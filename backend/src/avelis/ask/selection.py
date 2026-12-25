"""从一个已展示的受治理成员发起确定性重查。客户端不能指定指标、日期或 SQL。"""

from __future__ import annotations

import time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from avelis import audit, charts
from avelis.analysis.dataset_access import can_read_dataset
from avelis.analysis.ui import V2_DATA_COMPONENTS, referenced_datasets
from avelis.ask import service
from avelis.ask.intent import DimensionFilter, Intent
from avelis.governance.errors import Conflict, Forbidden, NotFound
from avelis.models import AnalysisDataset, AnalysisRun, AnalysisStep, Answer, User

_GRAIN_ORDER = {"day": 1, "week": 2, "month": 3}


class SelectionIn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    answer_id: str = Field(min_length=1, max_length=64)
    dimension: str = Field(min_length=1, max_length=255)
    value: str | None = Field(default=None, min_length=1, max_length=2000)
    values: list[str] | None = Field(default=None, min_length=2, max_length=10)
    time_grain: Literal["day", "week", "month"] = "day"
    drill_dimension: str | None = Field(default=None, min_length=1, max_length=255)
    run_id: str | None = Field(default=None, min_length=1, max_length=64)
    step_seq: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def validate_selection(self):
        if (self.run_id is None) != (self.step_seq is None):
            raise ValueError("run_id and step_seq must be supplied together")
        if self.value is None and not self.values:
            raise ValueError("value or values must be supplied")
        if self.value is not None and self.values is not None:
            raise ValueError("supply either value or values, not both")
        if self.values is not None:
            if any(not v or len(v) > 2000 for v in self.values):
                raise ValueError("each member in values must be a non-empty string")
            if len(set(self.values)) != len(self.values):
                raise ValueError("values must not contain duplicates")
        if self.drill_dimension is not None and self.drill_dimension == self.dimension:
            raise ValueError("drill_dimension must differ from dimension")
        return self

    @property
    def selected_values(self) -> list[str]:
        if self.values is not None:
            return list(self.values)
        assert self.value is not None
        return [self.value]


_HIDDEN = "答案不存在或无权访问"
_CHANGED = "口径或数据已变化，请重新问数"


def _contains_all(columns: list, rows: list, dimension: str, targets: list[str]) -> bool:
    if columns.count(dimension) != 1:
        return False
    index = columns.index(dimension)
    present = {
        charts.category_label(row[index]) for row in rows if len(row) > index and type(row[index]) in (str, int, float)
    }
    return all(target in present for target in targets)


def _is_masked(evidence: dict, name: str) -> bool:
    return bool(
        (evidence.get("pii_column_specs") or {}).get(name, {}).get("masked")
        or any(entry.get("column") == name for entry in evidence.get("pii_masking") or [])
    )


def _has_members(answer: Answer, selection: SelectionIn) -> bool:
    evidence, result = answer.evidence or {}, answer.result or {}
    name = selection.dimension
    if _is_masked(evidence, name):
        return False
    return (result.get("column_roles") or {}).get(name, {}).get("role") == "dimension" and _contains_all(
        result.get("columns") or [], result.get("rows") or [], name, selection.selected_values
    )


def _step_allows_selection(step: AnalysisStep, dataset_ref: str) -> bool:
    args = step.args or {}
    if isinstance(args.get("nodes"), list):
        if dataset_ref not in referenced_datasets(args):
            return False
        return any(isinstance(node, dict) and node.get("component") in V2_DATA_COMPONENTS for node in args["nodes"])
    return args.get("dataset") == dataset_ref and bool(
        set(args.get("components") or []) & {"chart", "ranking", "table"}
    )


def _source(session: Session, user: User, selection: SelectionIn) -> Answer:
    answer = session.get(Answer, selection.answer_id)
    if (
        answer is None
        or not user.is_active
        or answer.asked_by != user.id
        or answer.status != "answered"
        or answer.origin != "ask"
        or not answer.metric_version_ids
    ):
        raise NotFound(_HIDDEN)
    if selection.run_id is None:
        # 分析工具内部也会生成 origin=ask 的 Answer，不能只凭编号绕过数据集授权。
        if not answer.thread_id and session.scalar(
            select(AnalysisDataset.id).where(AnalysisDataset.answer_id == answer.id).limit(1)
        ):
            raise NotFound(_HIDDEN)
        dataset = AnalysisDataset(kind="governed", answer_id=answer.id, meta={})
    else:
        step = session.scalar(
            select(AnalysisStep)
            .join(AnalysisRun, AnalysisRun.id == AnalysisStep.run_id)
            .where(
                AnalysisRun.id == selection.run_id,
                AnalysisRun.user_id == user.id,
                AnalysisStep.seq == selection.step_seq,
                AnalysisStep.tool == "show_ui",
                AnalysisStep.status == "ok",
            )
        )
        dataset = session.get(AnalysisDataset, step.dataset_id) if step and step.dataset_id else None
        if (
            dataset is None
            or dataset.run_id != selection.run_id
            or dataset.answer_id != answer.id
            or dataset.kind != "governed"
            or dataset.inputs
            or (dataset.meta or {}).get("preview")
            or (dataset.meta or {}).get("closure")
            or (dataset.meta or {}).get("intent") != answer.intent
            or not _step_allows_selection(step, f"D{dataset.seq}")
            or not _contains_all(dataset.columns, dataset.rows, selection.dimension, selection.selected_values)
        ):
            raise NotFound(_HIDDEN)
    if not can_read_dataset(session, user, dataset) or not _has_members(answer, selection):
        raise NotFound(_HIDDEN)
    return answer


