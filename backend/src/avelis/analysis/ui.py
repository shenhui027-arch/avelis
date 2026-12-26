"""The model chooses components; surfaces reference authorized datasets with server-projected provenance."""

from __future__ import annotations

import json
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from avelis.analysis.dataset_projection import build_column_roles
from avelis.analysis.genui_catalog_generated import (
    ALLOWED_A2UI_ACTIONS,
    ALLOWED_DIRECTIVES,
    CATALOG_V2,
    FORBIDDEN_INLINE_DATA_KEYS,
    MAX_SURFACE_DATASETS,
    MAX_SURFACE_DEPTH,
    MAX_SURFACE_NODES,
    V2_ALL_COMPONENTS,
    V2_DATA_COMPONENTS,
    V2_INTERACTIVE_COMPONENTS,
    V2_LAYOUT_COMPONENTS,
    V2ComponentName,
    render_catalog_prompt,
)
from avelis.analysis.genui_ops import (
    project_causal_flow_node,
    project_formula_tree_node,
    project_governed_diagram_node,
    project_whatif_node,
    validate_directives,
    validate_operation_node,
    validate_surface_text_safety,
)
from avelis.analysis.spec_stream import decode_spec_stream, preview_spec_stream
from avelis.charts import recommend

CATALOG_V1 = "avelis:analysis:v1"

Widget = Literal["chart", "ranking", "compare", "table", "kpi"]
COMPONENTS = {
    "chart": "DatasetChart",
    "ranking": "DatasetRanking",
    "compare": "DatasetCompare",
    "table": "DatasetTable",
    "kpi": "DatasetKpi",
    "text": "DatasetText",
}

__all__ = [
    "ALLOWED_A2UI_ACTIONS",
    "ALLOWED_DIRECTIVES",
    "CATALOG_V1",
    "CATALOG_V2",
    "FORBIDDEN_INLINE_DATA_KEYS",
    "MAX_SURFACE_DATASETS",
    "MAX_SURFACE_DEPTH",
    "MAX_SURFACE_NODES",
    "V2_ALL_COMPONENTS",
    "V2_DATA_COMPONENTS",
    "V2_INTERACTIVE_COMPONENTS",
    "V2_LAYOUT_COMPONENTS",
    "V2ComponentName",
    "render_catalog_prompt",
]

_DATASET_REF_RE = re.compile(r"^D[1-9]\d*$")
_NODE_ID_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$")
_UNSAFE_PATH_SEGMENTS = frozenset({"__proto__", "prototype", "constructor"})


def _is_safe_path(path: str) -> bool:
    if not path or not path.startswith("/") or len(path) > 128:
        return False
    return not any(seg in _UNSAFE_PATH_SEGMENTS for seg in path.split("/"))


class ProvenanceBinding(BaseModel):
    """Server-projected provenance attached to every data component in avelis:ui:v2."""

    model_config = ConfigDict(extra="forbid")

    dataset_ref: str
    metric_version_ids: list[str] = Field(default_factory=list)
    kind: str
    truncated: bool = False
    denominator_ok: bool = True
    row_count: int = 0
    title: str | None = None
    window: dict[str, Any] = Field(default_factory=dict)


class UiTabSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=120)
    child: str = Field(pattern=r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$")


class UiStepSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200)
    detail: str | None = Field(default=None, max_length=500)
    state: Literal["done", "current", "pending", "failed"] = "done"


class UiOptionSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=200)
    value: str = Field(min_length=1, max_length=200)


class UiActionSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Literal[
        "clarify_select",
        "rerun_window",
        "drill_member",
        "apply_filter",
        "confirm_proposal",
        "pin_to_dashboard",
    ]
    label: str = Field(min_length=1, max_length=120)
    variant: Literal["primary", "secondary", "ghost"] = "secondary"
    dataset: str | None = Field(default=None, pattern=r"^D[1-9]\d*$")
    payload: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_payload(self):
        if any(k in {"url", "href", "openUrl", "sql"} for k in self.payload):
            raise ValueError("action payload 禁止包含 url/openUrl/sql 字段")
        return self


class WhatIfControlSpec(BaseModel):
    """Governed parameter slider for WhatIfSimulator.

    When `column` is provided, the server resolves the authoritative baseline from `dataset.rows[row_index][column]`.
    When `column` is omitted, the control represents a relative assumption parameter (e.g. price_delta_pct).
    """

    model_config = ConfigDict(extra="forbid")

    key: str = Field(pattern=r"^[a-zA-Z_][a-zA-Z0-9_]{0,31}$")
    label: str = Field(min_length=1, max_length=120)
    column: str | None = Field(default=None, max_length=128)
    row_index: int = Field(default=0, ge=0, le=500)
    min_factor: float | None = Field(default=None, ge=-10.0, le=10.0)
    max_factor: float | None = Field(default=None, ge=-10.0, le=20.0)
    min: float | None = None
    max: float | None = None
    step: float | None = Field(default=None, gt=0)
    default: float | None = None
    unit: str | None = Field(default=None, max_length=32)


class WhatIfMetricSpec(BaseModel):
    """Declarative safe arithmetic formula evaluated against declared WhatIfControlSpec keys."""

    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=120)
    expr: str = Field(min_length=1, max_length=256)
    unit: str | None = Field(default=None, max_length=32)
    max_value: float | None = Field(default=None, gt=0)
    warn_at: float | None = None
    bad_at: float | None = None
    invert_tone: bool = False


