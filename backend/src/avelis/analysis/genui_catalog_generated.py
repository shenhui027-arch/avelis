"""Auto-generated from `shared/genui/catalog.v2.json` by `scripts/gen_genui_catalog.py`.
DO NOT EDIT MANUALLY. Run `uv run python scripts/gen_genui_catalog.py` to regenerate.
"""

from __future__ import annotations

from typing import Any, Literal

CATALOG_V2 = "avelis:ui:v2"
CATALOG_V2_VERSION = "1.12.0"

MAX_SURFACE_DATASETS = 4
MAX_SURFACE_NODES = 64
MAX_SURFACE_DEPTH = 16
MAX_EXPR_LENGTH = 256
MAX_PARSE_DEPTH = 32

V2_LAYOUT_COMPONENTS: frozenset[str] = frozenset(
    {
        "Grid",
        "Section",
        "Tabs",
        "Summary",
        "Callout",
        "Steps",
    }
)

V2_DATA_COMPONENTS: frozenset[str] = frozenset(
    {
        "KpiStrip",
        "Chart",
        "BarList",
        "DataTable",
        "CompareMatrix",
        "AttributionCard",
        "GovernanceImpactCard",
        "WhatIfSimulator",
        "OperationView",
        "StatGrid",
        "KeyValue",
        "ProgressList",
        "Timeline",
        "FormulaTree",
        "CausalFlow",
        "GovernedDiagram",
    }
)

V2_INTERACTIVE_COMPONENTS: frozenset[str] = frozenset(
    {
        "ChoicePicker",
        "DateRangePicker",
        "FilterBar",
        "ActionBar",
    }
)

V2_ALL_COMPONENTS: frozenset[str] = V2_LAYOUT_COMPONENTS | V2_DATA_COMPONENTS | V2_INTERACTIVE_COMPONENTS

V2ComponentName = Literal[
    "Grid",
    "Section",
    "Tabs",
    "Summary",
    "Callout",
    "Steps",
    "KpiStrip",
    "Chart",
    "BarList",
    "DataTable",
    "CompareMatrix",
    "AttributionCard",
    "GovernanceImpactCard",
    "WhatIfSimulator",
    "OperationView",
    "StatGrid",
    "KeyValue",
    "ProgressList",
    "Timeline",
    "FormulaTree",
    "CausalFlow",
    "GovernedDiagram",
    "ChoicePicker",
    "DateRangePicker",
    "FilterBar",
    "ActionBar",
]

ALLOWED_A2UI_ACTIONS: frozenset[str] = frozenset(
    {
        "clarify_select",
        "rerun_window",
        "drill_member",
        "apply_filter",
        "confirm_proposal",
        "pin_to_dashboard",
    }
)

ALLOWED_DIRECTIVES: frozenset[str] = frozenset(
    {
        "$cond",
        "$filter",
        "$sort",
        "$format",
        "$math",
        "$aggregate",
    }
)

FORBIDDEN_INLINE_DATA_KEYS: frozenset[str] = frozenset(
    {
        "rows",
        "values",
        "series",
        "items",
        "kpis",
        "value",
        "points",
        "links",
        "data",
        "numbers",
        "cells",
        "metrics",
    }
)

