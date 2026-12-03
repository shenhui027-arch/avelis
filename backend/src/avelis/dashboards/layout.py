"""按小节顺序给生成的看板卡片分配 12 栏网格位置。"""

from __future__ import annotations

from avelis.dashboards.service import MAX_CARDS, _flow_layout

_CHART_SIZES = {"small": (4, 6), "medium": (6, 7), "large": (8, 8), "full": (12, 8)}


def layout_sections(sections: list[dict]) -> list[dict]:
    """保留能容纳的小节和数据卡前缀。文字卡随小节一起保留，空小节不占位置。"""
    cards = []
    for section in sections:
        if not section["cards"]:
            continue
        title, note = section["title"], section.get("note")
        heading = {"kind": "text", "title": title, "text": f"## {title}", "width": 12, "height": 1}
        text_cards = [heading]
        if note:
            text_cards.append({"kind": "text", "title": title, "text": note, "width": 12, "height": 2})
        available = MAX_CARDS - len(cards) - len(text_cards)
        if available < 1:
            break
        cards.extend(text_cards)
        for original in section["cards"][:available]:
            card = original.copy()
            size = card.pop("size", "medium")
            if card["kind"] == "kpi":
                width, height = 3, 4
            elif card["kind"] == "table":
                width, height = (6 if size in ("small", "medium") else 12), 7
            else:
                width, height = _CHART_SIZES[size]
            cards.append({**card, "width": width, "height": height})
    return _flow_layout(cards)