class OperationConfigSpec(BaseModel):
    """Interactive exploration configuration for OperationView (all values strictly sourced from dataset)."""

    model_config = ConfigDict(extra="forbid")

    sort_by: str | None = Field(default=None, max_length=128)
    order: Literal["asc", "desc"] = "desc"
    limit: int | None = Field(default=None, ge=1, le=100)
    filter_column: str | None = Field(default=None, max_length=128)
    filter_values: list[str] | None = Field(default=None, max_length=50)
    derived_mode: Literal["none", "share", "baseline_diff", "rank"] = "none"


class FormulaTreeNodeSpec(BaseModel):
    """Governed node inside a `FormulaTree` breakdown (values are projected strictly from dataset columns)."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$")
    label: str = Field(min_length=1, max_length=120)
    column: str | None = Field(default=None, max_length=128)
    row_index: int = Field(default=0, ge=0, le=500)
    operator: Literal["+", "-", "*", "/", "="] | None = None
    expression: str | None = Field(default=None, max_length=256)
    unit: str | None = Field(default=None, max_length=32)
    tone: Literal["neutral", "accent", "ok", "warn", "danger"] = "neutral"
    children: list[str] = Field(default_factory=list, max_length=12)


class DiagramNodeSpec(BaseModel):
    """Whitelisted node inside a `GovernedDiagram` (numeric values must come from `metric_column`)."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$")
    label: str = Field(min_length=1, max_length=120)
    role: str | None = Field(default=None, max_length=80)
    tone: Literal["neutral", "accent", "ok", "warn", "danger"] = "neutral"
    metric_column: str | None = Field(default=None, max_length=128)
    row_index: int = Field(default=0, ge=0, le=500)


