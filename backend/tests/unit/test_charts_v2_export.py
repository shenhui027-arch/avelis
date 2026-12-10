"""新图种沿用已物化规格，SVG、PDF 和 Markdown 导出均保留原始数据。"""

from copy import deepcopy
from math import isfinite

import pytest
from reportlab.graphics import renderSVG
from reportlab.graphics.shapes import Circle, Line, Polygon, Rect, String
from reportlab.lib.colors import HexColor

from avelis.analysis import export
from avelis.analysis.figures import _shows, report_figures
from avelis.i18n import locale_context
from tests.unit.test_charts_v2_kinds import categorical_data, chart_data, select, temporal_data
from tests.unit.test_charts_v3 import v3_data


def series(column="a", values=None, *, mark="bar", axis=0, unit=None):
    return {
        "column": column,
        "label": column,
        "name": column,
        "values": [10, 30, 20] if values is None else values,
        "mark": mark,
        "axis": axis,
        "unit": unit or {"kind": "count", "additive": True},
        "polarity": None,
        "other": False,
    }


def chart(kind):
    spec = {
        "kind": kind,
        "orientation": "vertical",
        "categories": ["Alpha", "Beta", "Gamma"],
        "series": [series()],
        "title": None,
        "reason": "dimension",
        "x": {"column": "member", "label": "成员", "role": "dimension"},
        "kpis": [],
        "marks": None,
        "highlight": None,
        "others": None,
        "omitted_categories": None,
    }
    if kind == "area":
        spec["series"][0]["mark"] = "line"
    elif kind == "combo":
        spec["series"].append(series("b", [0.1, 0.3, 0.2], mark="line", axis=1, unit={"kind": "ratio"}))
    elif kind == "pareto":
        spec["series"][0]["values"] = [30, 20, 10]
        spec["cumulative"] = [0.5, 5 / 6, 1]
    elif kind == "waterfall":
        spec["series"][0].update(values=[10, -5, 20], unit={"kind": "delta"})
        spec["waterfall"] = {"start": {"label": "Previous", "value": 100}, "end": {"label": "Current", "value": 125}}
    elif kind == "heatmap":
        spec["series"][0]["values"] = []
        spec["heatmap"] = {
            "y": {"column": "member", "label": "成员"},
            "y_categories": ["Delta", "Epsilon"],
            "cells": [[0, 0, 1], [1, 0, 2], [2, 0, None], [0, 1, 3], [1, 1, 4], [2, 1, 5]],
            "min": 1,
            "max": 5,
        }
    elif kind == "scatter":
        spec["series"] = [series("x", [-3, -2, -1]), series("y", [1, 2, 3]), series("size", [1, 4, 9])]
        spec["points"] = [
            {"name": name, "x": x, "y": y, "size": size}
            for name, x, y, size in zip(spec["categories"], [-3, -2, -1], [1, 2, 3], [1, 4, 9], strict=True)
        ]
    return spec


def view():
    return {
        "report": {"title": "结果", "summary": "已整理结果。"},
        "verification": {},
        "datasets": [
            {
                "ref": "D1",
                "kind": "calc",
                "title": "结果",
                "columns": ["member", "a"],
                "rows": [["Alpha", 10], ["Beta", 30], ["Gamma", 20]],
                "row_count": 3,
                "meta": {"units": {"a": {"kind": "count"}}},
                "inputs": [],
            }
        ],
    }


@pytest.mark.parametrize("kind", ["area", "combo", "pareto", "waterfall", "heatmap", "scatter"])
@pytest.mark.parametrize("audience", ["brief", "full"])
def test_new_kinds_export_svg_pdf_html_and_markdown_without_mutating_spec(monkeypatch, kind, audience):
    spec = chart(kind)
    original = deepcopy(spec)
    figure = {"ref": "D1", "title": "结果", "chart": spec}
    monkeypatch.setattr(export, "report_figures", lambda *args: [figure])
    drawing = export._spec_chart(spec, "Helvetica")
    assert "<svg" in renderSVG.drawToString(drawing)
    assert export.to_pdf(view(), audience=audience).startswith(b"%PDF")
    assert "<svg" in export.to_html(view(), audience=audience)
    assert "|" in export.to_markdown(view(), audience=audience)
    assert spec == original


