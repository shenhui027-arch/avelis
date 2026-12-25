"""读者按自己的权限取卡片数据（ADR 0025 §2）。

同一读者、卡片、内容版本和时间窗口可复用 Answer。先用当前治理和问数缓存确认
结果与依据仍一致，避免用户撤权、策略变化或缓存失效后返回旧结果。
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from copy import deepcopy
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from avelis.analysis.ui import surface_messages
from avelis.api.ask import _answer_charts, _answer_contract, display_column_roles
from avelis.ask import service as ask
from avelis.ask.intent import Intent, business_today, comparison_range, comparison_window
from avelis.config import get_settings
from avelis.connectors.base import QueryError
from avelis.dashboards import links, service
from avelis.dashboards.explore_cards import explore_card_data
from avelis.dashboards.presentation import card_component, chart_preference
from avelis.db import utcnow
from avelis.governance.errors import Invalid, NotFound
from avelis.i18n import gettext
from avelis.models import Answer, Dashboard, MetricVersion, User

log = logging.getLogger(__name__)
_DATES = {"start": "start_date", "end": "end_date", "compare_start": "compare_start", "compare_end": "compare_end"}


def resolve_window(card: dict[str, Any], *, today: date) -> dict[str, Any]:
    """复制意图；滚动时按固定跨度与滞后天数平移各日期。"""
    intent = deepcopy(card["intent"])
    window = card.get("window") or {}
    if window.get("mode") != "rolling":
        return intent
    original_end = date.fromisoformat(intent["end_date"])
    end = today - timedelta(days=window["lag_days"])
    shift = end - original_end
    intent["start_date"] = (end - timedelta(days=window["span_days"] - 1)).isoformat()
    intent["end_date"] = end.isoformat()
    for key in ("compare_start", "compare_end"):
        if intent.get(key):
            intent[key] = (date.fromisoformat(intent[key]) + shift).isoformat()
    return intent


def _effective_window(intent: Intent, resolved: dict[str, Any]) -> dict[str, Any]:
    """返回已生效的卡片时间窗口；非 custom 对比按实际执行口径推算对比期（ADR 0032）。"""
    window = {name: resolved[field] for name, field in _DATES.items() if resolved.get(field) is not None}
    if intent.compare and intent.start_date and intent.end_date:
        try:
            compare_start, compare_end = comparison_window(intent)
        except (Invalid, ValueError, OverflowError):
            return window
        window["compare_start"] = compare_start.isoformat()
        window["compare_end"] = compare_end.isoformat()
    return window


def origin_key(dashboard: Dashboard, card: dict[str, Any], intent: dict[str, Any]) -> str:
    """排序无关的查询条件摘要；不同读者另由 asked_by 隔离。"""
    parts = [dashboard.id, card["id"], dashboard.current_version, *(intent.get(key) for key in _DATES.values())]
    if filters := intent.get("filters"):
        parts.append(sorted((f["dimension"], sorted(set(f["values"]))) for f in filters))
    return hashlib.sha256(json.dumps(parts, default=str).encode()).hexdigest()[:32]


def _recent_answer(session: Session, user: User, key: str, seconds: int) -> Answer | None:
    return session.scalar(
        select(Answer)
        .where(
            Answer.asked_by == user.id,
            Answer.origin == "dashboard",
            Answer.origin_key == key,
            Answer.asked_at >= utcnow() - timedelta(seconds=seconds),
            Answer.status == "answered",
            Answer.recheck_status.is_(None),
        )
        .order_by(Answer.asked_at.desc(), Answer.id.desc())
        .limit(1)
    )


def _same_answer(current: Answer, previous: Answer) -> bool:
    return (
        current.status == "answered"
        and current.sql == previous.sql
        and current.metric_version_ids == previous.metric_version_ids
        and current.freshness == previous.freshness
        and current.result == previous.result
        and all(
            current.evidence.get(key) == previous.evidence.get(key)
            for key in ("sources", "rls_applied", "pii_masking", "pii_column_specs")
        )
    )


def _fetch_answer(
    session: Session,
    user: User,
    card: dict[str, Any],
    intent: Intent,
    catalog: ask.Catalog,
    key: str,
    previous: Answer | None,
) -> tuple[Answer, bool]:
    started = time.monotonic()
    if previous is None:
        answer = ask.start_answer(session, user, card["title"], "dashboard", None, origin="dashboard", origin_key=key)
    else:
        # 当前查询可能复用已有 Answer。用临时对象重新经过治理，缓存可沿用子查询的不带回答编号做法。
        answer = ask._scratch(previous, user)
        answer.origin, answer.origin_key = "dashboard", key
    answer.intent = intent.model_dump(mode="json")
    try:
        with session.begin_nested():
            ask.fulfil(session, user, intent, answer, catalog)
    except Exception as exc:  # noqa: BLE001 - 单张卡片的意外错误不影响其余卡片
        log.error("Dashboard card query failed: %s", type(exc).__name__)
        # 保存点回滚会让回答在保存点内改过的属性全部过期；finish_answer 要标记的字段都要重新赋值
        answer.intent, answer.steps = intent.model_dump(mode="json"), []
        answer.status = "error"
        answer.error_code = f"db_{exc.code}" if isinstance(exc, QueryError) else "ask_error"
        answer.message = gettext("看板卡片查询失败")
        answer.result, answer.plan, answer.evidence, answer.freshness = {}, {}, {}, {}
        answer.metric_version_ids, answer.sql, answer.cache_hit = [], None, False
    if previous is not None:
        if _same_answer(answer, previous):
            return previous, True
        session.add(answer)
        session.flush()
    return ask.finish_answer(session, user, answer, started), False


def _selectable(answer: Answer, dimension: str) -> bool:
    evidence = answer.evidence or {}
    spec = (evidence.get("pii_column_specs") or {}).get(dimension) or {}
    return (
        answer.result.get("columns", []).count(dimension) == 1
        and not spec.get("masked")
        and not any(item.get("column") == dimension for item in evidence.get("pii_masking") or [])
    )


def card_data(
    session: Session,
    user: User,
    dashboard_id: str,
    card_id: str,
    *,
    force: bool = False,
    start_date: date | None = None,
    end_date: date | None = None,
    source_card_id: str | None = None,
    dimension: str | None = None,
    value: str | None = None,
) -> dict[str, Any]:
    """以读者身份取数，返回卡片结果或安全的错误状态。"""
    dashboard, _ = service.get_dashboard(session, user, dashboard_id, need="viewer")
    cards = {item["id"]: item for item in service._current(session, dashboard).cards}
    card = cards.get(card_id)
    if card is None:
        raise NotFound("看板卡片不存在")
    if card_component(card) == "text":
        raise Invalid("文字卡片没有查询数据")
    dates = start_date is not None or end_date is not None
    member = any(item is not None for item in (source_card_id, dimension, value))
    if (card.get("source") or {}).get("type") == "explore":
        if dates or member:
            raise Invalid("该卡片不支持联动")
        result = explore_card_data(session, user, dashboard, card, force=force)
        if result["status"] == "ok":
            result["a2ui"] = surface_messages(0, card["presentation"], surface_id=f"dashboard-{card_id}")
        return result
    catalog = service._visible_catalog(session, user)
    if not service._can_read_card(session, user, card, catalog.versions):
        return {"card_id": card_id, "status": "forbidden"}

    source = cards.get(source_card_id) if source_card_id else None
    if member:
        if (
            not source
            or not dimension
            or not value
            or source.get("link_dimension") != dimension
            or card_id not in source.get("link_targets", [])
            or not service._can_read_card(session, user, source, catalog.versions)
            or card_id not in links.candidates(session, source, [card], catalog.versions).get(dimension, [])
        ):
            raise Invalid("卡片联动设置无效")
    if dates and not (card.get("date_linked") or (source and source.get("date_linked"))):
        raise Invalid("该卡片不支持日期联动")
    if source:
        # 只重放来源自身的日期，不递归传入成员。用读者此刻实际可见的行校验，拒绝猜值和脱敏值。
        scope = {"start_date": start_date, "end_date": end_date} if source.get("date_linked") else {}
        current = card_data(session, user, dashboard_id, source["id"], **scope)
        if current.get("selectable_dimension") != dimension:
            return {"card_id": card_id, "status": "forbidden"}
        index = current["columns"].index(dimension)
        if not any(row[index] is not None and str(row[index]) == value for row in current["rows"]):
            raise Invalid("所选成员不可用，请重新选择")

    settings = get_settings()
    resolved = resolve_window(card, today=business_today(settings.business_timezone))
    if dates or member:
        scope = {"start_date": start_date, "end_date": end_date} if card.get("date_linked") else {}
        resolved = links.apply_filters(resolved, dimension=dimension, value=value, **scope)
        if resolved is None:
            return {"card_id": card_id, "status": "ok", "rows": [], "row_count": 0}
    intent = Intent.model_validate(resolved)
    if (
        (card.get("window") or {}).get("mode") == "rolling"
        and intent.compare not in (None, "custom")
        and not intent.time_grain
    ):
        # 自然周期和同比按日期重新推算会改变与原窗口的间隔。已有显式日期时执行平移后的对比期。
        # 按时间分组的逐期对比每次按新窗口整体平移（ADR 0032），不改成 custom。
        if intent.compare_start and intent.compare_end and intent.start_date and intent.end_date:
            try:
                automatic = comparison_range(intent.start_date, intent.end_date, intent.compare)
            except Invalid:
                automatic = None
            if automatic != (intent.compare_start, intent.compare_end):
                intent.compare = "custom"
    effective_window = _effective_window(intent, resolved)
    if intent.compare and intent.compare != "custom" and "compare_start" in effective_window:
        intent.compare_start = date.fromisoformat(effective_window["compare_start"])
        intent.compare_end = date.fromisoformat(effective_window["compare_end"])
    key = origin_key(dashboard, card, resolved)
    previous = (
        _recent_answer(session, user, key, settings.answer_cache_seconds)
        if not force and settings.answer_cache_seconds > 0
        else None
    )
    answer, reused = _fetch_answer(session, user, card, intent, catalog, key, previous)
    versions = {}
    for code in card["metric_codes"]:
        pinned, current = card["pinned_versions"].get(code), catalog.versions[code][1]
        pinned_row = session.get(MetricVersion, pinned) if pinned else None
        # 编号用于比较，版本号（v1、v2…）用于界面说明
        versions[code] = {
            "pinned": pinned,
            "current": current.id,
            "pinned_no": pinned_row.version_no if pinned_row is not None else None,
            "current_no": current.version_no,
        }
    view = {
        "card_id": card_id,
        "answer_id": answer.id,
        "explore": None,
        "window": effective_window,
        "metric_versions": versions,
        "version_changed": any(item["pinned"] != item["current"] for item in versions.values()),
        "cache_hit": reused or answer.cache_hit,
    }
    if answer.status != "answered":
        return {**view, "status": "error", "error_code": answer.error_code, "message": answer.message}

    result = _answer_contract(answer, session)
    if (selected := card.get("link_dimension")) and _selectable(answer, selected):
        view["selectable_dimension"] = selected
    return {
        **view,
        "status": "ok",
        "a2ui": surface_messages(0, card["presentation"], surface_id=f"dashboard-{card_id}"),
        "columns": result.get("columns") or [],
        "rows": result.get("rows") or [],
        "row_count": result.get("row_count", len(result.get("rows") or [])),
        "truncated": bool(result.get("truncated")),
        "units": result.get("units") or {},
        "polarity": result.get("polarity") or {},
        "column_roles": display_column_roles(answer, result) or {},
        "charts": _answer_charts(answer, result, chart_preference(card)),
        "freshness": answer.freshness or {},
        "sources": (answer.evidence or {}).get("sources") or [],
    }