def _grain_allowed(data_grain: str | None, requested_grain: str) -> bool:
    base = _GRAIN_ORDER.get(data_grain or "day")
    target = _GRAIN_ORDER.get(requested_grain)
    return base is not None and target is not None and target >= base


def select_member(
    session: Session,
    user: User,
    selection: SelectionIn,
    *,
    daily: bool,
    mode: Literal["auto", "compare"] = "auto",
) -> Answer:
    source = _source(session, user, selection)
    try:
        intent = Intent.model_validate(source.intent)
    except ValidationError:
        raise Conflict(_CHANGED) from None
    if (
        intent.group_by != [selection.dimension]
        or intent.time_grain
        or not intent.start_date
        or not intent.end_date
        or len(intent.metric_codes) != 1
        or intent.metric_code != intent.metric_codes[0]
        or intent.clarification
        or source.recheck_status == "needs_recheck"
    ):
        raise Conflict(_CHANGED)
    try:
        catalog = service.visible_catalog(session, user, with_values=False)
    except Forbidden:
        raise NotFound(_HIDDEN) from None
    if intent.metric_code not in catalog.versions:
        raise NotFound(_HIDDEN)
    _, version = catalog.versions[intent.metric_code]
    if version.id not in source.metric_version_ids or version.status != "published":
        raise Conflict(_CHANGED)

    # 先按当前行级权限和脱敏策略重查来源，再验证成员。旧结果不能单独作为授权依据。
    current = service._scratch(source, user)
    current.origin = "selection"
    service.fulfil(session, user, intent, current, catalog)
    if current.status == "denied":
        raise NotFound(_HIDDEN)
    if current.status != "answered" or set(current.metric_version_ids) != set(source.metric_version_ids):
        raise Conflict(_CHANGED)
    if not _has_members(current, selection):
        raise NotFound(_HIDDEN)
    if not daily and mode != "compare":
        current.id, current.asked_at = source.id, source.asked_at
        current.steps = [{"node": "govern", "status": current.status}]
        audit.record(session, user, "answer.selection", "answer", source.id, dimension=selection.dimension)
        return current

    selected_values = selection.selected_values
    merged_filters = [*intent.filters, DimensionFilter(dimension=selection.dimension, values=selected_values)]

    if selection.drill_dimension is not None:
        allowed_dims = {d["name"] for d in (version.dimensions or []) if isinstance(d, dict) and d.get("name")}
        if selection.drill_dimension not in allowed_dims or _is_masked(
            current.evidence or {}, selection.drill_dimension
        ):
            raise Conflict(_CHANGED)
        drill_intent = Intent(
            metric_code=intent.metric_code,
            start_date=intent.start_date,
            end_date=intent.end_date,
            group_by=[selection.drill_dimension],
            filters=merged_filters,
        )
    elif mode == "compare" or selection.values is not None:
        if not _grain_allowed(getattr(version, "data_grain", None), selection.time_grain):
            raise Conflict(_CHANGED)
        drill_intent = Intent(
            metric_code=intent.metric_code,
            start_date=intent.start_date,
            end_date=intent.end_date,
            group_by=[selection.dimension],
            time_grain=selection.time_grain,
            filters=merged_filters,
        )
    else:
        if not _grain_allowed(getattr(version, "data_grain", None), selection.time_grain):
            raise Conflict(_CHANGED)
        # 用户选中的是本期成员。去除原排名、占比和对比列，不把原来的 Top N 误用于日期。
        # 保留全部过滤器并取交集，不能用点选替换原有限制。
        drill_intent = Intent(
            metric_code=intent.metric_code,
            start_date=intent.start_date,
            end_date=intent.end_date,
            time_grain=selection.time_grain,
            filters=merged_filters,
        )

    started = time.monotonic()
    answer = service.start_answer(
        session, user, source.question, "selection", None, origin="selection", origin_key=source.id
    )
    service.fulfil(session, user, drill_intent, answer, catalog)
    if answer.status == "denied":
        raise NotFound(_HIDDEN)
    if answer.status != "answered" or set(answer.metric_version_ids) != set(source.metric_version_ids):
        raise Conflict(_CHANGED)
    answer.evidence["selection"] = selection.model_dump(exclude_none=True)
    answer.steps = [{"node": "govern", "status": answer.status}]
    return service.finish_answer(session, user, answer, started)
