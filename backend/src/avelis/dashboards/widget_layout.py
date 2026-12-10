"""Split an A2UI selection into independently positioned dashboard cards (migration 0041)."""

from collections.abc import Callable
from uuid import NAMESPACE_URL, uuid5

GRID_COLUMNS = 12
_WIDGETS = {
    "chart": ("图表", 7, 6),
    "ranking": ("排名", 5, 6),
    "compare": ("对比", 6, 6),
    "table": ("明细表", 12, 6),
    "kpi": ("关键指标", 4, 4),
}


def widget_size(component: str) -> tuple[int, int]:
    _, width, height = _WIDGETS[component]
    return width, height


def flow_layout(cards: list[dict]) -> list[dict]:
    """按输入顺序换行，行高取本行最高卡片。"""
    x = y = row_height = 0
    positioned = []
    for card in cards:
        if x + card["width"] > GRID_COLUMNS:
            x, y, row_height = 0, y + row_height, 0
        positioned.append({**card, "x": x, "y": y})
        x += card["width"]
        row_height = max(row_height, card["height"])
    return positioned


def split_card(
    card: dict,
    *,
    translate: Callable[[str], str] = str,
    new_child_id: Callable[[str], str] | None = None,
) -> list[dict]:
    """Keep the original identity on the first widget and copy its query binding to every sibling."""
    layout = card["presentation"]
    if len(layout["components"]) == 1:
        return [card]
    siblings = []
    for index, component in enumerate(layout["components"]):
        label, width, height = _WIDGETS[component]
        suffix = f" · {translate(label)}"
        presentation = {"components": [component]}
        settings = ("chart_kind", "preference") if component == "chart" else (component,)
        presentation.update({key: layout[key] for key in settings if key in layout})
        card_id = card["id"]
        if index:
            card_id = (
                new_child_id(component)
                if new_child_id is not None
                else uuid5(NAMESPACE_URL, f"avelis/dashboard-widget/{card_id}/{component}").hex
            )
        siblings.append(
            {
                **card,
                "id": card_id,
                "title": card["title"][: 200 - len(suffix)] + suffix,
                "width": width,
                "height": height,
                "presentation": presentation,
            }
        )
    return flow_layout(siblings)
