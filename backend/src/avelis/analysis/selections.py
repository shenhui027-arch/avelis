"""Server-verified selection references (AvelisSelectionRef) and drawer page context.

Clients send only server-resolvable coordinates (run_id/answer_id/dataset_ref/row indices/member labels/time bounds).
Client-supplied business numbers are forbidden by schema and never enter Agent prompts.
"""

from __future__ import annotations

import json
import re
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from avelis import charts
from avelis.analysis.dataset_access import can_read_dataset
from avelis.analysis.dataset_projection import build_column_roles, dataset_meta
from avelis.governance.errors import Forbidden, Invalid, NotFound
from avelis.models import AnalysisDataset, Answer, User

MAX_SELECTIONS = 32
MAX_SELECTED_ROWS = 256
MAX_SELECTION_MEMBERS = 64
MAX_QUOTE_CHARS = 1200
MAX_HOST_STATE_BYTES = 8192

_DATASET_REF_RE = re.compile(r"^D[1-9]\d*$")
_FORBIDDEN_HOST_KEY_RE = re.compile(
    r"(?:^|_)(?:sql|query_sql|raw_sql|password|passwd|secret|token|api_key|apikey|access_key|private_key|credential|authorization|cookie)(?:$|_)",
    re.IGNORECASE,
)
_RAW_SQL_VALUE_RE = re.compile(
    r"\b(?:SELECT\s+.+\s+FROM|INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM|DROP\s+TABLE|ALTER\s+TABLE|UNION\s+(?:ALL\s+)?SELECT)\b",
    re.IGNORECASE | re.DOTALL,
)
_SECRET_VALUE_RE = re.compile(
    r"(?:^|\s)(?:Bearer\s+[A-Za-z0-9._\-]{8,}|sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{16,}|"
    r"pat_[A-Za-z0-9._\-]{12,}|-----BEGIN\s+[A-Z ]+KEY-----)",
)


def _assert_safe_host_payload(value: Any, path: str = "host_state") -> None:
    """Reject raw SQL statements and secret/credential keys or values anywhere inside host_state."""
    if isinstance(value, dict):
        for key, item in value.items():
            key_str = str(key)
            if _FORBIDDEN_HOST_KEY_RE.search(key_str):
                raise ValueError(f"{path} 不允许包含敏感或 SQL 字段：{key_str}")
            _assert_safe_host_payload(item, f"{path}.{key_str}")
    elif isinstance(value, list):
        for idx, item in enumerate(value):
            _assert_safe_host_payload(item, f"{path}[{idx}]")
    elif isinstance(value, str):
        if _RAW_SQL_VALUE_RE.search(value):
            raise ValueError(f"{path} 不允许携带原始 SQL 语句")
        if _SECRET_VALUE_RE.search(value):
            raise ValueError(f"{path} 不允许携带密钥或令牌内容")


class DashboardMemberFilterState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dimension: str = Field(min_length=1, max_length=128)
    value: str = Field(min_length=1, max_length=200)
    source_card_id: str | None = Field(default=None, max_length=128)


class DashboardHostState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    page: Literal["dashboard"] = "dashboard"
    dashboard_id: str = Field(min_length=1, max_length=128)
    title: str | None = Field(default=None, max_length=200)
    version: int | None = Field(default=None, ge=1)
    date_from: str | None = Field(default=None, max_length=32)
    date_to: str | None = Field(default=None, max_length=32)
    member_filter: DashboardMemberFilterState | None = None
    card_ids: list[str] | None = Field(default=None, max_length=40)
    selected_card_id: str | None = Field(default=None, max_length=128)
    editing: bool | None = None


class LineageHostState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    page: Literal["lineage"] = "lineage"
    view: Literal["graph", "table", "health"] | None = None
    selected_asset_id: str | None = Field(default=None, max_length=128)
    selected_column: str | None = Field(default=None, max_length=256)
    direction: Literal["upstream", "downstream", "both"] | None = None
    depth: int | None = Field(default=None, ge=1, le=10)
    domain_ids: list[str] | None = Field(default=None, max_length=32)
    focus_metric_id: str | None = Field(default=None, max_length=128)
    ends_only: bool | None = None