def test_area_has_translucent_fill_and_keeps_missing_value_gaps():
    spec = chart("area")
    drawing = export._spec_chart_data(spec, "Helvetica")
    fills = [shape for shape in drawing.contents if isinstance(shape, Polygon)]
    assert len(fills) == 2 and all(shape.fillOpacity == 0.15 for shape in fills)
    assert len([shape for shape in drawing.contents if isinstance(shape, Circle)]) == 3
    spec["series"][0]["values"][1] = None
    assert not any(isinstance(shape, Polygon) for shape in export._spec_chart_data(spec, "Helvetica").contents)


@pytest.mark.parametrize("kind", ["combo", "pareto"])
def test_dual_axis_has_bars_line_points_and_percentage_ticks(kind):
    drawing = export._spec_chart_data(chart(kind), "Helvetica")
    assert len([shape for shape in drawing.contents if isinstance(shape, Rect)]) == 3
    points = [shape for shape in drawing.contents if isinstance(shape, Circle)]
    assert len(points) == 3 and points[-1].cy > 45
    assert any("%" in shape.text for shape in drawing.contents if isinstance(shape, String))
    assert any(isinstance(shape, Line) and shape.strokeWidth == 1.5 for shape in drawing.contents)


def test_waterfall_draws_start_end_and_floating_member_bars():
    drawing = export._spec_chart_data(chart("waterfall"), "Helvetica")
    bars = [shape for shape in drawing.contents if isinstance(shape, Rect)]
    assert len(bars) == 5
    assert bars[1].y > bars[0].y and bars[2].y > bars[0].y
    assert bars[2].fillColor != bars[1].fillColor
    assert bars[-1].height > bars[0].height


@pytest.mark.parametrize(
    "polarity,increase,decrease",
    [
        (None, export.POSITIVE, export.NEGATIVE),
        ("up_good", export.POSITIVE, export.NEGATIVE),
        ("down_good", export.NEGATIVE, export.POSITIVE),
    ],
)
def test_waterfall_delta_colors_follow_series_polarity(polarity, increase, decrease):
    spec = chart("waterfall")
    spec["series"][0]["polarity"] = polarity
    drawing = export._spec_chart_data(spec, "Helvetica")
    bars = [shape for shape in drawing.contents if isinstance(shape, Rect)]
    assert [bar.fillColor for bar in bars] == [
        HexColor(export.VIZ_PALETTE[0]),
        HexColor(increase),
        HexColor(decrease),
        HexColor(increase),
        HexColor(export.VIZ_PALETTE[0]),
    ]


def test_heatmap_draws_cells_missing_value_and_separate_member_axis():
    spec = chart("heatmap")
    drawing = export._spec_chart_data(spec, "Helvetica")
    cells = [shape for shape in drawing.contents if isinstance(shape, Rect)]
    assert len(cells) == 6 and cells[0].fillOpacity < cells[-1].fillOpacity
    assert cells[2].fillColor != cells[0].fillColor
    assert _shows(spec, "Delta")


def test_heatmap_export_dims_cells_outside_highlight():
    spec = chart("heatmap")
    spec["highlight"] = [str(spec["categories"][0])]
    drawing = export._spec_chart_data(spec, "Helvetica")
    cells = [shape for shape in drawing.contents if isinstance(shape, Rect)]
    kept = {cell.fillColor for index, cell in enumerate(cells) if spec["heatmap"]["cells"][index][0] == 0}
    dimmed = {cell.fillColor for index, cell in enumerate(cells) if spec["heatmap"]["cells"][index][0] != 0}
    assert HexColor(export.VIZ_DIM) in dimmed and HexColor(export.VIZ_DIM) not in kept


