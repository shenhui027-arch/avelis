"""企业级批量治理操作、安全模拟预览与变更影响 VQR 关联查询。"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from avelis import audit
from avelis.db import utcnow
from avelis.governance import access, data_policy, lineage_notes, metrics
from avelis.governance.errors import Conflict, Forbidden, GovernanceError, Invalid, NotFound
from avelis.models import (
    Asset,
    AssetColumn,
    AssetColumnPolicy,
    AssetRlsPolicy,
    ChangeEvent,
    ChangeSet,
    ColumnVersion,
    Domain,
    Impact,
    Metric,
    MetricVersion,
    ReviewTask,
    User,
    VerifiedQuery,
)

MAX_BATCH_SIZE = 100


def _err_text(exc: Exception) -> str:
    if isinstance(exc, GovernanceError):
        return str(exc.message)
    return str(exc)


def batch_metrics_action(
    session: Session,
    actor: User,
    *,
    action: str,
    metric_ids: list[str],
    version_ids: list[str],
    domain_id: str | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    """批量执行指标操作：submit / archive / assign_domain。每条在独立 savepoint 中执行，遵守原有权限与防自审约束。"""
    if action not in ("submit", "archive", "assign_domain"):
        raise Invalid("不支持的批量操作类型")
    targets = metric_ids if action == "assign_domain" else version_ids
    if not targets:
        raise Invalid("批量操作目标列表不能为空")
    if len(targets) > MAX_BATCH_SIZE:
        raise Invalid(f"单次批量操作最多 {MAX_BATCH_SIZE} 项")

    target_domain: Domain | None = None
    if action == "assign_domain":
        if not domain_id:
            raise Invalid("批量调整业务域必须提供 domain_id")
        target_domain = session.get(Domain, domain_id)
        if target_domain is None:
            raise NotFound("目标业务域不存在")

    allowed = access.domain_ids(session, actor)
    results: list[dict[str, Any]] = []
    succeeded = 0
    failed = 0

    for tid in targets:
        try:
            with session.begin_nested():
                if action == "assign_domain":
                    access.require_role(session, actor, "steward")
                    metric = metrics.metric_or_404(session, tid)
                    if metric.domain_id not in allowed:
                        raise NotFound("指标不存在或无权访问")
                    if target_domain.id not in allowed:
                        raise Forbidden("无权将指标移至目标业务域")
                    old_domain_id = metric.domain_id
                    metric.domain_id = target_domain.id
                    session.flush()
                    audit.record(
                        session,
                        actor,
                        "metric.assign_domain",
                        "metric",
                        metric.id,
                        from_domain_id=old_domain_id,
                        to_domain_id=target_domain.id,
                        reason=reason or "批量调整业务域",
                    )
                    results.append({"id": tid, "ok": True, "status": "updated", "error": None})
                elif action == "submit":
                    version = metrics.version_or_404(session, tid)
                    metric = session.get(Metric, version.metric_id)
                    if metric is None or metric.domain_id not in allowed:
                        raise NotFound("指标版本不存在或无权访问")
                    updated = metrics.submit(session, actor, version)
                    results.append({"id": tid, "ok": True, "status": updated.status, "error": None})
                elif action == "archive":
                    version = metrics.version_or_404(session, tid)
                    metric = session.get(Metric, version.metric_id)
                    if metric is None or metric.domain_id not in allowed:
                        raise NotFound("指标版本不存在或无权访问")
                    updated = metrics.archive(session, actor, version, reason or "批量归档")
                    results.append({"id": tid, "ok": True, "status": updated.status, "error": None})
            succeeded += 1
        except Exception as exc:
            failed += 1
            results.append({"id": tid, "ok": False, "status": None, "error": _err_text(exc)})

    return {
        "action": action,
        "total": len(targets),
        "succeeded": succeeded,
        "failed": failed,
        "results": results,
    }


def batch_confirm_field_notes(
    session: Session,
    actor: User,
    asset: Asset,
    *,
    items: list[dict[str, Any]],
    confirm_all_drafts: bool = False,
) -> dict[str, Any]:
    """批量确认资产字段说明草稿（复用 lineage_notes.save 的权限、校验码和乐观锁逻辑）。"""
    if confirm_all_drafts and not items:
        from avelis.governance import dossier

        basis = {f["column"]: f["basis_hash"] for f in dossier.field_lineage(session, asset)}
        notes = lineage_notes.notes_for(session, asset, basis)
        items = [
            {
                "column": col,
                "text": n["text"],
                "expected_basis_hash": basis.get(col),
                "expected_updated_at": n.get("updated_at"),
            }
            for col, n in notes.items()
            if col and n.get("status") == "draft"
        ]
    if len(items) > MAX_BATCH_SIZE:
        raise Invalid(f"单次批量确认最多 {MAX_BATCH_SIZE} 个字段")

    results: list[dict[str, Any]] = []
    succeeded = 0
    failed = 0
    for item in items:
        col = str(item.get("column") or "")
        text = str(item.get("text") or "")
        exp_hash = item.get("expected_basis_hash")
        exp_updated = item.get("expected_updated_at", lineage_notes.UNCHECKED)
        try:
            with session.begin_nested():
                saved = lineage_notes.save(
                    session,
                    actor,
                    asset,
                    col,
                    text,
                    expected_basis_hash=exp_hash,
                    expected_updated_at=exp_updated,
                )
            succeeded += 1
            results.append({"column": col, "ok": True, "note": saved, "error": None})
        except Exception as exc:
            failed += 1
            results.append({"column": col, "ok": False, "note": None, "error": _err_text(exc)})

    return {
        "asset_id": asset.id,
        "total": len(items),
        "succeeded": succeeded,
        "failed": failed,
        "results": results,
    }


def _synthetic_sample(column_name: str, data_type: str) -> Any:
    low = column_name.lower()
    if "email" in low or "mail" in low:
        return "alice@example.com"
    if "phone" in low or "mobile" in low or "tel" in low:
        return "13800138000"
    if "id_card" in low or "ssn" in low:
        return "110101199001011234"
    if "name" in low or "user" in low:
        return "SampleUser"
    if any(t in data_type.lower() for t in ("int", "decimal", "numeric", "float", "double")):
        return 123456
    return "sample_value"


def simulate_security_preview(
    session: Session,
    asset: Asset,
    *,
    target_roles: list[str],
    target_domain_ids: list[str],
    target_username: str,
    target_user_id: str,
    for_llm: bool,
    sample_values: dict[str, Any],
) -> dict[str, Any]:
    """只读安全模拟预览：不查询业务表真实数据，仅模拟指定角色/域的字段脱敏输出与 RLS 注入谓词。"""
    role_set = set(target_roles or [])
    domain_set = set(target_domain_ids or [])

    col_defs: list[tuple[str, str]] = []
    if asset.current_version_id:
        for cv in session.scalars(
            select(ColumnVersion)
            .where(ColumnVersion.asset_version_id == asset.current_version_id)
            .order_by(ColumnVersion.ordinal, ColumnVersion.name)
        ):
            col_defs.append((cv.name, cv.data_type))
    if not col_defs:
        for c in session.scalars(
            select(AssetColumn)
            .where(AssetColumn.asset_id == asset.id, AssetColumn.status == "active")
            .order_by(AssetColumn.name)
        ):
            col_defs.append((c.name, "TEXT"))
    pol_by_col: dict[str, AssetColumnPolicy] = {}
    for pol in session.scalars(select(AssetColumnPolicy).where(AssetColumnPolicy.asset_id == asset.id)):
        pol_by_col[pol.column_name.casefold()] = pol

    column_previews: list[dict[str, Any]] = []
    for col_name, col_type in col_defs:
        pol = pol_by_col.get(col_name.casefold())
        raw_val = sample_values[col_name] if col_name in sample_values else _synthetic_sample(col_name, col_type)
        if pol is None:
            column_previews.append(
                {
                    "column": col_name,
                    "data_type": col_type,
                    "classification": None,
                    "masking_strategy": "none",
                    "exempt_roles": [],
                    "exempt_matched": False,
                    "effective_masked": False,
                    "preview_input": raw_val,
                    "preview_output": raw_val,
                }
            )
            continue
        exempt_matched = (not for_llm) and bool(role_set & set(pol.exempt_roles or []))
        effective_masked = pol.masking_strategy != "none" and not exempt_matched
        out_val = (
            data_policy.mask_value(raw_val, pol.masking_strategy, column_name=col_name) if effective_masked else raw_val
        )
        column_previews.append(
            {
                "column": col_name,
                "data_type": col_type,
                "classification": pol.classification,
                "masking_strategy": pol.masking_strategy,
                "exempt_roles": list(pol.exempt_roles or []),
                "exempt_matched": exempt_matched,
                "effective_masked": effective_masked,
                "preview_input": raw_val,
                "preview_output": out_val,
            }
        )

    matched_rls: list[dict[str, Any]] = []
    bound_parts: list[str] = []
    policies = list(
        session.scalars(
            select(AssetRlsPolicy)
            .where(AssetRlsPolicy.asset_id == asset.id, AssetRlsPolicy.enabled.is_(True))
            .order_by(AssetRlsPolicy.id)
        )
    )
    for p in policies:
        applies = (
            p.scope_type == "all"
            or (p.scope_type == "role" and p.scope_value in role_set)
            or (p.scope_type == "domain" and p.scope_value in domain_set)
            or (
                p.scope_type == "user"
                and (
                    p.scope_value == target_user_id
                    or (p.scope_value or "").casefold() == (target_username or "").casefold()
                )
            )
        )
        if not applies:
            continue
        bound_sql = data_policy.bind_rls_predicate(
            p.predicate_sql, table_alias="t", user_id=target_user_id, username=target_username
        ).sql(dialect="postgres")
        bound_parts.append(bound_sql)
        matched_rls.append(
            {
                "id": p.id,
                "name": p.name,
                "scope_type": p.scope_type,
                "scope_value": p.scope_value,
                "predicate_sql": p.predicate_sql,
                "bound_sql": bound_sql,
            }
        )

    return {
        "asset_id": asset.id,
        "simulated_roles": sorted(role_set),
        "simulated_domain_ids": sorted(domain_set),
        "simulated_username": target_username,
        "for_llm": for_llm,
        "columns": column_previews,
        "rls_policies": matched_rls,
        "combined_where_sql": " AND ".join(bound_parts) if bound_parts else None,
        "note": "只读模拟结果，未查询生产表真实数据；向外部模型发送上下文时强制忽略豁免角色。",
    }


def acknowledge_change_sets_batch(
    session: Session,
    actor: User,
    *,
    change_set_ids: list[str],
    note: str | None = None,
) -> dict[str, Any]:
    """批量标为已知悉：仅允许关闭无未决复核任务、且无处于受影响状态口径的变更集。"""
    access.require_role(session, actor, "steward", "reviewer")
    if not change_set_ids:
        raise Invalid("变更集列表不能为空")
    if len(change_set_ids) > MAX_BATCH_SIZE:
        raise Invalid(f"单次最多处理 {MAX_BATCH_SIZE} 个变更集")

    from avelis.governance import card_impacts

    is_admin = access.is_admin(session, actor)
    results: list[dict[str, Any]] = []
    succeeded = 0
    failed = 0

    for cs_id in change_set_ids:
        try:
            with session.begin_nested():
                cs = session.get(ChangeSet, cs_id)
                if cs is None:
                    raise NotFound("变更集不存在")
                if not is_admin:
                    visible = session.scalar(
                        select(ChangeSet.id).where(ChangeSet.id == cs_id, card_impacts.visible_events(session, actor))
                    )
                    if visible is None:
                        raise NotFound("变更集不存在或无权访问")
                if cs.status != "open":
                    raise Conflict("变更集已处理，无需重复确认")
                open_task = session.scalar(
                    select(ReviewTask.id).where(ReviewTask.change_set_id == cs.id, ReviewTask.status == "open").limit(1)
                )
                if open_task is not None:
                    raise Conflict("存在未处理的复核任务，不能批量知悉关闭")
                for imp in session.scalars(
                    select(Impact).where(Impact.change_set_id == cs.id, Impact.object_type == "metric_version")
                ):
                    mv = session.get(MetricVersion, imp.object_id)
                    if mv is not None and mv.status == "affected":
                        raise Conflict("存在仍被拦截的受影响口径，请先完成复核")
                cs.status = "resolved"
                cs.resolved_at = utcnow()
                session.flush()
                audit.record(
                    session,
                    actor,
                    "change_set.acknowledge",
                    "change_set",
                    cs.id,
                    note=note or "批量确认已知悉（无影响）",
                )
            succeeded += 1
            results.append({"id": cs_id, "ok": True, "status": "resolved", "error": None})
        except Exception as exc:
            failed += 1
            results.append({"id": cs_id, "ok": False, "status": None, "error": _err_text(exc)})

    return {
        "total": len(change_set_ids),
        "succeeded": succeeded,
        "failed": failed,
        "results": results,
    }


def affected_verified_queries(
    session: Session,
    user: User,
    change_set_id: str,
    allowed: set[str] | None = None,
) -> list[dict[str, Any]]:
    """查找变更集可能影响到的标准查询（VQR）：按受影响口径编码或变更表名在 SQL 中匹配，并按用户可见性过滤。"""
    allowed = access.domain_ids(session, user) if allowed is None else allowed
    if not allowed and not access.is_admin(session, user):
        return []

    affected_metric_codes: set[str] = set()
    for imp in session.scalars(
        select(Impact).where(Impact.change_set_id == change_set_id, Impact.object_type == "metric_version")
    ):
        mv = session.get(MetricVersion, imp.object_id)
        if mv:
            m = session.get(Metric, mv.metric_id)
            if m:
                affected_metric_codes.add(m.code)

    changed_asset_names: dict[str, str] = {}
    for ev in session.scalars(select(ChangeEvent).where(ChangeEvent.change_set_id == change_set_id)):
        if ev.asset_id and ev.asset_id not in changed_asset_names:
            asset = session.get(Asset, ev.asset_id)
            if asset and access.can_read_asset(session, user, asset, allowed):
                changed_asset_names[asset.id] = asset.name

    if not affected_metric_codes and not changed_asset_names:
        return []

    stmt = select(VerifiedQuery).where(VerifiedQuery.status != "archived").order_by(VerifiedQuery.updated_at.desc())
    if not access.is_admin(session, user):
        stmt = stmt.where(VerifiedQuery.domain_id.in_(allowed))

    out: list[dict[str, Any]] = []
    for vq in session.scalars(stmt):
        if not access.can_see_object(session, user, "verified_query", vq.id, allowed):
            continue
        matched_metrics = sorted(affected_metric_codes & set(vq.metric_codes or []))
        sql_low = (vq.sql_text or "").lower()
        matched_assets = sorted(
            {
                name
                for name in changed_asset_names.values()
                if name and re.search(rf"(?<![a-z0-9_]){re.escape(name.lower())}(?![a-z0-9_])", sql_low)
            }
        )
        if not matched_metrics and not matched_assets:
            continue
        out.append(
            {
                "id": vq.id,
                "title": vq.title,
                "question": vq.question,
                "domain_id": vq.domain_id,
                "status": vq.status,
                "metric_codes": list(vq.metric_codes or []),
                "match_reason": "metric_code" if matched_metrics else "asset_reference",
                "matched_values": matched_metrics if matched_metrics else matched_assets,
            }
        )
    return out