CATALOG_COMPONENTS: tuple[dict[str, Any], ...] = (
    {
        "name": "Grid",
        "category": "layout",
        "footprint": "stack",
        "requires_dataset": False,
        "description": "自适应响应式多列网格容器（1–4 列），按子组件足迹自动编排。",
        "props": (
            "children",
            "columns",
            "directives",
        ),
    },
    {
        "name": "Section",
        "category": "layout",
        "footprint": "stack",
        "requires_dataset": False,
        "description": "带标题与可选折叠开关的分节容器。",
        "props": (
            "title",
            "subtitle",
            "children",
            "collapsible",
            "directives",
        ),
    },
    {
        "name": "Tabs",
        "category": "layout",
        "footprint": "stack",
        "requires_dataset": False,
        "description": "多视图标签页容器，减少同屏密度。",
        "props": (
            "tabs",
            "directives",
        ),
    },
    {
        "name": "Summary",
        "category": "layout",
        "footprint": "stack",
        "requires_dataset": False,
        "description": "结构化结论摘要卡，可嵌套子组件。",
        "props": (
            "title",
            "subtitle",
            "text",
            "tone",
            "children",
            "directives",
        ),
    },
    {
        "name": "Callout",
        "category": "layout",
        "footprint": "stack",
        "requires_dataset": False,
        "description": "治理风险、数据截断或口径提示横幅。",
        "props": (
            "title",
            "text",
            "tone",
            "directives",
        ),
    },
    {
        "name": "Steps",
        "category": "layout",
        "footprint": "stack",
        "requires_dataset": False,
        "description": "有序分析步骤与状态清单。",
        "props": (
            "title",
            "steps",
            "directives",
        ),
    },
    {
        "name": "KpiStrip",
        "category": "data",
        "footprint": "compact",
        "requires_dataset": True,
        "description": "绑定数据集的关键指标卡组（含对比期涨跌与趋势微线）。",
        "props": (
            "dataset",
            "title",
            "directives",
        ),
    },
    {
        "name": "Chart",
        "category": "data",
        "footprint": "plot",
        "requires_dataset": True,
        "description": "受治理 ECharts 图表，支持刷选、点击下钻与跨组件联动。",
        "props": (
            "dataset",
            "kind",
            "title",
            "directives",
        ),
    },
    {
        "name": "BarList",
        "category": "data",
        "footprint": "smallPlot",
        "requires_dataset": True,
        "description": "维度排名条形列表，支持排序与 Top-N 切换。",
        "props": (
            "dataset",
            "title",
            "measure",
            "order",
            "limit",
            "directives",
        ),
    },
    {
        "name": "DataTable",
        "category": "data",
        "footprint": "stack",
        "requires_dataset": True,
        "description": "虚拟滚动明细表，支持多行框选、筛选与复制。",
        "props": (
            "dataset",
            "title",
            "directives",
        ),
    },
    {
        "name": "CompareMatrix",
        "category": "data",
        "footprint": "plot",
        "requires_dataset": True,
        "description": "同数据集行间多指标并排对比与差额计算。",
        "props": (
            "dataset",
            "title",
            "directives",
        ),
    },
    {
        "name": "AttributionCard",
        "category": "data",
        "footprint": "smallPlot",
        "requires_dataset": True,
        "description": "正向/负向归因贡献拆解列表。",
        "props": (
            "dataset",
            "title",
            "limit",
            "directives",
        ),
    },
    {
        "name": "GovernanceImpactCard",
        "category": "data",
        "footprint": "stack",
        "requires_dataset": True,
        "description": "受治理边界、口径版本、分母完整性与截断核验卡。",
        "props": (
            "dataset",
            "title",
            "text",
            "directives",
        ),
    },
    {
        "name": "WhatIfSimulator",
        "category": "data",
        "footprint": "plot",
        "requires_dataset": True,
        "description": "基于服务端基线投影的零 eval 敏感性推演工作台。",
        "props": (
            "dataset",
            "title",
            "subtitle",
            "text",
            "whatif_controls",
            "whatif_metrics",
            "directives",
        ),
    },
    {
        "name": "OperationView",
        "category": "data",
        "footprint": "stack",
        "requires_dataset": True,
        "description": "客户端零幻觉探索表（排序、Top-N、条件过滤、占比/基期差额/排名派生列）。",
        "props": (
            "dataset",
            "title",
            "subtitle",
            "measure",
            "dimension",
            "operation",
            "directives",
        ),
    },
    {
        "name": "StatGrid",
        "category": "data",
        "footprint": "compact",
        "requires_dataset": True,
        "description": "紧凑多指标标量网格（支持数字滚动）。",
        "props": (
            "dataset",
            "title",
            "subtitle",
            "columns_filter",
            "row_index",
            "tone",
            "directives",
        ),
    },
    {
        "name": "KeyValue",
        "category": "data",
        "footprint": "smallPlot",
        "requires_dataset": True,
        "description": "单对象或两列键值属性卡。",
        "props": (
            "dataset",
            "title",
            "subtitle",
            "columns_filter",
            "row_index",
            "limit",
            "directives",
        ),
    },
    {
        "name": "ProgressList",
        "category": "data",
        "footprint": "smallPlot",
        "requires_dataset": True,
        "description": "目标达成率或比例进度列表。",
        "props": (
            "dataset",
            "title",
            "subtitle",
            "dimension",
            "measure",
            "target_column",
            "max_value",
            "limit",
            "order",
            "directives",
        ),
    },
    {
        "name": "Timeline",
        "category": "data",
        "footprint": "plot",
        "requires_dataset": True,
        "description": "按时间列排列的结构化事件与趋势时间线。",
        "props": (
            "dataset",
            "title",
            "subtitle",
            "time_column",
            "dimension",
            "measure",
            "limit",
            "directives",
        ),
    },
    {
        "name": "FormulaTree",
        "category": "data",
        "footprint": "plot",
        "requires_dataset": True,
        "description": "受治理派生指标拆解树，节点数值严格由后端从数据集投影。",
        "props": (
            "dataset",
            "title",
            "subtitle",
            "formula_nodes",
            "directives",
        ),
    },
    {
        "name": "CausalFlow",
        "category": "data",
        "footprint": "plot",
        "requires_dataset": True,
        "description": "受治理归因因果流向图，节点与边权重绑定后端归因数据集。",
        "props": (
            "dataset",
            "title",
            "subtitle",
            "dimension",
            "measure",
            "limit",
            "directives",
        ),
    },
    {
        "name": "GovernedDiagram",
        "category": "data",
        "footprint": "plot",
        "requires_dataset": True,
        "description": "白名单受治理结构流程图（使用设计令牌渲染，严禁内联业务数字）。",
        "props": (
            "dataset",
            "title",
            "subtitle",
            "diagram_spec",
            "directives",
        ),
    },
    {
        "name": "ChoicePicker",
        "category": "interactive",
        "footprint": "compact",
        "requires_dataset": False,
        "description": "单选/多选控件，通过 bind_path 驱动同画布响应式筛选或动作。",
        "props": (
            "title",
            "subtitle",
            "options",
            "bind_path",
            "selection_mode",
            "directives",
        ),
    },
    {
        "name": "DateRangePicker",
        "category": "interactive",
        "footprint": "compact",
        "requires_dataset": False,
        "description": "日期区间选择器，通过 bind_path 联动本地过滤或重跑窗口。",
        "props": (
            "title",
            "bind_path",
            "directives",
        ),
    },
    {
        "name": "FilterBar",
        "category": "interactive",
        "footprint": "stack",
        "requires_dataset": False,
        "description": "多维筛选胶囊栏，通过 bind_path 零往返联动同画布组件。",
        "props": (
            "title",
            "options",
            "bind_path",
            "directives",
        ),
    },
    {
        "name": "ActionBar",
        "category": "interactive",
        "footprint": "stack",
        "requires_dataset": False,
        "description": "白名单受治理动作按钮组（仅允许预定义动作名，禁止任意 URL/SQL）。",
        "props": (
            "actions",
            "directives",
        ),
    },
)


