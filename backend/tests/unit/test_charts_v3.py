"""验证图表候选和偏好都使用同一份后端物化规格。"""

import json
from copy import deepcopy
from datetime import date, timedelta

import pytest

from avelis.api.schemas import ChartSpec
from avelis.charts import MAX_PANELS, ChartPreference, recommend
from avelis.i18n import locale_context
from tests.unit.test_charts_v2_kinds import chart_data, comparison_data, kinds, select

DEFAULTS = {
    "percent_stacked_bar": "line",
    "stacked_area": "line",
    "funnel": "bar",
    "treemap": "bar",
    "sankey": "bar",
    "dumbbell": "diverging_bar",
    "radar": "grouped_bar",
    "gauge": "kpi",
    "calendar": "line",
    "kpi": "line",
}


def split_data(temporal=True):
    rows = [
        ["03", "成员 A", 18],
        ["02", "成员 B", 12],
        ["01", "成员 A", 10],
        ["01", "成员 B", 30],
        ["02", "成员 A", 8],
        ["03", "成员 B", 6],
    ]
    times, dimensions = (["x"], ["d"]) if temporal else ([], ["x", "d"])
    return chart_data(["x", "d", "a"], rows, times=times, dimensions=dimensions)


def radar_data(members=2, measures=3):
    columns = [f"v{i}" for i in range(measures)]
    vectors = ([12, 80, 3], [18, 65, 9])
    rows = [[f"成员 {i + 1}", *(vectors[i % 2][j % 3] for j in range(measures))] for i in range(members)]
    return chart_data(["d", *columns], rows, dimensions=["d"], measures=columns)


def daily_data():
    days = [(date(2026, 1, 21) + timedelta(days=i)).isoformat() for i in range(28)]
    data = chart_data(["t", "a"], [[day, i] for i, day in reversed(list(enumerate(days, 1)))], times=["t"])
    data["roles"]["t"]["grain"] = "day"
    return data


def v3_data(kind):
    if kind in ("percent_stacked_bar", "stacked_area"):
        return split_data()
    if kind in ("treemap", "sankey"):
        return split_data(temporal=False)
    if kind == "funnel":
        return chart_data(["d", "a"], [["成员 B", 90], ["成员 C", 45], ["成员 A", 120]], dimensions=["d"])
    if kind == "dumbbell":
        return comparison_data()
    if kind == "radar":
        return radar_data()
    if kind == "gauge":
        return chart_data(["a"], [[0.625]], units={"a": {"kind": "share", "additive": False}})
    if kind == "calendar":
        return daily_data()
    if kind == "kpi":
        return chart_data(["t", "a"], [["03", 24], ["01", 16], ["02", 20]], times=["t"])
    raise ValueError(kind)


@pytest.mark.parametrize("kind,default", DEFAULTS.items())
def test_candidate_keeps_default_and_can_be_promoted_without_losing_payload(kind, default):
    data = v3_data(kind)
    before = deepcopy(data)
    options = recommend(**data)
    assert options[0]["kind"] == default
    assert 1 < len({option["kind"] for option in options}) == len(options) <= MAX_PANELS
    candidate = next(option for option in options if option["kind"] == kind)
    selected = select(data, kind)
    assert selected == {**candidate, "title": "结果观察"}
    assert recommend(**data, preference={"kind": kind, "title": "结果观察"})[0] == selected
    assert ChartSpec.model_validate(selected).model_dump(mode="json") == selected
    assert kind in ChartPreference.model_fields["kind"].description
    json.dumps(selected, allow_nan=False)
    assert data == before


@pytest.mark.parametrize("temporal", [False, True])
def test_percent_stack_shares_are_per_category_aligned_to_raw_series(temporal):
    chart = select(split_data(temporal), "percent_stacked_bar")
    assert set(chart["categories"]) == {"01", "02", "03"}
    raw = {series["name"]: dict(zip(chart["categories"], series["values"], strict=True)) for series in chart["series"]}
    assert raw == {"成员 A": {"01": 10, "02": 8, "03": 18}, "成员 B": {"01": 30, "02": 12, "03": 6}}
    assert len(chart["shares"]) == len(chart["series"])
    for i, shares in enumerate(zip(*chart["shares"], strict=True)):
        total = sum(series["values"][i] for series in chart["series"])
        assert shares == pytest.approx([series["values"][i] / total for series in chart["series"]])
        assert sum(shares) == pytest.approx(1)