class DiagramEdgeSpec(BaseModel):
    """Whitelisted directed edge inside a `GovernedDiagram` (weights must come from `weight_column`)."""

    model_config = ConfigDict(extra="forbid")

    source: str = Field(pattern=r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$")
    target: str = Field(pattern=r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$")
    label: str | None = Field(default=None, max_length=80)
    weight_column: str | None = Field(default=None, max_length=128)
    row_index: int = Field(default=0, ge=0, le=500)


class GovernedDiagramSpec(BaseModel):
    """Whitelisted structural diagram specification rendered strictly with Avelis design tokens."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["flow", "hierarchy", "stage"] = "flow"
    direction: Literal["LR", "TB"] = "LR"
    nodes: list[DiagramNodeSpec] = Field(min_length=1, max_length=32)
    edges: list[DiagramEdgeSpec] = Field(default_factory=list, max_length=64)


class UiNodeSpec(BaseModel):
    """Declarative node for avelis:ui:v2. Data components must bind a dataset ref and never carry raw numbers."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$")
    component: V2ComponentName
    dataset: str | None = Field(default=None, pattern=r"^D[1-9]\d*$")
    children: list[str] | None = Field(default=None, min_length=1, max_length=32)
    columns: int | None = Field(default=None, ge=1, le=4)
    title: str | None = Field(default=None, max_length=200)
    subtitle: str | None = Field(default=None, max_length=300)
    text: str | None = Field(default=None, max_length=2000)
    tone: Literal["info", "good", "warn", "bad", "neutral"] | None = None
    kind: str | None = Field(default=None, max_length=64)
    tabs: list[UiTabSpec] | None = Field(default=None, min_length=1, max_length=8)
    steps: list[UiStepSpec] | None = Field(default=None, min_length=1, max_length=20)
    options: list[UiOptionSpec] | None = Field(default=None, min_length=1, max_length=50)
    actions: list[UiActionSpec] | None = Field(default=None, min_length=1, max_length=8)
    whatif_controls: list[WhatIfControlSpec] | None = Field(default=None, min_length=1, max_length=6)
    whatif_metrics: list[WhatIfMetricSpec] | None = Field(default=None, min_length=1, max_length=6)
    operation: OperationConfigSpec | None = None
    formula_nodes: list[FormulaTreeNodeSpec] | None = Field(default=None, min_length=1, max_length=32)
    diagram_spec: GovernedDiagramSpec | None = None
    directives: dict[str, Any] | None = None
    bind_path: str | None = Field(default=None, max_length=128)
    selection_mode: Literal["single", "multiple"] | None = None
    limit: int | None = Field(default=None, ge=1, le=50)
    order: Literal["asc", "desc"] | None = None
    measure: str | None = Field(default=None, max_length=128)
    dimension: str | None = Field(default=None, max_length=128)
    target_column: str | None = Field(default=None, max_length=128)
    time_column: str | None = Field(default=None, max_length=128)
    columns_filter: list[str] | None = Field(default=None, min_length=1, max_length=16)
    row_index: int | None = Field(default=None, ge=0, le=500)
    max_value: float | None = Field(default=None, gt=0)
    collapsible: bool | None = None

    @model_validator(mode="before")
    @classmethod
    def normalize_common_aliases(cls, raw: Any) -> Any:
        """将模型常见的良性字段别名归一化到规范字段，同时严格保留零直填数值安全红线。"""
        if not isinstance(raw, dict):
            return raw
        comp = raw.get("component")
        if comp in V2_DATA_COMPONENTS:
            bad = sorted(FORBIDDEN_INLINE_DATA_KEYS & set(raw.keys()))
            if bad:
                raise ValueError(
                    f"节点 ({comp}) 严禁模型直填业务数据字段：{', '.join(bad)}；请通过 dataset 引用后端数据集"
                )
        node = dict(raw)
        # 数据集引用别名
        for alias in ("dataset_ref", "data_ref"):
            if alias in node:
                val = node.pop(alias)
                if "dataset" not in node and isinstance(val, str):
                    node["dataset"] = val
        # 图表类型别名
        for alias in ("chart_kind", "chart_type"):
            if alias in node:
                val = node.pop(alias)
                if "kind" not in node and isinstance(val, str):
                    node["kind"] = val
        # 文案别名
        if "description" in node:
            val = node.pop("description")
            if "subtitle" not in node and isinstance(val, str):
                node["subtitle"] = val
        for alias in ("content", "body"):
            if alias in node:
                val = node.pop(alias)
                if "text" not in node and isinstance(val, str):
                    node["text"] = val
        # 列/度量选择别名（模型常写 measures / fields / metrics / columns: list[str]）
        if "measures" in node:
            val = node.pop("measures")
            if isinstance(val, str) and "measure" not in node:
                node["measure"] = val
            elif isinstance(val, list) and val and all(isinstance(x, str) for x in val):
                if "columns_filter" not in node:
                    node["columns_filter"] = val[:16]
                if len(val) == 1 and "measure" not in node:
                    node["measure"] = val[0]
        if "columns" in node and isinstance(node["columns"], list):
            col_list = node.pop("columns")
            if col_list and all(isinstance(x, str) for x in col_list) and "columns_filter" not in node:
                node["columns_filter"] = col_list[:16]
        for alias in ("fields", "metrics"):
            if alias in node:
                val = node.pop(alias)
                if (
                    isinstance(val, list)
                    and val
                    and all(isinstance(x, str) for x in val)
                    and "columns_filter" not in node
                ):
                    node["columns_filter"] = val[:16]
        # 排序提示别名（模型常在 DataTable / BarList / OperationView 上写 sort / sort_by / sort_order）
        if "sort" in node:
            sort_val = node.pop("sort")
            if isinstance(sort_val, str) and sort_val in ("asc", "desc") and "order" not in node:
                node["order"] = sort_val
            elif isinstance(sort_val, dict):
                sort_dir = sort_val.get("order") or sort_val.get("dir") or sort_val.get("direction")
                if isinstance(sort_dir, str) and sort_dir in ("asc", "desc") and "order" not in node:
                    node["order"] = sort_dir
                if comp == "OperationView":
                    op = dict(node.get("operation") or {}) if isinstance(node.get("operation"), dict) else {}
                    sort_col = sort_val.get("by") or sort_val.get("column") or sort_val.get("sort_by")
                    if isinstance(sort_col, str) and "sort_by" not in op:
                        op["sort_by"] = sort_col
                    if isinstance(sort_dir, str) and sort_dir in ("asc", "desc") and "order" not in op:
                        op["order"] = sort_dir
                    if op:
                        node["operation"] = op
        if "sort_by" in node:
            sort_col = node.pop("sort_by")
            if comp == "OperationView" and isinstance(sort_col, str):
                op = dict(node.get("operation") or {}) if isinstance(node.get("operation"), dict) else {}
                op.setdefault("sort_by", sort_col)
                node["operation"] = op
        if "sort_order" in node:
            sort_dir = node.pop("sort_order")
            if isinstance(sort_dir, str) and sort_dir in ("asc", "desc") and "order" not in node:
                node["order"] = sort_dir
        return node

    @model_validator(mode="after")
    def check_node(self):
        if self.bind_path is not None and not _is_safe_path(self.bind_path):
            raise ValueError("bind_path 必须是合法的 JSON Pointer 且不能包含受保护键名")
        for text_field in (self.title, self.subtitle, self.text):
            if not validate_surface_text_safety(text_field):
                raise ValueError("节点文本禁止包含脚本标签或危险协议")
        if self.component in ("Grid", "Section") and not self.children:
            raise ValueError(f"{self.component} 必须包含至少一个子节点 children")
        if self.component == "Tabs" and not self.tabs:
            raise ValueError("Tabs 必须包含至少一个标签页 tabs")
        if self.component != "Tabs" and self.tabs is not None:
            raise ValueError("仅 Tabs 组件支持 tabs 属性")
        if self.component == "Steps" and not self.steps:
            raise ValueError("Steps 必须包含 steps 列表")
        if self.component != "Steps" and self.steps is not None:
            raise ValueError("仅 Steps 组件支持 steps 属性")
        if self.component in ("ChoicePicker", "FilterBar") and not self.options:
            raise ValueError(f"{self.component} 必须包含 options 选项列表")
        if self.component not in ("ChoicePicker", "FilterBar") and self.options is not None:
            raise ValueError("仅 ChoicePicker 和 FilterBar 支持 options 属性")
        if self.component == "ActionBar" and not self.actions:
            raise ValueError("ActionBar 必须包含至少一个受治理动作 actions")
        if self.component != "ActionBar" and self.actions is not None:
            raise ValueError("仅 ActionBar 支持 actions 属性")
        if self.component == "WhatIfSimulator" and (not self.whatif_controls or not self.whatif_metrics):
            raise ValueError("WhatIfSimulator 必须同时提供 whatif_controls 与 whatif_metrics")
        if self.component != "WhatIfSimulator" and (
            self.whatif_controls is not None or self.whatif_metrics is not None
        ):
            raise ValueError("仅 WhatIfSimulator 支持 whatif_controls 与 whatif_metrics 属性")
        if self.component != "OperationView" and self.operation is not None:
            raise ValueError("仅 OperationView 支持 operation 属性")
        if self.component == "FormulaTree" and not self.formula_nodes:
            raise ValueError("FormulaTree 必须提供 formula_nodes 节点列表")
        if self.component != "FormulaTree" and self.formula_nodes is not None:
            raise ValueError("仅 FormulaTree 支持 formula_nodes 属性")
        if self.component == "GovernedDiagram" and self.diagram_spec is None:
            raise ValueError("GovernedDiagram 必须提供 diagram_spec 结构定义")
        if self.component != "GovernedDiagram" and self.diagram_spec is not None:
            raise ValueError("仅 GovernedDiagram 支持 diagram_spec 属性")
        if self.directives is not None:
            validate_directives(self.directives)
        if self.component in V2_DATA_COMPONENTS and self.children is not None:
            raise ValueError(f"数据组件 {self.component} 不能包含 children")
        if self.component in V2_INTERACTIVE_COMPONENTS and self.children is not None:
            raise ValueError(f"交互组件 {self.component} 不能包含 children")
        return self


class ShowUiArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # v1 兼容字段
    dataset: str | None = Field(default=None, pattern=r"^D[1-9]\d*$", description="本次运行的数据集编号，例如 D1")
    components: list[Widget] | None = Field(
        default=None, min_length=1, max_length=5, description="v1：按页面显示顺序列出需要的组件"
    )
    chart_kind: str | None = Field(None, description="可选，已有图表的 kind，例如 pie 或 line")

    # v2 扩展字段（avelis:ui:v2 多数据集与声明式组件树）
    datasets: list[str] | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_SURFACE_DATASETS,
        description="v2：单 Surface 绑定的数据集编号列表（最多 4 个）",
    )
    panel_id: str | None = Field(
        default=None, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$", description="同轮局部修订标识"
    )
    nodes: list[UiNodeSpec] | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_SURFACE_NODES,
        description="v2：声明式组件树平铺节点（必须包含 id=root）",
    )
    spec_stream: str | None = Field(
        default=None,
        max_length=65_536,
        description="v2 可选：紧凑 JSONL SpecStream 增量指令（+node/~prop/=state），与 nodes 二选一",
    )
    data_model: dict[str, Any] | None = Field(
        default=None, description="可选：仅限交互控件绑定初值（禁止放业务明细行）"
    )

    @model_validator(mode="before")
    @classmethod
    def reject_inline_business_numbers(cls, raw: Any) -> Any:
        if not isinstance(raw, dict):
            return raw
        if raw.get("spec_stream") is not None:
            if raw.get("nodes") is not None:
                raise ValueError("不能同时提供 nodes 与 spec_stream")
            decoded = decode_spec_stream(raw["spec_stream"])
            raw = {
                **raw,
                "nodes": decoded.nodes,
                "data_model": {**(decoded.data_model or {}), **(raw.get("data_model") or {})} or None,
            }
        nodes = raw.get("nodes")
        if isinstance(nodes, list):
            for idx, node in enumerate(nodes):
                if not isinstance(node, dict):
                    continue
                comp = node.get("component")
                if comp in V2_DATA_COMPONENTS:
                    bad = sorted(FORBIDDEN_INLINE_DATA_KEYS & set(node.keys()))
                    if bad:
                        raise ValueError(
                            f"nodes[{idx}] ({comp}) 严禁模型直填业务数据字段："
                            f"{', '.join(bad)}；请通过 dataset 引用后端数据集"
                        )
        return raw

    @model_validator(mode="after")
    def check_layout(self):
        if self.nodes is None:
            # v1 模式
            if self.dataset is None or not self.components:
                raise ValueError("v1 模式需要同时提供 dataset 与 components")
            if len(self.components) != len(set(self.components)):
                raise ValueError("同一种组件只能选择一次")
            if self.chart_kind is not None and "chart" not in self.components:
                raise ValueError("指定 chart_kind 时需要 chart 组件")
            if self.datasets is not None:
                raise ValueError("v1 模式请使用 dataset，多数据集编排请提供 nodes")
            return self

        # v2 模式
        if self.components is not None:
            raise ValueError("不能同时提供 v1 components 与 v2 nodes")
        if self.datasets is not None:
            for ref in self.datasets:
                if not _DATASET_REF_RE.fullmatch(ref):
                    raise ValueError(f"非法数据集编号：{ref}")
            if len(self.datasets) != len(set(self.datasets)):
                raise ValueError("datasets 中存在重复的数据集编号")
        if self.data_model is not None:
            _validate_data_model(self.data_model)

        by_id: dict[str, UiNodeSpec] = {}
        for node in self.nodes:
            if node.id in by_id:
                raise ValueError(f"存在重复节点 id：{node.id}")
            by_id[node.id] = node
        if "root" not in by_id:
            raise ValueError("v2 nodes 必须包含 id='root' 的根节点")

        default_ds = self.dataset or (self.datasets[0] if self.datasets and len(self.datasets) == 1 else None)
        all_refs: list[str] = []
        if self.dataset:
            all_refs.append(self.dataset)
        if self.datasets:
            all_refs.extend(self.datasets)

        # 树可达性、无环、单亲与深度校验
        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(nid: str, depth: int) -> None:
            if depth > MAX_SURFACE_DEPTH:
                raise ValueError(f"组件嵌套深度超过上限 {MAX_SURFACE_DEPTH}")
            if nid in visiting:
                raise ValueError(f"组件树存在环引用：{nid}")
            if nid in visited:
                raise ValueError(f"组件 {nid} 被重复引用，请使用独立节点 id")
            node = by_id.get(nid)
            if node is None:
                raise ValueError(f"引用了不存在的节点：{nid}")
            visiting.add(nid)
            visited.add(nid)
            if node.component in V2_DATA_COMPONENTS:
                ref = node.dataset or default_ds
                if not ref:
                    raise ValueError(f"数据组件 {node.id} ({node.component}) 必须绑定有效的数据集编号 dataset")
                all_refs.append(ref)
            elif node.dataset:
                all_refs.append(node.dataset)
            if node.children:
                for cid in node.children:
                    visit(cid, depth + 1)
            if node.tabs:
                for tab in node.tabs:
                    visit(tab.child, depth + 1)
            visiting.remove(nid)

        visit("root", 0)
        if len(visited) != len(by_id):
            unreachable = sorted(set(by_id) - visited)
            raise ValueError(f"存在无法从 root 到达的孤立节点：{', '.join(unreachable)}")

        unique_refs = list(dict.fromkeys(all_refs))
        if len(unique_refs) > MAX_SURFACE_DATASETS:
            raise ValueError(f"单次 Surface 最多绑定 {MAX_SURFACE_DATASETS} 个数据集，当前引用了 {len(unique_refs)} 个")
        return self


