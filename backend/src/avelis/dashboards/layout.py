"""按小节顺序给生成的看板卡片分配 12 栏网格位置（ADR 0027）。

每个小节：一张占一行、不带边框的小节标题（说明写在标题之后，界面收进标题旁的提示），
下面先排关键数字，再按模型给出的顺序排图表与表格。
逐行排满 12 栏：同一行的卡片等高，余下的栏位分给本行的图表与表格（全是关键数字时平均分），不留空白。
表格按生成时的行数定高，行少不留大片空白、行多不必在卡片里滚动（最高 12 行，再多才滚动）。
"""

from __future__ import annotations

import math

from avelis.dashboards.presentation import card_component
from avelis.dashboards.service import _GRID_COLUMNS, MAX_CARDS

_CHART_SIZES = {"small": (4, 6), "medium": (6, 7), "large": (8, 8), "full": (12, 8)}
_TABLE_SIZES = {"small": (6, 7), "medium": (6, 7), "large": (12, 7), "full": (12, 7)}
_KPI_HEIGHT = 4
_KPI_UNIT = 3  # 每个数值占的栏数
# 表格高度的像素依据，与前端看板样式保持一致：网格行 40px、行距 12px；卡片标题栏与页脚 86px，
# 表头 40px，每行 48px，合计行 44px（只有一行时不给合计）。
_ROW_PX, _GAP_PX = 40, 12
_TABLE_CHROME_PX, _TABLE_HEAD_PX, _TABLE_ROW_PX, _TABLE_TOTAL_PX = 86, 40, 48, 44
_TABLE_MIN_HEIGHT, _TABLE_MAX_HEIGHT = 4, 12


def _table_height(rows: int) -> int:
    px = _TABLE_CHROME_PX + _TABLE_HEAD_PX + _TABLE_ROW_PX * rows + (_TABLE_TOTAL_PX if rows > 1 else 0)
    grid_rows = math.ceil((px + _GAP_PX) / (_ROW_PX + _GAP_PX))
    return max(_TABLE_MIN_HEIGHT, min(_TABLE_MAX_HEIGHT, grid_rows))


def _measure_count(card: dict) -> int:
    if card.get("metric_codes"):
        return len(card["metric_codes"])
    roles = (card.get("query") or {}).get("column_roles") or {}
    return sum(1 for role in roles.values() if (role or {}).get("role") == "measure")


def _size(card: dict, size: str, rows: int | None = None) -> tuple[int, int]:
    if card_component(card) == "kpi":
        return min(_GRID_COLUMNS, _KPI_UNIT * max(1, _measure_count(card))), _KPI_HEIGHT
    if card_component(card) == "table":
        width, height = _TABLE_SIZES.get(size, _TABLE_SIZES["medium"])
        return width, height if rows is None else _table_height(rows)
    return _CHART_SIZES.get(size, _CHART_SIZES["medium"])


def _heading(title: str, note: str | None) -> dict:
    text = f"## {title}" + (f"\n\n{note}" if note else "")
    return {"presentation": {"components": ["text"]}, "title": title, "text": text, "width": _GRID_COLUMNS, "height": 1}


def _rows(cards: list[dict]) -> list[list[dict]]:
    rows: list[list[dict]] = []
    row: list[dict] = []
    used = 0
    for card in cards:
        if row and used + card["width"] > _GRID_COLUMNS:
            rows.append(row)
            row, used = [], 0
        row.append(card)
        used += card["width"]
    if row:
        rows.append(row)
    return rows


def _fill(row: list[dict]) -> None:
    """余下的栏位分给图表与表格（全是关键数字时平均分），整行取最高的高度。"""
    spare = _GRID_COLUMNS - sum(card["width"] for card in row)
    growable = [card for card in row if card_component(card) != "kpi"] or row
    share, extra = divmod(spare, len(growable))
    for index, card in enumerate(growable):
        card["width"] += share + (1 if index >= len(growable) - extra else 0)
    height = max(card["height"] for card in row)
    for card in row:
        card["height"] = height


def layout_sections(sections: list[dict]) -> list[dict]:
    """保留能容纳的小节和数据卡前缀；空小节不占位置。返回带 x、y 的卡片，顺序即阅读顺序。"""
    placed: list[dict] = []
    y = 0
    for section in sections:
        if not section["cards"]:
            continue
        available = MAX_CARDS - len(placed) - 1
        if available < 1:
            break
        heading = _heading(section["title"], section.get("note"))
        data = []
        for original in section["cards"][:available]:
            card = original.copy()
            rows = card.pop("row_count", None)  # 只用于排版，不存进卡片
            card["width"], card["height"] = _size(card, card.pop("size", "medium"), rows)
            data.append(card)
        # 关键数字排在小节最前面，图表与表格保持模型给出的顺序
        data = [c for c in data if card_component(c) == "kpi"] + [c for c in data if card_component(c) != "kpi"]
        placed.append({**heading, "x": 0, "y": y})
        y += heading["height"]
        for row in _rows(data):
            _fill(row)
            x = 0
            for card in row:
                placed.append({**card, "x": x, "y": y})
                x += card["width"]
            y += row[0]["height"]
    return placed