def test_scatter_uses_numeric_axes_and_bubble_size():
    drawing = export._spec_chart_data(chart("scatter"), "Helvetica")
    points = [shape for shape in drawing.contents if isinstance(shape, Circle)]
    assert len(points) == 3
    assert points[0].cx < points[1].cx < points[2].cx
    assert points[0].cy < points[1].cy < points[2].cy
    assert points[0].r < points[1].r < points[2].r


def test_scatter_bubble_size_uses_magnitude_like_browser():
    spec = chart("scatter")
    for point, size in zip(spec["points"], [-100, 1, 4]):
        point["size"] = size
    drawing = export._spec_chart_data(spec, "Helvetica")
    points = [shape for shape in drawing.contents if isinstance(shape, Circle)]
    assert points[0].r > points[2].r > points[1].r


@pytest.mark.parametrize("kind,mark", [("area", "line"), ("pareto", "bar")])
def test_mermaid_supported_fallback_retains_raw_values(kind, mark):
    spec = chart(kind)
    lines = export._mermaid_chart({"chart": spec})
    assert "xychart-beta" in lines
    assert any(line.startswith(f"    {mark} [") for line in lines)
    assert str(spec["series"][0]["values"][0]) in "\n".join(lines)


@pytest.mark.parametrize("kind", ["combo", "waterfall", "heatmap", "scatter"])
def test_mermaid_unsupported_kinds_leave_full_table(kind):
    assert export._mermaid_chart({"chart": chart(kind)}) == []


@pytest.mark.parametrize("kind", ["area", "combo", "pareto", "waterfall", "heatmap", "scatter"])
def test_figures_routes_explicit_new_kind_through_chart_contract(kind, monkeypatch):
    from avelis.analysis import figures

    spec = chart(kind)
    source = view()
    source["report"]["figures"] = [{"dataset": "D1", "kind": kind}]
    monkeypatch.setattr(figures, "dataset_charts", lambda dataset, preference: [spec])
    assert report_figures(source)[0]["chart"] == spec


@pytest.mark.parametrize(
    "kind",
    [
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
        "pie",
        "column",
        "dot_plot",
        "histogram",
        "step_line",
        "sunburst",
    ],
)
def test_saved_figure_renders_in_pdf_and_html(kind):
    if kind in ("pie", "column", "dot_plot", "histogram"):
        data = categorical_data()
    elif kind == "step_line":
        data = temporal_data()
    else:
        data = v3_data("treemap" if kind == "sunburst" else kind)
    source = view()
    dataset = source["datasets"][0]
    dataset.update(
        columns=data["columns"],
        rows=data["rows"],
        row_count=len(data["rows"]),
        column_roles=data["roles"],
        meta={key: data[key] for key in ("units", "intent", "polarity") if key in data},
    )
    source["report"]["figures"] = [{"dataset": "D1", "kind": kind, "title": "结果观察"}]

    [figure] = report_figures(source)
    assert figure["chart"]["kind"] == kind
    before = deepcopy(figure["chart"])
    assert "<svg" in renderSVG.drawToString(export._spec_chart(figure["chart"], "Helvetica"))
    assert figure["chart"] == before
    assert "<svg" in export.to_html(source, audience="brief")
    assert export.to_pdf(source, audience="full").startswith(b"%PDF")


def drawing_shapes(drawing):
    for shape in drawing.contents:
        if hasattr(shape, "contents"):
            yield from drawing_shapes(shape)
        else:
            yield shape


def rendered_shapes(kind):
    spec = select(v3_data(kind), kind)
    return spec, list(drawing_shapes(export._spec_chart_data(spec, "Helvetica")))


