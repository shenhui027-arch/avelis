"""从一个已展示的受治理成员发起确定性重查。客户端不能指定指标、日期或 SQL。"""

from __future__ import annotations

import time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from avelis import audit, charts
from avelis.analysis.dataset_access import can_read_dataset
from avelis.ask import service
from avelis.ask.intent import DimensionFilter, Intent
from avelis.governance.errors import Conflict, Forbidden, NotFound
from avelis.models import AnalysisDataset, AnalysisRun, AnalysisStep, Answer, User


class SelectionIn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    answer_id: str = Field(min_length=1, max_length=64)
    dimension: str = Field(min_length=1, max_length=255)
    value: str = Field(min_length=1, max_length=2000)
    time_grain: Literal["day"] = "day"
    run_id: str | None = Field(default=None, min_length=1, max_length=64)
    step_seq: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def paired_source(self):
        if (self.run_id is None) != (self.step_seq is None):
            raise ValueError("run_id and step_seq must be supplied together")
        return self


_HIDDEN = "答案不存在或无权访问"
_CHANGED = "口径或数据已变化，请重新问数"


def _contains(columns: list, rows: list, selection: SelectionIn) -> bool:
    if columns.count(selection.dimension) != 1:
        return False
    index = columns.index(selection.dimension)
    return any(
        len(row) > index
        and type(row[index]) in (str, int, float)
        and charts.category_label(row[index]) == selection.value
        for row in rows
    )


def _has_member(answer: Answer, selection: SelectionIn) -> bool:
    evidence, result = answer.evidence or {}, answer.result or {}
    name = selection.dimension
    if (evidence.get("pii_column_specs") or {}).get(name, {}).get("masked") or any(
        entry.get("column") == name for entry in evidence.get("pii_masking") or []
    ):
        return False
    return (result.get("column_roles") or {}).get(name, {}).get("role") == "dimension" and _contains(
        result.get("columns") or [], result.get("rows") or [], selection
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
            or step.args.get("dataset") != f"D{dataset.seq}"
            or not set(step.args.get("components") or []) & {"chart", "ranking", "table"}
            or not _contains(dataset.columns, dataset.rows, selection)
        ):
            raise NotFound(_HIDDEN)
    if not can_read_dataset(session, user, dataset) or not _has_member(answer, selection):
        raise NotFound(_HIDDEN)
    return answer


def select_member(session: Session, user: User, selection: SelectionIn, *, daily: bool) -> Answer:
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
    if not _has_member(current, selection):
        raise NotFound(_HIDDEN)
    if not daily:
        current.id, current.asked_at = source.id, source.asked_at
        current.steps = [{"node": "govern", "status": current.status}]
        audit.record(session, user, "answer.selection", "answer", source.id, dimension=selection.dimension)
        return current

    if (version.data_grain or "day") != "day":
        raise Conflict(_CHANGED)
    # 用户选中的是本期成员。去除原排名、占比和对比列，不把原来的 Top N 误用于日期。
    # 保留全部过滤器并取交集，不能用点选替换原有限制。
    trend = Intent(
        metric_code=intent.metric_code,
        start_date=intent.start_date,
        end_date=intent.end_date,
        time_grain=selection.time_grain,
        filters=[*intent.filters, DimensionFilter(dimension=selection.dimension, values=[selection.value])],
    )
    started = time.monotonic()
    answer = service.start_answer(
        session, user, source.question, "selection", None, origin="selection", origin_key=source.id
    )
    service.fulfil(session, user, trend, answer, catalog)
    if answer.status == "denied":
        raise NotFound(_HIDDEN)
    if answer.status != "answered" or set(answer.metric_version_ids) != set(source.metric_version_ids):
        raise Conflict(_CHANGED)
    answer.evidence["selection"] = selection.model_dump(exclude_none=True)
    answer.steps = [{"node": "govern", "status": answer.status}]
    return service.finish_answer(session, user, answer, started)