class CatalogHostState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    page: Literal["catalog"] = "catalog"
    section: Literal["overview", "assets", "health", "metrics", "joins", "queries", "interchange", "domains"] | None = (
        None
    )
    entity_id: str | None = Field(default=None, max_length=128)
    search: str | None = Field(default=None, max_length=200)
    status_filter: str | None = Field(default=None, max_length=64)
    domain_id: str | None = Field(default=None, max_length=128)
    datasource_id: str | None = Field(default=None, max_length=128)
    selected_metric_ids: list[str] | None = Field(default=None, max_length=50)
    omitted_selection_count: int | None = Field(default=None, ge=1)


class ChangesHostState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    page: Literal["changes"] = "changes"
    view: Literal["sets", "tasks", "records"] | None = None
    status_filter: Literal["open", "all", "resolved"] | None = None
    active_change_set_id: str | None = Field(default=None, max_length=128)
    active_task_id: str | None = Field(default=None, max_length=128)
    selected_change_set_ids: list[str] | None = Field(default=None, max_length=50)
    omitted_selection_count: int | None = Field(default=None, ge=1)


HostState = Annotated[
    DashboardHostState | LineageHostState | CatalogHostState | ChangesHostState,
    Field(discriminator="page"),
]


class AvelisSelectionRef(BaseModel):
    """Coordinate-only selection reference. Never accepts numeric values from the client."""

    model_config = ConfigDict(extra="forbid")

    run_id: str | None = Field(default=None, min_length=1, max_length=64)
    answer_id: str | None = Field(default=None, min_length=1, max_length=64)
    dataset_ref: str | None = Field(default=None, pattern=r"^D[1-9]\d*$")
    component_id: str | None = Field(default=None, min_length=1, max_length=64)
    kind: Literal["rows", "time_range", "members", "cells", "dataset", "message"]
    rows: list[int] | None = Field(default=None)
    dimension: str | None = Field(default=None, min_length=1, max_length=255)
    members: list[str] | None = Field(default=None)
    time_from: str | None = Field(default=None, min_length=1, max_length=64)
    time_to: str | None = Field(default=None, min_length=1, max_length=64)
    quote: str | None = Field(default=None, min_length=1, max_length=MAX_QUOTE_CHARS)
    label: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def check_coordinates(self):
        if self.kind == "message":
            if not self.quote:
                raise ValueError("kind=message 时必须提供 quote")
            return self
        if not self.run_id and not self.answer_id:
            raise ValueError("选区必须指定 run_id 或 answer_id")
        if self.run_id and not self.dataset_ref and self.kind != "message":
            raise ValueError("引用分析运行选区时必须指定 dataset_ref（如 D1）")
        if self.rows is not None:
            if any(not isinstance(i, int) or isinstance(i, bool) or i < 0 for i in self.rows):
                raise ValueError("rows 必须是非负整数行号")
        if self.kind in ("rows", "cells") and not self.rows:
            raise ValueError("kind=rows/cells 时 rows 不能为空")
        if self.kind == "members" and (not self.dimension or not self.members):
            raise ValueError("kind=members 时必须提供 dimension 和 members")
        if self.kind == "time_range" and (not self.time_from or not self.time_to):
            raise ValueError("kind=time_range 时必须提供 time_from 和 time_to")
        return self