def _validate_data_model(data_model: dict[str, Any], depth: int = 0) -> None:
    if depth > 4:
        raise ValueError("data_model 嵌套层级过深")
    if len(data_model) > 32:
        raise ValueError("data_model 顶层键数量过多")
    for key, value in data_model.items():
        if key in _UNSAFE_PATH_SEGMENTS:
            raise ValueError(f"data_model 包含受保护键名：{key}")
        if isinstance(value, dict):
            _validate_data_model(value, depth + 1)
        elif isinstance(value, list):
            if len(value) > 32:
                raise ValueError("data_model 数组长度超过 32，禁止放入数据集行")
            for item in value:
                if not isinstance(item, (str, int, float, bool)) and item is not None:
                    raise ValueError("data_model 数组只允许基础标量初值")
        elif not isinstance(value, (str, int, float, bool)) and value is not None:
            raise ValueError("data_model 只允许基础类型")


def is_v2_args(args: dict[str, Any]) -> bool:
    return (isinstance(args.get("nodes"), list) and len(args["nodes"]) > 0) or (
        isinstance(args.get("spec_stream"), str) and bool(args["spec_stream"].strip())
    )


def referenced_datasets(args: dict[str, Any]) -> list[str]:
    """Return unique Dn references bound by a v1 or v2 show_ui payload in stable order."""
    refs: list[str] = []
    if isinstance(args.get("dataset"), str) and _DATASET_REF_RE.fullmatch(args["dataset"]):
        refs.append(args["dataset"])
    if isinstance(args.get("datasets"), list):
        for ref in args["datasets"]:
            if isinstance(ref, str) and _DATASET_REF_RE.fullmatch(ref):
                refs.append(ref)
    nodes = args.get("nodes")
    if not nodes and isinstance(args.get("spec_stream"), str):
        try:
            nodes = decode_spec_stream(args["spec_stream"]).nodes
        except ValueError:
            nodes = []
    if isinstance(nodes, list):
        for node in nodes:
            if (
                isinstance(node, dict)
                and isinstance(node.get("dataset"), str)
                and _DATASET_REF_RE.fullmatch(node["dataset"])
            ):
                refs.append(node["dataset"])
    return list(dict.fromkeys(refs))


