"""Split an A2UI selection (v1 or avelis:ui:v2 multi-dataset surface) into positioned dashboard cards."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import NAMESPACE_URL, uuid5

GRID_COLUMNS = 12
_WIDGETS = {
    "chart": ("图表", 7, 6),
    "ranking": ("排名", 5, 6),
    "compare": ("对比", 6, 6),
    "table": ("明细表", 12, 6),
    "kpi": ("关键指标", 4, 4),
}

# Mapping from avelis:ui:v2 component names -> (dashboard presentation component, label, width, height)
_V2_WIDGETS: dict[str, tuple[str, str, int, int]] = {
    "Chart": ("chart", "图表", 7, 6),
    "BarList": ("ranking", "排名", 5, 6),
    "CompareMatrix": ("compare", "对比", 6, 6),
    "DataTable": ("table", "明细表", 12, 6),
    "KpiStrip": ("kpi", "关键指标", 4, 4),
    "AttributionCard": ("chart", "归因拆解", 6, 6),
    "GovernanceImpactCard": ("table", "治理影响", 12, 5),
    "Summary": ("text", "摘要", 12, 2),
    "Callout": ("text", "提示", 12, 2),
    "Section": ("text", "小节", 12, 1),
}


def widget_size(component: str) -> tuple[int, int]:
    if component in _WIDGETS:
        _, width, height = _WIDGETS[component]
        return width, height
    if component in _V2_WIDGETS:
        _, _, width, height = _V2_WIDGETS[component]
        return width, height
    raise KeyError(component)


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


def split_surface_v2(
    card: dict[str, Any],
    *,
    dataset_sources: dict[str, dict[str, Any]] | None = None,
    translate: Callable[[str], str] = str,
) -> list[dict[str, Any]]:
    """Split a multi-component / multi-dataset `avelis:ui:v2` surface into independently positioned dashboard cards."""
    layout = card.get("presentation") or {}
    nodes = layout.get("nodes") or []
    if not isinstance(nodes, list) or not nodes:
        return [card]

    by_id = {n["id"]: n for n in nodes if isinstance(n, dict) and isinstance(n.get("id"), str)}
    provenance_map = layout.get("provenance") if isinstance(layout.get("provenance"), dict) else {}
    default_dataset = layout.get("dataset") or (
        layout["datasets"][0] if isinstance(layout.get("datasets"), list) and len(layout["datasets"]) == 1 else None
    )

    ordered: list[dict[str, Any]] = []
    seen: set[str] = set()

    def walk(nid: str) -> None:
        if nid in seen or nid not in by_id:
            return
        seen.add(nid)
        node = by_id[nid]
        comp = node.get("component")
        if comp in _V2_WIDGETS:
            ordered.append(node)
        for child_id in node.get("children") or []:
            if isinstance(child_id, str):
                walk(child_id)
        for tab in node.get("tabs") or []:
            if isinstance(tab, dict) and isinstance(tab.get("child"), str):
                walk(tab["child"])

    if "root" in by_id:
        walk("root")
    else:
        for node in nodes:
            if isinstance(node, dict) and node.get("component") in _V2_WIDGETS:
                ordered.append(node)

    if not ordered:
        return [card]

    siblings: list[dict[str, Any]] = []
    for index, node in enumerate(ordered):
        comp = node["component"]
        mapped_comp, default_label, width, height = _V2_WIDGETS[comp]
        node_id = node["id"]
        card_id = card["id"] if index == 0 else uuid5(NAMESPACE_URL, f"avelis/dashboard-v2/{card['id']}/{node_id}").hex

        if comp in ("Section", "Summary", "Callout"):
            heading = (node.get("title") or "").strip()
            body = (node.get("text") or node.get("subtitle") or "").strip()
            text_md = f"## {heading}\n\n{body}".strip() if heading else body
            siblings.append(
                {
                    **card,
                    "id": card_id,
                    "title": (heading or card["title"])[:200],
                    "text": text_md,
                    "width": width,
                    "height": height,
                    "presentation": {"components": ["text"], "v2_component": comp},
                }
            )
            continue

        ds_ref = node.get("dataset") or default_dataset
        node_title = (node.get("title") or "").strip()
        suffix = f" · {translate(default_label)}"
        title = node_title[:200] if node_title else (card["title"][: 200 - len(suffix)] + suffix)
        presentation: dict[str, Any] = {"components": [mapped_comp], "v2_component": comp}
        if comp == "Chart" and node.get("kind"):
            presentation["chart_kind"] = node["kind"]
        if comp == "BarList":
            ranking_cfg = {k: node[k] for k in ("limit", "order", "measure") if node.get(k) is not None}
            if ranking_cfg:
                presentation["ranking"] = ranking_cfg
        if node_id in provenance_map:
            presentation["provenance"] = provenance_map[node_id]

        bound_source = card.get("source")
        if dataset_sources and ds_ref and ds_ref in dataset_sources:
            bound_source = dataset_sources[ds_ref]

        sibling = {
            **card,
            "id": card_id,
            "title": title,
            "width": width,
            "height": height,
            "presentation": presentation,
            **({"source": bound_source} if bound_source is not None else {}),
            **({"dataset": ds_ref} if ds_ref else {}),
        }
        siblings.append(sibling)

    return flow_layout(siblings)


def split_card(
    card: dict,
    *,
    translate: Callable[[str], str] = str,
    dataset_sources: dict[str, dict[str, Any]] | None = None,
) -> list[dict]:
    """Keep the original identity on the first widget and copy its query binding to every sibling."""
    layout = card["presentation"]
    if isinstance(layout.get("nodes"), list) and layout["nodes"]:
        return split_surface_v2(card, dataset_sources=dataset_sources, translate=translate)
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
            card_id = uuid5(NAMESPACE_URL, f"avelis/dashboard-widget/{card_id}/{component}").hex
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
