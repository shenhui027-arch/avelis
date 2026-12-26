"""探索查询的绑定、执行与审计（ADR 0009 第 6 点）；校验本身在 explore.py（纯函数）。

- 资产可见 = 整表全行全列可读（目前没有列级、行级权限）；表源绑定到 数据源 + 资产 + 资产版本 + 物理身份；
- 物理类型按引擎档案：StarRocks 只允许 default_catalog 下的原生内表；PostgreSQL 只允许当前库内的普通表（生成 FROM ONLY，
  不扫描继承子表），分区表拒绝；视图只有上游闭包全部可见、且上游血缘已确认时才允许；外部表、外部 catalog、物化视图拒绝；
- 执行前用只读账号核对物理身份与列（资产定义或依赖变化后已绑定的版本失效，拒绝且不执行）；执行前后各核对一次权限，
  撤权后不再交付结果；
- 每次探索查询都记审计：用户、运行、数据源与引擎、方言 / sqlglot / 档案版本、实际执行的 SQL、绑定的资产与版本、
  执行身份、资源上限、结果与完整性摘要；拒绝的记稳定错误码与阶段，并写明没有发到数据库。
"""

from __future__ import annotations

import hashlib
import json
import math
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from avelis import audit
from avelis.analysis.explore import (
    BoundColumn,
    BoundTable,
    ExploreProfile,
    ExploreRejected,
    OutputColumn,
    Validated,
    profile_for,
    validate,
)
from avelis.config import get_settings
from avelis.connectors.base import QueryError, QueryResult
from avelis.governance import access, data_policy
from avelis.i18n import gettext
from avelis.models import Asset, AssetVersion, ColumnVersion, Datasource, DatasourceCredential, Definition, User

EXPLORE_MAX_SECONDS = 60
EXPLORE_MEM_LIMIT = 2 * 1024**3


@dataclass
class ExploreSource:
    datasource: Datasource
    profile: ExploreProfile
    default_catalog: str


@dataclass
class ExploreAttempt:
    source: ExploreSource | None = None
    validated: Validated | None = None
    sent: bool = False


@dataclass
class ExploreRun:
    source: ExploreSource
    validated: Validated
    columns: list[str]
    rows: list[list]
    truncated: bool
    meta: dict


def explore_source(session: Session, ref: str) -> ExploreSource:
    """按名称或编号找可以探索的数据源：开关开启、引擎有探索档案、具备问数执行能力。"""
    from avelis.engines import UnsupportedEngine, dialect_of, engine_of
    from avelis.engines.base import QUERY

    ds = session.get(Datasource, ref) or session.scalar(select(Datasource).where(Datasource.name == ref))
    if ds is None:
        raise ExploreRejected("binding", "datasource_unknown", f"数据源 {ref} 不存在")
    profile = profile_for(ds.kind)
    try:
        engine = engine_of(ds)
    except UnsupportedEngine as exc:
        raise ExploreRejected("binding", "engine_unsupported", gettext("该引擎不支持探索查询")) from exc
    if profile is None or not engine.supports(QUERY):
        raise ExploreRejected("binding", "engine_unsupported", f"{engine.label} 尚不支持探索查询")
    if not ds.allow_exploration:
        raise ExploreRejected("binding", "exploration_disabled", f"数据源 {ds.name} 已关闭探索查询")
    return ExploreSource(ds, profile, dialect_of(ds).default_catalog)


