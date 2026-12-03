"""定时刷新、手动入队与投递（ADR 0025 §4、§5）。"""

from __future__ import annotations

from datetime import datetime
from itertools import pairwise
from typing import Any

from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.orm import Session

from avelis import audit, cache, jobs
from avelis.analysis import service as analysis
from avelis.config import get_settings
from avelis.dashboards import data, explore_cards, service
from avelis.db import session_scope, utcnow
from avelis.events import EventType
from avelis.governance.errors import Invalid
from avelis.i18n import Msg, gettext
from avelis.models import Dashboard, Job, MetricVersion, User

KIND = "dashboard_refresh"


def _pending(session: Session, dashboard_id: str) -> str | None:
    return session.scalar(
        select(Job.id)
        .where(
            Job.kind == KIND,
            Job.status.in_(("queued", "running")),
            Job.payload["dashboard_id"].as_string() == dashboard_id,
        )
        .order_by(Job.created_at, Job.id)
        .limit(1)
    )


def schedule_due() -> list[str]:
    """锁定到期看板，入队去重，并从当前时间算下一个触发时间。"""
    queued = []
    with session_scope() as session:
        now = utcnow()
        rows = session.scalars(
            select(Dashboard)
            .where(Dashboard.status == "active", Dashboard.refresh_cron.is_not(None), Dashboard.next_refresh_at <= now)
            .order_by(Dashboard.id)
            .with_for_update(skip_locked=True)
        )
        for dashboard in rows:
            dashboard.next_refresh_at = analysis.next_run(dashboard.refresh_cron, now)
            if not _pending(session, dashboard.id):
                queued.append(
                    jobs._enqueue(
                        session, KIND, {"dashboard_id": dashboard.id, "trigger": "schedule"}, dashboard.owner_id
                    )
                )
    for job_id in queued:
        jobs._wake(job_id)
    return queued


def request_refresh(session: Session, user: User, dashboard_id: str) -> str:
    """编辑者可手动刷新，调用方提交后唤醒 worker。"""
    service._locked(session, user, dashboard_id, "editor")
    return _pending(session, dashboard_id) or jobs._enqueue(
        session, KIND, {"dashboard_id": dashboard_id, "trigger": "manual"}, user.id
    )


def _invalidate_versions(session: Session, version: MetricVersion, invalidated: set[str]) -> None:
    if version.id in invalidated:
        return
    cache.invalidate_tag(f"metric_version:{version.id}")
    invalidated.add(version.id)
    for component in version.components or []:
        child = session.get(MetricVersion, component["version_id"])
        if child is not None:
            _invalidate_versions(session, child, invalidated)


