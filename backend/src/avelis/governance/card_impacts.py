"""按当前读者、当前看板版本及取数实际使用的治理版本，双向投影卡片影响。"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from avelis.analysis import dataset_access
from avelis.ask import service as ask
from avelis.ask.intent import business_today
from avelis.config import get_settings
from avelis.dashboards import data, service
from avelis.dashboards.presentation import card_component
from avelis.governance import access
from avelis.governance.errors import Forbidden, NotFound
from avelis.models import (
    AnalysisDataset,
    Answer,
    Asset,
    ChangeEvent,
    ChangeSet,
    Dashboard,
    DashboardShare,
    DashboardVersion,
    Impact,
    Metric,
    MetricVersion,
    ReviewTask,
    User,
)


def _versions(session: Session, user: User) -> dict[str, tuple[Metric, MetricVersion]]:
    # 与卡片取数共用目录规则（包括 affected / retired），不以固定时的版本回退。
    try:
        return {m.code: (m, v) for m, v, _ in ask.metric_catalog_rows(session, user)}
    except Forbidden:
        return {}


def _readable(session: Session, user: User, card: dict, versions: dict) -> bool:
    if (card.get("source") or {}).get("type") == "explore" or card_component(card) == "text":
        return False
    if not service._can_read_card(session, user, card, versions):
        return False
    # _can_read_card 检查固定版本及原始回答。当前版本可能更换了来源，须独立复核。
    current = {code: versions[code][1].id for code in card["metric_codes"]}
    if current == card.get("pinned_versions"):
        return True
    return dataset_access.can_read_dataset(session, user, AnalysisDataset(kind="governed", meta={"versions": current}))


def _boards(session: Session, user: User) -> Iterator[tuple[Dashboard, list[dict]]]:
    shared = (
        select(DashboardShare.id)
        .where(DashboardShare.dashboard_id == Dashboard.id, service._share_match(user))
        .exists()
    )
    stmt = (
        select(Dashboard, DashboardVersion.cards)
        .join(
            DashboardVersion,
            and_(DashboardVersion.dashboard_id == Dashboard.id, DashboardVersion.version == Dashboard.current_version),
        )
        .where(Dashboard.status == "active")
        .order_by(Dashboard.title, Dashboard.id)
    )
    if not access.is_admin(session, user):
        stmt = stmt.where(or_(Dashboard.owner_id == user.id, shared))
    for dashboard, cards in session.execute(stmt):
        yield dashboard, cards


def _role(roles: list[str | None]) -> str:
    if "join_key" in roles:
        return "join"
    if "filter" in roles or "time" in roles:
        return "filter"
    if any(r in ("measure", "dimension") for r in roles):
        return "value"
    return "unknown"


def _paths(session: Session, user: User, impacts: dict[str, Impact], version: MetricVersion) -> tuple[list[dict], bool]:
    """只沿本次 Impact 锁定的组成版本和采集时的字段边解释，不沿当前血缘猜测历史。"""
    paths: list[dict] = []
    uncertain = False
    pending = [(version, [])]
    seen = set()
    allowed = access.domain_ids(session, user)
    while pending:
        current, suffix = pending.pop()
        if current.id in seen:
            continue
        seen.add(current.id)
        impact = impacts.get(current.id)
        metric = session.get(Metric, current.metric_id)
        if not impact or not metric or metric.domain_id not in allowed:
            uncertain = True
            continue
        uncertain |= impact.level == "possibly_affected" or not impact.path
        tail = [f"{metric.name} V{current.version_no}", *suffix]
        for hit in impact.path:
            if hit.get("version_id"):
                child = session.get(MetricVersion, hit["version_id"])
                if child and any(c["version_id"] == child.id for c in current.components or []):
                    pending.append((child, tail))
                else:
                    uncertain = True
                continue
            deps = [
                d
                for d in current.dependency or []
                if d.get("asset_id") == hit.get("asset_id") and d.get("column") == hit.get("column")
            ]
            if not deps:
                uncertain = True
                continue
            uncertain |= hit.get("status") == "unknown"
            for source in hit.get("sources") or [[]]:
                fields = []
                for node in [*source, hit]:
                    asset = session.get(Asset, node["asset_id"])
                    if asset is None or not access.can_read_asset(session, user, asset, allowed):
                        uncertain = True
                        break
                    fields.append(f"{asset.db_name}.{asset.name}.{node['column']}")
                else:
                    for dep in deps:
                        if hit.get("role") and hit["role"] != dep.get("role"):
                            continue
                        role = _role([s.get("relation") for s in source] + [dep.get("role")])
                        row = {"role": role, "steps": [*fields, *tail]}
                        if row not in paths:
                            paths.append(row)
    return paths, uncertain or not paths


def _review(session: Session, impact: Impact) -> ReviewTask | None:
    task_id = next((h["task_id"] for h in impact.path if h.get("task_id")), None)
    return session.scalar(
        select(ReviewTask)
        .where(
            ReviewTask.object_type == "metric_version",
            ReviewTask.object_id == impact.object_id,
            ReviewTask.id == task_id if task_id else ReviewTask.change_set_id == impact.change_set_id,
        )
        .order_by(ReviewTask.created_at.desc())
        .limit(1)
    )


def _state(
    session: Session, user: User, dashboard: Dashboard, card: dict, version: MetricVersion, task: ReviewTask | None
) -> str:
    if version.status == "retired":
        return "retired"
    if version.status != "published" or (task and task.status == "open"):
        return "blocked"
    if not task or not task.resolved_at:
        return "pending_refresh"
    today = business_today(get_settings().business_timezone)
    key = data.origin_key(dashboard, card, data.resolve_window(card, today=today))
    latest = session.execute(
        select(Answer.status, Answer.metric_version_ids)
        .where(
            Answer.asked_by == user.id,
            Answer.origin == "dashboard",
            Answer.origin_key == key,
            Answer.asked_at > task.resolved_at,
        )
        .order_by(Answer.asked_at.desc(), Answer.id.desc())
        .limit(1)
    ).first()
    if not latest:
        return "pending_refresh"
    if latest.status != "answered":
        return "error"
    return "refreshed" if version.id in latest.metric_version_ids else "pending_refresh"


def affected_cards(session: Session, user: User, change_set_id: str) -> list[dict[str, Any]]:
    impacts = {
        i.object_id: i
        for i in session.scalars(
            select(Impact).where(Impact.change_set_id == change_set_id, Impact.object_type == "metric_version")
        )
    }
    if not impacts:
        return []
    versions = _versions(session, user)
    hits = {code: v for code, (_, v) in versions.items() if v.id in impacts}
    if not hits:
        return []
    result = []
    details = {}
    for dashboard, cards in _boards(session, user):
        for card in cards:
            matched = [code for code in dict.fromkeys(card.get("metric_codes") or []) if code in hits]
            if not matched or not _readable(session, user, card, versions):
                continue
            for code in matched:
                metric, version = versions[code]
                if code not in details:
                    paths, uncertain = _paths(session, user, impacts, version)
                    task = _review(session, impacts[version.id])
                    owner = session.get(User, task.assignee_id if task else metric.owner_id)
                    details[code] = paths, uncertain, task, owner.display_name if owner else ""
                paths, uncertain, task, name = details[code]
                pin_id = (card.get("pinned_versions") or {}).get(code)
                pin = session.get(MetricVersion, pin_id) if pin_id else None
                result.append(
                    {
                        "dashboard_id": dashboard.id,
                        "dashboard_title": dashboard.title,
                        "card_id": card["id"],
                        "card_title": card["title"],
                        "owner_name": name,
                        "metric_name": metric.name,
                        "metric_code": code,
                        "metric_version_id": version.id,
                        "version_no": version.version_no,
                        "pinned_no": pin.version_no if pin and pin.metric_id == metric.id else None,
                        "task_id": task.id if task else None,
                        "state": _state(session, user, dashboard, card, version, task),
                        "level": "possibly_affected" if uncertain else "affected",
                        "paths": paths,
                    }
                )
    return result


def visible_events(session: Session, user: User):
    return (
        select(ChangeEvent.id)
        .join(Asset, Asset.id == ChangeEvent.asset_id)
        .where(ChangeEvent.change_set_id == ChangeSet.id, access.asset_visibility_clause(session, user))
        .exists()
    )


def changes_for_card(session: Session, user: User, dashboard_id: str, card_id: str) -> list[dict[str, str]]:
    dashboard, _ = service.get_dashboard(session, user, dashboard_id)
    card = next((c for c in service._current(session, dashboard).cards if c["id"] == card_id), None)
    if card is None:
        raise NotFound("看板卡片不存在")
    versions = _versions(session, user)
    if not _readable(session, user, card, versions):
        return []
    current = {versions[code][1].id: versions[code][1] for code in card["metric_codes"]}
    stmt = (
        select(Impact)
        .join(ChangeSet, ChangeSet.id == Impact.change_set_id)
        .where(Impact.object_type == "metric_version", Impact.object_id.in_(current))
    )
    if not access.is_admin(session, user):
        stmt = stmt.where(visible_events(session, user))
    states: dict[str, str] = {}
    priority = ["refreshed", "pending_refresh", "error", "retired", "blocked"]
    for impact in session.scalars(stmt.order_by(ChangeSet.created_at.desc(), ChangeSet.id, Impact.id)):
        state = _state(session, user, dashboard, card, current[impact.object_id], _review(session, impact))
        previous = states.get(impact.change_set_id)
        if not previous or priority.index(state) > priority.index(previous):
            states[impact.change_set_id] = state
    return [{"change_set_id": key, "state": state} for key, state in states.items()]