def widget_options(dataset, meta: dict, *, include_charts: bool = True) -> tuple[set[str], set[str]]:
    roles = build_column_roles(dataset.columns, meta)
    role_names = {entry["role"] for entry in roles.values()}
    available = {"table"}
    if len(dataset.rows) >= 2 and "measure" in role_names:
        if "dimension" in role_names:
            available.add("ranking")
        if role_names & {"dimension", "time"}:
            available.add("compare")
    chart_kinds = set()
    if include_charts:
        options = recommend(
            dataset.columns,
            dataset.rows,
            roles,
            meta.get("units") or {},
            meta.get("polarity") or {},
            meta.get("intent"),
        )
        kinds = {option["kind"] for option in options}
        if "kpi" in kinds:
            available.add("kpi")
        chart_kinds = kinds - {"kpi"}
        if chart_kinds:
            available.add("chart")
    return available, chart_kinds


def validate_widgets(components: list[Widget], chart_kind: str | None, dataset, meta: dict) -> None:
    available, chart_kinds = widget_options(dataset, meta, include_charts=bool(set(components) & {"chart", "kpi"}))
    if chart_kind is not None and chart_kind not in chart_kinds:
        raise ValueError(f"此数据集不支持 {chart_kind}。可选图表：{'、'.join(sorted(chart_kinds)) or '无'}")
    if missing := set(components) - available:
        raise ValueError(f"此数据集不支持所选组件：{'、'.join(sorted(missing))}")


def build_provenance(dataset, meta: dict, *, ref: str | None = None, chart_kind: str | None = None) -> dict[str, Any]:
    """Build immutable server-projected ProvenanceBinding for a dataset."""
    dataset_ref = ref or f"D{dataset.seq}"
    truncated = bool(getattr(dataset, "truncated", False))
    intent = meta.get("intent") if isinstance(meta.get("intent"), dict) else {}
    has_share = bool(intent.get("share_by")) or chart_kind in {"pie", "donut"}
    denominator_ok = not (truncated and has_share)
    if meta.get("denominator_ok") is False:
        denominator_ok = False
    binding = ProvenanceBinding(
        dataset_ref=dataset_ref,
        metric_version_ids=list(meta.get("metric_version_ids") or []),
        kind=str(getattr(dataset, "kind", "governed")),
        truncated=truncated,
        denominator_ok=denominator_ok,
        row_count=len(getattr(dataset, "rows", None) or []),
        title=getattr(dataset, "title", None),
        window=dict(meta.get("window") or {}) if isinstance(meta.get("window"), dict) else {},
    )
    return binding.model_dump()