def render_catalog_prompt(*, categories: set[str] | None = None, include_directives: bool = True) -> str:
    """Render a compact, deterministic LLM prompt fragment describing governed `avelis:ui:v2` components."""
    lines = [
        f"可用受治理界面组件（Catalog: {CATALOG_V2} v{CATALOG_V2_VERSION}，共 {len(CATALOG_COMPONENTS)} 个）：",
        f"- 硬约束：最多绑定 {MAX_SURFACE_DATASETS} 个数据集（Dn）、最多 {MAX_SURFACE_NODES} 个节点、"
        f"最大深度 {MAX_SURFACE_DEPTH}；严禁在数据组件中手填业务数值。",
    ]
    for cat_key, cat_title in (
        ("layout", "布局与叙述"),
        ("data", "受治理数据与结构图（必须绑定 dataset）"),
        ("interactive", "受治理交互控件"),
    ):
        if categories is not None and cat_key not in categories:
            continue
        entries = [c for c in CATALOG_COMPONENTS if c["category"] == cat_key]
        if not entries:
            continue
        lines.append(f"### {cat_title}")
        for c in entries:
            props_str = "/".join(c["props"])
            lines.append(f"- {c['name']} [{c['footprint']}] ({props_str})：{c['description']}")
    if include_directives:
        dirs = ", ".join(sorted(ALLOWED_DIRECTIVES))
        lines.append(f"- 支持声明式响应式指令：{dirs}（均通过 bind_path 读写画布状态，不可加指标禁止客户端聚合）。")
    return "\n".join(lines)