def test_percent_stack_distinguishes_missing_cells_zero_totals_and_observed_zero():
    data = split_data()
    data["rows"] = [["01", "A", 0], ["01", "B", 0], ["02", "A", 7], ["03", "A", 0], ["03", "B", 5]]
    chart = select(data, "percent_stacked_bar")
    by_member = {series["name"]: shares for series, shares in zip(chart["series"], chart["shares"], strict=True)}
    assert by_member == {"A": [None, 1, 0], "B": [None, None, 1]}


def test_stacked_area_keeps_full_magnitude_when_tail_is_folded_into_eighth_series():
    data = split_data()
    data["rows"] = [[period, f"成员 {i}", i * scale] for period, scale in (("02", 2), ("01", 1)) for i in range(1, 11)]
    chart = select(data, "stacked_area")
    assert chart["categories"] == ["01", "02"]
    assert len(chart["series"]) == 8
    assert chart["others"] == {"count": 3}
    assert [series["values"] for series in chart["series"] if series["other"]] == [[6, 12]]
    assert [sum(values) for values in zip(*(s["values"] for s in chart["series"]), strict=True)] == [55, 110]
    assert "stacked_area" not in kinds(split_data(temporal=False))


def test_heatmap_ranking_cannot_change_the_stacked_series_tail():
    data = split_data()
    data["rows"] = [[p, f"成员 {i}", i] for p in ("01", "02", "03") for i in range(1, 9)]
    # 计入空期间时它排第一；热力图排除空期间后，它在最后。
    data["rows"].extend([[None, "成员 X", 1000], ["01", "成员 X", 1]])
    options = {chart["kind"]: chart for chart in recommend(**data)}
    assert None not in options["heatmap"]["categories"]
    for kind in ("stacked_area", "percent_stacked_bar"):
        chart = options[kind]
        pos = chart["categories"].index(None)
        assert chart["totals"][pos] == 1000
        assert next(s for s in chart["series"] if s["name"] == "成员 X")["values"][pos] == 1000
        assert next(s for s in chart["series"] if s["other"])["values"][pos] is None


@pytest.mark.parametrize("temporal", [False, True])
def test_zero_total_in_every_category_excludes_new_stack_candidates(temporal):
    data = split_data(temporal)
    for row in data["rows"]:
        row[-1] = 0
    assert {"percent_stacked_bar", "stacked_area"}.isdisjoint(kinds(data))


@pytest.mark.parametrize(
    "category_count,member_count,expected",
    [
        (22, 2, {"count": 3, "category_count": 3}),
        (2, 10, {"count": 3}),
        (22, 10, {"count": 6, "category_count": 3}),
    ],
)
def test_category_percent_stack_reports_merged_categories_and_members(category_count, member_count, expected):
    data = split_data(temporal=False)
    data["rows"] = [[f"类目 {i}", f"成员 {j}", 1] for i in range(category_count) for j in range(member_count)]
    chart = select(data, "percent_stacked_bar")
    assert chart["others"] == expected
    assert ChartSpec.model_validate(chart).model_dump(mode="json")["others"] == expected
    assert sum(chart["totals"]) == category_count * member_count


@pytest.mark.parametrize("kind", ["percent_stacked_bar", "stacked_area", "funnel", "treemap", "sankey"])
@pytest.mark.parametrize("invalid", ["ratio", "inconsistent_ratio", "unknown", "negative"])
def test_additive_transforms_require_registered_nonnegative_amounts(kind, invalid):
    data = v3_data(kind)
    if invalid == "negative":
        # 同格另有正值，不能用净额掩盖负数。
        data["rows"].append([*data["rows"][0][:-1], -1])
    elif invalid == "inconsistent_ratio":
        data["units"]["a"] = {"kind": "ratio", "additive": True}
    else:
        data["units"]["a"] = {"kind": "ratio", "additive": False} if invalid == "ratio" else {}
    assert kind not in kinds(data)


def test_funnel_sorts_by_value_and_materializes_both_denominators():
    data = v3_data("funnel")
    data["intent"] = {"order": "asc"}
    chart = select(data, "funnel")
    assert chart["categories"] == ["成员 A", "成员 B", "成员 C"]
    assert chart["series"][0]["values"] == [120, 90, 45]
    assert chart["conversion"] == [None, 0.75, 0.5]
    assert chart["of_first"] == [1, 0.75, 0.375]
    data["rows"] = [[f"成员 {i}", i] for i in range(9)]
    assert "funnel" not in kinds(data)