def route(session: Session, user: User, sql_text: str) -> ExploreSource:
    """方言路由（ADR 0009 第 6 点）：按标准 SQL 里的资产确定数据源，模型不填数据源。
    两段名 库.表 按各数据源的默认 catalog 解释（与 SQL 本身的含义一致），三段名精确匹配；只认当前用户可见的已采集资产，
    不可见与不存在报同样的错误。同名表落在多个数据源时要求写三段名；一条查询涉及多个数据源时拒绝。"""
    from avelis.analysis.explore import table_refs
    from avelis.engines import dialect_of

    allowed = access.domain_ids(session, user)
    defaults: dict[str, str | None] = {}
    chosen: dict[str, Datasource] = {}
    for catalog, db, name in table_refs(sql_text):
        label = ".".join(x for x in (catalog, db, name) if x)
        if not db:
            raise ExploreRejected("binding", "table_unqualified", f"表 {name} 需要写出库名（库.表）")
        query = select(Asset).where(Asset.db_name == db, Asset.name == name, Asset.status == "active")
        if catalog:
            query = query.where(Asset.catalog_name == catalog)
        hits = []
        for asset in session.scalars(query):
            if not access.can_read_asset(session, user, asset, allowed):
                continue
            ds = session.get(Datasource, asset.datasource_id)
            if ds is None:
                continue
            if not catalog:  # 两段名：只指该数据源默认 catalog 下的表
                if ds.id not in defaults:
                    try:
                        defaults[ds.id] = dialect_of(ds).default_catalog
                    except Exception:  # noqa: BLE001 - 未知引擎：不参与两段名解释
                        defaults[ds.id] = None
                if asset.catalog_name != defaults[ds.id]:
                    continue
            hits.append((asset, ds))
        sources = {ds.id: ds for _, ds in hits}
        if not sources:
            raise ExploreRejected("binding", "asset_not_visible", f"表 {label} 不存在或当前用户不可见")
        if len(sources) > 1:
            raise ExploreRejected(
                "binding",
                "ambiguous_table",
                f"表 {label} 在多个数据源里都有，请写出 catalog.库.表",
                sorted(f"{a.catalog_name}.{a.db_name}.{a.name}（{ds.name}）" for a, ds in hits),
            )
        chosen.update(sources)
    if not chosen:
        raise ExploreRejected("syntax", "no_source", "每个查询块都必须有表源（FROM 已采集的表）")
    if len(chosen) > 1:
        raise ExploreRejected(
            "binding",
            "cross_datasource",
            "一条探索查询只能用同一个数据源的表："
            f"{'、'.join(sorted(d.name for d in chosen.values()))}，请分别查询后用计算工具合并",
        )
    return explore_source(session, next(iter(chosen)))