def validate_show_ui_v2(
    args: ShowUiArgs,
    datasets_by_ref: dict[str, Any],
    meta_by_ref: dict[str, dict],
) -> dict[str, dict[str, Any]]:
    """Validate every node in a v2 ShowUiArgs against authorized datasets and return provenance per component."""
    if args.nodes is None:
        assert args.dataset is not None and args.components is not None
        ds = datasets_by_ref[args.dataset]
        meta = meta_by_ref[args.dataset]
        validate_widgets(args.components, args.chart_kind, ds, meta)
        prov = build_provenance(ds, meta, ref=args.dataset, chart_kind=args.chart_kind)
        return {comp: prov for comp in args.components}

    default_ds = args.dataset or (args.datasets[0] if args.datasets and len(args.datasets) == 1 else None)
    cache_opts: dict[str, tuple[set[str], set[str]]] = {}
    provenance: dict[str, dict[str, Any]] = {}

    for node in args.nodes:
        if node.component not in V2_DATA_COMPONENTS:
            continue
        ref = node.dataset or default_ds
        if not ref or ref not in datasets_by_ref:
            raise ValueError(f"节点 {node.id} 引用的数据集 {ref or '空'} 不存在或无权访问")
        ds = datasets_by_ref[ref]
        meta = meta_by_ref[ref]
        if ref not in cache_opts:
            cache_opts[ref] = widget_options(ds, meta, include_charts=True)
        available, chart_kinds = cache_opts[ref]

        if node.component == "Chart":
            if "chart" not in available:
                raise ValueError(f"数据集 {ref} 不支持 Chart 组件")
            if node.kind is not None and node.kind not in chart_kinds:
                # 良性图表类型不匹配（如分类数据请求 combo/line）自动降级到当前数据集最优候选图，避免浪费多轮重试
                fallback_order = ("bar", "line", "area", "combo", "pie", "scatter", "multiples", "radar")
                adapted = next((k for k in fallback_order if k in chart_kinds), None) or (
                    sorted(chart_kinds)[0] if chart_kinds else None
                )
                if adapted is None:
                    raise ValueError(f"数据集 {ref} 不支持图表 {node.kind}。可选：无")
                node.kind = adapted
        elif node.component == "KpiStrip":
            if "kpi" not in available and len(getattr(ds, "rows", []) or []) == 0:
                raise ValueError(f"数据集 {ref} 没有可用于 KpiStrip 的数据")
        elif node.component == "BarList":
            if "ranking" not in available:
                raise ValueError(f"数据集 {ref} 不支持 BarList（需要至少 2 行且含维度与度量列）")
        elif node.component == "CompareMatrix":
            if "compare" not in available:
                raise ValueError(f"数据集 {ref} 不支持 CompareMatrix（需要至少 2 行且含度量与分组列）")
        elif node.component == "WhatIfSimulator":
            node_dict = node.model_dump(exclude_none=True)
            node_dict["dataset"] = ref
            project_whatif_node(node_dict, ds, meta)
        elif node.component == "OperationView":
            node_dict = node.model_dump(exclude_none=True)
            validate_operation_node(node_dict, ds, meta)
        elif node.component == "FormulaTree":
            node_dict = node.model_dump(exclude_none=True)
            node_dict["dataset"] = ref
            project_formula_tree_node(node_dict, ds, meta)
        elif node.component == "CausalFlow":
            node_dict = node.model_dump(exclude_none=True)
            node_dict["dataset"] = ref
            project_causal_flow_node(node_dict, ds, meta)
        elif node.component == "GovernedDiagram":
            node_dict = node.model_dump(exclude_none=True)
            node_dict["dataset"] = ref
            project_governed_diagram_node(node_dict, ds, meta)
        elif node.component in ("StatGrid", "KeyValue", "ProgressList", "Timeline"):
            rows = getattr(ds, "rows", None) or []
            cols = set(getattr(ds, "columns", None) or [])
            if not rows:
                raise ValueError(f"数据集 {ref} 没有可用于 {node.component} 的数据行")
            for col_field in (node.measure, node.dimension, node.target_column, node.time_column):
                if col_field is not None and col_field not in cols:
                    raise ValueError(f"{node.component} 节点 {node.id} 引用的列 {col_field} 不在数据集 {ref} 中")
            if node.columns_filter:
                missing_cols = [c for c in node.columns_filter if c not in cols]
                if missing_cols:
                    raise ValueError(
                        f"{node.component} 节点 {node.id} 引用的列不在数据集 {ref} 中：{', '.join(missing_cols)}"
                    )
        if node.directives is not None:
            validate_directives(node.directives, ds, meta)

        provenance[node.id] = build_provenance(ds, meta, ref=ref, chart_kind=node.kind)
    return provenance