def _lock_active(session: Session, dashboard_id: str) -> Dashboard | None:
    dashboard = session.scalar(
        select(Dashboard)
        .where(Dashboard.id == dashboard_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return dashboard if dashboard is not None and dashboard.status == "active" else None


def run_refresh(session: Session, dashboard_id: str, *, trigger: str, job_id: str | None) -> dict[str, Any]:
    """以创建人身份刷新数据卡片，记录结果、事件与失败通知。

    逐卡查询期间不持有看板行锁，避免编辑、固定或恢复被整次刷新阻塞；只在写回结果时短暂加锁。
    """
    skipped = {"status": "skipped", "cards_total": 0, "cards_failed": 0}
    dashboard = session.get(Dashboard, dashboard_id, populate_existing=True)
    if dashboard is None or dashboard.status != "active":
        return skipped
    owner = session.get(User, dashboard.owner_id, populate_existing=True)
    if owner is None or not owner.is_active:
        dashboard = _lock_active(session, dashboard_id)
        if dashboard is None:
            return skipped
        dashboard.next_refresh_at = None
        dashboard.paused_reason = gettext("发起人账号不存在或已停用")
        session.flush()
        return {"status": "paused", "cards_total": 0, "cards_failed": 0}

    cards = [card for card in service._current(session, dashboard).cards if card["kind"] != "text"]
    versions = service._visible_versions(session, owner, cards)
    states: dict[str, dict] = {}
    invalidated: set[str] = set()
    for card in cards:
        try:
            for code in card["metric_codes"]:
                if code in versions:
                    _invalidate_versions(session, versions[code][1], invalidated)
            if (card.get("source") or {}).get("type") == "explore":
                # 读者的探索卡片缓存按人分开；刷新时整体作废，打开着的看板随后重取到的是新结果
                cache.invalidate_tag(explore_cards.card_tag(dashboard_id, card["id"]))
        except RedisError:
            result = {"status": "error", "error_code": "cache_invalidation_failed"}
        else:
            result = data.card_data(session, owner, dashboard_id, card["id"], force=True)
        states[card["id"]] = {
            "status": result["status"],
            "error_code": result.get("error_code"),
            "row_count": result.get("row_count", 0),
            "refreshed_at": service._iso(utcnow()),
        }
    total = len(cards)
    failed = sum(state["status"] != "ok" for state in states.values())
    status = "succeeded" if not failed else "failed" if failed == total else "partial"
    dashboard = _lock_active(session, dashboard_id)
    if dashboard is None:
        # 刷新期间看板被删除或归档，不再写回结果
        return skipped
    dashboard.refresh_state, dashboard.refresh_status = states, status
    dashboard.last_refreshed_at = utcnow()
    dashboard.paused_reason = None

    path = f"/dashboards/{dashboard.id}"
    base = (get_settings().public_url or "").rstrip("/")
    result = {"status": status, "cards_total": total, "cards_failed": failed}
    audit.record(
        session,
        owner,
        EventType.DASHBOARD_REFRESHED.value,
        "dashboard",
        dashboard.id,
        **result,
        dashboard_id=dashboard.id,
        trigger=trigger,
        job_id=job_id,
        link=f"{base}{path}",
        delivery_targets=(dashboard.delivery or {}).get("webhook_ids", []),
    )
    if failed:
        title = gettext("看板刷新失败") if status == "failed" else gettext("看板刷新部分失败")
        analysis._notify(session, owner.id, KIND, title, dashboard.title, path)
    session.flush()
    return result


def refresh_schedule(refresh_cron: str | None) -> tuple[str | None, datetime | None]:
    """校验接下来 24 个触发间隔，返回规范化的 cron 与首次刷新时间。"""
    cron = " ".join((refresh_cron or "").split())
    if not cron:
        return None, None
    triggers = [analysis.next_run(cron, utcnow())]
    for _ in range(24):
        triggers.append(analysis.next_run(cron, triggers[-1]))
    minutes = get_settings().dashboard_min_refresh_minutes
    if min((end - start).total_seconds() for start, end in pairwise(triggers)) < minutes * 60:
        raise Invalid(Msg("刷新间隔不能短于 {minutes} 分钟", minutes=minutes))
    return cron, triggers[0]


def update_settings(
    session: Session, user: User, dashboard_id: str, *, refresh_cron: str | None, delivery: dict[str, Any] | None
) -> None:
    """创建人设置计划与投递目标，复用定时任务的校验。"""
    dashboard = service._locked(session, user, dashboard_id, "owner")
    cron, next_refresh = refresh_schedule(refresh_cron)
    targets = analysis._validate_delivery(
        session, (delivery or {}).get("webhook_ids"), event=EventType.DASHBOARD_REFRESHED
    )
    dashboard.refresh_cron, dashboard.next_refresh_at, dashboard.delivery = cron, next_refresh, targets
    dashboard.paused_reason, dashboard.updated_at = None, utcnow()
    audit.record(
        session,
        user,
        "dashboard.refresh_settings",
        "dashboard",
        dashboard_id,
        cron=cron,
        delivery_targets=targets.get("webhook_ids", []),
    )
    session.flush()
