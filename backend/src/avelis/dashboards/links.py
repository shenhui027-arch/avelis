"""看板版本只保存关联。读者选中的日期与成员只参与这一次取数。"""

from __future__ import annotations

from copy import deepcopy
from datetime import date

from sqlalchemy.orm import Session

from avelis.ask.intent import Intent, comparison_window
from avelis.dashboards.presentation import card_component
from avelis.governance import derived
from avelis.governance.errors import Invalid
from avelis.models import Asset


def governed(card: dict) -> bool:
    return bool(
        card.get("intent")
        and len(card.get("metric_codes") or []) == 1
        and (card.get("source") or {}).get("type") != "explore"
        and card_component(card) != "text"
    )


def date_linkable(card: dict) -> bool:
    intent = card.get("intent") or {}
    return bool(
        governed(card) and intent.get("start_date") and intent.get("end_date") and intent.get("compare") != "custom"
    )


def candidates(session: Session, source: dict, readable: list[dict], versions: dict) -> dict[str, list[str]]:
    """两卡必须解析到同一当前口径。派生口径只接受同源、各层都开放的维度。"""
    if not governed(source) or card_component(source) not in ("chart", "ranking", "table"):
        return {}
    code = source["metric_codes"][0]
    if code not in versions:
        return {}
    targets = [
        card["id"]
        for card in readable
        if card["id"] != source["id"] and governed(card) and card["metric_codes"] == [code]
    ]
    grouped = source["intent"].get("group_by") or []
    if not targets or not grouped:
        return {}
    metric, version = versions[code]
    try:
        tree = derived.expand(session, version, metric)
    except Invalid:
        return {}
    dimensions = set(grouped)
    for _, part in [*tree.nodes, *tree.leaves]:
        if part.status != "published":
            return {}
        dimensions.intersection_update(d["name"] for d in part.dimensions or [] if d.get("filterable", True))
    sources = set()
    for _, leaf in tree.leaves:
        asset = session.get(Asset, leaf.base_asset_id) if leaf.base_asset_id else None
        if not asset:
            return {}
        sources.add(asset.datasource_id)
    return {name: targets for name in grouped if name in dimensions} if len(sources) == 1 else {}


def project(session: Session, cards: list[dict], versions: dict, *, editing: bool) -> None:
    """只修改投影副本。读者不能得知受限卡的联动范围。"""
    readable = [c for c in cards if c.get("access") == "ok"]
    for card in readable:
        if not governed(card):
            continue
        options = candidates(session, card, readable, versions) if editing or card.get("link_targets") else {}
        if editing:
            card["date_linkable"] = date_linkable(card)
            card["link_candidates"] = options
        if not date_linkable(card):
            card.pop("date_linked", None)
        dimension = card.pop("link_dimension", None)
        linked = [key for key in card.pop("link_targets", []) if key in options.get(dimension, [])]
        if linked:
            card.update(link_dimension=dimension, link_targets=linked)


def configure(session: Session, cards: list[dict], patches: list[dict], readable_ids: set[str], versions: dict) -> None:
    """按编辑后实际保留的卡片校验。不允许通过手写编号建立对占位卡的关联。"""
    readable = [card for card in cards if card["id"] in readable_ids]
    for card, patch in zip(cards, patches, strict=True):
        if not {"date_linked", "link_dimension", "link_targets"}.intersection(patch):
            continue
        if card["id"] not in readable_ids or not governed(card):
            raise Invalid("该卡片不支持联动")
        if "date_linked" in patch:
            if patch["date_linked"] and not date_linkable(card):
                raise Invalid("该卡片不支持日期联动")
            card["date_linked"] = bool(patch["date_linked"])
        if "link_dimension" in patch or "link_targets" in patch:
            dimension = patch.get("link_dimension")
            targets = patch.get("link_targets") or []
            allowed = candidates(session, card, readable, versions).get(dimension, [])
            if len(set(targets)) != len(targets) or not set(targets).issubset(allowed):
                raise Invalid("卡片联动设置无效")
            card.pop("link_dimension", None)
            card.pop("link_targets", None)
            if targets:
                card.update(link_dimension=dimension, link_targets=targets)


def prune(cards: list[dict]) -> None:
    """删除目标或复制可见子集时，去掉失效的引用。"""
    retained = {card["id"] for card in cards}
    for card in cards:
        if "link_targets" in card:
            card["link_targets"] = [key for key in card["link_targets"] if key in retained]
            if not card["link_targets"] or card_component(card) not in ("chart", "ranking", "table"):
                del card["link_targets"]
                card.pop("link_dimension", None)


def apply_filters(
    resolved: dict,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
    dimension: str | None = None,
    value: str | None = None,
) -> dict | None:
    """和解析后的时间窗、每个同维度条件取交集。空集不能退化成无条件查询。"""
    result = deepcopy(resolved)
    if start_date is not None or end_date is not None:
        if not start_date or not end_date or start_date > end_date or result.get("compare") == "custom":
            raise Invalid("看板筛选日期无效")
        start = max(result["start_date"], start_date.isoformat())
        end = min(result["end_date"], end_date.isoformat())
        if start > end:
            return None
        result.update(start_date=start, end_date=end)
        if result.get("compare"):
            try:
                left, right = comparison_window(Intent.model_validate(result))
            except (ValueError, OverflowError):
                raise Invalid("看板筛选日期无效") from None
            result.update(compare_start=left.isoformat(), compare_end=right.isoformat())
    if dimension is not None or value is not None:
        if not dimension or not value:
            raise Invalid("卡片联动设置无效")
        filters = result.get("filters") or []
        if any(f["dimension"] == dimension and value not in f["values"] for f in filters):
            return None
        result["filters"] = [f for f in filters if f["dimension"] != dimension]
        result["filters"].append({"dimension": dimension, "values": [value]})
    return result