def test_percent_stacked_columns_use_shares_for_a_fixed_hundred_percent_axis():
    spec = chart("percent_stacked_bar")
    spec.update(
        categories=["甲", "乙"],
        series=[series("A", [10, 150]), series("B", [30, 50])],
        shares=[[0.25, 0.75], [0.75, 0.25]],
    )
    shapes = list(drawing_shapes(export._spec_chart_data(spec, "Helvetica")))
    bars = [shape for shape in shapes if isinstance(shape, Rect)]
    assert len(bars) == 4
    columns = {}
    for bar in bars:
        columns.setdefault(bar.x, []).append(bar)
    first, second = (sorted(columns[x], key=lambda bar: bar.y) for x in sorted(columns))
    assert first[0].y == pytest.approx(second[0].y)
    assert first[0].height == pytest.approx(first[1].height / 3)
    assert second[0].height == pytest.approx(second[1].height * 3)
    assert first[1].y + first[1].height == pytest.approx(second[1].y + second[1].height)
    assert any("100%" in shape.text for shape in shapes if isinstance(shape, String))


def test_stacked_area_draws_an_elevated_band():
    spec = chart("stacked_area")
    spec.update(categories=["第 1 周", "第 2 周"], series=[series("A", [10, 20]), series("B", [3, 5])])
    shapes = drawing_shapes(export._spec_chart_data(spec, "Helvetica"))
    bands = [shape for shape in shapes if isinstance(shape, Polygon)]
    assert len(bands) == 2
    assert min(bands[1].points[1::2]) > min(bands[0].points[1::2])


@pytest.mark.parametrize(
    "locale,relative_label",
    [("zh-CN", "相对上一项"), ("zh-TW", "相對上一項"), ("en", "Relative to previous item")],
)
def test_funnel_labels_show_amount_and_ratio_to_previous_item(locale, relative_label):
    with locale_context(locale):
        spec, shapes = rendered_shapes("funnel")
        labels = [shape.text for shape in shapes if isinstance(shape, String)]
        assert len([shape for shape in shapes if isinstance(shape, Rect)]) == len(spec["categories"])
        measure = spec["series"][0]
        for category, value, rate in zip(spec["categories"], measure["values"], spec["conversion"], strict=True):
            assert category in labels
            amount = export._formatted(value, measure["unit"])
            if rate is None:
                assert amount in labels
            else:
                fraction = export._formatted(rate, {"kind": "share"})
                assert f"{amount}  ·  {relative_label} {fraction}" in labels


def test_funnel_draws_finite_bars_and_formats_very_large_values():
    spec = chart("funnel")
    spec.update(
        categories=["甲", "乙"],
        series=[series("A", [1e308, 5e307])],
        conversion=[None, 0.5],
        of_first=[1.0, 0.5],
    )
    shapes = list(drawing_shapes(export._spec_chart_data(spec, "Helvetica")))
    bars = [shape for shape in shapes if isinstance(shape, Rect)]
    assert len(bars) == 2 and all(isfinite(bar.width) and bar.width > 0 for bar in bars)
    assert bars[0].width == pytest.approx(2 * bars[1].width)
    labels = [shape.text for shape in shapes if isinstance(shape, String)]
    assert any(label.startswith("1") for label in labels) and any(label.startswith("5") for label in labels)


@pytest.mark.parametrize("kind", ["treemap", "sankey", "dumbbell", "radar"])
def test_grouped_and_ranked_fallbacks_cover_every_displayed_value(kind):
    spec = select(categorical_data() if kind == "treemap" else v3_data(kind), kind)
    shapes = list(drawing_shapes(export._spec_chart_data(spec, "Helvetica")))
    labels = " ".join(shape.text for shape in shapes if isinstance(shape, String))
    if kind == "treemap":
        count = len(spec["tree"])
        assert all(node["name"] in labels for node in spec["tree"])
    elif kind == "sankey":
        count = len(spec["flow"]["links"])
        for link in spec["flow"]["links"]:
            assert f"{link['source']} → {link['target']}" in labels
    elif kind == "radar":
        count = sum(len(member["values"]) for member in spec["radar"]["series"])
        assert all(indicator["name"] in labels for indicator in spec["radar"]["indicators"])
    else:
        count = sum(len(s["values"]) for s in spec["series"])
        assert all(s["name"] in labels for s in spec["series"])
    assert len([shape for shape in shapes if isinstance(shape, Rect)]) == count