def test_funnel_keeps_zero_stages_without_dividing_by_zero():
    data = v3_data("funnel")
    data["rows"] = [["A", 4], ["B", 0], ["C", 0]]
    chart = select(data, "funnel", sort="value_desc")
    assert chart["conversion"] == [None, 0, None]
    assert chart["of_first"] == [1, 0, 0]


@pytest.mark.parametrize("rows", [[["A", 1], ["A", 2]], [["A", 0], ["B", 0]]])
def test_composition_candidates_require_two_members_and_positive_total(rows):
    data = chart_data(["d", "a"], rows, dimensions=["d"])
    assert {"funnel", "treemap"}.isdisjoint(kinds(data))


@pytest.mark.parametrize("rows", [[["A", "X", 1], ["A", "X", 2]], [["A", "X", 0], ["B", "Y", 0]]])
def test_two_level_tree_requires_two_distinct_paths_and_positive_total(rows):
    data = chart_data(["d", "e", "a"], rows, dimensions=["d", "e"])
    assert "treemap" not in kinds(data)


def test_tree_children_and_parents_preserve_totals_and_descending_order():
    chart = select(v3_data("treemap"), "treemap")
    tree = chart["tree"]
    assert [(node["name"], node["value"]) for node in tree] == [("01", 40), ("03", 24), ("02", 20)]
    assert [(child["name"], child["value"]) for child in tree[0]["children"]] == [("成员 B", 30), ("成员 A", 10)]
    for node in tree:
        child_values = [child["value"] for child in node["children"]]
        assert child_values == sorted(child_values, reverse=True)
        assert sum(child_values) == node["value"]


def test_tree_over_fifty_members_preserves_tail_in_other():
    data = v3_data("funnel")
    data["rows"] = [[f"成员 {i}", i] for i in range(1, 56)]
    data["rows"].append(["成员 1", 0])
    with locale_context("en"):
        chart = select(data, "treemap")
    tree = chart["tree"]
    assert chart["others"] == {"count": 6}
    assert len(tree) == 50
    assert [node["value"] for node in tree if node["name"] == "Other"] == [sum(range(1, 7))]
    assert sum(node["value"] for node in tree) == sum(range(1, 56))


def test_tree_caps_leaf_count_across_parents_without_losing_mass():
    data = v3_data("treemap")
    data["rows"] = [[f"A{i}", f"B{j}", j + 1] for i in range(10) for j in range(10)]
    with locale_context("en"):
        chart = select(data, "treemap")
    tree = chart["tree"]
    assert chart["others"] == {"count": 60}
    assert len(tree) == 10
    leaves = [child for parent in tree for child in parent["children"]]
    assert len(leaves) == 50
    assert any(child["name"] == "Other" for child in leaves)
    for node in tree:
        assert node["value"] == sum(child["value"] for child in node["children"]) == 55


def test_tree_displays_a_parent_as_a_leaf_when_there_is_no_room_for_its_children():
    data = v3_data("treemap")
    data["rows"] = [[f"A{i}", child, 1] for i in range(51) for child in ("B", "C")]
    with locale_context("en"):
        chart = select(data, "treemap")
    tree = chart["tree"]
    assert len(tree) == 50
    assert all("children" not in node for node in tree)
    assert [node["value"] for node in tree if node["name"] == "Other"] == [4]
    assert sum(node["value"] for node in tree) == 102
    # 尾部两个父项各含两条原始路径；其余 49 个父项在原位折叠。
    assert chart["others"] == {"count": 4}


def test_sankey_keeps_largest_thirty_pairs_and_conserves_remaining_flow():
    data = v3_data("sankey")
    # 两侧有同名成员，链接端点仍须唯一且方向明确。
    data["rows"] = [[f"成员 {i // 6}", f"成员 {i % 6}", i + 1] for i in range(36)]
    data["rows"].extend([["成员 5", "成员 5", 7], ["成员 0", "成员 0", 0]])
    chart = select(data, "sankey")
    assert chart["others"] == {"count": 6}
    flow = chart["flow"]
    depths = {node["name"]: node["depth"] for node in flow["nodes"]}
    links = flow["links"]
    assert len(depths) == len(flow["nodes"])
    assert len(links) == 31
    assert all(depths[link["source"]] == 0 and depths[link["target"]] == 1 for link in links)
    assert sorted(link["value"] for link in links) == sorted([*range(7, 36), 43, 21])


