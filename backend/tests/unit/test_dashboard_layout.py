"""生成看板的网格排版与尾部截断。"""

from copy import deepcopy

import pytest

from avelis.dashboards.layout import _size, layout_sections
from avelis.dashboards.presentation import card_component

_TWO_MEASURES = {"d": {"role": "dimension"}, "m": {"role": "measure"}, "n": {"role": "measure"}}


def _card(kind, **fields):
    return {"presentation": {"components": [kind]}, **fields}


@pytest.mark.parametrize(
    ("card", "size", "expected"),
    [
        (_card("kpi"), "full", (3, 4)),
        (_card("kpi", metric_codes=["a", "b"]), "small", (6, 4)),
        (_card("kpi", metric_codes=list("abcde")), "medium", (12, 4)),
        (_card("kpi", query={"column_roles": _TWO_MEASURES}), "medium", (6, 4)),
        (_card("chart"), "small", (4, 6)),
        (_card("chart"), "medium", (6, 7)),
        (_card("chart"), "large", (8, 8)),
        (_card("chart"), "full", (12, 8)),
        (_card("table"), "small", (6, 7)),
        (_card("table"), "medium", (6, 7)),
        (_card("table"), "large", (12, 7)),
        (_card("table"), "full", (12, 7)),
    ],
)
def test_sizes(card, size, expected):
    assert _size(card, size) == expected


def _rows(cards):
    rows = {}
    for card in cards:
        rows.setdefault(card["y"], []).append(card)
    return rows


def test_sections_put_key_figures_first_and_fill_every_row_at_equal_height():
    sections = [
        {
            "title": "A",
            "note": "Summary",
            "cards": [_card("chart", size="large"), _card("kpi"), _card("chart")],
        },
        {"title": "Empty", "cards": []},
        {"title": "B", "cards": [_card("table")]},
    ]
    before = deepcopy(sections)
    cards = layout_sections(sections)
    assert sections == before
    assert [(card_component(c), c["x"], c["y"], c["width"], c["height"]) for c in cards] == [
        ("text", 0, 0, 12, 1),
        ("kpi", 0, 1, 3, 8),
        ("chart", 3, 1, 9, 8),
        ("chart", 0, 9, 12, 7),
        ("text", 0, 16, 12, 1),
        ("table", 0, 17, 12, 7),
    ]
    assert [(c["title"], c["text"]) for c in cards if card_component(c) == "text"] == [
        ("A", "## A\n\nSummary"),
        ("B", "## B"),
    ]
    for row in _rows(cards).values():
        assert sum(c["width"] for c in row) == 12
        assert len({c["height"] for c in row}) == 1


_SMALL = _card("chart", size="small")


def test_spare_columns_go_to_charts_or_spread_across_key_figures():
    cards = layout_sections(
        [
            {"title": "A", "cards": [_card("kpi"), _card("kpi")]},
            {"title": "B", "cards": [_SMALL, _SMALL, _card("kpi")]},
        ]
    )
    data = [(card_component(c), c["x"], c["width"], c["height"]) for c in cards if card_component(c) != "text"]
    assert data == [("kpi", 0, 6, 4), ("kpi", 6, 6, 4), ("kpi", 0, 3, 6), ("chart", 3, 4, 6), ("chart", 7, 5, 6)]


def test_section_note_never_adds_height():
    """说明在界面上收进标题旁的提示，标题卡始终只占一行。"""
    [heading, chart] = layout_sections([{"title": "A", "note": "说明" * 200, "cards": [_card("chart")]}])
    assert (heading["height"], chart["y"]) == (1, 1)
    assert heading["text"] == "## A\n\n" + "说明" * 200


@pytest.mark.parametrize(("rows", "height"), [(None, 7), (0, 4), (1, 4), (3, 7), (8, 11), (50, 12)])
def test_tables_take_the_height_their_rows_need(rows, height):
    assert _size(_card("table"), "full", rows) == (12, height)
    assert _size(_card("chart"), "medium", rows) == (6, 7)


def test_row_count_only_drives_layout_and_is_not_stored():
    table = _card("table", size="full", row_count=1)
    _, card = layout_sections([{"title": "A", "cards": [table]}])
    assert (card["width"], card["height"]) == (12, 4)
    assert "row_count" not in card and "size" not in card


def test_limit_preserves_earliest_data_and_never_leaves_a_heading_without_data():
    data = [_card("kpi", dataset=f"D{i}") for i in range(1, 32)]
    sections = [
        {"title": "A", "cards": data[:24]},
        {"title": "B", "note": "Summary", "cards": data[24:30]},
        {"title": "C", "cards": data[30:]},
    ]
    cards = layout_sections(sections)
    assert len(cards) == 30
    assert [c["dataset"] for c in cards if card_component(c) != "text"] == [f"D{i}" for i in range(1, 29)]
    assert [c["text"] for c in cards if card_component(c) == "text"] == ["## A", "## B\n\nSummary"]
    sections[0]["cards"] = data[:28]  # 只剩一格，容不下 B 小节的标题和一张数据卡。
    cards = layout_sections(sections)
    assert len(cards) == 29
    assert [c["text"] for c in cards if card_component(c) == "text"] == ["## A"]