def resolver(session: Session, user: User, source: ExploreSource):
    """表源绑定：只认当前用户可见的已采集资产；不可见与不存在报同样的错误（不泄露存在性）。"""
    from avelis.ask.service import upstream_closure

    allowed = access.domain_ids(session, user)

    def deny(name: str, code: str = "asset_not_visible", detail: str = "不存在或当前用户不可见") -> ExploreRejected:
        return ExploreRejected("binding", code, f"表 {name} {detail}")

    def resolve(catalog: str | None, db: str | None, name: str) -> BoundTable:
        label = ".".join(x for x in (catalog, db, name) if x)
        if not db:
            raise ExploreRejected("binding", "table_unqualified", f"表 {name} 需要写出库名（库.表）")
        catalog = catalog or source.default_catalog
        asset = session.scalar(
            select(Asset).where(
                Asset.datasource_id == source.datasource.id,
                Asset.catalog_name == catalog,
                Asset.db_name == db,
                Asset.name == name,
                Asset.status == "active",
            )
        )
        if asset is None or not access.can_read_asset(session, user, asset, allowed):
            raise deny(label)
        version = session.get(AssetVersion, asset.current_version_id) if asset.current_version_id else None
        if version is None:
            raise deny(label, "asset_version_missing", "没有已采集的版本")
        use_only, definition, upstream_versions = False, None, ()
        if asset.kind == "view":
            upstream = upstream_closure(session, [asset.id])
            closure = dict(upstream)
            upstream.pop(asset.id, None)
            if not upstream:
                raise deny(label, "view_lineage_unknown", "是视图，但上游血缘未确认，无法判断上游是否都可见")
            if _unresolved_lineage(session, closure):  # 固定文案：未绑定的来源名可能是用户无权看到的表
                raise deny(label, "view_lineage_unresolved", "是视图，但上游血缘不完整，无法确认可读范围，拒绝执行")
            if not all(access.can_read_asset(session, user, a, allowed) for a in upstream.values()):
                raise deny(label, "view_upstream_not_visible", "是视图，它的上游有当前用户不可见的资产")
            if not data_policy.active_rls_predicates_for_user(session, user, asset.id) and any(
                data_policy.active_rls_predicates_for_user(session, user, up.id) for up in upstream.values()
            ):
                raise deny(label, "rls_upstream_view", "是视图，其上游表启用了行级权限，暂不支持通过视图查询")
            definition = session.scalar(select(Definition.raw_sql).where(Definition.asset_version_id == version.id))
            if definition is None:
                raise deny(label, "view_definition_missing", "是视图，但没有采集到定义")
            upstream_versions = tuple(sorted((a.id, a.current_version_id) for a in upstream.values()))
        elif asset.kind != "table":
            raise deny(label, "kind_not_allowed", f"是 {asset.kind}，探索查询只允许普通表与上游可见的视图")
        elif source.profile.engine == "starrocks":
            if catalog != "default_catalog" or not version.table_model:
                raise deny(label, "kind_not_allowed", "不是 default_catalog 下的原生内表")
        elif source.profile.engine == "doris":
            if catalog != "internal" or not version.table_model:
                raise deny(label, "kind_not_allowed", "不是 internal 下的原生内表")
        elif source.profile.engine == "postgres":
            relkind = (version.properties or {}).get("relkind")
            if relkind == "p":
                raise deny(label, "partitioned_table", "是分区表（查询父表会扫描全部分区），第一版不支持")
            if relkind != "r":
                raise deny(label, "kind_not_allowed", "不是普通表")
            use_only = True
        columns = tuple(
            BoundColumn(c.name, c.data_type, c.comment)
            for c in session.scalars(
                select(ColumnVersion)
                .where(ColumnVersion.asset_version_id == version.id)
                .order_by(ColumnVersion.ordinal)
            )
        )
        rls_preds = tuple(data_policy.active_rls_predicates_for_user(session, user, asset.id))
        col_pols = data_policy.column_policies_for_assets(session, [asset.id])
        pii_cols = tuple(
            (col_lower, pol.classification, pol.masking_strategy, tuple(pol.exempt_roles or ()))
            for (_aid, col_lower), pol in sorted(col_pols.items())
            if pol.masking_strategy != "none"
        )
        return BoundTable(
            asset.id,
            version.id,
            asset.physical_id,
            catalog,
            db,
            name,
            asset.kind,
            columns,
            use_only,
            definition,
            upstream_versions,
            rls_preds,
            (user.id, getattr(user, "username", None) or user.id),
            pii_cols,
        )

    return resolve


def _unresolved_lineage(session: Session, closure: dict[str, Asset]) -> str | None:
    """视图上游闭包里的血缘必须全部解析并绑定到资产：有来源未绑定（source_asset_id 为空）的边，或闭包里的视图没有
    任何已确认的来源边，都返回说明（拒绝）。"""
    from avelis.models import LineageEdge

    for asset in closure.values():
        edges = list(
            session.execute(
                select(LineageEdge.source_asset_id, LineageEdge.source_ref).where(
                    LineageEdge.target_asset_id == asset.id,
                    LineageEdge.status == "active",
                    LineageEdge.origin.in_(("parsed", "manual")),
                )
            )
        )
        unbound = [ref for source, ref in edges if source is None]
        if unbound:
            return f"{asset.db_name}.{asset.name} ← {unbound[0]}"
        if asset.kind in ("view", "materialized_view") and not edges:
            return f"{asset.db_name}.{asset.name} 的上游血缘未确认"
    return None


