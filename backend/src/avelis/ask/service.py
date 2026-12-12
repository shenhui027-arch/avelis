"""问数管线：理解问题 → 检索有权访问的口径 → 处理歧义 → 检查版本、状态与新鲜度 → 编译 SQL
→ 确定性校验 → 只读执行 → 解释结果并给出依据。每一步的结论都写入 answer 记录。

后端约束（不依赖前端或提示词）：
- 受影响 / 失效的指标版本不执行，返回 blocked 并说明原因，不悄悄切换到其他口径；
- 执行前再次核对依赖指纹（计划与执行之间发生变化则拒绝）；
- 权限覆盖检索（只给模型看有权指标）、SQL（沿血缘检查来源资产所属域）、结果与缓存（键含权限范围）；
- 数据库报错如实返回，不改写成看似成功的答案。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

import sqlglot
from sqlalchemy import Text, cast, func, literal, or_, select, union_all
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified
from sqlglot import exp

from avelis import audit, cache
from avelis.analysis import attribution, measures
from avelis.analysis.dataset_projection import build_column_roles
from avelis.analysis.grounding import _unit, number
from avelis.analysis.locale_numbers import localized_display
from avelis.ask.compiler import TIME_GRAINS, ValidationFailed, compile_metric_query, distinct_values_sql, validate_sql
from avelis.ask.insights import build as build_insights
from avelis.ask.intent import (
    SHARE_CHANGE_SUFFIX,
    SHARE_SUFFIX,
    DimensionFilter,
    Intent,
    MetricCard,
    comparison_window,
    period_column,
    period_offset,
    shift_period_key,
)
from avelis.collect.service import freshness_boundary
from avelis.config import get_settings
from avelis.connectors.base import QueryError
from avelis.db import utcnow
from avelis.engines import dialect_of, engine_of, query_connector
from avelis.engines.base import LIVE_CHECK, QUERY
from avelis.governance import access, data_policy, derived
from avelis.governance.errors import GovernanceError, Invalid
from avelis.governance.metric_sql import column_ref
from avelis.governance.metrics import (
    dependency_drift,
    describe_version,
    latest_governed_version,
    metric_ai_context,
    publish_check,
    resolve_joins,
    validate_spec,
)
from avelis.i18n import Msg, current_locale, gettext, locale_context, translate
from avelis.lineage.sql import canonical_hash_of
from avelis.models import (
    Answer,
    Asset,
    ColumnVersion,
    Datasource,
    Definition,
    Domain,
    Impact,
    Job,
    LineageEdge,
    Metric,
    MetricVersion,
    ReviewTask,
    User,
)
from avelis.observability import METRICS
from avelis.retrieval_hybrid import SearchDocument, hybrid_rank, tokenize

TRACEABLE_NOTE = "可追溯 ≠ 可复现：保存了 SQL、口径与元数据版本，但不保存数据快照，历史答案不保证能按当时数据重算。"
DISCOVERY_NOTE = "元数据按轮询采集，最长延迟为一个采集间隔：未发现变更不代表没有变更。"
DIMENSION_VALUES_LIMIT = 200


def filter_alignment_restricted(session: Session | None, user: User | None, explanations: list[dict]) -> bool:
    """保存的维表说明按阅读者当前权限投影；旧说明缺少来源 id 时保守隐藏。"""
    sources = [
        item
        for item in explanations
        if item.get("method") == "dimension_table" or item.get("table") or item.get("column") or item.get("asset_id")
    ]
    if not sources:
        return False
    if session is None or user is None:
        return True
    ids = {item.get("asset_id") for item in sources}
    if any(not isinstance(asset_id, str) or not asset_id for asset_id in ids):
        return True
    if any(session.get(Asset, asset_id, populate_existing=True) is None for asset_id in ids):
        return True
    allowed = access.domain_ids(session, user)
    try:
        closure = upstream_closure(session, list(ids))
        return any(
            not access.can_read_asset(session, user, session.get(Asset, asset_id, populate_existing=True), allowed)
            for asset_id in closure
        )
    except GovernanceError:
        return True


def project_alignment_clarifications(session: Session | None, user: User | None, value: Any) -> tuple[Any, bool]:
    """仅投影返回值，不改写检查点；自由文本可能复述候选，失权时保守移除。"""
    if isinstance(value, list):
        items = [project_alignment_clarifications(session, user, item) for item in value]
        return [item for item, _ in items], any(restricted for _, restricted in items)
    if not isinstance(value, dict):
        return value, False
    projected, restricted = {}, False
    for key, item in value.items():
        projected[key], hidden = project_alignment_clarifications(session, user, item)
        restricted |= hidden
    sources = value.get("candidate_sources", {})
    hidden_values = {
        candidate
        for candidate, ids in sources.items()
        if not ids
        or filter_alignment_restricted(session, user, [{"method": "dimension_table", "asset_id": i} for i in ids])
    }
    if hidden_values:
        restricted = True
        projected["candidate_sources"] = {c: ids for c, ids in sources.items() if c not in hidden_values}
        for key in ("options", "candidates"):
            if key in projected:
                projected[key] = [c for c in projected[key] if c not in hidden_values]
    if restricted:
        # 顶层 options 是第一项的副本；不可留着未投影的旧副本。
        if projected.get("items"):
            projected["options"] = projected["items"][0].get("options", [])
        elif "candidate_sources" not in value and "options" in projected:
            projected["options"] = []
        question = gettext("请补充问题的指标与日期")
        if projected.get("items"):
            question = "\n".join(
                gettext(
                    "筛选值“{original}”需要确认（维度：{dimension}）；候选：{candidates}。",
                    original=item["original"],
                    dimension=item["dimension"],
                    candidates="、".join(item.get("options", [])),
                )
                for item in projected["items"]
            )
        for key in ("question", "summary", "message", "explanation", "reason", "answer", "notes", "errors"):
            if key in projected:
                projected[key] = (
                    question if key in {"question", "summary", "message"} else "" if key == "answer" else None
                )
    return projected, restricted


@dataclass
class Catalog:
    """当前用户可检索的口径：只含有权业务域、且进入过发布流程的指标。"""

    cards: list[MetricCard]
    versions: dict[str, tuple[Metric, MetricVersion]]


def _metric_keyword_clause(session: Session, keyword: str):
    """保持问数检索的大小写敏感、字面子串语义；JSON 只匹配数组元素，不匹配键或转义原文。"""
    postgres = session.get_bind().dialect.name == "postgresql"
    position = func.strpos if postgres else func.instr
    matches = [position(Metric.name, keyword) > 0, position(Metric.code, keyword) > 0]
    for values in (Metric.aliases, Metric.ai_context["synonyms"], Metric.ai_context["examples"]):
        elements = (
            func.jsonb_array_elements_text(values).table_valued("value").render_derived()
            if postgres
            else func.json_each(values).table_valued("value")
        )
        matches.append(select(1).select_from(elements).where(position(elements.c.value, keyword) > 0).exists())
    return or_(*matches)


FULL_SCAN_LIMIT = 2000
CANDIDATE_LIMIT = 300


def _has_similarity(session: Session) -> bool:
    if session.get_bind().dialect.name != "postgresql":
        return False
    return bool(session.scalar(select(func.to_regprocedure("similarity(text,text)").is_not(None))))


def catalog_hit_scores(session: Session, keyword: str, fields):
    """各字段分别匹配，按对象汇总。同一词元命中多个字段或多列只计一次。"""
    terms = list(dict.fromkeys(tokenize(keyword)))[:8]
    if not terms:
        return None
    with_similarity = _has_similarity(session)
    hits = []
    for field_query, expression in fields:
        score = func.similarity(expression, keyword.lower()) if with_similarity else literal(0)
        for i, term in enumerate(terms):
            pattern = "%" + term.replace("/", "//").replace("%", "/%").replace("_", "/_") + "%"
            hits.append(
                field_query.add_columns(literal(i).label("term"), score.label("score")).where(
                    expression.like(pattern, escape="/")
                )
            )
    matched = union_all(*hits).subquery()
    return (
        select(
            matched.c.object_id,
            func.count(matched.c.term.distinct()).label("hits"),
            func.max(matched.c.score).label("similarity"),
        )
        .group_by(matched.c.object_id)
        .subquery()
    )


def metric_catalog_rows(
    session: Session,
    user: User,
    *,
    keyword: str = "",
    domain_id: str | None = None,
    limit: int | None = None,
    offset: int = 0,
    published_only: bool = False,
    hybrid: bool = False,
) -> list[tuple[Metric, MetricVersion, Domain]]:
    """权限、匹配、最新治理版本和分页都由 SQL 完成；hybrid=True 时用混合检索重排可见口径。"""
    access.require_role(session, user, "analyst", "steward", "reviewer")
    latest = (
        select(MetricVersion.id)
        .where(
            MetricVersion.metric_id == Metric.id,
            MetricVersion.status.in_(("published", "affected", "retired")),
        )
        .order_by(MetricVersion.version_no.desc())
        .limit(1)
        .correlate(Metric)
        .scalar_subquery()
    )
    statement = (
        select(Metric, MetricVersion, Domain)
        .join(MetricVersion, MetricVersion.id == latest)
        .join(Domain, Domain.id == Metric.domain_id)
        .where(access.domain_visibility_clause(session, user, Metric.domain_id))
        .order_by(Metric.code, Metric.id)
    )
    if domain_id:
        statement = statement.where(Metric.domain_id == domain_id)
    if published_only:
        statement = statement.where(MetricVersion.status == "published")
    if hybrid and keyword.strip():
        probe = statement.with_only_columns(Metric.id).order_by(None).limit(FULL_SCAN_LIMIT + 1)
        if len(list(session.execute(probe))) > FULL_SCAN_LIMIT:
            by_metric = select(Metric.id.label("object_id"))
            scores = catalog_hit_scores(
                session,
                keyword,
                [
                    (by_metric, func.lower(Metric.code)),
                    (by_metric, func.lower(Metric.name)),
                    (by_metric, func.lower(cast(Metric.aliases, Text))),
                ],
            )
            if scores is None:
                return []
            statement = (
                statement.join(scores, scores.c.object_id == Metric.id)
                .order_by(None)
                .order_by(scores.c.hits.desc(), scores.c.similarity.desc(), Metric.code, Metric.id)
                .limit(CANDIDATE_LIMIT)
            )
        rows = list(session.execute(statement))
        if not rows:
            return []
        docs: list[SearchDocument] = []
        by_id: dict[str, tuple[Metric, MetricVersion, Domain]] = {}
        for metric, version, domain in rows:
            by_id[metric.id] = (metric, version, domain)
            context = metric_ai_context(metric)
            fields: list[tuple[float, str]] = [
                (3.0, metric.name),
                *((3.0, a) for a in (metric.aliases or [])),
                *((3.0, s) for s in context.get("synonyms", [])),
                *((2.0, e) for e in context.get("examples", [])),
                (1.0, metric.code),
                (1.0, version.description or ""),
            ]
            semantic_text = " ".join(
                p
                for p in (
                    metric.name,
                    *(metric.aliases or []),
                    *context.get("synonyms", []),
                    version.description or "",
                )
                if p
            )
            docs.append(SearchDocument(key=metric.id, fields=fields, semantic_text=semantic_text))
        ranked = [by_id[key] for key, score in hybrid_rank(keyword, docs) if score > 0.0]
        sliced = ranked[offset:]
        return sliced[:limit] if limit is not None else sliced
    if keyword:
        statement = statement.where(_metric_keyword_clause(session, keyword))
    if limit is not None:
        statement = statement.limit(limit)
    return list(session.execute(statement.offset(offset)))


def search_metric_catalog(
    session: Session,
    user: User,
    *,
    keyword: str = "",
    domain_id: str | None = None,
    limit: int | None = None,
    offset: int = 0,
    published_only: bool = False,
) -> list[tuple[Metric, MetricVersion, Domain]]:
    """供问数搜索使用的混合检索入口；保留域可见性与确定性平局序。"""
    return metric_catalog_rows(
        session,
        user,
        keyword=keyword,
        domain_id=domain_id,
        limit=limit,
        offset=offset,
        published_only=published_only,
        hybrid=bool(keyword and keyword.strip()),
    )


def visible_catalog(session: Session, user: User, *, with_values: bool) -> Catalog:
    settings = get_settings()
    cards, versions = [], {}
    for metric, version, domain in metric_catalog_rows(session, user):
        versions[metric.code] = (metric, version)
        cards.append(
            MetricCard(
                code=metric.code,
                name=metric.name,
                domain=domain.name,
                aliases=metric.aliases or [],
                ai_context=metric_ai_context(metric),
                dimensions=version.dimensions or [],
                dimension_values=_dimension_values(session, user, version, settings) if with_values else {},
                description=version.description,
                status=version.status,
            )
        )
    return Catalog(cards, versions)


def visible_metric(session: Session, code: str, allowed: set[str]) -> tuple[Metric | None, MetricVersion | None]:
    """单个口径的可见性，与 visible_catalog 同一规则（不建全量目录）：allowed 为用户可访问的业务域。
    指标不存在时为 (None, None)；存在但不在 allowed 中、或没有进入过发布流程的版本时，版本为 None。"""
    metric = session.scalar(select(Metric).where(Metric.code == code))
    if metric is None:
        return None, None
    if metric.domain_id not in allowed:
        return metric, None
    return metric, latest_governed_version(session, metric)


def version_sources(session: Session, version: MetricVersion) -> dict[str, Asset]:
    """一个口径版本查询时会读到的全部来源：主表与关联的右表（resolve_joins），再沿血缘向上（upstream_closure）。
    与 _fulfil 的来源权限检查是同一范围。"""
    aliases, _ = resolve_joins(session, version)
    return upstream_closure(session, [a.id for a in aliases.values()])


def start_answer(
    session: Session,
    user: User,
    question: str,
    adapter: str,
    thread_id: str | None,
    *,
    origin: str = "ask",
    origin_key: str | None = None,
) -> Answer:
    answer = Answer(
        question=question,
        asked_by=user.id,
        status="error",
        model_adapter=adapter,
        thread_id=thread_id,
        origin=origin,
        origin_key=origin_key,
    )
    session.add(answer)
    session.flush()
    return answer


def finish_answer(session: Session, user: User, answer: Answer, started: float) -> Answer:
    answer.duration_ms = int((time.monotonic() - started) * 1000)
    # JSON 字段在管线中被原地修改；显式标记，确保持久化的依据与返回给用户的一致
    for name in ("intent", "plan", "metric_version_ids", "evidence", "result", "freshness", "steps"):
        flag_modified(answer, name)
    session.flush()
    audit.record(
        session,
        user,
        "ask",
        "answer",
        answer.id,
        status=answer.status,
        error_code=answer.error_code,
        metric_version_ids=answer.metric_version_ids,
        cache_hit=answer.cache_hit,
        thread_id=answer.thread_id,
    )
    METRICS.observe_ask(answer.status, (answer.duration_ms or 0) / 1000.0)
    return answer


def fulfil(
    session: Session,
    user: User,
    intent: Intent,
    answer: Answer,
    catalog: Catalog,
    *,
    settings=None,
    execute: bool = True,
) -> None:
    """意图已由模型（或演示规则）给出：其余全部是确定性的治理、编译、校验与执行。
    单指标、无对比：整条下推为一条 SQL。多个指标、对比期、派生指标：展开为执行计划（见 _fulfil_plan）。"""
    settings = settings or get_settings()
    try:
        version = catalog.versions.get(intent.metric_code or "", (None, None))[1]
        simple = intent.is_simple and (version is None or version.kind != "derived")
        if simple:
            _fulfil(
                session, user, intent, answer, catalog.versions, settings, **({"execute": False} if not execute else {})
            )
        else:
            _fulfil_plan(
                session, user, intent, answer, catalog, settings, **({"execute": False} if not execute else {})
            )
        if answer.status == "answered":
            requested = (
                [catalog.versions[intent.metric_code]]
                if simple
                else [catalog.versions[code] for code in intent.metric_codes]
            )
            answer.result = _result_contract(answer.result, intent, requested, value_column="value" if simple else None)
    except GovernanceError as exc:
        answer.status = "error"
        answer.message = translate(exc.message)
        answer.error_code = "governance"


def _check_version(session: Session, user: User, metric: Metric, version: MetricVersion, answer: Answer) -> bool:
    """基础查询与派生计划共用版本状态和锁定依赖检查，不用另一版本替代失效依赖。"""
    answer.evidence["metric_version"] = _version_evidence(session, metric, version)
    if version.status != "published":
        answer.status = "blocked"
        answer.error_code = f"metric_{version.status}"
        answer.message = _blocked_message(session, metric, version, user)
        return False
    drift = dependency_drift(session, version)
    if drift:
        answer.status = "blocked"
        answer.error_code = "dependency_drift"
        cols = "、".join(f"{d['qualified']}.{d['column']}" for d in drift)
        answer.message = gettext(
            "指标“{metric}”V{version} 的依赖 {columns} 与发布时不一致，已停止使用该口径，等待重新采集与复核",
            metric=metric.name,
            version=version.version_no,
            columns=cols,
        )
        answer.evidence["drift"] = drift
        return False
    return True


def _fulfil(
    session: Session,
    user: User,
    intent: Intent,
    answer: Answer,
    versions: dict[str, tuple[Metric, MetricVersion]],
    settings,
    *,
    execute: bool = True,
) -> None:
    answer.intent = intent.model_dump(mode="json")
    if intent.metric_code not in versions:
        answer.status = "denied"
        answer.message = gettext("意图引用了不可见或不存在的指标，已拒绝")
        answer.error_code = "invalid_intent"
        return
    metric, version = versions[intent.metric_code]
    answer.metric_version_ids = [version.id]
    allowed_dims = {d["name"] for d in version.dimensions or []}
    bad = [d for d in [*intent.group_by, *(f.dimension for f in intent.filters)] if d not in allowed_dims]
    if bad:
        answer.status = "denied"
        answer.error_code = "invalid_intent"
        answer.message = gettext("维度 {dimensions} 不在指标允许的维度中", dimensions="、".join(bad))
        return
    if intent.start_date and intent.end_date and intent.start_date > intent.end_date:
        answer.status = "clarify"
        answer.message = gettext("开始日期晚于结束日期")
        return

    # 版本与状态：两条状态线都要满足
    version_info = describe_version(session, version)
    if not _check_version(session, user, metric, version, answer):
        return

    resolved = validate_spec(session, version)
    aliases, steps = resolved["aliases"], resolved["steps"]
    from avelis.governance.joins import effectively_approved

    for step in steps:
        if not effectively_approved(session, step["path"]):
            answer.status = "blocked"
            answer.error_code = "join_path_not_approved"
            answer.message = gettext(
                "关联路径 {code} 当前为 {status}，不能用于问数", code=step["path"].code, status=step["path"].status
            )
            return
    if steps:
        # 关联基数按当前粒度重新判定：粒度被证伪、键变化后，发布时的 N:1 依据可能已不成立
        fan_out = publish_check(session, version, user)["fan_out"]
        if fan_out:
            answer.status = "blocked"
            answer.error_code = "fan_out"
            answer.message = gettext(
                "关联会放大度量，已停止执行：{reasons}", reasons="；".join(translate(item) for item in fan_out)
            )
            return

    # 权限：查询会读到的全部来源（含视图背后的表）都必须可见
    closure = upstream_closure(session, [a.id for a in aliases.values()])
    allowed = access.domain_ids(session, user)
    denied = [a for a in closure.values() if not access.can_read_asset(session, user, a, allowed)]
    if denied:
        answer.status = "denied"
        answer.error_code = "permission"
        unassigned = gettext("（未归属业务域）")
        sources = sorted(
            f"{a.catalog_name}.{a.db_name}.{a.name}{unassigned if a.domain_id is None else ''}" for a in denied
        )
        answer.message = gettext("没有权限读取查询涉及的来源：{sources}", sources="、".join(sources))
        return

    # 视图上游 RLS 防绕过：若视图本身未配 RLS 而其上游表启用了针对当前用户的 RLS，拒绝通过视图查询
    for alias_asset in aliases.values():
        if alias_asset.kind != "view":
            continue
        if data_policy.active_rls_predicates_for_user(session, user, alias_asset.id):
            continue
        view_up = upstream_closure(session, [alias_asset.id])
        view_up.pop(alias_asset.id, None)
        if any(data_policy.active_rls_predicates_for_user(session, user, up.id) for up in view_up.values()):
            answer.status = "blocked"
            answer.error_code = "rls_upstream_view"
            answer.message = gettext(
                "视图 {view} 的上游表启用了行级权限，暂不支持通过视图查询",
                view=f"{alias_asset.catalog_name}.{alias_asset.db_name}.{alias_asset.name}",
            )
            return

    pre_agg_aliases = {s["alias"] for s in steps if s.get("pre_aggregate")}
    rls_predicates: list[exp.Expression] = []
    pre_agg_rls: dict[str, list[exp.Expression]] = {}
    rls_by_asset: dict[str, list[str]] = {}
    rls_applied: list[dict[str, Any]] = []
    for alias_name, alias_asset in sorted(aliases.items()):
        preds = data_policy.active_rls_predicates_for_user(session, user, alias_asset.id)
        if not preds:
            continue
        rls_by_asset[alias_asset.id] = preds
        rls_applied.append(
            {
                "asset_id": alias_asset.id,
                "qualified": f"{alias_asset.catalog_name}.{alias_asset.db_name}.{alias_asset.name}",
                "predicates": preds,
            }
        )
        target_alias = "x" if alias_name in pre_agg_aliases else alias_name
        bound_preds = [
            data_policy.bind_rls_predicate(p, table_alias=target_alias, user_id=user.id, username=user.username)
            for p in preds
        ]
        if alias_name in pre_agg_aliases:
            pre_agg_rls[alias_name] = bound_preds
        else:
            rls_predicates.extend(bound_preds)
    if rls_applied:
        answer.evidence["rls_applied"] = rls_applied

    base = aliases["b"]
    ds = session.get(Datasource, base.datasource_id)
    dialect = dialect_of(ds)
    time_alias, time_col = column_ref(version.time_column, dialect=dialect.name, label="时间字段", aliases=set(aliases))
    time_type = _column_type(session, aliases[time_alias], time_col)
    time_aggregation = getattr(version, "time_aggregation", None) or "sum"
    data_grain = getattr(version, "data_grain", None) or "day"
    # 存量先取完整的时间桶，排名和用户限行必须在跨时间合成后执行。
    query_intent = intent.model_copy(update={"order": None, "limit": None}) if time_aggregation != "sum" else intent
    compiled = compile_metric_query(
        version=version,
        aliases=aliases,
        steps=steps,
        intent=query_intent,
        max_rows=settings.query_max_rows,
        time_type=time_type,
        dialect=dialect,
        reserved_names=(metric.name, "value"),
        rls_predicates=rls_predicates,
        pre_agg_rls=pre_agg_rls or None,
        **({"bucket_grain": data_grain} if time_aggregation != "sum" else {}),
    )
    answer.sql = compiled.sql
    answer.plan = {
        **compiled.plan,
        "metric_version_id": version.id,
        "dependency_fingerprint": version.dependency_fingerprint,
    }
    answer.evidence["time_aggregation"] = {
        "method": time_aggregation,
        "data_grain": data_grain,
        "output_grain": intent.time_grain,
        "note": {
            "sum": gettext("沿用口径表达式跨时间汇总"),
            "last": gettext("每个输出期间取全局最后一个有数据的桶，成员缺失为未知"),
            "avg": gettext("每个成员按有数据的桶计算均值，空桶不补零"),
        }[time_aggregation],
    }
    schema = {f"{a.catalog_name}.{a.db_name}.{a.name}": set(_columns(session, a)) for a in aliases.values()}
    try:
        validate_sql(
            compiled.sql,
            dialect=dialect,
            allowed_tables=set(compiled.tables),
            schema=schema,
            max_rows=settings.query_max_rows,
        )
    except ValidationFailed as exc:
        answer.status = "denied"
        answer.error_code = "validation"
        answer.message = gettext("SQL 校验未通过：{reasons}", reasons="；".join(exc.reasons))
        return

    if not execute:
        # 外部客户端禁发数据时仍走相同治理、编译与 SQL 校验；不读取缓存、鲜度或业务数据。
        answer.status = "compiled"
        answer.message = gettext("数据外发已关闭，仅提供口径定义与编译后的查询说明")
        return

    connector = query_connector(session, ds)
    # 元数据过期：轮询采集之间库侧可能已变。执行（含使用缓存）前核对来源对象，与上次采集不一致就停下并触发采集
    stale = _live_check(session, ds, connector, closure.values(), resolved["dependency"], settings)
    if stale:
        answer.status = "blocked"
        answer.error_code = "metadata_stale"
        answer.message = gettext(
            "来源结构在上次采集之后已变化，未执行；已为该数据源排队重新采集，采集完成后再问：{reasons}",
            reasons="；".join(s["summary"] for s in stale),
        )
        answer.evidence["live_check"] = stale
        return
    internal = [(a.db_name, a.name) for a in closure.values() if a.datasource_id == ds.id and a.kind == "table"]
    freshness = {
        "tables": connector.freshness(internal),
        **{k: _iso(v) for k, v in freshness_boundary(session, ds.id).items()},
        "note": gettext(DISCOVERY_NOTE),
    }
    answer.freshness = freshness
    answer.evidence.update(
        {
            "sources": [_asset_evidence(session, a) for a in closure.values()],
            "lineage": _lineage_evidence(session, version),
            "limits": {
                "query_timeout_seconds": settings.query_timeout_seconds,
                "query_mem_limit_bytes": settings.query_mem_limit_bytes,
                "max_rows": settings.query_max_rows,
                "account": gettext("只读账号（query 凭据）"),
            },
            "traceability": gettext(TRACEABLE_NOTE),
            "version_detail": {
                k: version_info.get(k)
                for k in (
                    "expression",
                    "time_column",
                    "timezone",
                    "filters",
                    "dimensions",
                    "grain",
                    "joins",
                    "time_format",
                    "data_grain",
                    "time_aggregation",
                    "value_kind",
                    "polarity",
                )
            },
        }
    )

    col_policies = data_policy.column_policies_for_assets(session, [a.id for a in closure.values()])
    user_roles = access.roles_of(session, user)
    rls_sig = data_policy.rls_signature(rls_by_asset, user=user)
    pii_sig = data_policy.pii_signature(col_policies, user_roles)

    key = cache.answer_cache_key(
        {
            "sql": compiled.sql,
            "version": version.id,
            "deps": version.dependency_fingerprint,
            "assets": sorted((a.id, a.current_version_id) for a in closure.values()),
            "scope": sorted(allowed),
            "rls": rls_sig,
            "pii": pii_sig,
            "freshness": freshness.get("tables"),
            "locale": current_locale(),
            **(
                {"time_aggregation": time_aggregation, "order": intent.order, "limit": intent.limit}
                if time_aggregation != "sum"
                else {}
            ),
        }
    )
    cached = _cache_get(key)
    if cached is not None:
        answer.status = "answered"
        answer.result = cached["result"]
        answer.executed_at = utcnow()
        answer.cache_hit = True
        answer.evidence["cache"] = {
            "hit": True,
            "original_answer_id": cached.get("answer_id"),
            "original_executed_at": cached.get("executed_at"),
        }
        if cached.get("pii_masking"):
            answer.evidence["pii_masking"] = cached["pii_masking"]
        if cached.get("pii_column_specs"):
            answer.evidence["pii_column_specs"] = cached["pii_column_specs"]
        if cached.get("query_warnings"):
            answer.evidence["query_warnings"] = cached["query_warnings"]
        answer.message = _explain(metric, version, intent, answer.result)
        return

    # 执行前最后一次核对：计划绑定的版本不能在此期间变化
    session.refresh(version)
    if version.status != "published" or dependency_drift(session, version):
        answer.status = "blocked"
        answer.error_code = "version_changed"
        answer.message = gettext("生成计划后指标版本或其依赖发生变化，已停止执行，请重试")
        return
    query_started = time.perf_counter()
    try:
        result = connector.execute_select(
            compiled.sql,
            timeout_seconds=settings.query_timeout_seconds,
            mem_limit_bytes=settings.query_mem_limit_bytes,
            max_rows=settings.query_max_rows,
            timezone=version.timezone,
        )
        METRICS.observe_datasource_query(getattr(ds, "kind", "unknown"), "ok", time.perf_counter() - query_started)
    except QueryError as exc:
        METRICS.observe_datasource_query(
            getattr(ds, "kind", "unknown"), exc.code or "error", time.perf_counter() - query_started
        )
        answer.status = "error"
        answer.error_code = f"db_{exc.code}"
        label = {
            "timeout": gettext("查询超时"),
            "permission": gettext("数据库拒绝访问"),
            "invalid_object": gettext("对象或列无法解析"),
        }.get(exc.code, gettext("数据库执行错误"))
        answer.message = gettext(
            "{label}（数据库错误 {errno}）：{error}", label=label, errno=exc.db_errno, error=exc.message
        )
        answer.executed_at = utcnow()
        return
    answer.executed_at = utcnow()
    columns, rows = result.columns, result.rows
    truncated = result.truncated
    if time_aggregation != "sum":
        columns, rows = _aggregate_time_rows(
            columns,
            rows,
            bucket_column=compiled.plan["bucket_column"],
            method=time_aggregation,
            time_grain=intent.time_grain,
        )
        rows = _sort_time_rows(rows, intent)
        truncated = truncated or len(result.rows) >= settings.query_max_rows
    if getattr(result, "warnings", None):
        answer.evidence["query_warnings"] = result.warnings

    dims_map = {d["name"]: d for d in version.dimensions or []}
    col_policy_specs: dict[int, tuple[str, str, tuple[str, ...]]] = {}
    for idx, col_label in enumerate(columns):
        dim_spec = dims_map.get(col_label)
        if not dim_spec:
            continue
        ref = dim_spec.get("column", "")
        d_alias, d_col = ref.split(".", 1) if "." in ref else ("b", ref)
        dim_asset = aliases.get(d_alias)
        if dim_asset is None:
            continue
        pol = col_policies.get((dim_asset.id, d_col.casefold()))
        if pol and pol.masking_strategy != "none":
            col_policy_specs[idx] = (pol.classification, pol.masking_strategy, tuple(pol.exempt_roles or []))

    raw_rows = [[_jsonable(v) for v in row] for row in rows]
    masked_rows, pii_applied = data_policy.apply_pii_masking(
        columns,
        raw_rows,
        col_policy_specs,
        user_roles=user_roles,
        for_llm=False,
    )
    if pii_applied:
        answer.evidence["pii_masking"] = pii_applied
    pii_column_specs = {
        columns[idx]: {
            "classification": spec[0],
            "strategy": spec[1],
            "exempt_roles": list(spec[2]),
            "masked": not bool(user_roles & set(spec[2])),
        }
        for idx, spec in col_policy_specs.items()
    }
    if pii_column_specs:
        answer.evidence["pii_column_specs"] = pii_column_specs

    answer.result = {
        "columns": columns,
        "rows": masked_rows,
        "row_count": len(masked_rows),
        "truncated": truncated,
        "column_docs": _dimension_docs(session, user, version, aliases, intent.group_by),
    }
    answer.status = "answered"
    answer.evidence["cache"] = {"hit": False}
    answer.message = _explain(metric, version, intent, answer.result)
    _cache_put(
        key,
        {
            "result": answer.result,
            "answer_id": answer.id,
            "executed_at": answer.executed_at.isoformat(),
            "query_warnings": answer.evidence.get("query_warnings", []),
            "pii_masking": pii_applied,
            "pii_column_specs": pii_column_specs,
        },
        settings.answer_cache_seconds,
        [f"metric_version:{version.id}"],
    )


def _upstream_columns(session: Session, dependency: list[dict[str, Any]]) -> dict[str, set[str]]:
    """口径依赖的列沿已解析的血缘向上展开：资产 → 实际影响结果的列（含过滤、关联、分组等影响条件的来源列）。"""
    out: dict[str, set[str]] = {}
    stack = [(d["asset_id"], d["column"]) for d in dependency]
    while stack:
        asset_id, column = stack.pop()
        if column in out.setdefault(asset_id, set()):
            continue
        out[asset_id].add(column)
        asset = session.get(Asset, asset_id)
        if asset is None or not asset.current_version_id:
            continue
        for edge in session.scalars(
            select(LineageEdge).where(
                LineageEdge.target_asset_id == asset_id,
                LineageEdge.status == "active",
                LineageEdge.origin.in_(("parsed", "manual")),
                LineageEdge.target_asset_version_id == asset.current_version_id,
                or_(LineageEdge.target_column == column, LineageEdge.target_column.is_(None)),
            )
        ):
            if edge.source_asset_id and edge.source_column:
                stack.append((edge.source_asset_id, edge.source_column))
    return out


def _live_check(
    session: Session, ds: Datasource, connector, assets, dependency: list[dict[str, Any]], settings
) -> list[dict[str, Any]]:
    """用只读账号读取来源对象当前的列与视图定义，与当前资产版本比较，返回不一致的对象。
    - 只看口径实际依赖的列（沿血缘展开）：无关列的增删不拦截；视图定义变化总是拦截。
    - 只核对本数据源内部 Catalog 的表与视图；他库经外部表的变化由那个数据源的采集发现。
    - 发现不一致时为该数据源排队一次采集（已有待办则不重复）。"""
    engine = engine_of(ds)
    if not settings.ask_live_check or not engine.supports(LIVE_CHECK):
        return []
    dialect = dialect_of(ds)
    targets = [
        a
        for a in assets
        if a.datasource_id == ds.id
        and a.catalog_name == dialect.default_catalog
        and a.kind in ("table", "view")
        and a.current_version_id
    ]
    if not targets:
        return []
    relevant = _upstream_columns(session, dependency)
    try:
        live = connector.describe_objects([(a.db_name, a.name) for a in targets])
    except QueryError:
        return []  # 核对失败不阻止问数：执行时数据库会如实报错
    stale = []
    for a in targets:
        now = live.get((a.db_name, a.name))
        if now is None:
            continue
        cols = [
            [c.name, c.data_type]
            for c in session.scalars(
                select(ColumnVersion)
                .where(ColumnVersion.asset_version_id == a.current_version_id)
                .order_by(ColumnVersion.ordinal)
            )
        ]
        problems = []
        if not now["columns"]:
            problems.append(gettext("对象已不存在"))
        elif a.physical_id and now.get("physical_id") and now["physical_id"] != a.physical_id:
            problems.append(gettext("对象已被删除后同名重建"))
        elif now["columns"] != cols:
            before, after = {c[0]: c[1] for c in cols}, {c[0]: c[1] for c in now["columns"]}
            used = relevant.get(a.id) or set(before)
            problems += [gettext("列 {column} 已删除", column=n) for n in before if n in used and n not in after]
            problems += [
                gettext("列 {column} 类型 {before} → {after}", column=n, before=before[n], after=after[n])
                for n in before
                if n in used and n in after and before[n] != after[n]
            ]
        if a.kind == "view" and now["columns"]:
            stored = session.scalar(
                select(Definition.canonical_hash).where(Definition.asset_version_id == a.current_version_id)
            )
            current = canonical_hash_of(now["definition"], dialect)[1] if now["definition"] else None
            if current != stored:
                problems.append(gettext("视图定义已变化"))
        if problems:
            stale.append(
                {
                    "asset_id": a.id,
                    "qualified": f"{a.catalog_name}.{a.db_name}.{a.name}",
                    "problems": problems,
                    "summary": f"{a.db_name}.{a.name}（{'、'.join(problems)}）",
                }
            )
    if stale:
        from avelis import jobs  # 避免循环导入

        pending = session.scalar(
            select(Job.id)
            .where(
                Job.kind == "collect",
                Job.status.in_(("queued", "running")),
                Job.payload["datasource_id"].as_string() == ds.id,
            )
            .limit(1)
        )
        if pending is None:
            jobs.enqueue("collect", {"datasource_id": ds.id, "trigger": "live_check"}, None)
    return stale


def _cache_get(key: str):
    try:
        return cache.cache_get(key)
    except Exception:  # Redis 不可用只影响性能
        return None


def _cache_put(key: str, value: dict, ttl: int, tags: list[str]) -> None:
    try:
        cache.cache_put(key, value, ttl, tags)
    except Exception:
        pass


def _dimension_docs(
    session: Session, user: User, version: MetricVersion, aliases: dict[str, Asset], names: list[str]
) -> dict[str, dict[str, Any]]:
    """结果中各维度列的数据库注释（原样列名 + 注释状态）。Avelis 不另起显示名：注释缺失就如实标出，
    推动数据库侧补齐（见 governance/column_docs.py）。"""
    from avelis.governance.column_docs import column_doc, visible_to

    can_see = visible_to(session, user)
    dims = {d["name"]: d for d in version.dimensions or []}
    out = {}
    for name in names:
        ref = dims.get(name, {}).get("column", "")
        alias, column = ref.split(".", 1) if "." in ref else ("b", ref)
        asset = aliases.get(alias)
        if asset is not None and column:
            out[name] = column_doc(session, asset, column, can_see=can_see)
    return out


PERIOD_LABEL = {
    "current": "本期",
    "previous_period": "上一期",
    "previous_year": "去年同期",
    "previous_calendar": "上一自然期",
    "custom": "对比期",
}
SHARE_BASE_LABEL = "占比基数"  # SQL 分段标题与执行计划里占比分母子查询的标记


@dataclass(frozen=True)
class Subquery:
    """执行计划中的一条子查询规格（ADR 0032）。period：current 或对比方式；share_base：占比分母。"""

    period: str
    share_base: bool
    start: date
    end: date
    group_by: tuple[str, ...]
    filters: tuple[DimensionFilter, ...]


def plan_subqueries(intent: Intent) -> list[Subquery]:
    """展开一次问数需要的子查询（每个基础指标版本各执行一遍）：
    1. 本期：意图的窗口、分组与筛选；
    2. 对比期（有 compare 时）：comparison_window(intent) 的窗口，分组与筛选同本期；
    3. 占比分母（有 share_by 时，本期与对比期各一条）：窗口同所属期间，分组与筛选都去掉 share_by 中的维度。
    顺序固定为：本期、对比期、本期分母、对比期分母。时间分组（time_grain）沿用到每一条。"""
    windows = [("current", intent.start_date, intent.end_date)]
    if intent.compare:
        windows.append((intent.compare, *comparison_window(intent)))
    subs = [Subquery(p, False, start, end, tuple(intent.group_by), tuple(intent.filters)) for p, start, end in windows]
    if intent.share_by:
        groups = tuple(d for d in intent.group_by if d not in intent.share_by)
        filters = tuple(f for f in intent.filters if f.dimension not in intent.share_by)
        subs.extend(Subquery(p, True, start, end, groups, filters) for p, start, end in windows)
    return subs


def share_parent_key(key: tuple, intent: Intent) -> tuple:
    """结果行键（有时间分组时第一个是期间，其后按 group_by 顺序）投影为占比分母的行键：
    保留期间与不在 share_by 里的维度，顺序与分母子查询的分组一致。"""
    first = int(bool(intent.time_grain))
    return key[:first] + tuple(v for d, v in zip(intent.group_by, key[first:]) if d not in intent.share_by)


def comparison_key(key: tuple, intent: Intent, *, forward: bool = False) -> tuple:
    """本期行键对应的对比期行键：有时间分组且有对比时，期间按 period_offset 向过去平移（shift_period_key），
    其余位置不变；没有时间分组时原样返回。forward 时返回本期候选键，按日时限制在本期窗口内。"""
    if not intent.time_grain or not intent.compare:
        return key
    offset = period_offset(
        intent.time_grain, intent.compare, intent.start_date, intent.end_date, intent.compare_start, intent.compare_end
    )
    period = shift_period_key(key[0], intent.time_grain, offset, forward=forward)
    if forward and intent.time_grain == "day" and period != key[0] and intent.start_date and intent.end_date:
        # 上年 2 月 28 日优先配本期同日。如果窗口从闰日开始，候选日改为 2 月 29 日。
        period = min(max(period, intent.start_date.isoformat()), intent.end_date.isoformat())
    return (period, *key[1:])


def _result_contract(
    result: dict, intent: Intent, requested: list[tuple[Metric, MetricVersion]], *, value_column: str | None = None
) -> dict:
    """用执行时锁定的口径补齐展示契约；返回副本，避免修改缓存保存的结果。"""
    columns = result.get("columns") or []
    period_label = PERIOD_LABEL.get(intent.compare)
    metrics = {metric.name: version for metric, version in requested}
    if value_column is not None:
        metric, version = requested[0]
        # 单指标 SQL 的结果别名固定为 value，按编译契约映射，不从列名或值推断。
        units = measures.governed_units(columns, {value_column: version}, None)
        directions = measures.governed_polarity([metric.name], {metric.name: version}, period_label)
        polarity = (
            {value_column: directions[metric.name]} if value_column in columns and metric.name in directions else {}
        )
        labels = {value_column: metric.name}
    else:
        units = measures.governed_units(columns, metrics, period_label)
        polarity = measures.governed_polarity(columns, metrics, period_label)
        labels = {
            column: metric.name
            for metric, version in requested
            for column in measures.governed_units(columns, {metric.name: version}, period_label)
        }
    dimension_labels = {}
    for _, version in requested:
        for dimension in version.dimensions or []:
            dimension_labels.setdefault(dimension["name"], dimension.get("label") or dimension["name"])
    # 编译器与计划组装都将显式时间分组列放在首列，其名称可能因重名而改变。
    meta = {
        "units": units,
        "intent": intent.model_dump(mode="json"),
        "time_column": columns[0] if intent.time_grain and columns else None,
        "dimension_labels": dimension_labels,
        "measure_labels": labels,
    }
    roles = build_column_roles(columns, meta)
    # 占比维度只用于筛选（某个成员占整体）时不在结果列里，单独给出显示名供答案标签使用
    share_labels = {d: dimension_labels.get(d, d) for d in intent.share_by if d not in columns}
    time_aggregations = {
        column: getattr(version, "time_aggregation", None) or "sum"
        for column, version in ({value_column: requested[0][1]} if value_column is not None else metrics).items()
        if column in columns
    }
    return {
        **result,
        "units": units,
        "polarity": polarity,
        "column_roles": roles,
        **({"share_labels": share_labels} if share_labels else {}),
        "time_aggregations": time_aggregations,
        "insights": build_insights(
            columns,
            result.get("rows") or [],
            roles,
            units,
            polarity,
            time_aggregations=time_aggregations,
            truncated=result.get("truncated", False),
        ),
    }


def _scratch(answer: Answer, user: User) -> Answer:
    """子查询用的临时答案对象（不入库）：沿用完整的单指标治理管线，只取它的结论与结果。"""
    return Answer(
        question=answer.question,
        asked_by=user.id,
        status="error",
        model_adapter=answer.model_adapter,
        intent={},
        plan={},
        evidence={},
        result={},
        metric_version_ids=[],
        freshness={},
        steps=[],
        cache_hit=False,
    )


def _decimal(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def _aggregate_time_rows(
    columns: list[str], rows: list[list[Any]], *, bucket_column: str, method: str, time_grain: str | None
) -> tuple[list[str], list[list[Any]]]:
    """每个输出期间独立合成；期末桶由该期间所有成员共同确定，不用成员自己的最后一期补齐。"""
    bucket_index = columns.index(bucket_column)
    keys: dict[tuple, dict[Any, Decimal | None]] = {}
    last_buckets: dict[Any, Any] = {}
    for row in rows:
        bucket = row[bucket_index]
        key = tuple(row[:bucket_index] + row[bucket_index + 1 : -1])
        output_period = key[0] if time_grain else None
        keys.setdefault(key, {})[bucket] = _decimal(row[-1])
        if output_period not in last_buckets or bucket > last_buckets[output_period]:
            last_buckets[output_period] = bucket
    out = []
    for key, buckets in keys.items():
        if method == "last":
            value = buckets.get(last_buckets[key[0] if time_grain else None])
        else:
            values = [v for v in buckets.values() if v is not None]
            value = sum(values, Decimal(0)) / len(values) if values else None
        out.append([*key, value])
    output_columns = columns[:bucket_index] + columns[bucket_index + 1 :]
    if not rows and len(output_columns) == 1:
        out = [[None]]
    return output_columns, out


def _sort_time_rows(rows: list[list[Any]], intent: Intent) -> list[list[Any]]:
    if intent.order:
        present = [row for row in rows if row[-1] is not None]
        present.sort(key=lambda row: row[-1], reverse=intent.order == "desc")
        rows = present + [row for row in rows if row[-1] is None]
    if intent.limit:
        rows = rows[: intent.limit]
    return rows


def _fulfil_plan(
    session: Session,
    user: User,
    intent: Intent,
    answer: Answer,
    catalog: Catalog,
    settings,
    *,
    execute: bool = True,
) -> None:
    """执行计划：把问题展开为若干“指标 × 时间段”的子查询，每个子查询都经过完整的单指标治理管线
    （两条状态线、来源权限、执行前核对、只读执行）。任何一个没有通过，整个答案就按它的原因拦截或报错；
    全部通过后在后端按维度键对齐，计算派生公式与对比列，最后排序、取前 N。模型只给出意图，不参与计算。"""
    answer.intent = intent.model_dump(mode="json")
    unknown = [c for c in intent.metric_codes if c not in catalog.versions]
    if not intent.metric_codes or unknown:
        answer.status, answer.error_code = "denied", "invalid_intent"
        answer.message = gettext("意图引用了不可见或不存在的指标，已拒绝")
        return
    if intent.start_date is None or intent.end_date is None or intent.start_date > intent.end_date:
        answer.status, answer.message = "clarify", gettext("请指定有效的日期或日期范围")
        return

    requested = [(code, *catalog.versions[code]) for code in intent.metric_codes]
    runs: dict[tuple[str, str], tuple[Metric, MetricVersion]] = {}
    trees = {}
    formulas = {}
    non_additive = []
    allowed = access.domain_ids(session, user)
    for code, metric, version in requested:
        if version.kind == "derived" and version.id not in answer.metric_version_ids:
            answer.metric_version_ids = [*answer.metric_version_ids, version.id]
        data_grain = getattr(version, "data_grain", None) or "day"
        if intent.time_grain and (
            data_grain not in TIME_GRAINS or TIME_GRAINS.index(intent.time_grain) < TIME_GRAINS.index(data_grain)
        ):
            raise Invalid(
                Msg(
                    "时间分组粒度 {grain} 不能比指标“{metric}”的数据粒度 {data_grain} 更细",
                    grain=intent.time_grain,
                    metric=metric.name,
                    data_grain=data_grain,
                )
            )
        tree = derived.DerivedExpansion(leaves=[(metric, version)])
        if version.kind == "derived":
            if not _check_version(session, user, metric, version, answer):
                return
            try:
                tree = derived.expand(session, version, metric)
            except Invalid as exc:
                answer.status, answer.error_code = "denied", "invalid_intent"
                answer.message = translate(exc.message)
                return
            for cm, _ in (*tree.nodes, *tree.leaves):
                if cm.domain_id not in allowed:
                    answer.status, answer.error_code = "denied", "permission"
                    answer.message = gettext(
                        "派生指标“{metric}”的组成指标 {component} 不在你可访问的业务域",
                        metric=metric.name,
                        component=cm.name,
                    )
                    return
        if intent.share_by:
            if measures.metric_kind(version) == "ratio":
                answer.status, answer.error_code = "denied", "invalid_intent"
                answer.message = gettext(
                    "指标“{metric}”是比率，占比没有意义；可以分别查看分子、分母的占比", metric=metric.name
                )
                return
            if not (
                all(derived.linear(v.expression) for _, v in tree.nodes)
                and all(
                    measures.metric_unit(v)["kind"] in {"level", "count"} and attribution.base_additive(v.expression)[0]
                    for _, v in tree.leaves
                )
            ):
                non_additive.append(metric.name)
        for cm, cv in tree.nodes:
            formulas.setdefault(
                cm.code, {"metric_code": cm.code, "formula": cv.expression, "components": cv.components}
            )
            if cv.id not in answer.metric_version_ids:
                answer.metric_version_ids = [*answer.metric_version_ids, cv.id]
        trees[code] = tree
        for cm, cv in tree.leaves:
            runs[(cm.id, cv.id)] = (cm, cv)

    used = {d for d in [*intent.group_by, *(f.dimension for f in intent.filters)]}
    for metric, version in runs.values():
        missing = used - {d["name"] for d in version.dimensions or []}
        if missing:
            answer.status, answer.error_code = "denied", "invalid_intent"
            answer.message = gettext(
                "维度 {dimensions} 不是指标“{metric}”开放的维度，不能一起过滤或分组",
                dimensions="、".join(sorted(missing)),
                metric=metric.name,
            )
            return

    values: dict[tuple[str, str, str, bool], dict[tuple, Decimal | None]] = {}
    keys: dict[tuple, None] = {}
    plan, sqls, sources, lineage = [], [], {}, []
    truncated, cache_hits = False, []
    for spec in plan_subqueries(intent):
        label, start, end = spec.period, spec.start, spec.end
        period_name = PERIOD_LABEL[label] + (f"·{SHARE_BASE_LABEL}" if spec.share_base else "")
        for (metric_id, version_id), (metric, version) in runs.items():
            code = metric.code
            if version_id not in answer.metric_version_ids:
                answer.metric_version_ids = [*answer.metric_version_ids, version_id]
            sub = _scratch(answer, user)
            sub_intent = Intent(
                metric_code=code,
                start_date=start,
                end_date=end,
                filters=list(spec.filters),
                group_by=list(spec.group_by),
                time_grain=intent.time_grain,
            )
            _fulfil(
                session,
                user,
                sub_intent,
                sub,
                {code: (metric, version)},
                settings,
                **({"execute": False} if not execute else {}),
            )
            plan.append(
                {
                    "metric_code": code,
                    "metric_version_id": version.id,
                    "period": label,
                    "share_base": spec.share_base,
                    "range": [str(start), str(end)],
                    "status": sub.status,
                    "error_code": sub.error_code,
                    "cache_hit": sub.cache_hit,
                    "time_aggregation": sub.evidence.get("time_aggregation"),
                    "query_warnings": sub.evidence.get("query_warnings", []),
                }
            )
            if sub.sql:
                head = f"-- {metric.name} V{version.version_no} · {period_name} {start} ~ {end}"
                sqls.append(head + chr(10) + sub.sql)
            if sub.status != ("answered" if execute else "compiled"):
                answer.status, answer.error_code = sub.status, sub.error_code
                answer.message = gettext(
                    "{metric}（{period}）：{message}",
                    metric=metric.name,
                    period=gettext(PERIOD_LABEL[label]) + (f"·{gettext(SHARE_BASE_LABEL)}" if spec.share_base else ""),
                    message=sub.message,
                )
                answer.sql = (chr(10) * 2).join(sqls) or None
                answer.evidence = {**sub.evidence, "plan": plan}
                return
            if not execute:
                continue
            rows = {tuple(r[:-1]): _decimal(r[-1]) for r in sub.result.get("rows", [])}
            values[(metric_id, version_id, label, spec.share_base)] = rows
            if not spec.share_base:
                for k in rows:
                    mapped = k if label == "current" else comparison_key(k, intent, forward=True)
                    # 跨闰日或月末可能无法往返。只补入本期确实会用到的对比行。
                    if intent.time_grain == "day" and mapped != k and comparison_key(mapped, intent) != k:
                        continue
                    keys.setdefault(mapped, None)
            truncated = truncated or bool(sub.result.get("truncated"))
            cache_hits.append(sub.cache_hit)
            for s in sub.evidence.get("sources", []):
                sources.setdefault(s.get("qualified"), s)
            lineage += sub.evidence.get("lineage", [])
            if sub.evidence.get("rls_applied"):
                existing_rls = answer.evidence.setdefault("rls_applied", [])
                for entry in sub.evidence["rls_applied"]:
                    if entry not in existing_rls:
                        existing_rls.append(entry)
            if sub.evidence.get("pii_masking"):
                existing_pii = answer.evidence.setdefault("pii_masking", [])
                for entry in sub.evidence["pii_masking"]:
                    if entry not in existing_pii:
                        existing_pii.append(entry)
            if sub.evidence.get("pii_column_specs"):
                specs = answer.evidence.setdefault("pii_column_specs", {})
                specs.update(sub.evidence["pii_column_specs"])
            if not answer.freshness:
                answer.freshness = sub.freshness
            if label == "current" and not spec.share_base and "limits" in sub.evidence:
                answer.evidence["limits"] = sub.evidence["limits"]
    answer.plan = {
        "kind": "plan",
        "subqueries": plan,
        "compare": intent.compare,
        "share_by": intent.share_by,
        "time_grain": intent.time_grain,
    }
    answer.evidence["derived"] = list(formulas.values())
    if non_additive:
        answer.evidence["share_non_additive"] = non_additive
    if not execute:
        answer.status = "compiled"
        answer.message = gettext("数据外发已关闭，仅提供口径定义与编译后的查询说明")
        answer.sql = (chr(10) * 2).join(sqls)
        return

    metric_of = {version_id: metric_id for metric_id, version_id in runs}  # 基础版本 → 所属指标

    def value(code: str, period: str, key: tuple, share_base: bool = False) -> Decimal | None:
        metric, version = catalog.versions[code]
        if version.kind != "derived":
            return values[(metric.id, version.id, period, share_base)].get(key)

        def leaf_value(v):
            return values[(metric_of[v.id], v.id, period, share_base)].get(key)

        return derived.evaluate_tree(session, version, leaf_value)

    def missing_row(code: str, label: str, key: tuple) -> bool:
        return all(key not in values[(m.id, v.id, label, False)] for m, v in trees[code].leaves)

    def share(code: str, label: str, key: tuple, numerator: Decimal | None) -> Decimal | None:
        denominator = value(code, label, share_parent_key(key, intent), share_base=True)
        return numerator / denominator if numerator is not None and denominator else None

    # 选中单维占比时保留实际查询的本期基数，不能从舍入后的占比或 Top N 反算。
    if getattr(answer, "origin", None) == "selection" and intent.share_by == intent.group_by and intent.share_by:
        answer.evidence["share_denominator"] = _jsonable(value(intent.metric_code, "current", (), share_base=True))

    metric_columns = []
    for _, metric, _ in requested:
        metric_columns.append(metric.name)
        if intent.compare:
            metric_columns += [
                f"{metric.name}·{PERIOD_LABEL[intent.compare]}",
                f"{metric.name}·变化",
                f"{metric.name}·变化率",
            ]
        if intent.share_by:
            metric_columns.append(f"{metric.name}·{SHARE_SUFFIX}")
            if intent.compare:
                metric_columns += [
                    f"{metric.name}·{PERIOD_LABEL[intent.compare]}{SHARE_SUFFIX}",
                    f"{metric.name}·{SHARE_CHANGE_SUFFIX}",
                ]
    period_columns = [period_column(intent.group_by, metric_columns)] if intent.time_grain else []
    columns = [*period_columns, *intent.group_by, *metric_columns]
    rows_out = []
    missing_members: dict[tuple, list[str]] = {}
    for key in keys or ([()] if not intent.group_by and not intent.time_grain else []):
        row: list[Any] = list(key)
        previous_key = comparison_key(key, intent)
        missing_members[key] = []
        for code, metric, _ in requested:
            current = value(code, "current", key)
            row.append(current)
            if missing_row(code, "current", key):
                missing_members[key].append(metric.name)
            if intent.compare:
                before = value(code, intent.compare, previous_key)
                if missing_row(code, intent.compare, previous_key):
                    missing_members[key].append(f"{metric.name}·{PERIOD_LABEL[intent.compare]}")
                delta = current - before if current is not None and before is not None else None
                rate = (delta / before).quantize(Decimal("0.0001")) if delta is not None and before else None
                row += [before, delta, rate]
            if intent.share_by:
                precision = Decimal("0.0001")
                part = share(code, "current", key, current)
                row.append(part.quantize(precision) if part is not None else None)
                if intent.compare:
                    prior = share(code, intent.compare, previous_key, before)
                    row.append(prior.quantize(precision) if prior is not None else None)
                    row.append((part - prior).quantize(precision) if part is not None and prior is not None else None)
        rows_out.append(row)
    if intent.time_grain and not intent.order:
        rows_out.sort(key=lambda r: str(r[0]))
    if intent.order:  # 按第一个指标的本期值排序；空值排最后
        first = len(intent.group_by) + (1 if intent.time_grain else 0)
        present = [r for r in rows_out if r[first] is not None]
        present.sort(key=lambda r: r[first], reverse=intent.order == "desc")
        rows_out = present + [r for r in rows_out if r[first] is None]
    if intent.limit:
        rows_out = rows_out[: intent.limit]
    key_width = len(intent.group_by) + (1 if intent.time_grain else 0)
    answer.evidence["missing_member_rows"] = [missing_members[tuple(r[:key_width])] for r in rows_out]

    first_code, first_metric, first_version = requested[0]
    answer.status = "answered"
    first_run = next(iter(runs.values()))[1]
    docs = _dimension_docs(session, user, first_run, validate_spec(session, first_run)["aliases"], intent.group_by)
    answer.result = {
        "columns": columns,
        "rows": [[_jsonable(v) for v in r] for r in rows_out],
        "row_count": len(rows_out),
        "truncated": truncated,
        "column_docs": docs,
    }
    answer.sql = (chr(10) * 2).join(sqls)
    answer.plan = {**answer.plan, "order": intent.order, "limit": intent.limit}
    answer.evidence.update(
        {
            "metric_version": _version_evidence(session, first_metric, first_version),
            "plan": plan,
            "sources": list(sources.values()),
            "lineage": lineage,
            "cache": {"hit": all(cache_hits)},
        }
    )
    answer.executed_at = utcnow()
    answer.cache_hit = bool(cache_hits) and all(cache_hits)
    if truncated and (intent.order or intent.limit):
        answer.evidence["warning"] = gettext("子查询结果超过行数上限被截断，排名可能不完整")
    # 模板句按量纲显示数值，先用锁定口径补齐展示契约（调用方之后再补一次是幂等的）。
    contracted = _result_contract(answer.result, intent, [(metric, version) for _, metric, version in requested])
    answer.message = _explain_plan(requested, intent, contracted)


def _reply_locale() -> str:
    language = getattr(get_settings(), "reply_language", "auto")
    return current_locale() if language == "auto" else language


def _answer_text(template: str, **params) -> str:
    with locale_context(_reply_locale()):
        return gettext(template, **params)


def _display_measure(value: Any, column: str | None, result: dict[str, Any]) -> Any:
    meta = _unit((result.get("units") or {}).get(column))
    role = (result.get("column_roles") or {}).get(column, {}).get("role")
    parsed = number(value)
    if role not in ("time", "dimension") and meta["kind"] != "unknown" and parsed is not None:
        with locale_context(_reply_locale()):
            return localized_display(parsed, meta)
    return value


def _explain_plan(requested, intent: Intent, result: dict[str, Any]) -> str:
    same_day = intent.start_date == intent.end_date
    period = (
        str(intent.start_date)
        if same_day
        else _answer_text("{start} 至 {end}", start=intent.start_date, end=intent.end_date)
    )
    scope = "，".join(f"{f.dimension}={'/'.join(f.values)}" for f in intent.filters)
    names = "、".join(f"{m.name}（V{v.version_no}）" for _, m, v in requested)
    head = f"{period}{('（' + scope + '）') if scope else ''} {names}"
    if not result["rows"]:
        return _answer_text("{head}：没有符合条件的数据", head=head)
    if not intent.group_by and len(result["rows"]) == 1:
        cells = dict(zip(result["columns"], result["rows"][0]))
        return _answer_text(
            "{head}：{value}",
            head=head,
            value="；".join(
                f"{k} {_answer_text('无数据') if v is None else _display_measure(v, k, result)}"
                for k, v in cells.items()
            ),
        )
    rank = (
        _answer_text(
            "，按{metric}{direction}",
            metric=requested[0][1].name,
            direction=_answer_text("从高到低" if intent.order == "desc" else "从低到高"),
        )
        if intent.order
        else ""
    )
    return _answer_text(
        "{head}：共 {row_count} 行{rank}{truncated}",
        head=head,
        row_count=result["row_count"],
        rank=rank,
        truncated=_answer_text("（已截断）") if result["truncated"] else "",
    )


def _jsonable(value: Any) -> Any:
    if isinstance(value, (int, float, str)) or value is None:
        return value
    return str(value)


def _iso(value) -> str | None:
    return value.isoformat() if value else None


def _explain(metric: Metric, version: MetricVersion, intent: Intent, result: dict[str, Any]) -> str:
    same_day = intent.start_date == intent.end_date
    period = (
        str(intent.start_date)
        if same_day
        else _answer_text("{start} 至 {end}", start=intent.start_date, end=intent.end_date)
    )
    scope = "，".join(f"{f.dimension}={'/'.join(f.values)}" for f in intent.filters)
    head = f"{period}{('（' + scope + '）') if scope else ''} {metric.name}（V{version.version_no}）"
    if not result["rows"]:
        return _answer_text("{head}：没有符合条件的数据", head=head)
    if not intent.group_by and len(result["rows"]) == 1:
        value = result["rows"][0][-1]
        columns = result.get("columns") or []
        value = _display_measure(value, columns[-1] if columns else None, result)
        return _answer_text("{head}：{value}", head=head, value=value if value is not None else _answer_text("无数据"))
    return _answer_text(
        "{head}：共 {row_count} 行{rank}{truncated}",
        head=head,
        row_count=result["row_count"],
        rank="",
        truncated=_answer_text("（已截断）") if result["truncated"] else "",
    )


def _blocked_message(session: Session, metric: Metric, version: MetricVersion, user: User) -> str:
    if version.status == "affected":
        task = session.scalar(
            select(ReviewTask).where(
                ReviewTask.object_type == "metric_version",
                ReviewTask.object_id == version.id,
                ReviewTask.status == "open",
            )
        )
        return gettext(
            "指标“{metric}”V{version} 已受影响：{reason}。"
            "在负责人复核前，不会把当前数据当作已确认的“{metric}”返回，也不会自动改用其他口径{task}",
            metric=metric.name,
            version=version.version_no,
            reason=version.status_reason,
            task=gettext("（复核任务 {id}）", id=task.id) if task else "",
        )
    if version.status == "retired":
        task = session.scalar(
            select(ReviewTask).where(
                ReviewTask.object_type == "metric_version",
                ReviewTask.object_id == version.id,
                ReviewTask.status == "resolved",
            )
        )
        hint = ""
        if task and task.linked_metric_version_id:
            linked = session.get(MetricVersion, task.linked_metric_version_id)
            linked_metric = session.get(Metric, linked.metric_id) if linked else None
            if linked_metric and access.can_see_object(session, user, "metric", linked_metric.id):
                hint = gettext(
                    "。负责人已发布新口径“{metric}”V{version}，如需该口径请直接询问",
                    metric=linked_metric.name,
                    version=linked.version_no,
                )
        return gettext(
            "指标“{metric}”V{version} 已停用：{reason}{hint}",
            metric=metric.name,
            version=version.version_no,
            reason=version.status_reason,
            hint=hint,
        )
    return gettext("指标“{metric}”当前没有可用的已发布版本", metric=metric.name)


def _version_evidence(session: Session, metric: Metric, version: MetricVersion) -> dict[str, Any]:
    owner = session.get(User, metric.owner_id)
    reviewer = session.get(User, version.reviewed_by) if version.reviewed_by else None
    return {
        "id": version.id,
        "metric_code": metric.code,
        "metric_name": metric.name,
        "version_no": version.version_no,
        "status": version.status,
        "description": version.description,
        "expression": version.expression,
        "owner": owner.display_name if owner else None,
        "reviewed_by": reviewer.display_name if reviewer else None,
        "published_at": _iso(version.published_at),
        "dependency_fingerprint": version.dependency_fingerprint,
    }


def upstream_closure(session: Session, asset_ids: list[str]) -> dict[str, Asset]:
    """沿已确认血缘和外部表身份映射向上找全部来源（视图是 SECURITY NONE，授予视图等于暴露来源）。"""
    from avelis.models import IdentityLink

    out: dict[str, Asset] = {}
    queue = list(asset_ids)
    while queue:
        asset_id = queue.pop()
        if asset_id in out:
            continue
        asset = session.get(Asset, asset_id)
        if asset is None:
            continue
        out[asset_id] = asset
        for (source_id,) in session.execute(
            select(LineageEdge.source_asset_id)
            .where(
                LineageEdge.target_asset_id == asset_id,
                LineageEdge.status == "active",
                LineageEdge.origin.in_(("parsed", "manual")),
                LineageEdge.source_asset_id.is_not(None),
            )
            .distinct()
        ):
            queue.append(source_id)
        link = session.scalar(
            select(IdentityLink).where(IdentityLink.source_asset_id == asset_id, IdentityLink.superseded_at.is_(None))
        )
        if link and link.target_asset_id and link.status in ("confirmed", "candidate"):
            queue.append(link.target_asset_id)
    return out


def _asset_evidence(session: Session, asset: Asset) -> dict[str, Any]:
    from avelis.models import AssetVersion

    version = session.get(AssetVersion, asset.current_version_id) if asset.current_version_id else None
    ds = session.get(Datasource, asset.datasource_id)
    return {
        "asset_id": asset.id,
        "qualified": f"{asset.catalog_name}.{asset.db_name}.{asset.name}",
        "kind": asset.kind,
        "datasource": ds.name,
        "datasource_id": ds.id,
        "engine": ds.kind,
        "is_test_adapter": ds.is_test_adapter,
        "version_id": version.id if version else None,
        "version_no": version.version_no if version else None,
        "observed_at": _iso(version.observed_at) if version else None,
        "last_seen_at": _iso(version.last_seen_at) if version else None,
    }


def _lineage_evidence(session: Session, version: MetricVersion) -> list[dict[str, Any]]:
    out = []
    for dep in version.dependency or []:
        edges = session.scalars(
            select(LineageEdge).where(
                LineageEdge.target_asset_id == dep["asset_id"],
                LineageEdge.target_column == dep["column"],
                LineageEdge.status == "active",
            )
        )
        out.append(
            {
                "column": f"{dep['qualified']}.{dep['column']}",
                "role": dep["role"],
                "fingerprint": dep["fingerprint"],
                "sources": [
                    {
                        "source": f"{e.source_ref}.{e.source_column}",
                        "relation": e.relation,
                        "expression": e.expression,
                        "origin": e.origin,
                    }
                    for e in edges
                ],
            }
        )
    return out


def _columns(session: Session, asset: Asset) -> list[str]:
    return list(
        session.scalars(select(ColumnVersion.name).where(ColumnVersion.asset_version_id == asset.current_version_id))
    )


def _column_type(session: Session, asset: Asset, column: str) -> str:
    return (
        session.scalar(
            select(ColumnVersion.data_type).where(
                ColumnVersion.asset_version_id == asset.current_version_id, ColumnVersion.name == column
            )
        )
        or ""
    ).lower()


def _dimension_query_timeout(remaining_seconds: Callable[[], float] | None = None) -> int:
    """问数取值维持原有单次上限；分析按同一运行的剩余预算收紧。"""
    # 连接器按整秒设置超时；不足一秒时不能传 0（数据库会解释为不限时）。
    return 10 if remaining_seconds is None else max(0, min(10, int(remaining_seconds())))


def _existing_dimension_values(
    session: Session,
    user: User,
    version: MetricVersion,
    dimension: str,
    values: list[str],
    settings,
    *,
    remaining_seconds: Callable[[], float] | None = None,
) -> set[str] | None:
    """精确核验样本之外的取值；守卫或查询失败时返回未知，不据此宣称取值不存在。"""
    requested = list(dict.fromkeys(values))
    if not requested:
        return set()
    if _dimension_query_timeout(remaining_seconds) <= 0:
        return None
    if len(requested) > DIMENSION_VALUES_LIMIT:
        return None
    query_budget = {"remaining_seconds": remaining_seconds} if remaining_seconds is not None else {}
    if version.kind == "derived":
        if (
            version.status != "published"
            or dependency_drift(session, version)
            or dimension not in {d["name"] for d in version.dimensions or []}
        ):
            return None
        checked = []
        for component in version.components or []:
            source = session.get(MetricVersion, component["version_id"])
            checked.append(
                _existing_dimension_values(session, user, source, dimension, requested, settings, **query_budget)
                if source
                else None
            )
        existing = set().union(*(values or set() for values in checked))
        return (
            existing
            if checked and (all(values is not None for values in checked) or set(requested) <= existing)
            else None
        )
    result = _dimension_values(session, user, version, settings, exact_values={dimension: requested}, **query_budget)
    return set(result[dimension]) if dimension in result else None


def _dimension_values(
    session: Session,
    user: User,
    version: MetricVersion,
    settings,
    *,
    exact_values: dict[str, list[str]] | None = None,
    remaining_seconds: Callable[[], float] | None = None,
) -> dict[str, list[str]]:
    """维度可选值（只读查询，带超时与行数上限；按资产版本缓存）。只用于理解问题中的维度取值。

    与正式问数同一套守卫，且在读缓存之前执行：口径已发布且依赖未漂移；维度所在资产的完整来源闭包对当前用户都可见；
    真正查库前再做执行前核对。取值会进入模型上下文，不能成为绕过权限读取来源数据的旁路。"""
    out: dict[str, list[str]] = {}
    if _dimension_query_timeout(remaining_seconds) <= 0:
        return out
    if version.status != "published" or dependency_drift(session, version):
        return out
    if version.kind == "derived":  # 派生：取值来自锁定的组成指标（各自按完整来源权限过滤）
        query_budget = {"remaining_seconds": remaining_seconds} if remaining_seconds is not None else {}
        for c in version.components or []:
            component = session.get(MetricVersion, c["version_id"])
            for name, vals in (
                _dimension_values(session, user, component, settings, exact_values=exact_values, **query_budget)
                if component
                else {}
            ).items():
                out.setdefault(name, vals)
        shared = {d["name"] for d in version.dimensions or []}
        return {k: v for k, v in out.items() if k in shared}
    try:
        resolved = validate_spec(session, version)
    except GovernanceError:
        return out
    aliases = resolved["aliases"]
    allowed = access.domain_ids(session, user)
    timezone = getattr(version, "timezone", None) or getattr(settings, "business_timezone", None)
    for dim in version.dimensions or []:
        if _dimension_query_timeout(remaining_seconds) <= 0:
            break
        if exact_values is not None and dim["name"] not in exact_values:
            continue
        alias, column = dim["column"].split(".", 1) if "." in dim["column"] else ("b", dim["column"])
        asset = aliases.get(alias)
        if asset is None:
            continue
        closure = upstream_closure(session, [asset.id])
        if not all(access.can_read_asset(session, user, a, allowed) for a in closure.values()):
            continue
        col_pol = data_policy.column_policies_for_assets(session, [asset.id]).get((asset.id, column.casefold()))
        if (
            col_pol
            and col_pol.masking_strategy != "none"
            and not (access.roles_of(session, user) & set(col_pol.exempt_roles or []))
        ):
            continue
        rls_preds = data_policy.active_rls_predicates_for_user(session, user, asset.id)
        if getattr(asset, "kind", None) == "view" and not rls_preds:
            view_up = dict(closure)
            view_up.pop(asset.id, None)
            if any(data_policy.active_rls_predicates_for_user(session, user, up.id) for up in view_up.values()):
                continue
        rls_sig = data_policy.rls_signature({asset.id: rls_preds}, user=user) if rls_preds else "none"
        key = f"avelis:dimvals:{asset.id}:{asset.current_version_id}:{column}:{timezone}:{rls_sig}"
        cached = None
        if exact_values is None:
            try:
                cached = cache.client().get(key)
            except Exception:
                pass
        if cached is not None:
            out[dim["name"]] = cached.split("\x1f") if cached else []
            continue
        ds = session.get(Datasource, asset.datasource_id)
        engine = engine_of(ds)
        if not engine.supports(QUERY):
            continue
        qualified = f"{asset.catalog_name}.{asset.db_name}.{asset.name}"
        dialect = dialect_of(ds)
        bound_rls = [
            data_policy.bind_rls_predicate(p, table_alias="t", user_id=user.id, username=user.username)
            for p in rls_preds
        ]
        sql = distinct_values_sql(
            qualified, column, limit=DIMENSION_VALUES_LIMIT, dialect=dialect, rls_predicates=bound_rls
        )
        if exact_values is not None:
            literals = [
                exp.National(this=v) if dialect.national_strings else exp.Literal.string(v)
                for v in exact_values[dim["name"]]
            ]
            matches = [
                exp.Max(
                    this=exp.Case()
                    .when(exp.In(this=exp.column(column, table="t"), expressions=[value.copy()]), exp.Literal.number(1))
                    .else_(exp.Literal.number(0))
                )
                for value in literals
            ]
            sql = (
                sqlglot.parse_one(sql, read=dialect.name)
                .select(*matches, append=False)
                .distinct(distinct=False)
                .where(exp.In(this=exp.column(column, table="t"), expressions=literals))
                .sql(dialect=dialect.name, identify=True)
            )
        try:
            validate_sql(
                sql,
                dialect=dialect,
                allowed_tables={qualified},
                schema={qualified: {column}},
                max_rows=DIMENSION_VALUES_LIMIT,
            )
            connector = query_connector(session, ds)
            dep = [{"asset_id": asset.id, "column": column}]
            if _dimension_query_timeout(remaining_seconds) <= 0:
                break
            if _live_check(session, ds, connector, closure.values(), dep, settings):
                continue  # 库侧已变、尚未采集：不读取（已排队采集）
            timeout = _dimension_query_timeout(remaining_seconds)
            if timeout <= 0:
                break
            result = connector.execute_select(
                sql,
                timeout_seconds=timeout,
                mem_limit_bytes=512 * 1024**2,
                max_rows=DIMENSION_VALUES_LIMIT,
                timezone=timezone,
            )
        except (QueryError, ValidationFailed):
            continue
        if exact_values is not None and result.truncated:
            continue
        if exact_values is not None:
            requested = exact_values[dim["name"]]
            if result.rows and (len(result.rows) != 1 or len(result.rows[0]) != len(requested)):
                continue
            flags = (
                [_decimal(value) if value is not None else Decimal(0) for value in result.rows[0]]
                if result.rows
                else [Decimal(0)] * len(requested)
            )
            if any(flag not in (Decimal(0), Decimal(1)) for flag in flags):
                continue
            values = [value for value, flag in zip(requested, flags) if flag == 1]
        else:
            values = [str(r[0]) for r in result.rows]
        out[dim["name"]] = values
        if exact_values is None:
            try:
                cache.client().set(key, "\x1f".join(values), ex=600)
            except Exception:
                pass
    return out


def impacts_for(session: Session, object_type: str, object_id: str) -> list[Impact]:
    return list(
        session.scalars(
            select(Impact)
            .where(Impact.object_type == object_type, Impact.object_id == object_id)
            .order_by(Impact.created_at.desc())
        )
    )
