"""全局数据治理总览与健康度评分聚合（严格按当前用户可见范围汇总）。"""

from __future__ import annotations

from collections import Counter
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from avelis.db import table_exists
from avelis.governance import access, lineage_health
from avelis.governance.column_docs import GAPS, asset_docs
from avelis.models import (
    Asset,
    AssetColumn,
    AssetColumnPolicy,
    AssetRlsPolicy,
    ChangeSet,
    Definition,
    Domain,
    JoinPath,
    LineageEdge,
    Metric,
    MetricVersion,
    ParseResult,
    ReviewTask,
    User,
    VerifiedQuery,
)

MAX_TOP_ISSUES = 15


def _pct(num: int, den: int) -> float | None:
    if den <= 0:
        return None
    return round(num * 100.0 / den, 1)


def _metric_latest_versions(session: Session, metric_ids: list[str]) -> dict[str, MetricVersion]:
    if not metric_ids:
        return {}
    latest: dict[str, MetricVersion] = {}
    for v in session.scalars(
        select(MetricVersion)
        .where(MetricVersion.metric_id.in_(metric_ids))
        .order_by(MetricVersion.metric_id, MetricVersion.version_no.desc(), MetricVersion.id)
    ):
        latest.setdefault(v.metric_id, v)
    return latest


def _domain_assets(
    session: Session, user: User, domain_id: str | None = None
) -> tuple[list[Asset], set[str], set[str]]:
    allowed = access.domain_ids(session, user)
    roles = access.roles_of(session, user)
    stmt = select(Asset).where(Asset.status == "active").order_by(Asset.catalog_name, Asset.db_name, Asset.name)
    if domain_id:
        stmt = stmt.where(Asset.domain_id == domain_id)
    visible = [a for a in session.scalars(stmt) if access.can_read_asset(session, user, a, allowed, roles)]
    return visible, allowed, roles