def live_check(connector: Any, validated: Validated, *, timeout_seconds: int) -> None:
    """执行前核对物理身份与列：与绑定的资产版本不一致就拒绝（资产定义已变化），探索查询不执行。
    核对查询同样受统一截止时间约束（timeout_seconds 取剩余时间）。"""
    objects = [(t.db, t.name) for t in validated.tables]
    current = connector.describe_objects(objects, timeout_seconds=timeout_seconds)
    for t in validated.tables:
        now = current.get((t.db, t.name)) or {}
        if t.physical_id and now.get("physical_id") != t.physical_id:
            raise ExploreRejected("binding", "asset_changed", f"表 {t.qualified} 的物理身份已变化，请等待重新采集")
        expected = [c.name for c in t.columns]
        if [c[0] for c in now.get("columns") or []] != expected:
            raise ExploreRejected("binding", "asset_changed", f"表 {t.qualified} 的列已变化，请等待重新采集")
        if t.kind == "view" and _normalized(now.get("definition")) != _normalized(t.definition):
            raise ExploreRejected("binding", "asset_changed", f"视图 {t.qualified} 的定义已变化，请等待重新采集")


def _normalized(definition: str | None) -> str | None:
    return " ".join(definition.split()) if definition else None


def recheck_access(session: Session, user: User, validated: Validated) -> None:
    """执行前、交付前再核对一次：撤权后停止读取，也不再交付结果。"""
    allowed = access.domain_ids(session, user)
    for t in validated.tables:
        asset = session.get(Asset, t.asset_id, populate_existing=True)
        if asset is None or asset.status != "active" or not access.can_read_asset(session, user, asset, allowed):
            raise ExploreRejected("binding", "access_revoked", f"表 {t.qualified} 当前已无权访问")
        if asset.current_version_id != t.asset_version_id:
            raise ExploreRejected("binding", "asset_changed", f"表 {t.qualified} 已有新版本，请重新提交查询")
        for upstream_id, version_id in t.upstream:  # 视图的上游闭包一起复查
            up = session.get(Asset, upstream_id, populate_existing=True)
            if up is None or up.status != "active" or not access.can_read_asset(session, user, up, allowed):
                raise ExploreRejected("binding", "access_revoked", f"视图 {t.qualified} 的上游当前已无权访问")
            if up.current_version_id != version_id:
                raise ExploreRejected(
                    "binding", "asset_changed", f"视图 {t.qualified} 的上游已有新版本，请重新提交查询"
                )


@contextmanager
def _connector_errors(dashboard: bool) -> Iterator[None]:
    """部分连接器的初始化和物理核对直接抛驱动异常；看板只向读者交付稳定错误码。"""
    if not dashboard:
        yield
        return
    from cryptography.fernet import InvalidToken
    from pymysql.err import MySQLError

    from avelis.engines import CapabilityMissing, CredentialMissing, UnsupportedEngine

    try:
        yield
    except (CredentialMissing, CapabilityMissing, UnsupportedEngine, InvalidToken, MySQLError, OSError, ValueError):
        raise QueryError("query_failed", None, gettext("看板卡片查询失败")) from None


