"""按看板读者的绑定、行级策略与脱敏角色重放探索查询。"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from avelis import charts
from avelis.analysis import exploration
from avelis.ask import service as ask
from avelis.config import get_settings
from avelis.connectors.base import QueryError, sha256_json
from avelis.dashboards import service
from avelis.dashboards.presentation import chart_preference
from avelis.governance import access
from avelis.i18n import current_locale, gettext
from avelis.models import Dashboard, User


def card_tag(dashboard_id: str, card_id: str) -> str:
    """一张探索卡片在所有读者下的缓存标签：刷新时整体作废，读者重新打开即按本人身份重查。"""
    return f"dashboard-explore:{dashboard_id}:{card_id}"


def _cache_scope(source: exploration.ExploreSource, validated: exploration.Validated, roles: set[str]) -> str:
    # 同一用户也可能被撤销脱敏豁免，或在缓存有效期内换用新的行级策略或资产版本。
    return sha256_json(
        [
            source.datasource.id,
            source.datasource.name,
            validated.profile,
            validated.sql,
            [(t.asset_id, t.asset_version_id, t.physical_id, t.upstream, t.pii_columns) for t in validated.tables],
            sorted(roles),
            current_locale(),
        ]
    )


def _rejected_message(code: str) -> str:
    if code == "columns_changed":
        return gettext("探索查询的输出列与固定时不一致")
    if code in ("binding_changed", "asset_changed"):
        return gettext("探索查询的来源与固定时不一致")
    if code == "exploration_disabled":
        return gettext("该数据源已关闭探索查询")
    if code == "engine_unsupported":
        return gettext("该引擎不支持探索查询")
    if code == "query_failed":
        return gettext("看板卡片查询失败")
    return gettext("探索查询未通过校验")


def explore_card_data(
    session: Session, user: User, dashboard: Dashboard, card: dict[str, Any], *, force: bool
) -> dict[str, Any]:
    card_id = card["id"]
    if not service._can_read_card(session, user, card, {}):
        return {"card_id": card_id, "status": "forbidden"}

    query = card["query"]
    sql = query["standard_sql"]
    settings = get_settings()
    ttl = settings.answer_cache_seconds
    # 整次请求使用同一代次，刷新前开始的查询即使迟到写回，也只会写入旧键。
    refreshed_at = dashboard.last_refreshed_at
    generation = refreshed_at.strftime("%Y%m%d%H%M%S%f") if refreshed_at is not None else "0"
    key = f"dashboard-explore:{dashboard.id}:{dashboard.current_version}:{generation}:{card_id}:{user.id}"
    cached = ask._cache_get(key) if ttl > 0 and not force else None
    if cached:
        try:
            # 只核对当前元数据和治理策略，命中时无需连接数据源。
            source = exploration.route(session, user, sql)
            validated = exploration.validate(
                sql, source.profile, exploration.resolver(session, user, source), max_rows=settings.query_max_rows
            )
        except exploration.ExploreRejected:
            pass  # 交给完整管线记录本次拒绝的阶段和错误码。
        else:
            if not service._can_read_card(session, user, card, {}):
                return {"card_id": card_id, "status": "forbidden"}
            if cached.get("scope") == _cache_scope(source, validated, access.roles_of(session, user)):
                return {**cached["data"], "cache_hit": True}

    def authorize() -> None:
        if not service._can_query(session, user):
            raise exploration.ExploreRejected("binding", "permission_lost", gettext("你已没有该数据的访问权限"))

    roles = access.roles_of(session, user)
    try:
        result = exploration.run_as(
            session,
            user,
            sql,
            purpose=card["title"],
            origin="dashboard",
            max_rows=settings.query_max_rows,
            timeout_seconds=exploration.EXPLORE_MAX_SECONDS,
            expected_columns=query["columns"],
            expected_binding=query,
            authorize=authorize,
        )
    except (exploration.ExploreRejected, QueryError) as exc:
        if ttl > 0 and (force or cached):
            # 强制重查可能先于元数据采集发现物理绑定已失效，旧行不能继续命中。
            ask._cache_put(key, {}, ttl, [])
        if exc.code == "permission_lost" or not service._can_read_card(session, user, card, {}):
            return {"card_id": card_id, "status": "forbidden"}
        if isinstance(exc, exploration.ExploreRejected):
            code, message = exc.code or "rejected", _rejected_message(exc.code)
        else:
            code, message = exc.code or "query_failed", gettext("看板卡片查询失败")
        return {"card_id": card_id, "status": "error", "error_code": code, "message": message}

    meta = result.meta
    # 与分析保存的行及 Redis 的 JSON 表示一致，包括 Decimal 和日期。
    rows = json.loads(json.dumps(result.rows, ensure_ascii=False, default=str))
    view = {
        "card_id": card_id,
        "status": "ok",
        "columns": result.columns,
        "rows": rows,
        "row_count": len(rows),
        "truncated": result.truncated,
        "units": query["units"],
        "column_roles": query["column_roles"],
        "charts": charts.recommend(
            columns=result.columns,
            rows=rows,
            roles=query["column_roles"],
            units=query["units"],
            polarity={},
            intent=meta.get("intent"),
            preference=chart_preference(card),
        ),
        "polarity": {},
        "window": None,
        "answer_id": None,
        "metric_versions": {},
        "version_changed": False,
        "cache_hit": False,
        "explore": {
            "sql": meta["sql"],
            "standard_sql": sql,
            "datasource": meta["datasource"],
            "engine": meta["engine"],
            "tables": [t["qualified"] for t in meta["tables"]],
            "rls_applied": bool(meta.get("rls_applied")),
            "masked_columns": [item["column"] for item in meta.get("pii_masking", [])],
            "executed_at": datetime.now(timezone.utc).isoformat(),
        },
    }
    # 查询期间可能获得或失去豁免。只把结果存入与实际遮蔽决定一致的角色范围。
    if ttl > 0 and all(
        spec["masked"] == roles.isdisjoint(spec["exempt_roles"])
        for spec in (meta.get("pii_column_specs") or {}).values()
    ):
        ids = set(query["asset_ids"]) | set(query["upstream_asset_ids"])
        scope = _cache_scope(result.source, result.validated, roles)
        tags = [f"asset:{aid}" for aid in sorted(ids)] + [card_tag(dashboard.id, card_id)]
        ask._cache_put(key, {"scope": scope, "data": view}, ttl, tags)
    return view