@pytest.fixture
def regional_treemap_view():
    data = chart_data(
        ["region", "city", "a"],
        [["华东", "上海", 60], ["华东", "南京", 40], ["华南", "广州", 55], ["华南", "深圳", 45]],
        dimensions=["region", "city"],
        units={"a": {"kind": "level", "unit": "元", "additive": True}},
    )
    source = view()
    source["datasets"][0].update(
        columns=data["columns"],
        rows=data["rows"],
        row_count=len(data["rows"]),
        column_roles=data["roles"],
        meta={"units": data["units"]},
    )
    source["report"]["figures"] = [{"dataset": "D1", "kind": "treemap"}]
    return source


def test_treemap_pdf_draws_children_with_parent_and_currency(regional_treemap_view):
    [figure] = report_figures(regional_treemap_view)
    shapes = list(drawing_shapes(export._spec_chart(figure["chart"], "Helvetica", title="")))
    labels = [shape.text for shape in shapes if isinstance(shape, String)]
    assert labels == ["华东 · 上海", "60元", "华东 · 南京", "40元", "华南 · 广州", "55元", "华南 · 深圳", "45元"]
    widths = [shape.width for shape in shapes if isinstance(shape, Rect)]
    assert len(widths) == 4
    assert widths[0] > 0
    assert widths == pytest.approx([widths[0] * value / 60 for value in (60, 40, 55, 45)])


def test_treemap_brief_html_includes_each_child_with_its_parent(regional_treemap_view):
    html = export.to_html(regional_treemap_view, audience="brief")
    svg = html.partition("<figure>")[2].partition("</figure>")[0]
    for label, amount in (
        ("华东 · 上海", "60元"),
        ("华东 · 南京", "40元"),
        ("华南 · 广州", "55元"),
        ("华南 · 深圳", "45元"),
    ):
        assert label in svg and amount in svg


def test_treemap_preserves_other_children_and_standalone_roots():
    spec = chart("treemap")
    spec.update(
        categories=["华东", "西北", "华南"],
        series=[series(values=[65, 20, 30], unit={"kind": "level", "unit": "元", "additive": True})],
        others={"count": 4},
        tree=[
            {"name": "华东", "value": 65, "children": [{"name": "其他", "value": 15}, {"name": "上海", "value": 50}]},
            {"name": "西北", "value": 20},
            {"name": "华南", "value": 30, "children": [{"name": "广州", "value": 22}, {"name": "其他", "value": 8}]},
        ],
    )
    shapes = list(drawing_shapes(export._spec_chart_data(spec, "Helvetica")))
    labels = [shape.text for shape in shapes if isinstance(shape, String)]
    assert labels == [
        *("华东 · 其他", "15元", "华东 · 上海", "50元", "西北", "20元"),
        *("华南 · 广州", "22元", "华南 · 其他", "8元"),
    ]
    assert len([shape for shape in shapes if isinstance(shape, Rect)]) == 5


def test_treemap_keeps_full_child_labels_across_columns():
    parent = "北部区域第一组"
    rows = [[parent, f"观测地点第 {index} 号", index] for index in range(1, 51)]
    spec = select(chart_data(["region", "site", "a"], rows, dimensions=["region", "site"]), "treemap")
    shapes = list(drawing_shapes(export._spec_chart_data(spec, "Helvetica")))
    labels = {shape.text for shape in shapes if isinstance(shape, String)}
    assert all(f"{region} · {site}" in labels for region, site, _ in rows)
    assert len([shape for shape in shapes if isinstance(shape, Rect)]) == len(rows)


def test_calendar_draws_date_labels_and_an_observation_per_nonempty_day():
    spec, shapes = rendered_shapes("calendar")
    labels = [shape.text for shape in shapes if isinstance(shape, String)]
    assert any(spec["calendar"]["range"][0] in text for text in labels)
    cells = spec["calendar"]["cells"]
    assert len([shape for shape in shapes if isinstance(shape, Circle)]) == sum(value is not None for _, value in cells)