def execute_query(
    session: Session,
    user: User,
    sql_text: str,
    attempt: ExploreAttempt,
    *,
    limits: dict[str, int],
    timezone_for: Callable[[], str],
    timeout_for: Callable[[], int],
    before_validate: Callable[[], None] | None = None,
    authorize: Callable[[], None] | None = None,
    may_execute: Callable[[], bool] | None = None,
    expected_columns: list[str] | None = None,
    expected_binding: dict | None = None,
    dashboard: bool = False,
) -> tuple[QueryResult, dict[int, tuple[str, str, tuple[str, ...]]]] | None:
    """共用查询管线；保留已完成的阶段供调用方审计，校验后停止时返回 None。"""
    from avelis.engines import CredentialMissing, query_connector
    from avelis.observability import METRICS

    source = attempt.source = route(session, user, sql_text)
    if before_validate is not None:
        before_validate()
    max_rows = limits["max_rows"]
    validated = validate(sql_text, source.profile, resolver(session, user, source), max_rows=max_rows)
    attempt.validated = validated
    if expected_columns is not None and [c.name for c in validated.columns] != expected_columns:
        raise ExploreRejected("contract", "columns_changed", gettext("探索查询的输出列与固定时不一致"))
    if expected_binding is not None and (
        source.datasource.id != expected_binding["datasource_id"]
        or {t.asset_id for t in validated.tables} != set(expected_binding["asset_ids"])
        or {aid for t in validated.tables for aid, _ in t.upstream} != set(expected_binding["upstream_asset_ids"])
    ):
        raise ExploreRejected("binding", "binding_changed", gettext("探索查询的来源与固定时不一致"))
    if may_execute is not None and not may_execute():
        return None

    with _connector_errors(dashboard):
        try:
            connector = query_connector(session, source.datasource)
        except CredentialMissing:
            if dashboard:
                raise  # 由 _connector_errors 统一隐藏看板数据源详情。
            raise ExploreRejected(
                "binding",
                "query_credential_missing",
                gettext("数据源 {name} 未配置 {purpose} 账号", name=source.datasource.name, purpose="query"),
            ) from None
        check_timeout = timeout_for()
        if check_timeout <= 0:
            raise ExploreRejected("binding", "deadline", "接近统一截止时间，不再执行探索查询")
        live_check(connector, validated, timeout_seconds=check_timeout)
    if authorize is not None:
        authorize()
    recheck_access(session, user, validated)
    # 核对可能耗尽剩余时间；不能把 0 传给数据库，否则会解除超时限制。
    timeout = limits["timeout_seconds"] = timeout_for()
    if timeout <= 0:
        raise ExploreRejected("binding", "deadline", "接近统一截止时间，不再执行探索查询")

    attempt.sent = True
    started = time.perf_counter()
    try:
        with _connector_errors(dashboard):
            result = connector.execute_explore(
                validated.sql,
                timeout_seconds=timeout,
                max_rows=max_rows,
                mem_limit_bytes=limits["mem_limit_bytes"],
                timezone=timezone_for(),
            )
    except QueryError as exc:
        METRICS.observe_datasource_query(
            getattr(source.datasource, "kind", "unknown"), exc.code or "error", time.perf_counter() - started
        )
        raise
    METRICS.observe_datasource_query(getattr(source.datasource, "kind", "unknown"), "ok", time.perf_counter() - started)

    if authorize is not None:
        authorize()
    recheck_access(session, user, validated)
    if list(result.columns) != [c.name for c in validated.columns]:
        raise ExploreRejected("evidence", "columns_mismatch", "数据库返回的列与校验结果不一致，不交付")

    pii_lookup = {
        f"{t.qualified}.{col_lower}".casefold(): (cls, strategy, exempt)
        for t in validated.tables
        for col_lower, cls, strategy, exempt in t.pii_columns
    }
    specs: dict[int, tuple[str, str, tuple[str, ...]]] = {}
    if pii_lookup:
        for idx, column in enumerate(validated.columns):
            matched = [pii_lookup[dep.casefold()] for dep in column.deps if dep.casefold() in pii_lookup]
            if not matched:
                continue
            cls, strategy, _ = max(matched, key=lambda m: data_policy.STRATEGY_RANK.get(m[1], 0))
            common_exempt = tuple(sorted(set.intersection(*(set(m[2]) for m in matched))))
            specs[idx] = (cls, strategy, common_exempt)
    return result, specs