def test_sankey_requires_exactly_two_dimensions():
    assert "sankey" not in kinds(v3_data("funnel"))
    data = v3_data("sankey")
    data["columns"].insert(0, "extra")
    data["roles"]["extra"] = {"role": "dimension"}
    for row in data["rows"]:
        row.insert(0, "成员 X")
    assert "sankey" not in kinds(data)


def test_sankey_requires_positive_total_flow():
    data = v3_data("sankey")
    for row in data["rows"]:
        row[-1] = 0
    assert "sankey" not in kinds(data)


def test_dumbbell_pairs_previous_and_current_in_change_order_and_requires_comparison():
    chart = select(comparison_data(), "dumbbell")
    previous, current = chart["series"]
    assert chart["categories"] == ["甲", "丙", "乙"]
    assert (previous["column"], previous["values"]) == ("a·上一期", [100, 50, 80])
    assert (current["column"], current["values"]) == ("a", [120, 60, 30])
    assert "dumbbell" not in kinds(v3_data("funnel"))
    assert "dumbbell" not in kinds(comparison_data([["甲", 5, None, None, None], ["乙", 8, None, None, None]]))


def test_dumbbell_only_combines_duplicate_members_with_additive_endpoints():
    data = comparison_data([["A", 6, 4, 2, 0.5], ["B", 1, 2, -1, -0.5], ["A", 9, 6, 3, 0.5]])
    chart = select(data, "dumbbell")
    assert chart["categories"] == ["A", "B"]
    assert [s["values"] for s in chart["series"]] == [[10, 2], [15, 1]]
    for column in ("a", "a·上一期"):
        data["units"][column] = {"kind": "ratio", "additive": False}
    assert "dumbbell" not in kinds(data)


def test_radar_materializes_each_axis_in_its_own_unit_and_preserves_member_values():
    data = radar_data()
    data["units"]["v1"] = {"kind": "count", "unit": "次", "additive": True}
    radar = select(data, "radar")["radar"]
    assert [indicator["name"] for indicator in radar["indicators"]] == ["指标 v0", "指标 v1", "指标 v2"]
    assert [indicator["max"] for indicator in radar["indicators"]] == [18, 80, 9]
    assert [indicator["unit"] for indicator in radar["indicators"]] == [data["units"][f"v{i}"] for i in range(3)]
    assert {s["name"]: s["values"] for s in radar["series"]} == {"成员 1": [12, 80, 3], "成员 2": [18, 65, 9]}


def test_radar_requires_multiple_members_and_keeps_zero_axis_drawable():
    data = chart_data(["a", "b", "c"], [[10, 0, 4]], measures=["a", "b", "c"])
    options = recommend(**data)
    assert options[0]["kind"] == "kpi"
    assert all(chart["kind"] != "radar" for chart in options)
    data = chart_data(
        ["d", "a", "b", "c"], [["A", 10, 0, 4], ["B", 3, 0, 2]], dimensions=["d"], measures=["a", "b", "c"]
    )
    radar = select(data, "radar")["radar"]
    assert [i["max"] for i in radar["indicators"]] == [10, 1, 4]


def test_single_row_across_dimensions_does_not_offer_radar():
    data = chart_data(
        ["d", "e", "a", "b", "c"], [["A", "B", 10, 8, 4]], dimensions=["d", "e"], measures=["a", "b", "c"]
    )
    assert recommend(**data)[0]["kind"] == "grouped_bar"
    assert "radar" not in kinds(data)


@pytest.mark.parametrize("members,measures", [(1, 3), (7, 3), (3, 2), (2, 9)])
def test_radar_rejects_unsupported_member_and_measure_counts(members, measures):
    assert "radar" not in kinds(radar_data(members=members, measures=measures))


@pytest.mark.parametrize("kind", ["ratio", "share"])
@pytest.mark.parametrize("value", [0, 0.625, 1])
def test_gauge_preserves_a_bounded_proportion_and_its_display_metadata(kind, value):
    data = v3_data("gauge")
    data["units"]["a"]["kind"] = kind
    data["rows"] = [[value]]
    assert select(data, "gauge")["gauge"] == {
        "value": value,
        "min": 0,
        "max": 1,
        "label": data["roles"]["a"]["label"],
        "unit": data["units"]["a"],
    }


@pytest.mark.parametrize("kind,value", [("ratio", -0.1), ("share", 1.01), ("level", 0.5), ("rate_change", 0.5)])
def test_gauge_rejects_wrong_unit_or_value(kind, value):
    data = v3_data("gauge")
    data["units"]["a"]["kind"] = kind
    data["rows"] = [[value]]
    assert "gauge" not in kinds(data)


