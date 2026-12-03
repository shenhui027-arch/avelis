"""生成看板的网格排版与尾部截断。"""

from copy import deepcopy

import pytest

from avelis.dashboards.layout import layout_sections


@pytest.mark.parametrize(
    ("kind", "size", "expected"),
    [
        ("kpi", "full", (3, 4)),
        ("chart", "small", (4, 6)),
        ("chart", "medium", (6, 7)),
        ("chart", "large", (8, 8)),
        ("chart", "full", (12, 8)),
        ("table", "small", (6, 7)),
        ("table", "medium", (6, 7)),
        ("table", "large", (12, 7)),
        ("table", "full", (12, 7)),
    ],
)
def test_sizes(kind, size, expected):
    _, card = layout_sections([{"title": "A", "cards": [{"kind": kind, "size": size}]}])
    assert (card["width"], card["height"]) == expected


def test_section_text_flow_and_mixed_row_height():
    sections = [
        {
            "title": "A",
            "note": "Summary",
            "cards": [{"kind": "kpi"}, {"kind": "chart", "size": "large"}, {"kind": "chart"}],
        },
        {"title": "Empty", "cards": []},
        {"title": "B", "cards": [{"kind": "table"}]},
    ]
    before = deepcopy(sections)
    cards = layout_sections(sections)
    assert sections == before
    assert [(c["x"], c["y"], c["width"], c["height"]) for c in cards] == [
        (0, 0, 12, 1),
        (0, 1, 12, 2),
        (0, 3, 3, 4),
        (3, 3, 8, 8),
        (0, 11, 6, 7),
        (0, 18, 12, 1),
        (0, 19, 6, 7),
    ]
    assert [(c["title"], c["text"]) for c in cards if c["kind"] == "text"] == [
        ("A", "## A"),
        ("A", "Summary"),
        ("B", "## B"),
    ]


def test_limit_preserves_earliest_data_and_never_leaves_a_heading_without_data():
    data = [{"kind": "kpi", "dataset": f"D{i}"} for i in range(1, 32)]
    sections = [
        {"title": "A", "cards": data[:24]},
        {"title": "B", "note": "Summary", "cards": data[24:30]},
        {"title": "C", "cards": data[30:]},
    ]
    cards = layout_sections(sections)
    assert len(cards) == 30
    assert [c["dataset"] for c in cards if c["kind"] != "text"] == [f"D{i}" for i in range(1, 28)]
    assert [c["text"] for c in cards if c["kind"] == "text"] == ["## A", "## B", "Summary"]
    sections[0]["cards"] = data[:28]  # 剩一格，容不下整个 B 小节的标题、说明和一张数据卡。
    cards = layout_sections(sections)
    assert len(cards) == 29
    assert [c["text"] for c in cards if c["kind"] == "text"] == ["## A"]