def test_calendar_keeps_day_spacing_and_does_not_bridge_unobserved_dates():
    spec = select(v3_data("calendar"), "calendar")
    calendar = spec["calendar"]
    start, second, _, fourth = calendar["cells"][:4]
    calendar["cells"] = [start, second, fourth]
    shapes = list(drawing_shapes(export._spec_chart_data(spec, "Helvetica")))
    dots = [shape for shape in shapes if isinstance(shape, Circle)]
    assert len(dots) == 3
    assert dots[2].cx - dots[1].cx == pytest.approx(2 * (dots[1].cx - dots[0].cx))
    connectors = [shape for shape in shapes if isinstance(shape, Line) and shape.y1 != shape.y2]
    assert len(connectors) == 1 and connectors[0].x2 == pytest.approx(dots[1].cx)


@pytest.mark.parametrize("low,high", [(-1e308, 1e308), (0.0, 5e-324)])
def test_calendar_extreme_finite_values_get_finite_distinct_positions(low, high):
    spec = select(v3_data("calendar"), "calendar")
    calendar = spec["calendar"]
    values = [low if i % 2 == 0 else high for i in range(len(calendar["cells"]))]
    cells = [[day, value] for day, value in zip(spec["categories"], values, strict=True)]
    calendar.update(min=low, max=high, cells=cells)
    spec["series"][0]["values"] = values
    shapes = list(drawing_shapes(export._spec_chart_data(spec, "Helvetica")))
    dots = [shape for shape in shapes if isinstance(shape, Circle)]
    assert len(dots) == len(values)
    assert all(isfinite(dot.cx) and isfinite(dot.cy) for dot in dots)
    assert dots[0].cy < dots[1].cy


def test_gauge_uses_its_original_unit_and_value():
    spec, shapes = rendered_shapes("gauge")
    gauge = spec["gauge"]
    labels = " ".join(shape.text for shape in shapes if isinstance(shape, String))
    assert gauge["label"] in labels and export._formatted(gauge["value"], gauge["unit"]) in labels


def test_trend_kpi_prints_period_values_and_change_without_a_sparkline():
    spec, shapes = rendered_shapes("kpi")
    card = spec["kpis"][0]
    labels = " ".join(shape.text for shape in shapes if isinstance(shape, String))
    assert card["previous_label"] in labels
    assert export._formatted(card["value"], card["unit"]) in labels
    assert export._formatted(card["previous"], card["unit"]) in labels
    assert export._formatted(card["change"], {**card["unit"], "kind": "delta"}) in labels
    assert export._formatted(card["rate"], {"kind": "rate_change"}) in labels
    assert not any(isinstance(shape, (Circle, Polygon, Line)) for shape in shapes)


def test_pie_dots_steps_and_sunburst_preserve_shapes_in_static_reports():
    def shapes(kind, data, cls):
        drawing = export._spec_chart_data(select(data, kind), "Helvetica")
        return [item for item in drawing.contents if isinstance(item, cls)]

    categorical = categorical_data()
    assert len(shapes("pie", categorical, Polygon)) == len(categorical["rows"])
    assert not shapes("pie", categorical, Circle)
    assert len(shapes("dot_plot", categorical, Circle)) == len(categorical["rows"])
    assert not shapes("dot_plot", categorical, Rect)
    segments = [segment for segment in shapes("step_line", temporal_data(), Line) if segment.strokeWidth == 1.5]
    assert len(segments) == 4
    assert all(segment.x1 == segment.x2 or segment.y1 == segment.y2 for segment in segments)
    tree = v3_data("treemap")
    nodes = select(tree, "sunburst")["tree"]
    assert len(shapes("sunburst", tree, Polygon)) == len(nodes) + sum(len(node["children"]) for node in nodes)
