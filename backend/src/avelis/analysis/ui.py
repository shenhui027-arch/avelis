"""The model chooses components; a surface references one authorized dataset through its tool step."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from avelis.analysis.dataset_projection import build_column_roles
from avelis.charts import recommend

Widget = Literal["chart", "ranking", "compare", "table", "kpi"]
COMPONENTS = {
    "chart": "DatasetChart",
    "ranking": "DatasetRanking",
    "compare": "DatasetCompare",
    "table": "DatasetTable",
    "kpi": "DatasetKpi",
    "text": "DatasetText",
}


class ShowUiArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset: str = Field(pattern=r"^D[1-9]\d*$", description="本次运行的数据集编号，例如 D1")
    components: list[Widget] = Field(min_length=1, max_length=5, description="按页面显示顺序列出需要的组件")
    chart_kind: str | None = Field(None, description="可选，已有图表的 kind，例如 pie 或 line")

    @model_validator(mode="after")
    def check_layout(self):
        if len(self.components) != len(set(self.components)):
            raise ValueError("同一种组件只能选择一次")
        if self.chart_kind is not None and "chart" not in self.components:
            raise ValueError("指定 chart_kind 时需要 chart 组件")
        return self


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


def surface_messages(seq: int, args: dict, *, lookup: bool = False, surface_id: str | None = None) -> list[dict]:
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
                "catalogId": "avelis:analysis:v1",
                "components": [{"id": "root", "component": "AnalysisColumn", "children": children}, *leaves],
            },
        }
    ]
