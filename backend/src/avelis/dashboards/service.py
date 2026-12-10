"""看板定义、分享、复制、版本与“固定到看板”（ADR 0025 §1、§3）。

约定：
- 调用方（API 路由）负责提交事务；本模块只 flush。
- 角色：创建人 owner；分享给本人或本人所在业务域的 editor / viewer（取最高）；管理员 admin（可看定义，不能改）。
  看不到看板时一律 NotFound（不暴露存在与否）。
- 卡片定义存在 DashboardVersion.cards，presentation 保存组件布局与图表偏好。
- 每次内容变化（保存、固定、恢复）生成新版本 current_version + 1，并同步 Dashboard.title / description / updated_at。
- 审计动作：dashboard.create / dashboard.update / dashboard.pin / dashboard.restore / dashboard.copy /
  dashboard.share / dashboard.delete / dashboard.refresh_settings（object_type = "dashboard"）。
- 复用：access.domain_ids / is_admin、audit.record、ask.service.visible_catalog、
  analysis.service.parse_cron 与下次运行时间的算法、analysis.service 的投递目标校验。
- src 里不写任何具体业务词（ADR 0010）。
"""

from __future__ import annotations

from copy import deepcopy
from operator import itemgetter
from typing import Any

from pydantic import ValidationError
from sqlalchemy import and_, delete, or_, select
from sqlalchemy.orm import Session

from avelis import audit
from avelis.analysis import dataset_access
from avelis.analysis.dataset_projection import build_column_roles
from avelis.analysis.ui import ShowUiArgs, surface_messages
from avelis.ask import service as ask
from avelis.ask.intent import Intent, business_today, comparison_window
from avelis.config import get_settings
from avelis.dashboards.presentation import card_kind, card_preference, presentation_for
from avelis.dashboards.widget_layout import GRID_COLUMNS as _GRID_COLUMNS
from avelis.dashboards.widget_layout import flow_layout as _flow_layout
from avelis.dashboards.widget_layout import split_card, widget_size
from avelis.db import new_id, utcnow
from avelis.governance import access
from avelis.governance.errors import Conflict, Forbidden, Invalid, NotFound
from avelis.i18n import Msg, gettext
from avelis.models import (
    AnalysisDataset,
    AnalysisRun,
    AnalysisStep,
    Answer,
    Dashboard,
    DashboardShare,
    DashboardVersion,
    Datasource,
    Domain,
    DomainMember,
    Metric,
    MetricVersion,
    User,
)

MAX_CARDS = 30
_MAX_CARD_Y = 999
_DEFAULT_CARD_SIZE = {"chart": (6, 6), "table": (6, 6), "kpi": (4, 4), "text": (12, 2)}
_LAYOUT_FIELDS = ("x", "y", "width", "height")
_CARD_POSITION = itemgetter("y", "x")
_ROLE_RANK = {"admin": 0, "viewer": 0, "editor": 1, "owner": 2}


def _share_match(user: User):
    memberships = select(DomainMember.domain_id).where(DomainMember.user_id == user.id)
    return or_(
        and_(DashboardShare.principal_type == "user", DashboardShare.principal_id == user.id),
        and_(DashboardShare.principal_type == "domain", DashboardShare.principal_id.in_(memberships)),
    )


def role_of(session: Session, user: User, dashboard: Dashboard) -> str | None:
    """owner | editor | viewer | admin | None。已删除的看板返回 None。"""
    if dashboard.status == "deleted":
        return None
    if dashboard.owner_id == user.id:
        return "owner"
    roles = set(
        session.scalars(
            select(DashboardShare.role).where(DashboardShare.dashboard_id == dashboard.id, _share_match(user))
        )
    )
    if roles:
        return max(roles, key=_ROLE_RANK.__getitem__)
    return "admin" if access.is_admin(session, user) else None


def _require_dashboard(session: Session, user: User, dashboard: Dashboard | None, need: str) -> tuple[Dashboard, str]:
    role = role_of(session, user, dashboard) if dashboard is not None else None
    if dashboard is None or role is None:
        raise NotFound("看板不存在或无权访问")
    if _ROLE_RANK[role] < _ROLE_RANK[need]:
        raise Forbidden("没有权限修改此看板")
    return dashboard, role


