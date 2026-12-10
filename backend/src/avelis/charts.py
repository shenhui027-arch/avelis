"""只依赖列契约的确定性选图；规格包含已排序、截断和透视的完整展示数据。"""

from __future__ import annotations

import json
import math
import re
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from itertools import zip_longest
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from avelis.analysis.grounding import number
from avelis.ask.intent import SHARE_SUFFIX
from avelis.i18n import gettext

MAX_PANELS = 8
_FIXED_VIEWS = {
    "histogram",
    "sunburst",
    "percent_stacked_bar",
    "stacked_area",
    "funnel",
    "treemap",
    "sankey",
    "dumbbell",
    "radar",
    "gauge",
    "calendar",
    "kpi",
}


def model_selectable_chart(option: dict) -> bool:
    """普通指标卡默认展示，带时间走势的指标卡可由模型显式选择。"""
    return option["kind"] != "kpi" or any(card.get("trend") for card in option.get("kpis", []))


def category_label(value) -> str:
    """类目的显示名：与页面（chartOption 的类目轴，JS 的 String()）和导出一致；highlight 按它匹配。

    空值为“—”；布尔值写成 true / false；整数值的浮点数去掉“.0”（String(1.0) 是 "1"）。"""
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


class ChartPreference(BaseModel):
    """图表偏好的唯一契约；两个智能体与保存偏好的投影均从这里派生。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    kind: Literal[
        "line",
        "bar",
        "grouped_bar",
        "stacked_bar",
        "diverging_bar",
        "donut",
        "pie",
        "column",
        "dot_plot",
        "step_line",
        "histogram",
        "sunburst",
        "multiples",
        "area",
        "combo",
        "pareto",
        "waterfall",
        "heatmap",
        "scatter",
        "percent_stacked_bar",
        "stacked_area",
        "funnel",
        "treemap",
        "sankey",
        "dumbbell",
        "radar",
        "gauge",
        "calendar",
        "kpi",
    ] = Field(
        description=(
            "只能选该数据集可画的图种；area 展示少量时间系列，combo 展示不同单位的两个度量，"
            "pareto 展示非负可加度量的累计集中度，waterfall 展示成员对期间变化的贡献，"
            "heatmap 展示时间与成员交叉的度量，scatter 展示两个度量的关系及可选的第三个大小度量。"
            "percent_stacked_bar 比较不同类目或期间内各成员对非负可加度量的占比。"
            "stacked_area 展示非负可加度量的总量和各成员贡献随时间的变化。"
            "funnel 按值降序比较二至八个成员的数值及相对上一项的比例。"
            "pie 是实心饼图（pie chart），donut 是环形图（doughnut），都用于非负可加度量的占比。"
            "column 为纵向柱形图，dot_plot 为分类点图，step_line 为时间阶梯线。"
            "histogram 是各返回分组的度量值频数直方图，sunburst 是两层成员占比的旭日图。"
            "treemap 展示一至两层成员对非负可加度量的贡献。"
            "sankey 展示两个维度之间的非负可加流量。"
            "dumbbell 比较各成员上期和本期的两个水平值。"
            "radar 比较二至六个成员在三至八个指标上的轮廓。"
            "gauge 展示单行占比或比率在其百分比量程中的位置。"
            "kpi 展示单行指标，或一至四个时间序列各自的最新一期及变化。"
            "calendar 按日展示至少二十八天的单个度量。"
        )
    )
    title: str = Field(max_length=40, description="用一句结论概括结果，不超过 40 字")
    top_n: int | None = Field(
        None, ge=2, le=20, description="可选：横向条形或排名图保留前 N 项；固定展示范围的图不支持"
    )
    measures: list[str] | None = Field(
        None,
        min_length=1,
        exclude_if=lambda value: value is None,
        description="可选：按顺序指定度量列名或对比指标名；不传时画全部",
    )
    sort: Literal["value_desc", "value_asc", "category"] | None = Field(
        None,
        exclude_if=lambda value: value is None,
        description="可选：类目图按第一条所选系列的值降序、升序或类目自然顺序排列；时间序列不接受此参数",
    )
    marks: list[Literal["max", "min", "average"]] | None = Field(
        None,
        exclude_if=lambda value: value is None,
        description="可选：每条系列标出最高点、最低点或平均线；average 是所示非空值的算术平均（比率也不加权）",
    )
    highlight: list[str] | None = Field(
        None,
        max_length=5,
        exclude_if=lambda value: value is None,
        description="可选：最多 5 个所示类目名，按完整显示值精确匹配；其余类目弱化",
    )

    @field_validator("marks", "highlight")
    @classmethod
    def distinct_items(cls, value):
        return list(dict.fromkeys(value)) if value is not None else None

    @classmethod
    def from_record(cls, record: dict) -> dict:
        return {name: record[name] for name in cls.model_fields if name in record}

    @classmethod
    def tool_description(cls) -> str:
        return "；".join(f"{name}：{field.description}" for name, field in cls.model_fields.items()) + "。"

    def options(self, columns, rows, roles, units, polarity, intent=None) -> list[dict]:
        """严格校验展示偏好；工具调用失败时保留可选项，读取旧偏好时由 recommend 回退。"""
        selected_measures(columns, roles, self.measures)
        options = _recommend(columns, rows, roles, units, polarity, intent, measures=self.measures)
        selected = next((option for option in options if option["kind"] == self.kind), None)
        if selected is None:
            return options
        if self.marks is not None and (
            self.kind in _FIXED_VIEWS or self.kind in ("heatmap", "scatter", "waterfall", "dot_plot")
        ):
            raise ValueError(gettext("{kind} 不支持 marks；请省略 marks。", kind=self.kind))
        if self.kind in _FIXED_VIEWS:
            if self.top_n is not None:
                raise ValueError(gettext("{kind} 不支持 top_n；请省略 top_n。", kind=self.kind))
            if self.sort is not None and self.kind != "funnel":
                raise ValueError(gettext("{kind} 不支持 sort；请省略 sort。", kind=self.kind))
            if self.kind == "funnel" and self.sort not in (None, "value_desc"):
                raise ValueError(
                    gettext("{kind} 只支持 value_desc 排序；请省略 sort 或使用 value_desc。", kind=self.kind)
                )
            if self.highlight is not None and self.kind not in (
                "funnel",
                "dumbbell",
                "percent_stacked_bar",
                "stacked_area",
            ):
                raise ValueError(gettext("{kind} 不支持 highlight；请省略 highlight。", kind=self.kind))
        if self.kind == "pareto" and self.sort not in (None, "value_desc"):
            raise ValueError(gettext("pareto 只支持 value_desc 排序；请省略 sort 或使用 value_desc。"))
        if self.kind == "waterfall" and self.sort is not None:
            raise ValueError(gettext("waterfall 按变化绝对值降序排列；请省略 sort。"))
        if self.sort is not None and (selected.get("x") or {}).get("role") != "dimension":
            raise ValueError(gettext("时间序列图不支持 sort；请省略 sort，时间轴保持自然顺序。"))
        if self.top_n is not None and (
            (selected["orientation"] == "horizontal" and self.kind in ("bar", "grouped_bar", "diverging_bar"))
            or (self.kind == "multiples" and (selected.get("x") or {}).get("role") == "dimension")
            or self.kind in ("pareto", "dot_plot", "column")
        ):
            limit = self.top_n
        else:
            limit = None
        if limit is not None or self.sort is not None:
            tuned = _recommend(
                columns,
                rows,
                roles,
                units,
                polarity,
                intent,
                top_n=limit,
                measures=self.measures,
                sort=self.sort,
            )
            selected = next((option for option in tuned if option["kind"] == self.kind), None)
            if selected is None:
                return tuned
        available = [category_label(category) for category in selected["categories"]]
        missing = [category for category in self.highlight or [] if category not in available]
        if missing:
            raise ValueError(
                gettext(
                    "类目 {categories} 不在所示图中；可选 highlight：{available}",
                    categories="、".join(missing),
                    available="、".join(available) or gettext("无"),
                )
            )
        marks = _materialized_marks(selected, self.marks) if self.marks is not None else None
        if self.marks and not marks:
            raise ValueError(gettext("所示系列没有可标注的数值；请取消 marks 或选择其他 measures。"))
        selected = {
            **selected,
            "title": self.title,
            "marks": marks,
            "highlight": list(self.highlight) if self.highlight is not None else None,
        }
        return [selected, *(option for option in options if option["kind"] != self.kind)]

    def materialize(self, columns, rows, roles, units, polarity, intent=None) -> dict:
        """返回已严格校验的所选图；不支持的图种报错并列出可选项。"""
        options = self.options(columns, rows, roles, units, polarity, intent)
        selected = next((option for option in options if option["kind"] == self.kind), None)
        if selected is None:
            raise ValueError(
                gettext(
                    "不支持 {kind}；可选 kind：{available}",
                    kind=self.kind,
                    available="、".join(option["kind"] for option in options) or gettext("无"),
                )
            )
        return selected


def _materialized_marks(chart: dict, requested: list[str]) -> list[dict]:
    marks = []
    for series_index, series in enumerate(chart["series"]):
        present = [(index, value) for index, value in enumerate(series["values"]) if value is not None]
        if not present:
            continue
        for kind in requested:
            if kind == "average":
                # 这是已显示值的均值，不把比率说成总体比率，也不将合并的“其他”拆回原成员。
                value = _number(sum(value / len(present) for _, value in present))
                x = None
            else:
                index, value = (max if kind == "max" else min)(present, key=lambda item: item[1])
                x = chart["categories"][index]
            if value is not None:
                marks.append(
                    {"type": kind, "series": series["column"], "series_index": series_index, "x": x, "value": value}
                )
    return marks


def _category_order(value) -> tuple:
    """按显示值自然排序；数字片段按数值比较，空类目置后。"""
    if value is None:
        return (True, ())
    numeric = _number(value)
    if numeric is not None:
        return (False, ((0, numeric),))
    return (
        False,
        tuple((0, int(part)) if part.isdigit() else (1, part.casefold()) for part in re.split(r"(\d+)", str(value))),
    )


def _unit_identity(unit: dict | None) -> tuple:
    unit = unit or {}
    return (unit.get("kind", "unknown"), unit.get("unit"), str(unit.get("scale") or 1), bool(unit.get("of_ratio")))


def additive(column: str, units: dict) -> bool:
    """只认登记过的可加性；未登记的探索、计算和旧结果不做相加类变换。"""
    return (units.get(column) or {}).get("additive") is True


def _summable(column, units):
    unit = units.get(column) or {}
    return additive(column, units) and unit.get("kind") not in ("ratio", "rate_change") and not unit.get("of_ratio")


@dataclass(frozen=True)
class _Structured:
    """数组、JSON 等结构化单元格的分组键：带类型比较，不会与内容相同的普通字符串合并；显示时转成文本。"""

    text: str

    def __str__(self) -> str:
        return self.text


def _number(value) -> float | None:
    parsed = number(value)
    if parsed is None:
        return None
    result = float(parsed)
    return result if math.isfinite(result) else None


def _sum(values) -> float | None:
    present = [value for value in values if value is not None]
    return _number(sum(present)) if present else None


def _shares(values):
    # 先缩放，避免有限原值之和溢出。零分母、含负数的组合没有组成占比。
    present = [v for v in values if v is not None]
    if not present or min(present) < 0 or max(present) == 0:
        return [None] * len(values)
    scale = max(present)
    total = math.fsum(v / scale for v in present)
    return [v / scale / total if v is not None else None for v in values]


def _histogram_bins(samples: list[float], unit: dict) -> tuple[list[str], list[int]] | None:
    """对返回分组的度量值分箱；计数与可见区间共用换算后的边界。"""
    if len(samples) < 4 or min(samples) == max(samples):
        return None
    kind = unit.get("kind")
    suffix = unit.get("unit") or ""
    scale = number(unit.get("scale")) or Decimal(1)
    if kind in ("share", "rate_change") or (kind == "ratio" and not suffix):
        scale, suffix = 100, "%"
    elif kind == "delta" and unit.get("of_ratio") and not suffix:
        scale, suffix = 100, gettext("个百分点")
    elif kind == "ratio":
        scale = 1
    elif kind == "unknown":
        suffix = ""
    observations = [Decimal(str(v)) * scale for v in samples]
    low, high = min(observations), max(observations)
    n = min(12, math.ceil(math.sqrt(len(samples))))
    # 界值取适合阅读的有效位数；窄区间保留更多位。末段含最大值。
    with localcontext() as ctx:
        ctx.prec = max(6, max(low.adjusted(), high.adjusted()) - (high - low).adjusted() + 5)
        edges = [low, *(low + (high - low) * i / n for i in range(1, n)), high]
    counts = [0] * n
    for v in observations:
        counts[min(bisect_right(edges, v) - 1, n - 1)] += 1

    def boundary(v):
        v = v.normalize()
        return (format(v, "f") if -5 <= v.adjusted() < 12 else str(v)) + suffix

    labels = [
        f"[{boundary(a)}, {boundary(b)}{']' if b == high else ')'}" for a, b in zip(edges[:-1], edges[1:], strict=True)
    ]
    return labels, counts


def _stack(chart):
    columns = list(zip(*(s["values"] for s in chart["series"]), strict=True))
    return {
        **chart,
        "totals": [_sum(values) for values in columns],
        "shares": [list(items) for items in zip(*(_shares(values) for values in columns), strict=True)],
    }


def _unused_name(name: str, occupied: set[str]) -> str:
    candidate = name
    suffix = 2
    while candidate in occupied:
        candidate = f"{name} ({suffix})"
        suffix += 1
    return candidate


def _member_names(keys, display=category_label):
    names = {key: display(key) for key in keys}
    reserved = set(names.values())
    used = set()
    for key, name in names.items():
        if name in used:
            name = _unused_name(name, reserved | used)
            names[key] = name
        used.add(name)
    return names


def _tree(entries: dict[tuple[str, ...], float], other: str) -> tuple[list[dict], int] | None:
    total = sum(entries.values())
    if len(entries) < 2 or total <= 0 or not math.isfinite(total):
        return None

    def ranked(items):
        return sorted(items, key=lambda item: (-item[1], item[0]))

    def capped(items, limit):
        if len(items) <= limit:
            return items, []
        tail = items[limit - 1 :]
        other_name = _unused_name(other, {name for name, _ in items})
        return ranked([*items[: limit - 1], (other_name, sum(amount for _, amount in tail))]), tail

    budget = 50
    if len(next(iter(entries))) == 1:
        items = ranked((name, amount) for (name,), amount in entries.items())
        kept, tail = capped(items, budget)
        return [{"name": name, "value": amount} for name, amount in kept], len(tail)

    groups = defaultdict(list)
    for (parent, child), amount in entries.items():
        groups[parent].append((child, amount))
    parent_totals = ranked((parent, sum(value for _, value in items)) for parent, items in groups.items())
    roots, root_tail = capped(parent_totals, budget)
    merged_count = sum(len(groups[parent]) for parent, _ in root_tail)
    children = {name: ranked(groups[name]) for name, _ in roots if name in groups}
    # 每个根先留一格。展开最大的子项时，仍给该根未展开的尾部留一格，保住每个父项的总值。
    limits = dict.fromkeys(children, 1)
    expansion = ranked(((parent, name), amount) for parent, items in children.items() for name, amount in items[:-1])
    for (parent, _), _amount in expansion[: budget - len(roots)]:
        limits[parent] += 1

    tree = []
    for name, amount in roots:
        node = {"name": name, "value": amount}
        if name in children and (limits[name] > 1 or len(children[name]) == 1):
            kept, tail = capped(children[name], limits[name])
            node["children"] = [{"name": child, "value": value} for child, value in kept]
            merged_count += len(tail)
        tree.append(node)
    return tree, merged_count


def _flow(entries: dict[tuple[str, str], float], other: str) -> tuple[dict, int] | None:
    total = sum(entries.values())
    if total <= 0 or not math.isfinite(total):
        return None
    ranked = sorted(entries.items(), key=lambda item: (-item[1], item[0]))
    kept = ranked[:30]
    # ECharts 以节点名识别端点。预留所有真实显示名，跨层同名及合并项都另取未占用的显示名。
    reserved = {name for pair in entries for name in pair}
    occupied = set()
    names = {}
    nodes = []
    for depth in (0, 1):
        for name in dict.fromkeys(pair[depth] for pair, _ in kept):
            display = name if name not in occupied else _unused_name(name, reserved | occupied)
            occupied.add(display)
            names[depth, name] = display
            nodes.append({"name": display, "depth": depth})
        if len(ranked) > 30:
            display = _unused_name(other, reserved | occupied)
            occupied.add(display)
            names[depth, None] = display
            nodes.append({"name": display, "depth": depth})
    links = [
        {"source": names[0, source], "target": names[1, target], "value": value} for (source, target), value in kept
    ]
    if len(ranked) > 30:
        links.append({"source": names[0, None], "target": names[1, None], "value": sum(v for _, v in ranked[30:])})
    return {"nodes": nodes, "links": links}, len(ranked) - len(kept)


def _comparison_groups(columns: list[str], roles: dict) -> list[tuple[str, str, str, str]]:
    groups = []
    index = 0
    while index + 3 < len(columns):
        current, previous, change, rate = columns[index : index + 4]
        # 本期可以是 SQL 别名；只按连续四列契约定位，不从别名猜业务指标。
        base, separator, suffix = change.rpartition("·")
        if (
            [roles.get(column, {}).get("role") for column in (current, previous, change, rate)]
            == ["measure", "measure", "change", "rate"]
            and separator
            and suffix == "变化"
            and rate == f"{base}·变化率"
            and previous.startswith(f"{base}·")
            and previous != f"{base}·"
        ):
            groups.append((current, previous, change, rate))
            index += 4
        else:
            index += 1
    return groups


def selected_measures(columns: list[str], roles: dict, requested: list[str] | None = None) -> list[str]:
    groups = _comparison_groups(columns, roles)
    previous = {group[1] for group in groups}
    available = [c for c in columns if roles.get(c, {}).get("role") == "measure" and c not in previous]
    available = available or [c for c in columns if roles.get(c, {}).get("role") == "change"]
    aliases: dict[str, str | None] = {column: column for column in available}
    # 模型看到的是显示名（问数解释用 column_roles 的 label）：唯一的显示名也能指定度量；
    # 重复的显示名有歧义，要求改用列名。
    labels: dict[str, list[str]] = {}
    for column in available:
        label = roles.get(column, {}).get("label")
        if label and label != column:
            labels.setdefault(label, []).append(column)
    for label, owners in labels.items():
        aliases.setdefault(label, owners[0] if len(owners) == 1 else None)
    aliases.update({group[2].rpartition("·")[0]: group[0] for group in groups})
    if requested is None:
        return available
    ambiguous = [name for name in requested if name in aliases and aliases[name] is None]
    if ambiguous:
        raise ValueError(
            gettext(
                "度量名 {measures} 对应多列，请改用列名：{columns}",
                measures="、".join(ambiguous),
                columns="、".join(c for name in ambiguous for c in labels[name]),
            )
        )
    missing = [name for name in requested if name not in aliases]
    if missing:
        raise ValueError(
            gettext(
                "度量 {measures} 不存在；可选 measures：{available}",
                measures="、".join(missing),
                available="、".join(name for name, column in aliases.items() if column is not None) or gettext("无"),
            )
        )
    return list(dict.fromkeys(aliases[name] for name in requested))


def recommend(
    columns: list[str],
    rows: list[list],
    roles: dict,
    units: dict,
    polarity: dict,
    intent: dict | None = None,
    preference: dict | None = None,
) -> list[dict]:
    """校验可选展示偏好；非法偏好整体忽略，原始查询结果不变。"""
    specs = _recommend(columns, rows, roles, units, polarity, intent)
    if not isinstance(preference, dict):
        return specs
    try:
        choice = ChartPreference.model_validate(
            {**preference, "title": preference["title"] if preference.get("title") is not None else ""}
        )
        selected_specs = choice.options(columns, rows, roles, units, polarity, intent)
    except (ValidationError, ValueError):
        return specs
    selected = next((s for s in selected_specs if s["kind"] == choice.kind), None)
    if selected is None:
        return selected_specs if choice.kind == "diverging_bar" else specs
    selected = {**selected, "title": preference.get("title")}
    return [selected, *(s for s in selected_specs if s["kind"] != choice.kind)]


def _recommend(
    columns: list[str],
    rows: list[list],
    roles: dict,
    units: dict,
    polarity: dict,
    intent: dict | None = None,
    *,
    top_n: int | None = None,
    measures: list[str] | None = None,
    sort: str | None = None,
) -> list[dict]:
    """返回默认图及同数据候选的已物化规格；没有合适图表时返回空列表。"""
    intent = intent or {}
    limit = top_n or 20
    by_role = {
        role: [c for c in columns if roles.get(c, {}).get("role") == role]
        for role in ("time", "dimension", "measure", "change")
    }
    if not rows or not (by_role["measure"] or by_role["change"]):
        return []
    if len(set(columns)) != len(columns):
        return []  # 列名重复（如两个业务域的同名口径）时按列名取值会张冠李戴，不出图，界面保留表格。
    indices = {column: index for index, column in enumerate(columns)}

    def cell(row, column):
        index = indices[column]
        raw = row[index] if index < len(row) else None
        # 探索结果可能保留数组、JSON 等原生值：转成稳定的文本作键，并保留“结构化”这一类型。
        if isinstance(raw, (list, dict, tuple, set)):
            return _Structured(
                json.dumps(
                    sorted(raw) if isinstance(raw, set) else raw, ensure_ascii=False, sort_keys=True, default=str
                )
            )
        return raw

    def value(row, column):
        return _number(cell(row, column))

    def series(column, values, *, name=None, mark="bar", axis=0, direction=None, other=False):
        label = roles[column].get("label") or column
        return {
            "name": label if name is None else name,
            "column": column,
            "label": label,
            "axis": axis,
            "mark": mark,
            "other": other,
            "unit": dict(units.get(column) or {"kind": "unknown"}),
            "polarity": polarity.get(direction or column),
            "values": values,
        }

    def omitted(count, merged=None):
        # 合并进“其他”的成员仍被展示，不再计入省略；规格的类目与系列只包含展示数据。
        return (
            {"count": count, "reason": "top_n" if top_n is not None else "display_limit"}
            if count and not merged
            else None
        )

    def spec(
        kind,
        reason,
        x,
        categories,
        series_list,
        *,
        orientation="vertical",
        others=None,
        dropped=0,
        kpis=None,
        omitted_categories=None,
    ):
        return {
            "kind": kind,
            "title": None,
            "orientation": orientation,
            "reason": reason,
            "x": {
                "column": x,
                "label": roles[x].get("label") or x,
                "role": roles[x]["role"],
                "grain": (roles[x].get("grain") or intent.get("time_grain")) if roles[x]["role"] == "time" else None,
            }
            if x
            else None,
            "categories": [str(c) if isinstance(c, _Structured) else c for c in categories],
            "series": series_list,
            "kpis": kpis or [],
            "others": others,
            "omitted_categories": omitted_categories,
            "dropped_series": dropped,
            "marks": None,
            "highlight": None,
        }

    def alternate(chart, kind, mark):
        return {**chart, "kind": kind, "series": [{**s, "mark": mark} for s in chart["series"]]}

    def ordered(items, key, *, asc=False):
        # 空值始终排最后；同值沿用输入顺序，不依赖集合遍历顺序。
        return sorted(items, key=lambda item: (key(item) is None, (key(item) or 0) * (1 if asc else -1)))

    groups = _comparison_groups(columns, roles)
    measures = selected_measures(columns, roles, measures)
    comparisons = {group[0]: group for group in groups}
    groups = [comparisons[column] for column in measures if column in comparisons]
    time = next(iter(by_role["time"]), None)
    dimensions = by_role["dimension"]
    dimension = next(iter(dimensions), None)

    def member_key(row):
        # 两个及以上维度时用全部维度值的元组作分组键（不会因值里含“ / ”而撞车），显示时再拼成“甲 / 乙”。
        if len(dimensions) >= 2:
            return tuple(cell(row, column) for column in dimensions)
        return cell(row, dimension)

    def label(key):
        return " / ".join(str(part) for part in key) if isinstance(key, tuple) else key

    category = member_key

    def area_candidate(charts):
        line = next((chart for chart in charts if chart["kind"] == "line"), None)
        if line is not None and 1 <= len(line["series"]) <= 3:
            result = [alternate(line, "area", "line")]
            if len(by_role["time"]) == 1 and all(p is not None and str(p).strip() for p in line["categories"]):
                result.append(alternate(line, "step_line", "line"))
            return result
        return []

    def combo_candidate(x, categories, values):
        if len(measures) != 2 or (
            len({_unit_identity(units.get(column)) for column in measures}) == 1
            and not any((units.get(column) or {}).get("kind") == "ratio" for column in measures)
        ):
            return []
        return [
            spec(
                "combo",
                "multi_measure",
                x,
                categories,
                [series(measures[0], values[0], mark="bar"), series(measures[1], values[1], mark="line", axis=1)],
            )
        ]

    def scatter_candidate():
        if len(measures) < 2 or len(rows) < 3:
            return []
        selected_rows = (
            sorted(rows, key=lambda row: _category_order(label(category(row))))
            if sort == "category"
            else ordered(rows, lambda row: value(row, measures[0]), asc=sort == "value_asc")
            if sort is not None
            else rows
        )
        categories = [label(category(row)) for row in selected_rows]
        values = [[value(row, column) for row in selected_rows] for column in measures[:3]]
        if not any(x is not None and y is not None for x, y in zip(values[0], values[1], strict=True)):
            return []
        shown = list(zip(measures[:3], values[:3], strict=True))
        chart = spec(
            "scatter",
            "multi_measure",
            dimension,
            categories,
            [series(column, items, mark="line", axis=index) for index, (column, items) in enumerate(shown)],
        )
        chart["points"] = [
            {
                "name": category_label(category),
                "x": values[0][index],
                "y": values[1][index],
                "size": values[2][index] if len(values) >= 3 else None,
            }
            for index, category in enumerate(chart["categories"])
        ]
        return [chart]

    def radar_candidate(names, values):
        if not (3 <= len(measures) <= 8 and 2 <= len(names) <= 6):
            return []
        if any(v is None or v < 0 for items in values for v in items):
            return []
        axes = [series(c, items, axis=i) for i, (c, items) in enumerate(zip(measures, values, strict=True))]
        chart = spec("radar", "multi_measure", dimension, names, axes)
        chart["radar"] = {
            "indicators": [{"name": s["label"], "max": max(s["values"]) or 1.0, "unit": s["unit"]} for s in axes],
            "series": [
                {"name": category_label(name), "values": list(items)}
                for name, items in zip(names, zip(*values, strict=True), strict=True)
            ],
        }
        return [chart]

    def whole_share(column):
        share_by = intent.get("share_by")
        if not share_by:
            return True
        # A pie normalizes the displayed values. Only use it if every wedge agrees
        # with the governed denominator queried separately by the ask engine.
        if time or dimensions != share_by or len(dimensions) != 1 or intent.get("limit") or intent.get("_truncated"):
            return False
        if any(f.get("dimension") in share_by for f in intent.get("filters") or []):
            return False
        share_column = f"{column}·{SHARE_SUFFIX}"
        if (units.get(share_column) or {}).get("kind") != "share" or share_column not in indices:
            return False
        amounts = [number(cell(row, column)) for row in rows]
        if any(amount is None or amount < 0 for amount in amounts):
            return False
        total = sum(amounts)
        if total == 0:
            return False
        # Match the Decimal rounding of the separately queried share denominator.
        return all(
            (amount / total).quantize(Decimal("0.0001")) == number(cell(row, share_column))
            for row, amount in zip(rows, amounts, strict=True)
        )

    def nonnegative_additive(column):
        return _summable(column, units) and all(
            (amount := value(row, column)) is not None and amount >= 0 for row in rows
        )

    def gauge_candidate():
        if len(rows) != 1 or len(measures) != 1 or groups:
            return []
        column = measures[0]
        unit = units.get(column) or {}
        if unit.get("kind") == "share" or (unit.get("kind") == "ratio" and not unit.get("unit")):
            upper = 1
        elif unit.get("kind") == "ratio" and unit.get("unit") in ("%", "％"):
            upper = 100  # 有单位的 ratio 按原值显示，如 62 %。
        else:
            return []
        amount = value(rows[0], column)
        if amount is None or not 0 <= amount <= upper:
            return []
        gauge = spec("gauge", "kpi", None, [], [])
        gauge["gauge"] = {
            "label": roles[column].get("label") or column,
            "value": amount,
            "min": 0,
            "max": upper,
            "unit": dict(unit),
        }
        return [gauge]

    if not time and not dimension and len(rows) == 1:
        comparisons = {group[0]: group for group in groups}
        kpis = []
        for column in measures:
            group = comparisons.get(column)
            kpis.append(
                {
                    "label": roles[column].get("label") or column,
                    "column": column,
                    "unit": dict(units.get(column) or {"kind": "unknown"}),
                    "polarity": polarity.get(column),
                    "value": value(rows[0], column),
                    "previous": value(rows[0], group[1]) if group else None,
                    "change": value(rows[0], group[2]) if group else None,
                    "rate": value(rows[0], group[3]) if group else None,
                    "previous_label": gettext(group[1].rsplit("·", 1)[1]) if group else None,
                }
            )
        return [spec("kpi", "kpi", None, [], [], kpis=kpis), *gauge_candidate()]

    if groups and dimension and len(rows) >= 2:

        def comparison_data(sort_column, columns):
            ranked = (
                sorted(rows, key=lambda row: _category_order(label(category(row))))
                if sort == "category"
                else ordered(rows, lambda row: value(row, sort_column), asc=sort == "value_asc")
            )
            kept, tail = ranked[:limit], ranked[limit:]
            categories = [label(category(row)) for row in kept]
            values = [[value(row, column) for row in kept] for column in columns]
            merged = None
            if top_n is not None and tail and all(additive(c, units) for c in columns):
                merged = {"count": len(tail)}
                categories.append(gettext("其他"))
                for column, items in zip(columns, values, strict=True):
                    items.append(_sum(value(row, column) for row in tail))
            return categories, values, merged, omitted(len(tail), merged)

        currents = [group[0] for group in groups]
        changes = [group[2] for group in groups]
        same_unit = (
            len({_unit_identity(units.get(c)) for c in currents}) == 1
            and len({_unit_identity(units.get(c)) for c in changes}) == 1
        )
        # 发散条形按涨跌着色，多条系列在同一张图里分不出属于哪个指标；多指标变化图每个指标一个面板
        # （multiples 每条 series 一个面板，也不会把不同量纲挤进同一坐标轴）。
        single = len(groups) == 1
        shown_groups = groups if single else groups[:MAX_PANELS]
        shown_changes = [group[2] for group in shown_groups]
        categories, values, merged, omission = comparison_data(changes[0], shown_changes)
        default = spec(
            "diverging_bar" if single else "multiples",
            "change",
            dimension,
            categories,
            [
                series(change, items, direction=current, axis=0 if single else index)
                for index, ((current, _, change, _), items) in enumerate(zip(shown_groups, values, strict=True))
            ],
            orientation="horizontal",
            others=merged,
            dropped=len(groups) - len(shown_groups),
            omitted_categories=omission,
        )
        change_options = [default] if not single or any(item is not None for item in values[0]) else []
        combo_categories, combo_values, combo_merged, combo_omission = comparison_data(measures[0], measures)
        extra = combo_candidate(dimension, combo_categories, combo_values)
        for chart in extra:
            chart["others"] = combo_merged
            chart["omitted_categories"] = combo_omission
        if groups:
            current, previous, change, _ = groups[0]
            pairs = [tuple(value(row, column) for column in (current, previous, change)) for row in rows]
            start = _sum(pair[1] for pair in pairs)
            end = _sum(pair[0] for pair in pairs)
            complete = all(
                all(item is not None for item in pair)
                and math.isclose(pair[0] - pair[1], pair[2], rel_tol=1e-9, abs_tol=1e-9)
                for pair in pairs
            )
            if (
                all(additive(column, units) for column in (current, previous, change))
                and complete
                and start is not None
                and end is not None
            ):
                members = defaultdict(list)
                for row in rows:
                    members[category(row)].append(row)
                changes_by_member = {
                    member: _sum(value(row, change) for row in items) for member, items in members.items()
                }
                ranked = ordered(
                    list(members),
                    lambda member: abs(changes_by_member[member]) if changes_by_member[member] is not None else None,
                )
                kept, tail = ranked[:limit], ranked[limit:]
                categories = [label(member) for member in kept]
                changes = [changes_by_member[member] for member in kept]
                if tail:
                    categories.append(gettext("其他"))
                    changes.append(_sum(changes_by_member[member] for member in tail))
                position = start
                for amount in changes:
                    if amount is None or not math.isfinite(position + amount):
                        complete = False
                        break
                    position += amount
                if complete and math.isclose(position, end, rel_tol=1e-9, abs_tol=1e-9):
                    waterfall = spec(
                        "waterfall",
                        "change",
                        dimension,
                        categories,
                        [series(change, changes, direction=current)],
                        others={"count": len(tail)} if tail else None,
                    )
                    waterfall["waterfall"] = {
                        "start": {"label": gettext(previous.rsplit("·", 1)[1]), "value": start},
                        "end": {"label": gettext("本期"), "value": end},
                    }
                    extra.append(waterfall)
        extra.extend(scatter_candidate())

        def dumbbell_candidate():
            current, previous, _, _ = groups[0]
            unit = units.get(current) or {}
            if time or len(measures) != 1 or _unit_identity(unit) != _unit_identity(units.get(previous)):
                return []
            can_merge = _summable(current, units) and _summable(previous, units)
            endpoints = {}
            for row in rows:
                member = category(row)
                start, end = value(row, previous), value(row, current)
                if start is None or end is None:
                    return []
                if member in endpoints:
                    if not can_merge:
                        return []
                    start += endpoints[member][0]
                    end += endpoints[member][1]
                endpoints[member] = (start, end)
            changes = {member: end - start for member, (start, end) in endpoints.items()}
            if not all(math.isfinite(amount) for amount in changes.values()):
                return []
            ranked = ordered(list(endpoints), changes.get)
            kept = ranked[:20]
            return [
                spec(
                    "dumbbell",
                    "comparison",
                    dimension,
                    [label(member) for member in kept],
                    [
                        series(previous, [endpoints[m][0] for m in kept], name=gettext(previous.rsplit("·", 1)[1])),
                        series(current, [endpoints[m][1] for m in kept], name=gettext("本期")),
                    ],
                    orientation="horizontal",
                    omitted_categories=omitted(len(ranked) - len(kept)),
                )
            ]

        extra.extend(dumbbell_candidate())
        if not same_unit:
            return [*change_options, *extra]
        comparison_columns = [column for current, previous, _, _ in groups for column in (current, previous)]
        categories, values, merged, omission = comparison_data(currents[0], comparison_columns)
        candidate = spec(
            "grouped_bar",
            "comparison",
            dimension,
            categories,
            [
                series(
                    column,
                    items,
                    name=(period if len(groups) == 1 else f"{roles[current].get('label') or current} / {period}"),
                )
                for (current, previous, _, _), pair in zip(
                    groups, zip(values[::2], values[1::2], strict=True), strict=True
                )
                for column, items, period in (
                    (current, pair[0], gettext("本期")),
                    (previous, pair[1], gettext(previous.rsplit("·", 1)[1])),
                )
            ],
            orientation="horizontal",
            others=merged,
            omitted_categories=omission,
        )
        return [*change_options, candidate, *extra]

    def pivot(x_column, split, column):
        categories = list(dict.fromkeys(cell(row, x_column) for row in rows))
        keys = list(dict.fromkeys(split(row) for row in rows))
        cells = defaultdict(list)
        for row in rows:
            cells[cell(row, x_column), split(row)].append(value(row, column))
        values = {key: _sum(items) if additive(column, units) else items[0] for key, items in cells.items()}
        return categories, keys, values

    def multi(x, categories, values, *, temporal=False):
        same_unit = len({_unit_identity(units.get(c)) for c in measures}) == 1
        reason = "multi_measure" if len(measures) > 1 else "time_series"
        if not temporal:
            reason = "multi_measure"
        if not same_unit:
            chart = spec(
                "multiples",
                reason,
                x,
                categories,
                [
                    series(column, items, mark="line" if temporal else "bar", axis=index)
                    for index, (column, items) in enumerate(
                        zip(measures[:MAX_PANELS], values[:MAX_PANELS], strict=True)
                    )
                ],
                dropped=max(0, len(measures) - MAX_PANELS),
            )
            mark = "line" if temporal else "bar"
            candidate = spec(
                "line" if temporal else "bar",
                reason,
                x,
                categories,
                [series(measures[0], values[0], mark=mark)],
                orientation="vertical" if temporal else "horizontal",
            )
            charts = [chart, candidate]
        else:
            chart = spec(
                "line" if temporal else "grouped_bar",
                reason,
                x,
                categories,
                [series(c, v, mark="line" if temporal else "bar") for c, v in zip(measures, values, strict=True)],
                orientation="vertical" if temporal else "horizontal",
            )
            charts = (
                [chart, alternate(chart, "bar" if len(measures) == 1 else "grouped_bar", "bar")]
                if temporal
                else [chart]
            )
        extra = area_candidate(charts) if temporal else []
        extra.extend(combo_candidate(x, categories, values))
        return [*charts, *extra]

    if time:
        periods = sorted(dict.fromkeys(cell(row, time) for row in rows), key=_category_order)
        if len(periods) >= 2:
            if dimension:
                if len(measures) > 1:
                    # 现有分图契约每个系列一个面板；分别物化各指标，再按“指标 / 成员”分图。
                    charts = []
                    for column in measures:
                        selected_columns = [time, *dimensions, column]
                        selected_rows = [
                            [row[indices[c]] if indices[c] < len(row) else None for c in selected_columns]
                            for row in rows
                        ]
                        charts.append(
                            _recommend(selected_columns, selected_rows, roles, units, polarity, intent, top_n=top_n)[0]
                        )
                    # 沿用各指标内部的成员优先级，逐轮分配面板，先让每个指标都有展示机会。
                    candidates = [
                        (s, chart["others"]["count"] if s["other"] else 1)
                        for members in zip_longest(*(chart["series"] for chart in charts))
                        for chart, s in zip(charts, members, strict=True)
                        if s
                    ]
                    kept = candidates[:MAX_PANELS]
                    panels = [
                        {**s, "name": f"{s['label']} / {s['name']}", "axis": index} for index, (s, _) in enumerate(kept)
                    ]
                    # 聚合面板按其覆盖的原始成员数计数；截掉的“其他”不能再覆盖任何成员。
                    merged_count = sum(count for s, count in kept if s["other"])
                    result = [
                        spec(
                            "multiples",
                            "time_by_dimension",
                            time,
                            periods,
                            panels,
                            others={"count": merged_count} if merged_count else None,
                            dropped=sum(chart["dropped_series"] for chart in charts)
                            + sum(count for _, count in candidates[MAX_PANELS:]),
                        )
                    ]
                    extra = (
                        combo_candidate(time, periods, [chart["series"][0]["values"] for chart in charts])
                        if all(len(chart["series"]) == 1 for chart in charts)
                        else []
                    )
                    return [*result, *extra, *scatter_candidate()]
                column = measures[0]
                _, members, values = pivot(time, member_key, column)
                merged, dropped = None, 0
                selected = members
                if len(members) > 8:
                    ranked = ordered(
                        members, lambda member: abs(sum(values.get((period, member)) or 0 for period in periods))
                    )
                    selected = ranked[:7]
                    if additive(column, units):
                        merged = {"count": len(ranked) - 7}
                    else:
                        dropped = len(ranked) - 7
                names = _member_names(members, lambda member: str(label(member)))
                lines = [
                    series(
                        column,
                        [values.get((period, member)) for period in periods],
                        name=names[member],
                        mark="line",
                    )
                    for member in selected
                ]
                if merged:
                    lines.append(
                        series(
                            column,
                            [_sum(values.get((period, member)) for member in ranked[7:]) for period in periods],
                            name=gettext("其他"),
                            mark="line",
                            other=True,
                        )
                    )
                chart = spec("line", "time_by_dimension", time, periods, lines, others=merged, dropped=dropped)
                bars = alternate(chart, "stacked_bar" if additive(column, units) else "grouped_bar", "bar")
                result = [chart, _stack(bars) if bars["kind"] == "stacked_bar" else bars]
                extra = area_candidate(result)
                heatmap_periods = [
                    period
                    for period in periods
                    if period is not None and (not isinstance(period, str) or period.strip())
                ]
                heatmap_members = [
                    member for member in members if any((period, member) in values for period in heatmap_periods)
                ]
                if (
                    len(by_role["time"]) == len(dimensions) == 1
                    and len(heatmap_periods) >= 3
                    and len(heatmap_members) >= 2
                ):
                    selected_members = heatmap_members
                    if len(heatmap_members) > 12:
                        selected_members = ordered(
                            heatmap_members,
                            lambda member: _sum(values.get((period, member)) for period in heatmap_periods),
                        )[:12]
                    cells = [
                        [x_index, y_index, values.get((period, member))]
                        for x_index, period in enumerate(heatmap_periods)
                        for y_index, member in enumerate(selected_members)
                    ]
                    present = [cell[2] for cell in cells if cell[2] is not None]
                    if present:
                        heatmap = spec(
                            "heatmap",
                            "time_by_dimension",
                            time,
                            heatmap_periods,
                            [series(column, [])],
                            dropped=max(0, len(heatmap_members) - 12),
                        )
                        heatmap["heatmap"] = {
                            "y": {"column": dimension, "label": roles[dimension].get("label") or dimension},
                            "y_categories": [category_label(label(member)) for member in selected_members],
                            "cells": cells,
                            "min": min(present),
                            "max": max(present),
                        }
                        extra.append(heatmap)
                if (
                    len(by_role["time"]) == len(dimensions) == 1
                    and len(members) >= 2
                    and nonnegative_additive(column)
                    and all(v is not None for v in values.values())
                    and max(values.values()) > 0
                    and (
                        not merged
                        or all(
                            v is not None or not any((p, m) in values for m in ranked[7:])
                            for p, v in zip(periods, lines[-1]["values"], strict=True)
                        )
                    )
                ):
                    stack = result[1]
                    if all(total is not None for total in stack["totals"]):
                        extra.append(alternate(stack, "stacked_area", "line"))
                    extra.append(alternate(stack, "percent_stacked_bar", "bar"))
                return [*result, *extra]
            # 时间分组结果通常每期一行；同一格的可加值合计，不可加值保留首行。
            values = []
            for column in measures:
                cells = defaultdict(list)
                for row in rows:
                    cells[cell(row, time)].append(value(row, column))
                values.append([_sum(cells[p]) if additive(column, units) else cells[p][0] for p in periods])
            result = multi(time, periods, values, temporal=True)
            if len(by_role["time"]) != 1:
                return result
            categories = result[0]["categories"]
            if len(measures) <= 4 and all(p is not None and str(p).strip() for p in categories):
                kpis = []
                for column, items in zip(measures, values, strict=True):
                    previous, current = items[-2:]
                    change = rate = None
                    if current is not None and previous is not None:
                        before = number(previous)
                        delta = number(current) - before
                        change = _number(delta)
                        # 与查询对比期的十进制变化率一致，保留四位小数，零基数没有变化率。
                        rate = _number(f"{delta / before:.4f}") if before else None
                    kpis.append(
                        {
                            "column": column,
                            "label": roles[column].get("label") or column,
                            "unit": dict(units.get(column) or {"kind": "unknown"}),
                            "polarity": polarity.get(column),
                            "value": current,
                            "previous": previous,
                            "change": change,
                            "rate": rate,
                            "previous_label": category_label(categories[-2]),
                            "trend": {"categories": categories, "values": items},
                        }
                    )
                result.append(spec("kpi", "time_series", time, [], [], kpis=kpis))
            if len(measures) == 1 and len(periods) >= 28 and result[0]["x"]["grain"] == "day":
                calendar = _daily_calendar(periods, values[0])
                if calendar:
                    chart = spec("calendar", "time_series", time, categories, [series(measures[0], values[0])])
                    result.append({**chart, "calendar": calendar})
            return result
        if not dimension:
            return []

    if not dimension:
        return []
    grouped = defaultdict(list)
    for row in rows:
        grouped[category(row)].append(row)
    values = {
        category: [
            _sum(value(row, column) for row in items) if additive(column, units) else value(items[0], column)
            for column in measures
        ]
        for category, items in grouped.items()
    }
    categories = (
        sorted(grouped, key=lambda category: _category_order(label(category)))
        if sort == "category"
        else ordered(
            list(grouped),
            lambda category: values[category][0],
            asc=sort == "value_asc" or (sort is None and intent.get("order") == "asc"),
        )
    )
    ordered_members = categories
    tail = categories[limit:]
    categories = categories[:limit]
    materialized = [[values[category][index] for category in categories] for index in range(len(measures))]
    categories = [label(category) for category in categories]
    if len(measures) >= 2:
        result = multi(dimension, categories, materialized)
        for chart in result:
            if top_n is not None and tail and all(additive(s["column"], units) for s in chart["series"]):
                chart["others"] = {"count": len(tail)}
                chart["categories"] = [*categories, gettext("其他")]
                for s in chart["series"]:
                    index = measures.index(s["column"])
                    s["values"] = [*s["values"], _sum(values[category][index] for category in tail)]
            chart["omitted_categories"] = omitted(len(tail), chart["others"])
        if (
            not time
            and len(dimensions) == 1
            and not groups
            and not tail
            and all(len(items) == 1 or all(_summable(c, units) for c in measures) for items in grouped.values())
        ):
            result.extend(radar_candidate(categories, materialized))
        if intent.get("share_by") and len(measures) == 2 and whole_share(measures[0]):
            single = _recommend(
                columns, rows, roles, units, polarity, intent, top_n=top_n, measures=[measures[0]], sort=sort
            )
            result.extend(chart for chart in single if chart["kind"] in {"pie", "donut"})
        return [*result, *scatter_candidate()]
    column = measures[0]
    merged = None
    if tail and additive(column, units):
        merged = {"count": len(tail)}
        categories.append(gettext("其他"))
        materialized[0].append(_sum(values[category][0] for category in tail))
    reason = "ranking" if intent.get("order") is not None or intent.get("limit") is not None else "composition"
    chart = spec(
        "bar",
        reason,
        dimension,
        categories,
        [series(column, materialized[0])],
        orientation="horizontal",
        others=merged,
        omitted_categories=omitted(len(tail), merged),
    )
    result = [chart]
    if (
        nonnegative_additive(column)
        and len(grouped) >= 2
        and all(v[0] is not None for v in values.values())
        and whole_share(column)
    ):
        # 超过八个扇区时合并尾部，分母仍覆盖完整查询结果。
        shown = ordered_members if len(ordered_members) <= 8 else ordered_members[:7]
        remainder = ordered_members[len(shown) :]
        names = _member_names(shown, lambda key: category_label(label(key)))
        slices = [names[key] for key in shown]
        amounts = [values[key][0] for key in shown]
        if remainder:
            slices.append(_unused_name(gettext("其他"), set(names.values())))
            amounts.append(_sum(values[key][0] for key in remainder))
        if all(amount is not None for amount in amounts) and any(amounts):
            donut = spec(
                "donut",
                reason,
                dimension,
                slices,
                [series(column, amounts)],
                others={"count": len(remainder)} if remainder else None,
            )
            donut["shares"] = [_shares(amounts)]
            if (total := _sum(amounts)) is not None:
                donut["total"] = total
            result.extend([donut, {**donut, "kind": "pie"}])
    if len(categories) >= 2:
        result.extend([{**chart, "kind": "column", "orientation": "vertical"}, {**chart, "kind": "dot_plot"}])
    if (
        len(dimensions) == 1
        and not time
        and all(len(items) == 1 or _summable(column, units) for items in grouped.values())
    ):
        bins = _histogram_bins([amount for (amount,) in values.values() if amount is not None], units.get(column) or {})
        if bins:
            labels, counts = bins
            name = gettext("分组数")
            frequency = {
                **series(column, counts, name=name),
                "label": name,
                "unit": {"kind": "count", "additive": True},
                "polarity": None,
            }
            histogram = spec("histogram", "distribution", dimension, labels, [frequency])
            histogram["x"].update(column=column, label=roles[column].get("label") or column)
            result.append(histogram)
    if (
        additive(column, units)
        and len(grouped) >= 4
        and all(items[0] is not None and items[0] >= 0 for items in values.values())
    ):
        ranked = ordered(list(grouped), lambda category: values[category][0])
        kept, tail = ranked[:limit], ranked[limit:]
        categories = [label(category) for category in kept]
        amounts = [values[category][0] for category in kept]
        if tail:
            categories.append(gettext("其他"))
            amounts.append(_sum(values[category][0] for category in tail))
        pareto = spec(
            "pareto",
            "composition",
            dimension,
            categories,
            [series(column, amounts)],
            others={"count": len(tail)} if tail else None,
        )
        scale = max(values[category][0] for category in ranked)
        weights = [values[category][0] / scale if scale else 0.0 for category in ranked]
        shown_weights = weights[:limit]
        if tail:
            shown_weights.append(math.fsum(weights[limit:]))
        total = math.fsum(weights)
        running = 0
        cumulative = []
        for weight in shown_weights:
            running += weight
            cumulative.append(min(1.0, running / total) if total else 0.0)
        pareto["cumulative"] = cumulative
        result.append(pareto)
    result.extend(gauge_candidate())
    if time or len(dimensions) > 2 or not nonnegative_additive(column):
        return result
    # 同一层的两个原始成员可能显示成相同文本。先逐层消歧，再物化树、流和组成系列。
    paths = [key if isinstance(key, tuple) else (key,) for key in values]
    names = [_member_names(parts) for parts in zip(*paths, strict=True)]
    entries = {
        tuple(layer[key] for layer, key in zip(names, path, strict=True)): items[0]
        for path, items in zip(paths, values.values(), strict=True)
    }
    if any(amount is None for amount in entries.values()):
        return result
    other = gettext("其他")
    if len(dimensions) == 1 and 2 <= len(entries) <= 8 and max(entries.values()) > 0:
        ranked = sorted(entries.items(), key=lambda item: -item[1])
        amounts = [amount for _, amount in ranked]
        funnel = spec("funnel", "composition", dimension, [key[0] for key, _ in ranked], [series(column, amounts)])
        funnel["conversion"] = [None, *(v / p if p else None for p, v in zip(amounts[:-1], amounts[1:], strict=True))]
        funnel["of_first"] = [v / amounts[0] if amounts[0] else None for v in amounts]
        result.append(funnel)
    tree_data = _tree(entries, other)
    if tree_data:
        tree, merged_count = tree_data
        treemap = spec(
            "treemap",
            "composition",
            dimension,
            [n["name"] for n in tree],
            [series(column, [n["value"] for n in tree])],
            others={"count": merged_count} if merged_count else None,
        )
        result.append({**treemap, "tree": tree})
        if len(dimensions) == 2 and any(node.get("children") for node in tree):
            result.append({**treemap, "kind": "sunburst", "tree": tree})
    if len(dimensions) == 2:
        flow_data = _flow(entries, other)
        if flow_data:
            flow, merged_count = flow_data
            sankey = spec(
                "sankey",
                "composition",
                dimension,
                [],
                [series(column, [])],
                others={"count": merged_count} if merged_count else None,
            )
            result.append({**sankey, "flow": flow})
        stack = _category_stack(entries, other)
        if stack:
            categories, members, merged = stack
            chart = spec(
                "percent_stacked_bar",
                "composition",
                dimension,
                categories,
                [series(column, items, name=name, other=is_other) for name, items, is_other in members],
                others=merged,
            )
            result.append(_stack(chart))
    return result


def _daily_calendar(periods, values):
    # 查询编译器统一输出 YYYY-MM-DD；缺日期的格子留白，不能把缺数当作零。
    days = [str(period) for period in periods]
    try:
        dates = [date.fromisoformat(day) for day in days]
        if any(parsed.isoformat() != day for parsed, day in zip(dates, days, strict=True)):
            return None
    except ValueError:
        return None
    if len(set(days)) != len(days) or (dates[-1] - dates[0]).days >= 366:
        return None
    cells = [[day, value] for day, value in zip(days, values, strict=True) if value is not None]
    if not cells:
        return None
    present = [value for _, value in cells]
    return {"range": [days[0], days[-1]], "cells": cells, "min": min(present), "max": max(present)}


def _category_stack(entries: dict[tuple[str, str], float], other: str):
    total = sum(entries.values())
    if total <= 0 or not math.isfinite(total):
        return None
    category_totals = defaultdict(float)
    member_totals = defaultdict(float)
    for (category, member), amount in entries.items():
        category_totals[category] += amount
        member_totals[member] += amount
    if len(member_totals) < 2:
        return None

    def capped(totals, limit):
        ranked = sorted(totals, key=lambda name: (-totals[name], name))
        if len(ranked) <= limit:
            return ranked, {}
        other_name = _unused_name(other, set(ranked))
        return [*ranked[: limit - 1], other_name], dict.fromkeys(ranked[limit - 1 :], other_name)

    categories, category_tail = capped(category_totals, 20)
    members, member_tail = capped(member_totals, MAX_PANELS)
    cells = defaultdict(float)
    for (category, member), amount in entries.items():
        cells[category_tail.get(category, category), member_tail.get(member, member)] += amount
    other_member = members[-1] if member_tail else None
    series = [
        (member, [cells.get((category, member)) for category in categories], member == other_member)
        for member in members
    ]
    merged_count = len(member_tail) + len(category_tail)
    others = {"count": merged_count}
    if category_tail:
        others["category_count"] = len(category_tail)
    return categories, series, others if merged_count else None