def run_as(
    session: Session,
    user: User,
    standard_sql: str,
    *,
    purpose: str,
    origin: str,
    max_rows: int,
    timeout_seconds: int,
    expected_columns: list[str] | None = None,
    expected_binding: dict | None = None,
    run_id: str | None = None,
    step: int | None = None,
    attempt: ExploreAttempt | None = None,
    before_validate: Callable[[], None] | None = None,
    timeout_for: Callable[[], int] | None = None,
    authorize: Callable[[], None] | None = None,
) -> ExploreRun:
    """按当前用户路由、绑定、执行与遮蔽，记录本次查询的来源与结果。分析工具另有运行预算和执行权复核。"""
    attempt = attempt or ExploreAttempt()
    limits = {"max_rows": max_rows, "mem_limit_bytes": EXPLORE_MEM_LIMIT}
    deadline = time.monotonic() + timeout_seconds

    def log(
        outcome: str,
        *,
        error: ExploreRejected | QueryError | None = None,
        result: QueryResult | None = None,
        identity: str | None = None,
    ) -> None:
        record(
            session,
            user,
            run_id,
            step=step,
            source=attempt.source,
            purpose=purpose,
            origin=origin,
            outcome=outcome,
            validated=attempt.validated,
            error=error,
            result=result,
            limits=limits,
            identity=identity,
        )

    try:
        execution = execute_query(
            session,
            user,
            standard_sql,
            attempt,
            limits=limits,
            timezone_for=lambda: get_settings().business_timezone,
            timeout_for=timeout_for or (lambda: math.ceil(deadline - time.monotonic())),
            before_validate=before_validate,
            authorize=authorize,
            expected_columns=expected_columns,
            expected_binding=expected_binding,
            dashboard=origin == "dashboard",
        )
    except ExploreRejected as exc:
        log("withheld" if attempt.sent else "rejected", error=exc)
        raise
    except QueryError as exc:
        if origin == "dashboard" and not attempt.sent:
            log("rejected", error=ExploreRejected("binding", exc.code or "query_failed", gettext("看板卡片查询失败")))
        else:
            log("failed", error=exc)
        raise

    source, validated = attempt.source, attempt.validated
    assert source is not None and validated is not None and execution is not None
    result, specs = execution
    columns = list(result.columns)
    user_roles = access.roles_of(session, user)
    rows, pii_applied = data_policy.apply_pii_masking(columns, result.rows, specs, user_roles=user_roles, for_llm=False)
    pii_column_specs = {
        columns[idx]: {
            "classification": spec[0],
            "strategy": spec[1],
            "exempt_roles": list(spec[2]),
            "masked": not bool(user_roles & set(spec[2])),
        }
        for idx, spec in specs.items()
    }
    rls_entries = _rls_entries(validated)
    meta = {
        "sql": validated.sql,
        "datasource_id": source.datasource.id,
        "query_warnings": list(getattr(result, "warnings", None) or []),
        "datasource": source.datasource.name,
        "engine": source.datasource.kind,
        "profile": validated.profile,
        "sqlglot": validated.sqlglot,
        "purpose": purpose,
        "tables": [
            {"asset_id": t.asset_id, "asset_version_id": t.asset_version_id, "qualified": t.qualified}
            for t in validated.tables
        ],
        "upstream_asset_ids": sorted({asset_id for t in validated.tables for asset_id, _ in t.upstream}),
        "units": units(validated.columns),
        "intent": {"group_by": list(getattr(validated, "group_by", []))},
        "time_column": getattr(validated, "time_column", None),
        "column_evidence": evidence(validated.columns),
        **({"pii_column_specs": pii_column_specs} if pii_column_specs else {}),
        **({"pii_masking": pii_applied} if pii_applied else {}),
        **({"rls_applied": rls_entries} if rls_entries else {}),
    }
    log("ok", result=result, identity=execution_identity(session, source.datasource))
    return ExploreRun(source, validated, columns, rows, result.truncated, meta)


def _rls_entries(validated: Validated) -> list[dict]:
    return [
        {"asset_id": t.asset_id, "qualified": t.qualified, "predicates": list(t.rls_predicates)}
        for t in validated.tables
        if t.rls_predicates
    ]


def units(columns: list[OutputColumn]) -> dict[str, dict]:
    """有效量纲只由后端按表达式推断；探索数据没有口径单位。"""
    return {c.name: {"kind": c.kind} for c in columns if c.kind != "text"}