def surface_messages_v2(
    seq: int,
    args: dict[str, Any],
    *,
    datasets_by_ref: dict[str, Any] | None = None,
    meta_by_ref: dict[str, dict] | None = None,
    provenance: dict[str, dict[str, Any]] | None = None,
    lookup: bool = False,
    surface_id: str | None = None,
    previous: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Emit A2UI v1.0 protocol messages for catalog `avelis:ui:v2` with server-projected provenance."""
    sid = surface_id or (f"analysis-panel-{args['panel_id']}" if args.get("panel_id") else f"analysis-ui-{seq}")
    default_ds = args.get("dataset") or (
        args["datasets"][0] if isinstance(args.get("datasets"), list) and len(args["datasets"]) == 1 else None
    )
    raw_nodes: list[dict[str, Any]] = []
    computed_prov: dict[str, dict[str, Any]] = dict(provenance or {})
    computed_whatif: dict[str, dict[str, Any]] = {}
    computed_ops: dict[str, dict[str, Any]] = {}
    computed_formula_trees: dict[str, dict[str, Any]] = {}
    computed_causal_flows: dict[str, dict[str, Any]] = {}
    computed_diagrams: dict[str, dict[str, Any]] = {}

    if not args.get("nodes") and isinstance(args.get("spec_stream"), str):
        decoded = decode_spec_stream(args["spec_stream"])
        args = {
            **args,
            "nodes": decoded.nodes,
            "data_model": {**(decoded.data_model or {}), **(args.get("data_model") or {})} or None,
        }

    for node in args.get("nodes") or []:
        if isinstance(node, BaseModel):
            node = node.model_dump(mode="json", exclude_none=True)
        if not isinstance(node, dict):
            continue
        clean = {k: v for k, v in node.items() if v is not None}
        comp = clean.get("component")
        if comp in V2_DATA_COMPONENTS:
            # 二次防线：序列化出站前再次剔除任何潜在的业务数字直填字段
            for forbidden in FORBIDDEN_INLINE_DATA_KEYS:
                clean.pop(forbidden, None)
            ref = clean.get("dataset") or default_ds
            if ref:
                clean["dataset"] = ref
                if datasets_by_ref and ref in datasets_by_ref:
                    ds_obj = datasets_by_ref[ref]
                    meta_obj = (meta_by_ref or {}).get(ref) or {}
                    if clean["id"] not in computed_prov:
                        computed_prov[clean["id"]] = build_provenance(
                            ds_obj,
                            meta_obj,
                            ref=ref,
                            chart_kind=clean.get("kind"),
                        )
                    if comp == "WhatIfSimulator":
                        computed_whatif[clean["id"]] = project_whatif_node(clean, ds_obj, meta_obj)
                    elif comp == "OperationView":
                        computed_ops[clean["id"]] = validate_operation_node(clean, ds_obj, meta_obj)
                    elif comp == "FormulaTree":
                        computed_formula_trees[clean["id"]] = project_formula_tree_node(clean, ds_obj, meta_obj)
                    elif comp == "CausalFlow":
                        computed_causal_flows[clean["id"]] = project_causal_flow_node(clean, ds_obj, meta_obj)
                    elif comp == "GovernedDiagram":
                        computed_diagrams[clean["id"]] = project_governed_diagram_node(clean, ds_obj, meta_obj)
        raw_nodes.append(clean)

    if lookup:
        root = next((n for n in raw_nodes if n.get("id") == "root"), None)
        if root is not None and isinstance(root.get("children"), list):
            root["children"] = ["lookupMeta", *root["children"], "lookupNarrative", "lookupEvidence", "lookupActions"]
            raw_nodes.extend(
                [
                    {"id": "lookupMeta", "component": "LookupMeta"},
                    {"id": "lookupNarrative", "component": "LookupNarrative"},
                    {"id": "lookupEvidence", "component": "LookupEvidence"},
                    {"id": "lookupActions", "component": "LookupActions"},
                ]
            )

    messages: list[dict[str, Any]] = []
    if previous is None:
        messages.append(
            {
                "version": "1.0",
                "createSurface": {
                    "surfaceId": sid,
                    "catalogId": CATALOG_V2,
                    "components": raw_nodes,
                },
            }
        )
    else:
        prev_map = {n.get("id"): json.dumps(n, sort_keys=True, ensure_ascii=False) for n in previous.get("nodes") or []}
        changed = [
            n for n in raw_nodes if prev_map.get(n.get("id")) != json.dumps(n, sort_keys=True, ensure_ascii=False)
        ]
        if changed:
            messages.append({"version": "1.0", "updateComponents": {"surfaceId": sid, "components": changed}})

    data_payload: dict[str, Any] = {}
    if isinstance(args.get("data_model"), dict):
        data_payload.update(args["data_model"])
    if computed_prov:
        data_payload["provenance"] = computed_prov
    if computed_whatif:
        data_payload["whatif"] = computed_whatif
    if computed_ops:
        data_payload["operations"] = computed_ops
    if computed_formula_trees:
        data_payload["formula_trees"] = computed_formula_trees
    if computed_causal_flows:
        data_payload["causal_flows"] = computed_causal_flows
    if computed_diagrams:
        data_payload["diagrams"] = computed_diagrams
    if data_payload:
        messages.append({"version": "1.0", "updateDataModel": {"surfaceId": sid, "value": data_payload}})
    return messages


def preview_surface_v2(
    raw_prefix: str,
    readable_datasets: dict[str, Any],
    meta_by_ref: dict[str, dict],
) -> dict[str, Any] | None:
    """Safely extract closed v2 nodes from a streaming show_ui JSON prefix for `ui_preview` SSE frames.

    Never repairs truncated numbers/strings and strips interactive controls until tool commit.
    """
    if not raw_prefix or len(raw_prefix) > 32_768:
        return None
    if raw_prefix.lstrip().startswith('["+node"'):
        return preview_spec_stream(raw_prefix, readable_datasets, meta_by_ref)
    idx = raw_prefix.find('"nodes"')
    if idx < 0:
        return None
    arr_start = raw_prefix.find("[", idx)
    if arr_start < 0:
        return None

    decoder = json.JSONDecoder()
    pos = arr_start + 1
    length = len(raw_prefix)
    parsed_nodes: list[dict[str, Any]] = []
    while pos < length and len(parsed_nodes) < MAX_SURFACE_NODES:
        while pos < length and raw_prefix[pos] in " \t\r\n,":
            pos += 1
        if pos >= length or raw_prefix[pos] == "]":
            break
        try:
            obj, end = decoder.raw_decode(raw_prefix, pos)
        except ValueError:
            break
        if not isinstance(obj, dict):
            break
        parsed_nodes.append(obj)
        pos = end

    if not parsed_nodes:
        return None

    by_id: dict[str, dict[str, Any]] = {}
    for raw_node in parsed_nodes:
        nid = raw_node.get("id")
        comp = raw_node.get("component")
        if not isinstance(nid, str) or not _NODE_ID_RE.fullmatch(nid) or nid in by_id:
            continue
        if comp not in V2_ALL_COMPONENTS or comp in V2_INTERACTIVE_COMPONENTS:
            continue
        if comp in V2_DATA_COMPONENTS and (FORBIDDEN_INLINE_DATA_KEYS & set(raw_node.keys())):
            continue
        by_id[nid] = raw_node

    if "root" not in by_id:
        first_comp = parsed_nodes[0].get("component")
        return {"pending": first_comp} if isinstance(first_comp, str) and first_comp in V2_ALL_COMPONENTS else None

    ready: list[dict[str, Any]] = []
    seen: set[str] = set()
    provenance: dict[str, dict[str, Any]] = {}

    def visit(nid: str, depth: int) -> bool:
        if depth > MAX_SURFACE_DEPTH or nid in seen or nid not in by_id:
            return False
        seen.add(nid)
        node = dict(by_id[nid])
        comp = node["component"]
        if comp in V2_DATA_COMPONENTS:
            ref = node.get("dataset")
            if not isinstance(ref, str) or ref not in readable_datasets:
                return False
            if comp == "WhatIfSimulator":
                try:
                    project_whatif_node(node, readable_datasets[ref], meta_by_ref.get(ref) or {})
                except ValueError:
                    return False
            elif comp == "OperationView":
                try:
                    validate_operation_node(node, readable_datasets[ref], meta_by_ref.get(ref) or {})
                except ValueError:
                    return False
            provenance[nid] = build_provenance(
                readable_datasets[ref],
                meta_by_ref.get(ref) or {},
                ref=ref,
                chart_kind=node.get("kind") if isinstance(node.get("kind"), str) else None,
            )
            ready.append(node)
            return True

        start_idx = len(ready)
        ready.append(node)
        if isinstance(node.get("children"), list):
            kept: list[str] = []
            for cid in node["children"]:
                if isinstance(cid, str) and visit(cid, depth + 1):
                    kept.append(cid)
                else:
                    break
            if not kept and comp in ("Grid", "Section"):
                del ready[start_idx:]
                return False
            if kept:
                node["children"] = kept
            else:
                node.pop("children", None)
        if comp == "Tabs" and isinstance(node.get("tabs"), list):
            kept_tabs = []
            for tab in node["tabs"]:
                if isinstance(tab, dict) and isinstance(tab.get("child"), str) and visit(tab["child"], depth + 1):
                    kept_tabs.append(tab)
                else:
                    break
            if not kept_tabs:
                del ready[start_idx:]
                return False
            node["tabs"] = kept_tabs
        return True

    if not visit("root", 0):
        return {"pending": by_id["root"]["component"]}
    return {
        "catalogId": CATALOG_V2,
        "preview": True,
        "components": ready,
        "provenance": provenance,
    }


def surface_messages(
    seq: int,
    args: dict,
    *,
    lookup: bool = False,
    surface_id: str | None = None,
    datasets_by_ref: dict[str, Any] | None = None,
    meta_by_ref: dict[str, dict] | None = None,
    provenance: dict[str, dict[str, Any]] | None = None,
) -> list[dict]:
    if is_v2_args(args):
        return surface_messages_v2(
            seq,
            args,
            datasets_by_ref=datasets_by_ref,
            meta_by_ref=meta_by_ref,
            provenance=provenance,
            lookup=lookup,
            surface_id=surface_id,
        )
    children = args["components"]
    leaves = [{"id": key, "component": COMPONENTS[key]} for key in children]
    chart_kind = args.get("chart_kind") or (args.get("preference") or {}).get("kind")
    for leaf in leaves:
        if leaf["id"] == "chart" and chart_kind:
            leaf["kind"] = chart_kind
    if lookup:
        leaves = [
            {"id": "lookupMeta", "component": "LookupMeta"},
            *leaves,
            {"id": "lookupNarrative", "component": "LookupNarrative"},
            {"id": "lookupEvidence", "component": "LookupEvidence"},
            {"id": "lookupActions", "component": "LookupActions"},
        ]
        children = [leaf["id"] for leaf in leaves]
    return [
        {
            "version": "1.0",
            "createSurface": {
                "surfaceId": surface_id or f"analysis-ui-{seq}",
                "catalogId": CATALOG_V1,
                "components": [{"id": "root", "component": "AnalysisColumn", "children": children}, *leaves],
            },
        }
    ]
