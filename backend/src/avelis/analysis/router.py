"""Deterministic + pluggable-policy PresentationRouter for `avelis:ui:v2`.

Decides the optimal presentation modality from question intent and authorized dataset profiles:
  - `text_only`: narrative answer suffices (no dataset or trivial empty/single confirmation)
  - `single_widget`: one focused governed component (Chart / BarList / StatGrid / KeyValue / DataTable / Timeline)
  - `composed_surface`: multi-view orchestrated dashboard/report surface (`Grid` + 2–6 components, SpecStream enabled)
  - `whatif_workbench`: interactive sensitivity simulator workbench (`WhatIfSimulator` + baseline KPIs)

Pure functions exported cleanly for `@skill-router-builder` to wire into `analysis/agent.py`.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from avelis.analysis.dataset_projection import build_column_roles
from avelis.charts import recommend

PresentationMode = Literal["text_only", "single_widget", "composed_surface", "whatif_workbench"]

_WHATIF_RE = re.compile(
    r"(?:what[\s-]?if|敏感性|推演|模拟|假设|情景|弹性|如果.{0,12}(?:提高|降低|增加|减少|变动|调整)|测算)",
    re.IGNORECASE,
)
_ATTRIBUTION_RE = re.compile(r"(?:归因|为什么|原因|贡献|拆解|驱动|拉动|拖累|变化来源)", re.IGNORECASE)
_FORMULA_RE = re.compile(r"(?:公式|派生|组成|构成|计算口径|拆解树)", re.IGNORECASE)
_COMPARE_RE = re.compile(r"(?:对比|比较|差异|环比|同比|vs\b)", re.IGNORECASE)
_EXPLORE_RE = re.compile(r"(?:明细|排序|筛选|top\s*\d+|前\s*\d+|导出|探索)", re.IGNORECASE)
_TIMELINE_RE = re.compile(r"(?:时间线|历程|演变|节点|事件顺序)", re.IGNORECASE)
_DIAGRAM_RE = re.compile(r"(?:流程图|结构图|链路|架构图|拓扑|阶段流转)", re.IGNORECASE)


class DatasetProfile(BaseModel):
    """Compact shape summary of an authorized dataset used for presentation routing."""

    model_config = ConfigDict(extra="forbid")

    ref: str
    row_count: int = 0
    column_count: int = 0
    measure_count: int = 0
    dimension_count: int = 0
    has_time: bool = False
    has_change: bool = False
    has_formula: bool = False
    truncated: bool = False
    denominator_ok: bool = True
    chart_kinds: list[str] = Field(default_factory=list)


class RouteDecision(BaseModel):
    """Structured presentation routing decision consumed by the agent prompt and telemetry."""

    model_config = ConfigDict(extra="forbid")

    mode: PresentationMode
    recommended_components: list[str] = Field(default_factory=list)
    layout_hint: str = ""
    use_spec_stream: bool = False
    reason: str = ""
    confidence: float = Field(default=0.85, ge=0.0, le=1.0)


PolicyFn = Callable[[str, list[DatasetProfile]], RouteDecision | None]


def profile_dataset(ref: str, dataset: Any, meta: dict[str, Any] | None = None) -> DatasetProfile:
    """Build a deterministic `DatasetProfile` from an authorized dataset and its metadata."""
    meta = meta or {}
    columns = list(getattr(dataset, "columns", None) or [])
    rows = list(getattr(dataset, "rows", None) or [])
    roles = build_column_roles(columns, meta)
    role_values = [entry.get("role") for entry in roles.values()]
    truncated = bool(getattr(dataset, "truncated", False))
    intent = meta.get("intent") if isinstance(meta.get("intent"), dict) else {}
    has_share = bool(intent.get("share_by"))
    denominator_ok = not (truncated and has_share) and meta.get("denominator_ok") is not False

    chart_kinds: list[str] = []
    if columns and rows:
        try:
            recs = recommend(
                columns,
                rows,
                roles,
                meta.get("units") or {},
                meta.get("polarity") or {},
                meta.get("intent"),
            )
            chart_kinds = sorted({str(opt["kind"]) for opt in recs if opt.get("kind")})
        except Exception:  # noqa: BLE001
            chart_kinds = []

    return DatasetProfile(
        ref=ref,
        row_count=len(rows),
        column_count=len(columns),
        measure_count=sum(1 for r in role_values if r == "measure"),
        dimension_count=sum(1 for r in role_values if r == "dimension"),
        has_time="time" in role_values,
        has_change="change" in role_values,
        has_formula=bool(meta.get("formula_tree") or meta.get("derived_components")),
        truncated=truncated,
        denominator_ok=denominator_ok,
        chart_kinds=chart_kinds,
    )


class PresentationRouter:
    """Deterministic + optional policy-backed router choosing optimal `avelis:ui:v2` presentation."""

    def __init__(self, policy_fn: PolicyFn | None = None) -> None:
        self._policy_fn = policy_fn

    def route(self, question: str, profiles: list[DatasetProfile]) -> RouteDecision:
        if self._policy_fn is not None:
            custom = self._policy_fn(question, profiles)
            if custom is not None:
                return custom

        non_empty = [p for p in profiles if p.row_count > 0 and p.column_count > 0]
        if not non_empty:
            return RouteDecision(
                mode="text_only",
                recommended_components=[],
                layout_hint="无非空数据集，直接以受治理文字说明作答。",
                use_spec_stream=False,
                reason="no_non_empty_datasets",
                confidence=0.98,
            )

        q = question or ""
        any_measure = any(p.measure_count > 0 for p in non_empty)

        # 1. What-If / sensitivity simulation workbench
        if _WHATIF_RE.search(q) and any_measure:
            comps = ["Grid", "KpiStrip", "WhatIfSimulator"]
            if any(len(p.chart_kinds) > 0 for p in non_empty):
                comps.append("Chart")
            return RouteDecision(
                mode="whatif_workbench",
                recommended_components=comps,
                layout_hint="顶部放置 KpiStrip 展示基线，主体放置 WhatIfSimulator（参数绑定数据集列基准）。",
                use_spec_stream=True,
                reason="whatif_intent_detected",
                confidence=0.92,
            )

        # 2. Multi-dataset or rich analytical intent -> composed_surface
        is_multi = len(non_empty) >= 2
        wants_attr = bool(_ATTRIBUTION_RE.search(q))
        wants_formula = bool(_FORMULA_RE.search(q))
        wants_compare = bool(_COMPARE_RE.search(q))
        wants_explore = bool(_EXPLORE_RE.search(q))
        wants_diagram = bool(_DIAGRAM_RE.search(q))

        if is_multi or wants_attr or wants_formula or wants_diagram or (wants_compare and wants_explore):
            comps: list[str] = ["Grid", "Summary"]
            if any("kpi" in p.chart_kinds or p.row_count == 1 for p in non_empty):
                comps.append("KpiStrip")
            if wants_formula or any(p.has_formula for p in non_empty):
                comps.append("FormulaTree")
            if wants_attr or any(p.has_change for p in non_empty):
                comps.append("CausalFlow")
            if wants_diagram:
                comps.append("GovernedDiagram")
            if any(set(p.chart_kinds) - {"kpi"} for p in non_empty):
                comps.append("Chart")
            if wants_compare and any(p.row_count >= 2 and p.measure_count > 0 for p in non_empty):
                comps.append("CompareMatrix")
            if wants_explore or any(p.row_count >= 8 for p in non_empty):
                comps.append("OperationView")
            elif any(p.dimension_count > 0 and p.measure_count > 0 and p.row_count >= 2 for p in non_empty):
                comps.append("BarList")
            if any(p.truncated or not p.denominator_ok for p in non_empty):
                comps.append("GovernanceImpactCard")
            # Deduplicate preserving order
            unique_comps = list(dict.fromkeys(comps))
            return RouteDecision(
                mode="composed_surface",
                recommended_components=unique_comps,
                layout_hint="使用 Grid 自适应排版组合概览、主视图与交互探索表，推荐输出紧凑 SpecStream。",
                use_spec_stream=True,
                reason="multi_dataset_or_composite_intent",
                confidence=0.88,
            )

        # 3. Single dataset routing
        p = non_empty[0]
        if p.row_count == 1 and p.column_count == 1:
            return RouteDecision(
                mode="single_widget",
                recommended_components=["StatGrid"],
                layout_hint="单值结果优先使用紧凑 StatGrid 或直接文本汇报。",
                use_spec_stream=False,
                reason="single_scalar_dataset",
                confidence=0.9,
            )
        if p.row_count == 1 and p.column_count > 1:
            comp = "KpiStrip" if "kpi" in p.chart_kinds or p.measure_count >= 2 else "KeyValue"
            return RouteDecision(
                mode="single_widget",
                recommended_components=[comp],
                layout_hint=f"单行多列结果适合使用 {comp} 清晰呈现各字段。",
                use_spec_stream=False,
                reason="single_row_profile",
                confidence=0.88,
            )
        if _TIMELINE_RE.search(q) and p.has_time:
            return RouteDecision(
                mode="single_widget",
                recommended_components=["Timeline"],
                layout_hint="按时间列顺序展示 Timeline。",
                use_spec_stream=False,
                reason="timeline_intent",
                confidence=0.86,
            )
        if wants_explore and p.row_count >= 5:
            return RouteDecision(
                mode="single_widget",
                recommended_components=["OperationView"],
                layout_hint="使用 OperationView 提供客户端排序、Top-N 与派生列探索。",
                use_spec_stream=False,
                reason="interactive_exploration_intent",
                confidence=0.88,
            )
        non_kpi_charts = [k for k in p.chart_kinds if k != "kpi"]
        if non_kpi_charts:
            return RouteDecision(
                mode="single_widget",
                recommended_components=["Chart"],
                layout_hint=f"推荐单一 Chart（可选图种：{', '.join(non_kpi_charts[:3])}）。",
                use_spec_stream=False,
                reason="single_chartable_dataset",
                confidence=0.86,
            )
        if p.dimension_count > 0 and p.measure_count > 0 and p.row_count >= 2:
            return RouteDecision(
                mode="single_widget",
                recommended_components=["BarList"],
                layout_hint="维度+度量数据适合使用 BarList 展示排名。",
                use_spec_stream=False,
                reason="single_ranking_dataset",
                confidence=0.84,
            )
        return RouteDecision(
            mode="single_widget",
            recommended_components=["DataTable"],
            layout_hint="使用 DataTable 呈现明细数据。",
            use_spec_stream=False,
            reason="fallback_table",
            confidence=0.8,
        )


def route_presentation(
    question: str,
    datasets_by_ref: dict[str, Any],
    meta_by_ref: dict[str, dict[str, Any]] | None = None,
    *,
    router: PresentationRouter | None = None,
) -> RouteDecision:
    """Convenience entry point for `agent.py` to compute a governed presentation route."""
    meta_map = meta_by_ref or {}
    profiles = [profile_dataset(ref, ds, meta_map.get(ref)) for ref, ds in datasets_by_ref.items()]
    active_router = router or PresentationRouter()
    return active_router.route(question, profiles)


def render_routing_prompt(decision: RouteDecision) -> str:
    """Render a compact agent prompt instruction from a `RouteDecision`."""
    if decision.mode == "text_only":
        return f"呈现路由：text_only（{decision.layout_hint}）。本轮无需调用 show_ui。"
    comps = " / ".join(decision.recommended_components)
    wire_hint = "优先使用紧凑 spec_stream JSONL 格式。" if decision.use_spec_stream else "可使用标准 nodes 数组。"
    return (
        f"呈现路由：{decision.mode}；推荐组件：{comps}。"
        f"{decision.layout_hint}{wire_hint}严禁内联手填业务数字，数据组件必须绑定已有数据集编号 Dn。"
    )