def build_overview(session: Session, user: User, domain_id: str | None = None) -> dict[str, Any]:
    """汇总当前用户可见业务域的治理态势与健康度评分。

    原则：分母为 0 时百分比/单项评分返回 None，不编造 100%。
    """
    assets, allowed, roles = _domain_assets(session, user, domain_id)
    asset_ids = [a.id for a in assets]
    asset_map = {a.id: a for a in assets}

    if domain_id:
        visible_domain_ids = {domain_id} if domain_id in allowed else set()
    else:
        visible_domain_ids = allowed

    domain_rows = (
        list(session.scalars(select(Domain).where(Domain.id.in_(visible_domain_ids)).order_by(Domain.code)))
        if visible_domain_ids
        else []
    )

    # --- 元数据与注释覆盖率 ---
    unassigned_assets = sum(1 for a in assets if a.domain_id is None)
    comment_covered_cols = 0
    comment_total_cols = 0
    comment_gaps_count = 0
    commented_assets = 0
    gap_samples: list[dict[str, Any]] = []

    col_counts: dict[str, int] = {}
    if asset_ids:
        for aid, cnt in session.execute(
            select(AssetColumn.asset_id, func.count(AssetColumn.id))
            .where(AssetColumn.asset_id.in_(asset_ids), AssetColumn.status == "active")
            .group_by(AssetColumn.asset_id)
        ):
            col_counts[aid] = int(cnt)
    total_columns = sum(col_counts.values())

    for asset in assets:
        docs = asset_docs(
            session,
            asset,
            can_see=lambda a: access.can_read_asset(session, user, a, allowed, roles),
        )
        if not docs:
            continue
        comment_total_cols += len(docs)
        covered_here = sum(1 for d in docs if d["status"] not in GAPS)
        comment_covered_cols += covered_here
        if covered_here > 0:
            commented_assets += 1
        gaps_here = [d for d in docs if d["status"] in GAPS]
        comment_gaps_count += len(gaps_here)
        if gaps_here and len(gap_samples) < 5:
            inherited = sum(1 for d in gaps_here if d["status"] == "inherited")
            gap_samples.append(
                {
                    "kind": "comment_gap",
                    "severity": "info",
                    "title": f"{asset.catalog_name}.{asset.db_name}.{asset.name}",
                    "target_type": "asset",
                    "target_id": asset.id,
                    "domain_id": asset.domain_id,
                    "detail": (
                        f"缺少 {len(gaps_here)} 列数据库注释（{inherited} 列可沿用上游注释）"
                        if inherited
                        else f"缺少 {len(gaps_here)} 列数据库注释"
                    ),
                    "action_href": f"/catalog/assets/{asset.id}",
                }
            )

    comment_coverage_pct = _pct(comment_covered_cols, comment_total_cols)

    # --- 血缘健康度（复用 lineage_health 全局扫描） ---
    health = lineage_health.check(session, user, None)
    summary = health.get("summary") or {}
    findings = health.get("findings") or []
    if domain_id:
        findings = [f for f in findings if f.get("asset_id") in asset_map]
        summary = dict(Counter(f["code"] for f in findings))

    active_edges = 0
    if asset_ids:
        active_edges = int(
            session.scalar(
                select(func.count(LineageEdge.id)).where(
                    LineageEdge.status == "active",
                    (LineageEdge.source_asset_id.in_(asset_ids)) | (LineageEdge.target_asset_id.in_(asset_ids)),
                )
            )
            or 0
        )

    version_ids = [a.current_version_id for a in assets if a.current_version_id]
    parse_status_by_version: dict[str, str] = {}
    if version_ids:
        for vid, status in session.execute(
            select(Definition.asset_version_id, ParseResult.status)
            .join(ParseResult, ParseResult.definition_id == Definition.id)
            .where(Definition.asset_version_id.in_(version_ids))
            .order_by(ParseResult.created_at.desc(), ParseResult.id.desc())
        ):
            parse_status_by_version.setdefault(vid, status)
    parsed_definitions = sum(1 for s in parse_status_by_version.values() if s == "parsed")
    unparsed_definitions = sum(1 for s in parse_status_by_version.values() if s in lineage_health.UNPARSED_STATUSES)
    parse_rate_pct = _pct(parsed_definitions, parsed_definitions + unparsed_definitions)

    missing_column_count = int(summary.get("missing_column", 0))
    uncollected_source_count = int(summary.get("uncollected_source", 0))
    pending_candidates_count = int(summary.get("pending_candidates", 0))
    broken_links_count = missing_column_count + uncollected_source_count

    # --- 语义层指标与关联路径、标准查询 ---
    metrics_list = (
        list(session.scalars(select(Metric).where(Metric.domain_id.in_(visible_domain_ids)).order_by(Metric.code)))
        if visible_domain_ids
        else []
    )
    metric_by_id = {m.id: m for m in metrics_list}
    latest_versions = _metric_latest_versions(session, list(metric_by_id))

    published_metrics = 0
    draft_metrics = 0
    pending_review_metrics = 0
    affected_metrics = 0
    unit_missing_metrics = 0
    affected_metric_items: list[dict[str, Any]] = []
    unit_missing_items: list[dict[str, Any]] = []

    for m in metrics_list:
        v = latest_versions.get(m.id)
        if not v:
            continue
        if v.status == "published":
            published_metrics += 1
        elif v.status == "draft":
            draft_metrics += 1
        elif v.status == "pending_review":
            pending_review_metrics += 1
        elif v.status == "affected":
            affected_metrics += 1
            if len(affected_metric_items) < 5:
                affected_metric_items.append(
                    {
                        "kind": "affected_metric",
                        "severity": "danger",
                        "title": f"{m.name} ({m.code})",
                        "target_type": "metric",
                        "target_id": m.id,
                        "domain_id": m.domain_id,
                        "detail": v.status_reason or "上游依赖变化，口径已被拦截等待复核",
                        "action_href": f"/catalog/metrics/{m.id}?version_id={v.id}",
                    }
                )
        if v.status in ("published", "draft", "pending_review", "affected") and not v.unit:
            unit_missing_metrics += 1
            if len(unit_missing_items) < 4:
                unit_missing_items.append(
                    {
                        "kind": "unit_missing_metric",
                        "severity": "warn",
                        "title": f"{m.name} ({m.code})",
                        "target_type": "metric",
                        "target_id": m.id,
                        "domain_id": m.domain_id,
                        "detail": "口径未填写单位，报告数字将不带单位",
                        "action_href": f"/catalog/metrics/{m.id}?version_id={v.id}",
                    }
                )

    join_paths_pending = 0
    for jp in session.scalars(select(JoinPath).where(JoinPath.status == "pending")):
        if jp.left_asset_id in asset_map and jp.right_asset_id in asset_map:
            join_paths_pending += 1

    vq_total = 0
    vq_pending = 0
    if visible_domain_ids:
        for vq in session.scalars(select(VerifiedQuery).where(VerifiedQuery.domain_id.in_(visible_domain_ids))):
            if access.can_see_object(session, user, "verified_query", vq.id, allowed):
                vq_total += 1
                if vq.status == "pending_review":
                    vq_pending += 1

    # --- 变更与复核 ---
    open_cs_stmt = select(ChangeSet).where(ChangeSet.status == "open")
    if not access.is_admin(session, user):
        from avelis.governance import card_impacts

        open_cs_stmt = open_cs_stmt.where(card_impacts.visible_events(session, user))
    open_cs_rows = list(session.scalars(open_cs_stmt))
    if domain_id:
        from avelis.models import ChangeEvent

        cs_ids_in_domain = (
            set(session.scalars(select(ChangeEvent.change_set_id).where(ChangeEvent.asset_id.in_(asset_ids))))
            if asset_ids
            else set()
        )
        open_change_sets = sum(1 for cs in open_cs_rows if cs.id in cs_ids_in_domain)
    else:
        open_change_sets = len(open_cs_rows)

    def _task_in_domain(t: ReviewTask) -> bool:
        if not domain_id:
            return True
        if t.object_type == "metric_version":
            mv = session.get(MetricVersion, t.object_id)
            return mv is not None and mv.metric_id in metric_by_id
        if t.object_type == "metric":
            return t.object_id in metric_by_id
        if t.object_type == "asset":
            return t.object_id in asset_map
        if t.object_type == "join_path":
            jp = session.get(JoinPath, t.object_id)
            return jp is not None and (jp.left_asset_id in asset_map or jp.right_asset_id in asset_map)
        return False

    open_tasks = [
        t
        for t in session.scalars(
            select(ReviewTask).where(ReviewTask.status == "open").order_by(ReviewTask.created_at.desc())
        )
        if _task_in_domain(t)
        and (t.assignee_id == user.id or access.can_see_object(session, user, t.object_type, t.object_id, allowed))
    ]
    my_open_tasks = sum(1 for t in open_tasks if t.assignee_id == user.id)
    affected_metric_versions = (
        int(
            session.scalar(
                select(func.count(MetricVersion.id)).where(
                    MetricVersion.metric_id.in_(list(metric_by_id)),
                    MetricVersion.status == "affected",
                )
            )
            or 0
        )
        if metric_by_id
        else 0
    )

    # --- 安全脱敏与行级权限 ---
    pii_cols = 0
    sensitive_cols = 0
    confidential_cols = 0
    tagged_cols = 0
    if asset_ids and table_exists(session, "asset_column_policy"):
        for cls_name, cnt in session.execute(
            select(AssetColumnPolicy.classification, func.count(AssetColumnPolicy.id))
            .where(AssetColumnPolicy.asset_id.in_(asset_ids))
            .group_by(AssetColumnPolicy.classification)
        ):
            n = int(cnt)
            tagged_cols += n
            if cls_name == "pii":
                pii_cols = n
            elif cls_name == "sensitive":
                sensitive_cols = n
            elif cls_name == "confidential":
                confidential_cols = n

    active_rls = 0
    assets_with_rls = 0
    if asset_ids and table_exists(session, "asset_rls_policy"):
        active_rls = int(
            session.scalar(
                select(func.count(AssetRlsPolicy.id)).where(
                    AssetRlsPolicy.asset_id.in_(asset_ids), AssetRlsPolicy.enabled.is_(True)
                )
            )
            or 0
        )
        assets_with_rls = int(
            session.scalar(
                select(func.count(func.distinct(AssetRlsPolicy.asset_id))).where(
                    AssetRlsPolicy.asset_id.in_(asset_ids), AssetRlsPolicy.enabled.is_(True)
                )
            )
            or 0
        )
    pii_coverage_pct = _pct(tagged_cols, total_columns)

    # --- 各业务域统计 ---
    assets_by_domain = Counter(a.domain_id for a in assets if a.domain_id)
    metrics_by_domain = Counter(m.domain_id for m in metrics_list)
    domains_summary = [
        {
            "id": d.id,
            "code": d.code,
            "name": d.name,
            "asset_count": int(assets_by_domain.get(d.id, 0)),
            "metric_count": int(metrics_by_domain.get(d.id, 0)),
        }
        for d in domain_rows
    ]

    # --- Top 待修复问题 ---
    top_issues: list[dict[str, Any]] = []
    top_issues.extend(affected_metric_items)

    for f in findings:
        if len(top_issues) >= MAX_TOP_ISSUES:
            break
        if f["code"] == "missing_column":
            top_issues.append(
                {
                    "kind": "missing_column",
                    "severity": "danger",
                    "title": f["subject"],
                    "target_type": "asset",
                    "target_id": f["asset_id"],
                    "domain_id": asset_map[f["asset_id"]].domain_id if f["asset_id"] in asset_map else None,
                    "detail": f"血缘引用字段已不存在（涉及 {f['detail'].get('edges', 1)} 条边）",
                    "action_href": f"/lineage?asset={f['asset_id']}" if f["asset_id"] else "/lineage",
                }
            )
        elif f["code"] == "definition_unparsed":
            top_issues.append(
                {
                    "kind": "definition_unparsed",
                    "severity": "warn",
                    "title": f["subject"],
                    "target_type": "asset",
                    "target_id": f["asset_id"],
                    "domain_id": asset_map[f["asset_id"]].domain_id if f["asset_id"] in asset_map else None,
                    "detail": f"视图定义未完整解析：{f['detail'].get('status')}",
                    "action_href": f"/lineage?asset={f['asset_id']}" if f["asset_id"] else "/lineage",
                }
            )

    for t in open_tasks[:3]:
        top_issues.append(
            {
                "kind": "open_review_task",
                "severity": "warn",
                "title": f"复核任务 {t.id[:8]}",
                "target_type": t.object_type,
                "target_id": t.object_id,
                "domain_id": None,
                "detail": t.note or "等待负责人复核处理",
                "action_href": f"/changes/{t.change_set_id}",
            }
        )

    top_issues.extend(unit_missing_items)
    top_issues.extend(gap_samples)
    severity_rank = {"danger": 0, "warn": 1, "info": 2}
    top_issues.sort(key=lambda x: severity_rank.get(x["severity"], 9))
    top_issues = top_issues[:MAX_TOP_ISSUES]

    # --- 诚实的加权健康度评分（分母为 0 的维度返回 None 并从总分权重中剔除） ---
    lineage_score: float | None = None
    if assets:
        penalty = min(100.0, missing_column_count * 15.0 + unparsed_definitions * 10.0 + uncollected_source_count * 5.0)
        lineage_score = round(max(0.0, 100.0 - penalty), 1)

    semantic_score: float | None = None
    if metrics_list:
        healthy_metrics = max(0, len(metrics_list) - affected_metrics)
        base_score = healthy_metrics * 100.0 / len(metrics_list)
        unit_penalty = min(20.0, unit_missing_metrics * 20.0 / len(metrics_list))
        semantic_score = round(max(0.0, base_score - unit_penalty), 1)

    changes_score: float | None = None
    if metrics_list or open_tasks:
        c_penalty = min(100.0, affected_metric_versions * 20.0 + len(open_tasks) * 5.0)
        changes_score = round(max(0.0, 100.0 - c_penalty), 1)

    weighted_parts = [
        (comment_coverage_pct, 0.25),
        (lineage_score, 0.30),
        (semantic_score, 0.25),
        (changes_score, 0.20),
    ]
    available_parts = [(s, w) for s, w in weighted_parts if s is not None]
    overall_score = (
        round(sum(s * w for s, w in available_parts) / sum(w for _, w in available_parts), 1)
        if available_parts
        else None
    )

    return {
        "scope_domain_id": domain_id,
        "health_score": {
            "overall": overall_score,
            "metadata": comment_coverage_pct,
            "lineage": lineage_score,
            "semantic": semantic_score,
            "changes": changes_score,
            "security": pii_coverage_pct,
        },
        "domains": domains_summary,
        "metadata": {
            "total_assets": len(assets),
            "active_assets": len(assets),
            "unassigned_assets": unassigned_assets,
            "commented_assets": commented_assets,
            "comment_covered_columns": comment_covered_cols,
            "comment_total_columns": comment_total_cols,
            "comment_coverage_pct": comment_coverage_pct,
            "comment_gaps_count": comment_gaps_count,
        },
        "lineage": {
            "active_edges": active_edges,
            "parsed_definitions": parsed_definitions,
            "unparsed_definitions": unparsed_definitions,
            "parse_rate_pct": parse_rate_pct,
            "broken_links_count": broken_links_count,
            "missing_column_count": missing_column_count,
            "uncollected_source_count": uncollected_source_count,
            "pending_candidates_count": pending_candidates_count,
            "truncated": bool(health.get("truncated", False)),
        },
        "semantic": {
            "total_metrics": len(metrics_list),
            "published_metrics": published_metrics,
            "draft_metrics": draft_metrics,
            "pending_review_metrics": pending_review_metrics,
            "affected_metrics": affected_metrics,
            "unit_missing_metrics": unit_missing_metrics,
            "join_paths_pending": join_paths_pending,
            "verified_queries_total": vq_total,
            "verified_queries_pending": vq_pending,
        },
        "changes": {
            "open_change_sets": open_change_sets,
            "open_review_tasks": len(open_tasks),
            "my_open_review_tasks": my_open_tasks,
            "affected_metric_versions": affected_metric_versions,
        },
        "security": {
            "tagged_columns": tagged_cols,
            "pii_columns": pii_cols,
            "sensitive_columns": sensitive_cols,
            "confidential_columns": confidential_cols,
            "total_columns": total_columns,
            "pii_coverage_pct": pii_coverage_pct,
            "active_rls_policies": active_rls,
            "assets_with_rls": assets_with_rls,
        },
        "top_issues": top_issues,
    }