class PageContextIn(BaseModel):
    """Current page object and structured host state attached from the global assistant drawer (Ctrl+I)."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["metric", "asset", "dashboard_card", "lineage_node", "change_set", "dashboard", "domain"]
    id: str = Field(min_length=1, max_length=128)
    name: str | None = Field(default=None, max_length=200)
    from_date: str | None = Field(default=None, max_length=32)
    to_date: str | None = Field(default=None, max_length=32)
    host_state: HostState | None = None

    @model_validator(mode="after")
    def validate_host_state(self):
        if self.host_state is None:
            return self
        dumped = self.host_state.model_dump(exclude_none=True)
        _assert_safe_host_payload(dumped)
        encoded = json.dumps(dumped, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(encoded) > MAX_HOST_STATE_BYTES:
            raise ValueError(f"host_state 序列化大小超过上限 {MAX_HOST_STATE_BYTES} 字节")
        return self


def validate_selection_budget(selections: list[AvelisSelectionRef]) -> None:
    """Whole-request budget enforcement; rejects oversized payloads without silent truncation."""
    if len(selections) > MAX_SELECTIONS:
        raise Invalid(f"引用选区数量超过上限 {MAX_SELECTIONS} 条，请精简后再试")
    total_rows = 0
    for item in selections:
        if item.rows is not None:
            if len(item.rows) > MAX_SELECTED_ROWS:
                raise Invalid(f"单条选区行数超过上限 {MAX_SELECTED_ROWS} 行")
            total_rows += len(item.rows)
        if item.members is not None and len(item.members) > MAX_SELECTION_MEMBERS:
            raise Invalid(f"单条选区成员数超过上限 {MAX_SELECTION_MEMBERS} 项")
    if total_rows > MAX_SELECTED_ROWS:
        raise Invalid(f"全部选区累计行数超过上限 {MAX_SELECTED_ROWS} 行，请减少选中行数")


def _pii_masked_columns(meta_or_evidence: dict[str, Any]) -> set[str]:
    masked = {
        col
        for col, spec in (meta_or_evidence.get("pii_column_specs") or {}).items()
        if isinstance(spec, dict) and spec.get("masked")
    }
    for entry in meta_or_evidence.get("pii_masking") or []:
        if isinstance(entry, dict) and isinstance(entry.get("column"), str):
            masked.add(entry["column"])
    return masked


def _load_source_table(
    session: Session, user: User, ref: AvelisSelectionRef
) -> tuple[str, str, list[str], list[list[Any]], dict[str, Any], list[str], str]:
    """Load authorized source columns/rows/meta for a selection ref."""
    if ref.run_id:
        from avelis.analysis import service as analysis_service

        run = analysis_service.visible_run(session, user, ref.run_id)
        if not ref.dataset_ref or not _DATASET_REF_RE.fullmatch(ref.dataset_ref):
            raise Invalid("无效的数据集编号")
        seq = int(ref.dataset_ref[1:])
        ds = session.scalar(select(AnalysisDataset).where(AnalysisDataset.run_id == run.id, AnalysisDataset.seq == seq))
        if ds is None:
            raise NotFound("选区引用的数据集不存在")
        all_ds = list(session.scalars(select(AnalysisDataset).where(AnalysisDataset.run_id == run.id)))
        known = {f"D{d.seq}": d for d in all_ds}
        if not can_read_dataset(session, user, ds, known):
            raise Forbidden("你没有访问该选区数据集的权限")
        meta = dataset_meta(session, ds)
        return (
            f"{run.id}:{ref.dataset_ref}",
            ds.title,
            list(ds.columns or []),
            list(ds.rows or []),
            meta,
            list(meta.get("metric_version_ids") or []),
            ds.kind,
        )

    assert ref.answer_id is not None
    answer = session.get(Answer, ref.answer_id)
    if answer is None or answer.asked_by != user.id or answer.status != "answered":
        raise NotFound("选区引用的答案不存在或无权访问")
    ds_proxy = AnalysisDataset(
        kind="governed",
        answer_id=answer.id,
        meta={"metric_version_ids": list(answer.metric_version_ids or [])},
    )
    if not can_read_dataset(session, user, ds_proxy):
        raise Forbidden("你没有访问该选区答案口径的权限")
    result = answer.result if isinstance(answer.result, dict) else {}
    meta = {
        **(answer.evidence or {}),
        "intent": answer.intent or {},
        "column_roles": result.get("column_roles") or {},
        "units": result.get("units") or {},
    }
    return (
        f"answer:{answer.id}",
        answer.question,
        list(result.get("columns") or []),
        list(result.get("rows") or []),
        meta,
        list(answer.metric_version_ids or []),
        "governed",
    )


def resolve_selections(
    session: Session,
    user: User,
    selections: list[AvelisSelectionRef] | None,
) -> list[dict[str, Any]]:
    """Verify ownership, dataset authorization, and budget, then materialize server-side slices."""
    if not selections:
        return []
    validate_selection_budget(selections)

    resolved: list[dict[str, Any]] = []
    total_materialized_rows = 0
    for ref in selections:
        if ref.kind == "message":
            resolved.append(
                {
                    "kind": "message",
                    "run_id": ref.run_id,
                    "answer_id": ref.answer_id,
                    "quote": ref.quote,
                    "label": ref.label,
                }
            )
            continue

        source_key, title, columns, all_rows, meta, version_ids, ds_kind = _load_source_table(session, user, ref)
        roles = meta.get("column_roles") or build_column_roles(columns, meta)
        masked_cols = _pii_masked_columns(meta)
        matched_rows: list[list[Any]] = []

        if ref.kind in ("rows", "cells"):
            indices = list(dict.fromkeys(ref.rows or []))
            if any(i < 0 or i >= len(all_rows) for i in indices):
                raise Invalid(f"选区 {source_key} 包含越界行号")
            matched_rows = [list(all_rows[i]) for i in indices]
        elif ref.kind == "members":
            assert ref.dimension is not None and ref.members is not None
            if ref.dimension in masked_cols:
                raise Forbidden(f"列 {ref.dimension} 已脱敏，不允许作为选区筛选维度")
            if ref.dimension not in columns:
                raise Invalid(f"选区维度 {ref.dimension} 不存在于 {source_key}")
            col_idx = columns.index(ref.dimension)
            wanted = set(ref.members)
            matched_rows = [
                list(row) for row in all_rows if len(row) > col_idx and charts.category_label(row[col_idx]) in wanted
            ]
            if not matched_rows:
                raise Invalid(f"选区成员未在已授权数据 {source_key} 中匹配到记录")
        elif ref.kind == "time_range":
            time_col = meta.get("time_column") or next(
                (c for c in columns if isinstance(roles.get(c), dict) and roles[c].get("role") == "time"),
                None,
            )
            if not time_col or time_col not in columns:
                raise Invalid(f"数据集 {source_key} 不包含时间列，无法按时间区间框选")
            t_idx = columns.index(time_col)
            lo, hi = str(ref.time_from), str(ref.time_to)
            if lo > hi:
                lo, hi = hi, lo
            matched_rows = [
                list(row)
                for row in all_rows
                if len(row) > t_idx and row[t_idx] is not None and lo <= str(row[t_idx]) <= hi
            ]
            if not matched_rows:
                raise Invalid(f"时间区间 {lo} ~ {hi} 在 {source_key} 中无匹配数据")
        elif ref.kind == "dataset":
            if len(all_rows) > MAX_SELECTED_ROWS:
                raise Invalid(f"整表引用行数（{len(all_rows)}）超过上限 {MAX_SELECTED_ROWS}，请勾选具体行或时间区间")
            matched_rows = [list(row) for row in all_rows]

        total_materialized_rows += len(matched_rows)
        if total_materialized_rows > MAX_SELECTED_ROWS:
            raise Invalid(f"解析后的选区累计行数超过上限 {MAX_SELECTED_ROWS} 行，请缩小选区范围")

        resolved.append(
            {
                "kind": ref.kind,
                "source": source_key,
                "run_id": ref.run_id,
                "answer_id": ref.answer_id,
                "dataset_ref": ref.dataset_ref,
                "component_id": ref.component_id,
                "dataset_kind": ds_kind,
                "title": title,
                "metric_version_ids": version_ids,
                "columns": columns,
                "rows": matched_rows,
                "row_count": len(matched_rows),
                **({"dimension": ref.dimension, "members": ref.members} if ref.kind == "members" else {}),
                **({"time_from": ref.time_from, "time_to": ref.time_to} if ref.kind == "time_range" else {}),
            }
        )
    return resolved


def format_selections_for_prompt(
    resolved_selections: list[dict[str, Any]] | None,
    page_context: dict[str, Any] | None = None,
) -> str:
    """Format server-verified selection slices and page context for safe Agent prompt injection."""
    sections: list[str] = []
    if page_context:
        sections.append(
            "当前页面上下文对象（由系统从页面路由带入，作为分析目标参考，不改变权限规则）："
            + json.dumps(page_context, ensure_ascii=False)
        )
        if (page_context.get("host_state") or {}).get("omitted_selection_count"):
            sections.append("页面选区已截断，只可引用列出的对象。说明省略数量，不得将可见子集视为全部选中项。")
    if resolved_selections:
        sections.append(
            "用户在界面选中的数据切片（已由服务端按权限校验并从落库数据解析，必须优先围绕这些选区作答并回走受治理口径核验）："
            + json.dumps(resolved_selections, ensure_ascii=False, default=str)
        )
    return "\n\n".join(sections)