def evidence(columns: list[OutputColumn]) -> dict[str, dict]:
    return {
        c.name: {
            "eligible": c.eligible,
            "label_ok": c.label_ok,
            "assumption": c.assumption,
            "expression": c.expression,
            "deps": c.deps,
        }
        for c in columns
    }


def execution_identity(session: Session, ds: Datasource) -> str | None:
    cred = session.scalar(
        select(DatasourceCredential).where(
            DatasourceCredential.datasource_id == ds.id, DatasourceCredential.purpose == "query"
        )
    )
    return cred.username if cred else None


def digest(result: QueryResult) -> str:
    return hashlib.sha256(
        json.dumps([result.columns, result.rows], ensure_ascii=False, default=str).encode()
    ).hexdigest()


def record(
    session: Session,
    user: User,
    run_id: str | None,
    *,
    step: int | None = None,
    source: ExploreSource | None,
    purpose: str,
    outcome: str,
    validated: Validated | None = None,
    error: ExploreRejected | QueryError | None = None,
    result: QueryResult | None = None,
    limits: dict | None = None,
    identity: str | None = None,
    channel: str = "analysis",
    origin: str | None = None,
) -> None:
    detail: dict[str, Any] = {
        "run_id": run_id,
        "step": step,
        "purpose": purpose,
        "outcome": outcome,
        "sent_to_database": outcome in ("ok", "failed") or (run_id is None and outcome == "withheld"),
    }
    if origin is not None:
        detail["origin"] = origin
    if source is not None:
        detail.update(
            datasource_id=source.datasource.id,
            engine=source.datasource.kind,
            engine_version=(source.datasource.server_identity or {}).get("version"),
            profile=f"{source.profile.engine}/{source.profile.version}",
            dialect=source.profile.dialect,
        )
    if validated is not None:
        detail.update(
            sql=validated.sql,
            sqlglot=validated.sqlglot,
            row_limit=validated.limit,
            assets=[
                {
                    "asset_id": t.asset_id,
                    "asset_version_id": t.asset_version_id,
                    "physical_id": t.physical_id,
                    "qualified": t.qualified,
                }
                for t in validated.tables
            ],
            columns=[{"name": c.name, "deps": c.deps} for c in validated.columns],
        )
        rls_entries = _rls_entries(validated)
        if rls_entries:
            detail["rls_applied"] = rls_entries
    if isinstance(error, ExploreRejected):
        detail.update(stage=error.stage, code=error.code, message=error.message)
    elif isinstance(error, QueryError):
        detail.update(code=error.code, message=error.message)
        if getattr(error, "cancel", None):
            detail["cancel"] = error.cancel  # kill_sent / already_finished / cancel_failed
        if getattr(error, "cancel_error", None):
            detail["cancel_error"] = error.cancel_error  # 取消失败时的异常类别与消息（只进审计）
    if result is not None:
        detail.update(rows=len(result.rows), truncated=result.truncated, digest=digest(result))
        if getattr(result, "warnings", None):
            detail["query_warnings"] = list(result.warnings)
    if limits:
        detail["limits"] = limits
    if identity:
        detail["execution_identity"] = identity
    if run_id is None and origin is not None:
        audit.record(
            session, user, "analysis.explore", "datasource", source.datasource.id if source else None, **detail
        )
    elif run_id is None:
        audit.record(session, user, "analysis.explore", "mcp_tool", "query_data", channel=channel, **detail)
    else:
        audit.record(session, user, "analysis.explore", "analysis_run", run_id, **detail)


__all__ = [
    "EXPLORE_MAX_SECONDS",
    "EXPLORE_MEM_LIMIT",
    "ExploreAttempt",
    "ExploreRejected",
    "ExploreRun",
    "ExploreSource",
    "evidence",
    "execute_query",
    "explore_source",
    "live_check",
    "record",
    "recheck_access",
    "resolver",
    "route",
    "run_as",
    "units",
    "validate",
]