def get_dashboard(session: Session, user: User, dashboard_id: str, *, need: str = "viewer") -> tuple[Dashboard, str]:
    """取看板与调用者角色。不可见 → NotFound；可见但角色不够 → Forbidden。"""
    return _require_dashboard(session, user, session.get(Dashboard, dashboard_id), need)


def _locked(session: Session, user: User, dashboard_id: str, need: str) -> Dashboard:
    dashboard = session.scalar(
        select(Dashboard)
        .where(Dashboard.id == dashboard_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return _require_dashboard(session, user, dashboard, need)[0]


def _version(session: Session, dashboard_id: str, version: int) -> DashboardVersion:
    row = session.scalar(
        select(DashboardVersion).where(
            DashboardVersion.dashboard_id == dashboard_id, DashboardVersion.version == version
        )
    )
    if row is None:
        raise NotFound("看板版本不存在")
    return row


def _current(session: Session, dashboard: Dashboard) -> DashboardVersion:
    return _version(session, dashboard.id, dashboard.current_version)


def _iso(value) -> str | None:
    return value.isoformat() if value is not None else None


def _user_ref(session: Session, user_id: str) -> dict[str, str]:
    user = session.get(User, user_id)
    return {"id": user_id, "display_name": user.display_name if user is not None else user_id}


def _shares(session: Session, dashboard_id: str) -> list[DashboardShare]:
    return list(
        session.scalars(
            select(DashboardShare)
            .where(DashboardShare.dashboard_id == dashboard_id)
            .order_by(DashboardShare.principal_type, DashboardShare.principal_id)
        )
    )


def _principal(session: Session, principal_type: str, principal_id: str) -> User | Domain | None:
    if principal_type == "user":
        return session.get(User, principal_id)
    if principal_type == "domain":
        return session.get(Domain, principal_id)
    return None


def _principal_name(principal: User | Domain | None, fallback: str) -> str:
    if isinstance(principal, User):
        return principal.display_name
    return principal.name if principal is not None else fallback


def _share_view(session: Session, share: DashboardShare) -> dict[str, str]:
    principal = _principal(session, share.principal_type, share.principal_id)
    return {
        "principal_type": share.principal_type,
        "principal_id": share.principal_id,
        "principal_name": _principal_name(principal, share.principal_id),
        "role": share.role,
    }


def _summary(session: Session, dashboard: Dashboard, role: str, card_count: int, *, shared: bool) -> dict[str, Any]:
    return {
        "id": dashboard.id,
        "title": dashboard.title,
        "description": dashboard.description,
        "owner": _user_ref(session, dashboard.owner_id),
        "origin_run_id": dashboard.origin_run_id,
        "role": role,
        "current_version": dashboard.current_version,
        "card_count": card_count,
        "shared": shared,
        "refresh_cron": dashboard.refresh_cron,
        "refresh_status": dashboard.refresh_status,
        "last_refreshed_at": _iso(dashboard.last_refreshed_at),
        "updated_at": _iso(dashboard.updated_at),
    }


def list_dashboards(session: Session, user: User, *, scope: str = "all") -> list[dict[str, Any]]:
    """列出本人创建、分享给本人或全部可见的看板，按更新时间倒序。"""
    owned = Dashboard.owner_id == user.id
    shared = select(DashboardShare.id).where(DashboardShare.dashboard_id == Dashboard.id, _share_match(user)).exists()
    has_shares = select(DashboardShare.id).where(DashboardShare.dashboard_id == Dashboard.id).exists()
    stmt = (
        select(Dashboard, DashboardVersion.cards, has_shares.label("shared"))
        .join(
            DashboardVersion,
            and_(
                DashboardVersion.dashboard_id == Dashboard.id,
                DashboardVersion.version == Dashboard.current_version,
            ),
        )
        .where(Dashboard.status != "deleted")
        .order_by(Dashboard.updated_at.desc(), Dashboard.id)
    )
    if scope == "mine":
        stmt = stmt.where(owned)
    elif scope == "shared":
        stmt = stmt.where(~owned, shared)
    elif scope == "all":
        if not access.is_admin(session, user):
            stmt = stmt.where(or_(owned, shared))
    else:
        raise Invalid("看板列表范围无效")
    result = []
    for dashboard, cards, is_shared in session.execute(stmt):
        role = role_of(session, user, dashboard)
        if role is not None:
            result.append(_summary(session, dashboard, role, len(cards), shared=is_shared))
    return result


def _can_query(session: Session, user: User) -> bool:
    from avelis.analysis.service import identity_problem

    current = session.get(User, user.id, populate_existing=True)
    return identity_problem(session, current) is None


def _can_read_card(session: Session, user: User, card: dict[str, Any], versions: dict) -> bool:
    if (card.get("source") or {}).get("type") == "explore":
        query = card["query"]
        ids = set(query["asset_ids"])
        return (
            bool(ids)
            and _can_query(session, user)
            and dataset_access.can_read_assets(session, user, ids | set(query["upstream_asset_ids"]))
        )
    if card_kind(card) == "text":
        return True
    codes = card.get("metric_codes") or []
    if not codes or not all(code in versions for code in codes):
        return False
    binding = AnalysisDataset(
        kind="governed",
        answer_id=(card.get("source") or {}).get("answer_id"),
        meta={"versions": card.get("pinned_versions") or {code: versions[code][1].id for code in codes}},
    )
    return dataset_access.can_read_dataset(session, user, binding)


def _visible_catalog(session: Session, user: User) -> ask.Catalog:
    try:
        return ask.visible_catalog(session, user, with_values=False)
    except Forbidden:
        return ask.Catalog([], {})


def _visible_versions(session: Session, user: User, cards: list[dict[str, Any]]) -> dict:
    if not any(card.get("metric_codes") for card in cards):
        return {}
    return _visible_catalog(session, user).versions


def _cards_with_layout(cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if all("x" in card and "y" in card for card in cards):
        return cards
    positioned = [
        card if "x" in card and "y" in card else fallback
        for card, fallback in zip(cards, _flow_layout(cards), strict=True)
    ]
    return sorted(positioned, key=_CARD_POSITION)


def _layout_bottom(cards: list[dict[str, Any]]) -> int:
    return max((card["y"] + card["height"] for card in cards if "y" in card), default=0)


def dashboard_view(session: Session, user: User, dashboard: Dashboard, role: str) -> dict[str, Any]:
    """投影读者可见的卡片定义。分享名单和投递目标只给创建人。"""
    cards = _cards_with_layout(_current(session, dashboard).cards)
    shares = _shares(session, dashboard.id)
    versions = _visible_versions(session, user, cards)
    projected = []
    refresh_cards = {}
    for card in cards:
        if _can_read_card(session, user, card, versions):
            public = {
                **card,
                "access": "ok",
                "kind": card_kind(card),
                "preference": card_preference(card),
                "a2ui": surface_messages(0, card["presentation"], surface_id=f"dashboard-{card['id']}"),
            }
            if (card.get("source") or {}).get("type") == "explore":
                query = card["query"]
                datasource = session.get(Datasource, query["datasource_id"])
                public["query"] = {
                    "datasource_id": query["datasource_id"],
                    "datasource": datasource.name if datasource else None,
                    "engine": datasource.kind if datasource else None,
                    "sql": query["standard_sql"],
                }
            projected.append(public)
            if card["id"] in dashboard.refresh_state:
                state = dict(dashboard.refresh_state[card["id"]])
                if role != "owner":
                    state.pop("row_count", None)
                refresh_cards[card["id"]] = state
        else:
            public_fields = ("id", "title", *_LAYOUT_FIELDS)
            projected.append(
                {**{key: card[key] for key in public_fields}, "kind": card_kind(card), "access": "forbidden"}
            )
    view = {
        **_summary(session, dashboard, role, len(cards), shared=bool(shares)),
        "cards": projected,
        "refresh": {
            "refresh_cron": dashboard.refresh_cron,
            "next_refresh_at": _iso(dashboard.next_refresh_at),
            "paused_reason": dashboard.paused_reason,
            "status": dashboard.refresh_status,
            "last_refreshed_at": _iso(dashboard.last_refreshed_at),
            "cards": refresh_cards,
        },
        "created_at": _iso(dashboard.created_at),
    }
    if role == "owner":
        view["shares"] = [_share_view(session, share) for share in shares]
        view["delivery"] = {"webhook_ids": (dashboard.delivery or {}).get("webhook_ids", [])}
    return view


def _append_version(
    session: Session,
    user: User,
    dashboard: Dashboard,
    *,
    version: int,
    title: str,
    description: str | None,
    cards: list[dict[str, Any]],
    restored_from: int | None = None,
) -> None:
    for card in cards:
        if card["x"] + card["width"] > _GRID_COLUMNS:
            raise Invalid("卡片超出画布宽度")
        if card["y"] > _MAX_CARD_Y:
            raise Invalid("卡片超出画布高度")
    session.add(
        DashboardVersion(
            dashboard_id=dashboard.id,
            version=version,
            title=title,
            description=description,
            cards=deepcopy(sorted(cards, key=_CARD_POSITION)),
            restored_from=restored_from,
            created_by=user.id,
        )
    )
    dashboard.current_version = version
    dashboard.title, dashboard.description, dashboard.updated_at = title, description, utcnow()
    session.flush()


def _create(
    session: Session,
    user: User,
    title: str,
    description: str | None,
    cards: list[dict[str, Any]],
    *,
    origin_run_id: str | None = None,
) -> Dashboard:
    dashboard = Dashboard(owner_id=user.id, title=title, description=description, origin_run_id=origin_run_id)
    session.add(dashboard)
    session.flush()
    _append_version(session, user, dashboard, version=1, title=title, description=description, cards=cards)
    return dashboard


def create_dashboard(session: Session, user: User, *, title: str, description: str | None) -> Dashboard:
    """新建空看板（版本 1，cards = []）。"""
    dashboard = _create(session, user, title, description, [])
    audit.record(session, user, "dashboard.create", "dashboard", dashboard.id, version=1)
    return dashboard


def _check_base(dashboard: Dashboard, base_version: int) -> None:
    if dashboard.current_version != base_version:
        raise Conflict("看板已被他人修改，请刷新后再保存")


def _check_card_count(count: int, *, previous: int = 0) -> None:
    if count > max(MAX_CARDS, previous):
        raise Invalid(Msg("每张看板最多包含 {limit} 张卡片", limit=MAX_CARDS))


def _window(intent: Intent, mode: str) -> dict[str, Any]:
    today = business_today(get_settings().business_timezone)
    span = (intent.end_date - intent.start_date).days + 1 if intent.start_date and intent.end_date else 0
    lag = (today - intent.end_date).days if intent.end_date else -1
    window: dict[str, Any] = {"mode": mode}
    if 1 <= span <= 3660 and 0 <= lag <= 3660:
        window.update(span_days=span, lag_days=lag)
    elif mode == "rolling":
        raise Invalid("滚动窗口需要有效的日期范围，结束日期不得晚于今天")
    return window


def update_dashboard(
    session: Session,
    user: User,
    dashboard_id: str,
    *,
    base_version: int,
    title: str | None = None,
    description: str | None = None,
    cards: list[dict[str, Any]] | None = None,
    card_ids: list[str] | None = None,
) -> Dashboard:
    """合并卡片编辑字段，或按 MCP 提供的卡片编号保留和重排卡片。"""
    dashboard = _locked(session, user, dashboard_id, "editor")
    _check_base(dashboard, base_version)
    original = _cards_with_layout(_current(session, dashboard).cards)
    existing = {card["id"]: card for card in original}
    reorder = False
    if cards is None:
        description = dashboard.description if description is None else description or None
        retained_ids = existing.keys() if card_ids is None else set(card_ids)
        if retained_ids - existing.keys():
            raise NotFound("看板卡片不存在")
        current_order = [card["id"] for card in sorted(original, key=_CARD_POSITION) if card["id"] in retained_ids]
        requested_order = current_order if card_ids is None else card_ids
        reorder = requested_order != current_order
        cards = [{"id": card_id} for card_id in requested_order]
    if len({card["id"] for card in cards}) != len(cards):
        raise Invalid("看板卡片编号不能重复")
    visible = _visible_versions(session, user, original)
    merged = []
    additional = []
    for patch in cards:
        card = existing.get(patch["id"])
        presentation = patch.get("presentation")
        requested = card_kind({"presentation": presentation}) if presentation is not None else patch.get("kind")
        if card is None:
            if requested != "text":
                raise Invalid("新增数据卡片必须从回答或分析数据集固定")
            width, height = _DEFAULT_CARD_SIZE["text"]
            card = {
                "id": patch["id"],
                "presentation": presentation_for("text"),
                "title": gettext("文字说明"),
                "x": 0,
                "width": width,
                "height": height,
            }
        card = {**card, **{key: patch[key] for key in _LAYOUT_FIELDS if patch.get(key) is not None}}
        if _can_read_card(session, user, card, visible):
            kind = card_kind(card)
            if requested is not None and requested != kind:
                if requested not in _DEFAULT_CARD_SIZE or "text" in (kind, requested):
                    raise Invalid("卡片类型不能这样修改")
                kind = requested
                if presentation is None:
                    card["presentation"] = presentation_for(kind, card_preference(card))
            if presentation is not None:
                card["presentation"] = {key: value for key, value in presentation.items() if value is not None}
            elif kind != "text" and "preference" in patch:
                layout = dict(card["presentation"])
                if patch["preference"] is None:
                    layout.pop("preference", None)
                else:
                    layout["preference"] = patch["preference"]
                card["presentation"] = layout
            editable = ("title", "note", "text") if kind == "text" else ("title", "note")
            card.update(
                {key: patch[key] for key in editable if key in patch and (key != "title" or patch[key] is not None)}
            )
            if kind != "text" and (mode := patch.get("window_mode")):
                window = dict(card["window"])
                if mode != "fixed" and card["source"]["type"] == "explore":
                    raise Invalid("探索查询卡片只支持固定区间")
                if mode == "rolling" and window.get("span_days") is None:
                    raise Invalid("滚动窗口需要有效的日期范围，结束日期不得晚于今天")
                card["window"] = {**window, "mode": mode}
        if len(card["presentation"]["components"]) > 1:
            first, *siblings = split_card(card, translate=gettext, new_child_id=lambda _: new_id())
            merged.append({**first, **{key: card[key] for key in _LAYOUT_FIELDS}})
            additional.extend(siblings)
        else:
            merged.append(card)
    _check_card_count(len(merged) + len(additional), previous=len(original))
    bottom = _layout_bottom(merged)
    for card in merged:
        if "y" not in card:
            card["y"] = bottom
            bottom += card["height"]
    if reorder:
        merged = _flow_layout(merged)
        bottom = _layout_bottom(merged)
    for card in additional:
        merged.append({**card, "x": 0, "y": bottom})
        bottom += card["height"]
    version = base_version + 1
    title = dashboard.title if title is None else title
    _append_version(session, user, dashboard, version=version, title=title, description=description, cards=merged)
    audit.record(session, user, "dashboard.update", "dashboard", dashboard.id, version=version)
    return dashboard


def _answer_versions(session: Session, answer: Answer) -> dict[str, str]:
    plan = answer.plan or {}
    versions = {}
    for item in plan.get("subqueries", []):
        if item.get("metric_code") and item.get("metric_version_id"):
            versions.setdefault(item["metric_code"], item["metric_version_id"])
    # 请求的派生口径不直接生成子查询，仍记录其实际锁定的版本。
    version_ids = list(answer.metric_version_ids or [])
    if version_id := plan.get("metric_version_id"):
        version_ids.append(version_id)
    version_numbers: dict[str, int] = {}
    for version_id in version_ids:
        version = session.get(MetricVersion, version_id)
        metric = session.get(Metric, version.metric_id) if version is not None else None
        if metric is not None and version.version_no > version_numbers.get(metric.code, 0):
            versions[metric.code] = version_id
            version_numbers[metric.code] = version.version_no
    evidence = (answer.evidence or {}).get("metric_version") or {}
    if evidence.get("metric_code") and evidence.get("id"):
        versions[evidence["metric_code"]] = evidence["id"]
    return versions


def _governed_query(raw_intent: dict, versions: dict, window_mode: str) -> dict:
    try:
        intent = Intent.model_validate(raw_intent)
    except ValidationError:
        raise Invalid("问数意图无效") from None
    codes = list(dict.fromkeys([*intent.metric_codes, *([intent.metric_code] if intent.metric_code else [])]))
    if not codes:
        raise Invalid("只能固定包含口径的查询")
    if intent.compare and intent.compare != "custom" and intent.start_date and intent.end_date:
        intent.compare_start, intent.compare_end = comparison_window(intent)
    return {
        "intent": intent.model_dump(mode="json"),
        "metric_codes": codes,
        "pinned_versions": {code: versions[code] for code in codes if code in versions},
        "window": _window(intent, window_mode),
    }


def pinnable_dataset_source(dataset: AnalysisDataset) -> str | None:
    meta = dataset.meta or {}
    if meta.get("preview") or dataset.inputs or meta.get("closure"):
        return None
    if dataset.kind == "governed" and meta.get("intent"):
        try:
            intent = Intent.model_validate(meta["intent"])
        except ValidationError:
            return None
        return "dataset" if intent.metric_codes or intent.metric_code else None
    if dataset.kind == "explore" and meta.get("standard_sql") and meta.get("datasource_id"):
        tables = meta.get("tables") or []
        if tables and all(table.get("asset_id") for table in tables):
            return "explore"
    return None


def _pin_source(session: Session, user: User, source: dict, window_mode: str) -> tuple[str, dict, dict | None]:
    if source["type"] == "answer":
        answer = session.get(Answer, source["answer_id"])
        if answer is None or answer.asked_by != user.id:
            raise NotFound("答案不存在或无权访问")
        if answer.origin not in ("ask", "mcp") or answer.status != "answered":
            raise Invalid("只能固定已成功的受治理问数回答")
        if not _can_query(session, user):
            raise Forbidden("你已没有该数据的访问权限")
        versions = _answer_versions(session, answer)
        query = _governed_query(answer.intent, versions, window_mode)
        if not versions and not answer.metric_version_ids:
            catalog = _visible_catalog(session, user)
            if not all(code in catalog.versions for code in query["metric_codes"]):
                raise Forbidden("你已没有该数据的访问权限")
            versions = {code: catalog.versions[code][1].id for code in query["metric_codes"]}
            query["pinned_versions"] = versions
        dataset_access.require_dataset_access(
            session, user, AnalysisDataset(kind="governed", answer_id=answer.id, meta={"versions": versions})
        )
        return answer.question, query, (answer.evidence or {}).get("chart")
    explore = source["type"] == "explore"
    run = session.get(AnalysisRun, source["run_id"])
    if run is None or run.user_id != user.id:
        if explore:
            raise Invalid("只能固定通过校验并执行过的探索查询")
        raise NotFound("分析运行不存在或不属于当前用户")
    if not _can_query(session, user):
        raise Forbidden("你已没有该数据的访问权限")
    dataset = session.scalar(
        select(AnalysisDataset).where(AnalysisDataset.run_id == run.id, AnalysisDataset.seq == source["dataset_seq"])
    )
    if dataset is None:
        if explore:
            raise Invalid("只能固定通过校验并执行过的探索查询")
        raise NotFound("数据集不存在")
    meta = dataset.meta or {}
    if explore:
        if dataset.kind != "explore" or meta.get("preview"):
            raise Invalid("只能固定通过校验并执行过的探索查询")
        if not meta.get("standard_sql"):
            raise Invalid("这个探索结果来自旧版本，请重新运行分析后再固定")
        if window_mode != "fixed":
            raise Invalid("探索查询卡片只支持固定区间")
        tables = meta.get("tables") or []
        if pinnable_dataset_source(dataset) != "explore":
            raise Invalid("只能固定通过校验并执行过的探索查询")
        dataset_access.require_dataset_access(session, user, dataset)
        query = {
            "query": {
                "standard_sql": meta["standard_sql"],
                "datasource_id": meta["datasource_id"],
                "asset_ids": list(dict.fromkeys(table["asset_id"] for table in tables)),
                "upstream_asset_ids": meta.get("upstream_asset_ids") or [],
                "columns": dataset.columns,
                "units": meta.get("units") or {},
                "column_roles": build_column_roles(dataset.columns, meta),
            },
            "metric_codes": [],
            "pinned_versions": {},
            "window": {"mode": "fixed"},
        }
        return dataset.title, query, meta.get("chart")
    if pinnable_dataset_source(dataset) != "dataset":
        raise Invalid("只能固定保存了查询意图的受治理数据集")
    dataset_access.require_dataset_access(session, user, dataset)
    versions = meta.get("versions") or {}
    if not versions and dataset.answer_id and (answer := session.get(Answer, dataset.answer_id)):
        versions = _answer_versions(session, answer)
    return dataset.title, _governed_query(meta["intent"], versions, window_mode), meta.get("chart")


def _show_ui_presentation(session: Session, source: dict, step_seq: int) -> dict:
    if source["type"] not in ("dataset", "explore"):
        raise Invalid("生成式卡片必须绑定原工具使用的数据集")
    step = session.scalar(
        select(AnalysisStep)
        .join(AnalysisDataset, AnalysisStep.dataset_id == AnalysisDataset.id)
        .where(
            AnalysisStep.run_id == source["run_id"],
            AnalysisStep.seq == step_seq,
            AnalysisStep.kind == "tool",
            AnalysisStep.tool == "show_ui",
            AnalysisStep.status == "ok",
            AnalysisDataset.run_id == source["run_id"],
            AnalysisDataset.seq == source["dataset_seq"],
        )
    )
    if step is None or (step.args or {}).get("dataset") != f"D{source['dataset_seq']}":
        raise Invalid("找不到为该数据集生成卡片的成功工具调用")
    return ShowUiArgs.model_validate(step.args).model_dump(exclude={"dataset"}, exclude_none=True)


def build_data_card(
    session: Session,
    user: User,
    *,
    source: dict,
    show_ui_step: int | None = None,
    presentation: dict | None = None,
    kind: str = "chart",
    title: str | None = None,
    note: str | None = None,
    preference: dict | None = None,
    window_mode: str = "fixed",
    width: int | None = None,
    height: int | None = None,
) -> dict:
    """从调用者自己的来源生成可重放的卡片定义，由调用方安排位置。"""
    source_title, query, saved_preference = _pin_source(session, user, source, window_mode)
    if show_ui_step is not None:
        presentation = _show_ui_presentation(session, source, show_ui_step)
    elif presentation is None:
        presentation = presentation_for(kind, preference if preference is not None else saved_preference)
    else:
        presentation = {key: value for key, value in presentation.items() if value is not None}
        if "text" in presentation["components"]:
            raise Invalid("固定查询需要数据组件")
        if "chart" in presentation["components"] and not (
            presentation.get("chart_kind") or "preference" in presentation
        ):
            if saved_preference is not None:
                presentation["preference"] = saved_preference
    source_keys = ("type", "answer_id") if source["type"] == "answer" else ("type", "run_id", "dataset_seq")
    first = presentation["components"][0]
    if show_ui_step is not None or first not in _DEFAULT_CARD_SIZE:
        default_width, default_height = widget_size(first)
    else:
        default_width, default_height = _DEFAULT_CARD_SIZE[first]
    return {
        "id": new_id(),
        "presentation": presentation,
        "title": title or source_title[:200],
        "note": note,
        "x": 0,
        "y": 0,
        "width": default_width if width is None else width,
        "height": default_height if height is None else height,
        "source": {key: source[key] for key in source_keys},
        **query,
    }


def pin_card(session: Session, user: User, dashboard_id: str, **fields: Any) -> Dashboard:
    """校验调用者的来源，并将卡片追加到画布底部左侧。"""
    dashboard = _locked(session, user, dashboard_id, "editor")
    current = _current(session, dashboard)
    cards = _cards_with_layout(current.cards)
    additions = split_card(build_data_card(session, user, **fields), translate=gettext)
    _check_card_count(len(cards) + len(additions))
    if len(additions) > 1 and (fields.get("width") is not None or fields.get("height") is not None):
        additions[0].update({key: fields[key] for key in ("width", "height") if fields.get(key) is not None})
        additions = _flow_layout(additions)
    bottom = _layout_bottom(cards)
    for card in additions:
        card["y"] += bottom
    version = current.version + 1
    _append_version(
        session,
        user,
        dashboard,
        version=version,
        title=current.title,
        description=current.description,
        cards=[*cards, *additions],
    )
    ids = [card["id"] for card in additions]
    audit.record(
        session, user, "dashboard.pin", "dashboard", dashboard.id, version=version, card_id=ids[0], card_ids=ids
    )
    return dashboard


def restore_version(session: Session, user: User, dashboard_id: str, version: int, *, base_version: int) -> Dashboard:
    """以历史内容生成一个新版本。"""
    dashboard = _locked(session, user, dashboard_id, "editor")
    _check_base(dashboard, base_version)
    target = _version(session, dashboard_id, version)
    _append_version(
        session,
        user,
        dashboard,
        version=base_version + 1,
        title=target.title,
        description=target.description,
        cards=_cards_with_layout(target.cards),
        restored_from=version,
    )
    audit.record(
        session, user, "dashboard.restore", "dashboard", dashboard.id, version=base_version + 1, restored_from=version
    )
    return dashboard


def list_versions(session: Session, user: User, dashboard_id: str) -> list[dict[str, Any]]:
    """返回倒序版本摘要。"""
    get_dashboard(session, user, dashboard_id)
    return [
        {
            "version": version.version,
            "title": version.title,
            "card_count": len(version.cards),
            "created_by": _user_ref(session, version.created_by),
            "created_at": _iso(version.created_at),
            "restored_from": version.restored_from,
        }
        for version in session.scalars(
            select(DashboardVersion)
            .where(DashboardVersion.dashboard_id == dashboard_id)
            .order_by(DashboardVersion.version.desc())
        )
    ]


def copy_dashboard(session: Session, user: User, dashboard_id: str) -> tuple[Dashboard, int]:
    """只复制调用者有权查看的卡片。"""
    dashboard, _ = get_dashboard(session, user, dashboard_id)
    current = _current(session, dashboard)
    versions = _visible_versions(session, user, current.cards)
    cards = [card for card in _cards_with_layout(current.cards) if _can_read_card(session, user, card, versions)]
    suffix = gettext("（副本）")
    copied = _create(session, user, current.title[: 200 - len(suffix)] + suffix, current.description, cards)
    skipped = len(current.cards) - len(cards)
    audit.record(session, user, "dashboard.copy", "dashboard", copied.id, source_id=dashboard_id, skipped=skipped)
    return copied, skipped


def replace_shares(
    session: Session, user: User, dashboard_id: str, shares: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """创建人整体替换分享名单。"""
    dashboard = _locked(session, user, dashboard_id, "owner")
    allowed = access.domain_ids(session, user)
    validated = {}
    for share in shares:
        kind, principal_id, role = share["principal_type"], share["principal_id"], share["role"]
        principal = _principal(session, kind, principal_id)
        if kind == "user" and (not isinstance(principal, User) or not principal.is_active or principal_id == user.id):
            raise Invalid("分享目标必须是其他启用中的用户")
        if kind == "domain" and (principal is None or principal_id not in allowed):
            raise Invalid("业务域不存在或不可分享")
        if kind not in {"user", "domain"} or role not in {"editor", "viewer"}:
            raise Invalid("看板分享设置无效")
        if (kind, principal_id) in validated:
            raise Invalid("看板分享目标不能重复")
        validated[kind, principal_id] = role
    session.execute(delete(DashboardShare).where(DashboardShare.dashboard_id == dashboard_id))
    rows = [
        DashboardShare(
            dashboard_id=dashboard_id, principal_type=kind, principal_id=principal_id, role=role, created_by=user.id
        )
        for (kind, principal_id), role in validated.items()
    ]
    session.add_all(rows)
    dashboard.updated_at = utcnow()
    session.flush()
    audit.record(session, user, "dashboard.share", "dashboard", dashboard_id, share_count=len(rows))
    return [_share_view(session, row) for row in rows]


def share_candidates(session: Session, user: User, *, keyword: str) -> list[dict[str, Any]]:
    """列出启用的其他用户及允许分享的业务域。"""
    keyword = keyword.strip()
    users = select(User).where(User.is_active.is_(True), User.id != user.id)
    domains = select(Domain).where(Domain.id.in_(access.domain_ids(session, user)))
    if keyword:
        users = users.where(
            or_(
                User.username.icontains(keyword, autoescape=True), User.display_name.icontains(keyword, autoescape=True)
            )
        )
    return [
        {"principal_type": "user", "principal_id": row.id, "name": row.display_name}
        for row in session.scalars(users.order_by(User.username).limit(20))
    ] + [
        {"principal_type": "domain", "principal_id": row.id, "name": row.name}
        for row in session.scalars(domains.order_by(Domain.name, Domain.id))
    ]


def delete_dashboard(session: Session, user: User, dashboard_id: str) -> None:
    """创建人软删除看板，同步撤销分享与刷新计划。"""
    dashboard = _locked(session, user, dashboard_id, "owner")
    dashboard.status, dashboard.updated_at = "deleted", utcnow()
    dashboard.refresh_cron = dashboard.next_refresh_at = dashboard.paused_reason = None
    dashboard.delivery = {}
    if dashboard.origin_run_id:
        run = session.get(AnalysisRun, dashboard.origin_run_id)
        if run is not None and run.dashboard_id == dashboard.id:
            run.dashboard_id = None
            report = run.report or {}
            if report.get("dashboard"):
                run.report = {**report, "dashboard": {**report["dashboard"], "deleted": True}}
    session.execute(delete(DashboardShare).where(DashboardShare.dashboard_id == dashboard_id))
    audit.record(session, user, "dashboard.delete", "dashboard", dashboard_id)
    session.flush()