def test_gauge_rejects_dimensioned_ratio_and_multiple_rows():
    data = v3_data("gauge")
    data["units"]["a"] = {"kind": "ratio", "unit": "单位", "additive": False}
    assert "gauge" not in kinds(data)
    data = v3_data("gauge")
    data["rows"].append([0.75])
    assert "gauge" not in kinds(data)


@pytest.mark.parametrize("suffix", ["%", "％"])
def test_gauge_respects_explicit_percentage_unit(suffix):
    data = v3_data("gauge")
    data["units"]["a"] = {"kind": "ratio", "unit": suffix, "additive": False}
    data["rows"] = [[62.5]]
    gauge = select(data, "gauge")["gauge"]
    assert (gauge["value"], gauge["min"], gauge["max"]) == (62.5, 0, 100)
    data["rows"] = [[100.1]]
    assert "gauge" not in kinds(data)


def test_one_member_can_switch_to_gauge_without_changing_default():
    data = chart_data(["d", "a"], [["成员 A", 0.75]], dimensions=["d"], units={"a": {"kind": "share"}})
    assert recommend(**data)[0]["kind"] == "bar"
    assert select(data, "gauge")["gauge"]["value"] == 0.75


def test_calendar_uses_daily_display_range_sorted_cells_and_original_scale():
    chart = select(daily_data(), "calendar")["calendar"]
    cells = chart["cells"]
    assert chart["range"] == ["2026-01-21", "2026-02-17"]
    assert (chart["min"], chart["max"]) == (1, 28)
    assert [value for _, value in cells] == list(range(1, 29))
    assert [day for day, _ in cells] == sorted(day for day, _ in cells)
    assert [cells[0][0], cells[-1][0]] == chart["range"]


@pytest.mark.parametrize("invalid", ["few_days", "wrong_grain", "invalid_date"])
def test_calendar_requires_twenty_eight_distinct_dates_at_day_grain(invalid):
    data = daily_data()
    if invalid == "few_days":
        data["rows"][-1] = data["rows"][0].copy()
    elif invalid == "wrong_grain":
        data["roles"]["t"]["grain"] = "month"
    else:
        data["rows"][-1][0] = "2026-02-30"
    assert "calendar" not in kinds(data)


@pytest.mark.parametrize("span,eligible", [(366, True), (367, False)])
def test_calendar_span_is_measured_in_inclusive_days_even_with_sparse_observations(span, eligible):
    data = daily_data()
    start = date.fromisoformat(data["rows"][-1][0])
    data["rows"][0][0] = (start + timedelta(days=span - 1)).isoformat()
    assert ("calendar" in kinds(data)) == eligible


@pytest.mark.parametrize("count", [1, 4, 5])
def test_kpi_trend_uses_last_two_ordered_periods_and_full_series(count):
    measures = [f"v{i}" for i in range(count)]
    observations = (("03", 24), ("01", 16), ("02", 20))
    rows = [[period, *(value * (i + 1) for i in range(count))] for period, value in observations]
    data = chart_data(["t", *measures], rows, times=["t"], measures=measures)
    if count > 4:
        assert "kpi" not in kinds(data)
        return
    cards = select(data, "kpi")["kpis"]
    assert [card["column"] for card in cards] == measures
    for i, card in enumerate(cards, 1):
        assert card["trend"] == {"categories": ["01", "02", "03"], "values": [16 * i, 20 * i, 24 * i]}
        assert (card["value"], card["previous"], card["change"], card["rate"]) == (24 * i, 20 * i, 4 * i, 0.2)
        assert card["previous_label"] == "02"


def test_kpi_trend_leaves_rate_undefined_when_previous_is_zero():
    data = v3_data("kpi")
    data["rows"][-1][-1] = 0
    card = select(data, "kpi")["kpis"][0]
    assert (card["previous"], card["value"], card["change"], card["rate"]) == (0, 24, 24, None)


@pytest.mark.parametrize("kind", DEFAULTS)
@pytest.mark.parametrize("field,value", [("marks", ["max"]), ("sort", "value_asc"), ("top_n", 2)])
def test_unsupported_preferences_report_field_and_ignore_whole_saved_preference(kind, field, value):
    data = v3_data(kind)
    with pytest.raises(ValueError, match=field):
        select(data, kind, **{field: value})
    assert recommend(**data, preference={"kind": kind, "title": "不可应用", field: value}) == recommend(**data)
