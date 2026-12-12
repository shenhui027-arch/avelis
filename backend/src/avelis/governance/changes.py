"""变更 → 影响 → 复核。

影响按列判断：只有依赖字段推导指纹发生变化的指标、关联路径才受影响；未受影响、证据完整的指标照常可查。
证据不全（指纹状态 unknown）也按受影响处理。受影响的指标版本立即被后端拦截（问数前核对状态与指纹），
不会因为尚未复核就继续当作旧定义使用。
"""

from __future__ import annotations

from collections import deque
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from avelis import audit, cache
from avelis.db import utcnow
from avelis.governance import access
from avelis.governance.errors import Conflict, Forbidden, Invalid, NotFound
from avelis.governance.metrics import dependency_drift, mark_affected, status_before_affected, transition
from avelis.i18n import Msg
from avelis.models import (
    Answer,
    Asset,
    ChangeEvent,
    ChangeSet,
    Domain,
    Impact,
    JoinPath,
    LineageEdge,
    Metric,
    MetricVersion,
    ReviewTask,
    User,
)

RESOLUTIONS = ("restored", "new_version", "retired")


def _open_review(
    session: Session, change_set: ChangeSet, version: MetricVersion, owner_id: str, reason: str
) -> ReviewTask:
    """同一口径的连续变更共用未完成的复核；卡片数量不参与建单。"""
    task = session.scalar(
        select(ReviewTask).where(
            ReviewTask.object_type == "metric_version", ReviewTask.object_id == version.id, ReviewTask.status == "open"
        )
    )
    if task is None:
        task = ReviewTask(
            change_set_id=change_set.id,
            object_type="metric_version",
            object_id=version.id,
            assignee_id=owner_id,
            status="open",
            note=reason,
        )
        session.add(task)
    return task


def references_versions(session: Session, version_ids: list[str]):
    if session.get_bind().dialect.name == "sqlite":
        elements = func.json_each(Answer.metric_version_ids).table_valued("value")
        return select(1).select_from(elements).where(elements.c.value.in_(version_ids)).exists()
    return or_(*(Answer.metric_version_ids.contains([vid]) for vid in version_ids))


def _update_referencing_answers(session: Session, version_ids, *, restored: bool = False) -> None:
    ids = sorted(set(version_ids))
    for offset in range(0, len(ids), 500):
        batch = ids[offset : offset + 500]
        stmt = update(Answer).where(references_versions(session, batch))
        if restored:
            stmt = stmt.where(Answer.recheck_status == "needs_recheck").values(recheck_status="reconfirmed")
        else:
            stmt = stmt.where(Answer.status == "answered", Answer.recheck_status.is_(None)).values(
                recheck_status="needs_recheck"
            )
        session.execute(stmt.execution_options(synchronize_session="fetch"))


def analyze_change_set(session: Session, change_set: ChangeSet, fp_changes: list[dict[str, Any]]) -> None:
    changed = {(c["asset_id"], c["column"]): c for c in fp_changes}
    impacts = 0

    # 1. 下游资产：自身没有直接变化、但字段推导因上游而变化的资产，以及沿血缘继续传播到的资产
    direct = {
        e.asset_id
        for e in session.scalars(
            select(ChangeEvent).where(
                ChangeEvent.change_set_id == change_set.id,
                ChangeEvent.kind.not_in(("derivation_changed", "upstream_broken")),
            )
        )
    }
    affected_assets: dict[str, list[dict[str, Any]]] = {}
    # 在采集时固定传播路径。此后上游 SQL 可能再变，不用今天的边反推过去的影响。
    field_paths = _field_paths(session, set(changed), direct)
    for (asset_id, column), change in changed.items():
        if asset_id not in direct:
            affected_assets.setdefault(
                asset_id, [{"asset_id": asset_id, "column": column, "status": change["after"]["status"]}]
            )
    for asset_id, path in downstream_assets(session, set(changed)).items():
        if asset_id not in direct:
            affected_assets.setdefault(asset_id, path)
    for asset_id, path in affected_assets.items():
        session.add(
            Impact(
                change_set_id=change_set.id,
                object_type="asset",
                object_id=asset_id,
                level="affected",
                reason="上游字段推导发生变化",
                path=path,
            )
        )
        impacts += 1

    # 2. 指标版本：依赖指纹不一致即受影响
    affected_versions: list[MetricVersion] = []
    versions = session.scalars(
        select(MetricVersion).where(MetricVersion.status.in_(("published", "pending_review", "affected")))
    )
    for version in versions:
        hits = [d for d in version.dependency or [] if (d["asset_id"], d["column"]) in changed]
        if not hits:
            continue
        drift = dependency_drift(session, version)
        if not drift and version.status != "affected":
            continue
        metric = session.get(Metric, version.metric_id)
        cols = "、".join(f"{d['qualified'].split('.', 1)[1]}.{d['column']}" for d in hits)
        if not drift:
            level, reason = "affected", f"依赖字段 {cols} 的推导已恢复为与该版本一致，仍需负责人复核确认"
        elif any(d["current_status"] in ("ok", "broken") for d in drift):
            level, reason = "affected", f"依赖字段 {cols} 的推导已变化"
        else:
            level, reason = "possibly_affected", f"依赖字段 {cols} 的推导证据不全，按受影响处理"
        mark_affected(session, version, reason)
        task = _open_review(session, change_set, version, metric.owner_id, reason)
        session.add(
            Impact(
                change_set_id=change_set.id,
                object_type="metric_version",
                object_id=version.id,
                level=level,
                reason=reason,
                path=[
                    {
                        "asset_id": d["asset_id"],
                        "column": d["column"],
                        "before": d["fingerprint"],
                        "after": changed[(d["asset_id"], d["column"])]["after"].get("fingerprint"),
                        "status": changed[(d["asset_id"], d["column"])]["after"]["status"],
                        "role": d.get("role"),
                        "sources": field_paths.get((d["asset_id"], d["column"]), []),
                        **({"task_id": task.id} if task.change_set_id != change_set.id else {}),
                    }
                    for d in hits
                ],
            )
        )
        impacts += 1
        cache.invalidate_tag(f"metric_version:{version.id}")
        audit.record(
            session,
            None,
            "metric_version.affected",
            "metric_version",
            version.id,
            reason=reason,
            change_set_id=change_set.id,
        )
        affected_versions.append(version)

    # 2b. 派生指标：锁定的组成版本受影响，派生版本随之受影响并生成复核任务
    affected_ids = {v.id for v in affected_versions}
    parents: dict[str, list[MetricVersion]] = {}
    for derived in session.scalars(
        select(MetricVersion).where(
            MetricVersion.kind == "derived", MetricVersion.status.in_(("published", "pending_review", "affected"))
        )
    ):
        for c in derived.components or []:
            parents.setdefault(c["version_id"], []).append(derived)
    # 先找全受影响的版本，再记录每个派生版本直接命中的组成，避免遗漏从较长路径传来的变化。
    pending = deque(affected_ids)
    affected_derived = []
    while pending:
        for parent in parents.get(pending.popleft(), []):
            if parent.id not in affected_ids:
                affected_ids.add(parent.id)
                pending.append(parent.id)
                affected_derived.append(parent)
    _update_referencing_answers(session, affected_ids)
    for derived in affected_derived:
        hit = [c for c in derived.components if c["version_id"] in affected_ids]
        reason = "组成指标受影响：" + "、".join(f"{c['metric_name']} V{c['version_no']}" for c in hit)
        mark_affected(session, derived, reason)
        metric = session.get(Metric, derived.metric_id)
        task = _open_review(session, change_set, derived, metric.owner_id, reason)
        session.add(
            Impact(
                change_set_id=change_set.id,
                object_type="metric_version",
                object_id=derived.id,
                level="affected",
                reason=reason,
                path=[
                    {
                        "component": c["metric_code"],
                        "version_id": c["version_id"],
                        **({"task_id": task.id} if task.change_set_id != change_set.id else {}),
                    }
                    for c in hit
                ],
            )
        )
        cache.invalidate_tag(f"metric_version:{derived.id}")
        audit.record(
            session,
            None,
            "metric_version.affected",
            "metric_version",
            derived.id,
            reason=reason,
            change_set_id=change_set.id,
        )
        impacts += 1

    # 3. 关联路径
    for path in session.scalars(select(JoinPath).where(JoinPath.status == "approved")):
        hits = [d for d in path.dependency or [] if (d["asset_id"], d["column"]) in changed]
        if not hits:
            continue
        reason = "关联键的推导已变化：" + "、".join(d["column"] for d in hits)
        from avelis.governance.joins import reset_approvals

        reset_approvals(session, path, "affected", reason)
        session.add(
            Impact(
                change_set_id=change_set.id,
                object_type="join_path",
                object_id=path.id,
                level="affected",
                reason=reason,
                path=hits,
            )
        )
        left = session.get(Asset, path.left_asset_id)
        owner = session.get(Domain, left.domain_id).owner_id if left.domain_id else path.created_by
        session.add(
            ReviewTask(
                change_set_id=change_set.id,
                object_type="join_path",
                object_id=path.id,
                assignee_id=owner,
                status="open",
                note=reason,
            )
        )
        impacts += 1

    change_set.summary = {**(change_set.summary or {}), "impacts": impacts}
    if impacts == 0:
        change_set.status = "resolved"
        change_set.resolved_at = utcnow()


def _field_paths(session: Session, changed: set[tuple[str, str]], direct: set[str]) -> dict:
    """在本次指纹变化的字段间传播，分别保留取值、筛选、关联的最短证据。"""
    targets: dict[str, set[str]] = {}
    for asset_id, column in changed:
        targets.setdefault(asset_id, set()).add(column)
    if len(targets) < 2 or not direct:
        return {}
    edges: dict[tuple[str, str], list[LineageEdge]] = {}
    for edge in session.scalars(
        select(LineageEdge)
        .where(
            LineageEdge.status == "active",
            LineageEdge.origin.in_(("parsed", "manual")),
            LineageEdge.target_asset_id.in_(targets),
            LineageEdge.source_asset_id.in_(targets),
        )
        .order_by(LineageEdge.id)
    ):
        if edge.source_column:
            edges.setdefault((edge.source_asset_id, edge.source_column), []).append(edge)
    pending = deque((key, key, "value", []) for key in sorted(changed) if key[0] in direct)
    paths: dict[tuple[str, str], list] = {}
    seen = set()
    while pending:
        source, key, role, path = pending.popleft()
        if (source, key, role) in seen:
            continue
        seen.add((source, key, role))
        if path:
            paths.setdefault(key, []).append(path)
        for edge in edges.get(key, []):
            if edge.relation == "table":
                continue
            columns = [edge.target_column] if edge.target_column else sorted(targets[edge.target_asset_id])
            relation = edge.relation
            next_role = role if relation.startswith("value_") else relation
            for column in columns:
                nxt = (edge.target_asset_id, column)
                if nxt != source and nxt in changed and (source, nxt, next_role) not in seen:
                    step = {"asset_id": key[0], "column": key[1], "relation": relation}
                    pending.append((source, nxt, next_role, [*path, step]))
    return paths


def downstream_assets(session: Session, start: set[tuple[str, str]]) -> dict[str, list[dict[str, str]]]:
    """从变化的字段出发，沿已确认血缘（解析、人工）找下游资产，返回每个资产的一条传播路径。"""
    edges = list(
        session.scalars(
            select(LineageEdge).where(LineageEdge.status == "active", LineageEdge.origin.in_(("parsed", "manual")))
        )
    )
    by_source: dict[tuple[str, str], list[LineageEdge]] = {}
    for e in edges:
        if e.source_asset_id:
            by_source.setdefault((e.source_asset_id, e.source_column or ""), []).append(e)
    out: dict[str, list[dict[str, str]]] = {}
    queue = deque((key, [{"asset_id": key[0], "column": key[1]}]) for key in start)
    seen = set(start)
    while queue:
        key, path = queue.popleft()
        for e in by_source.get(key, []):
            targets = [e.target_column] if e.target_column else _all_columns(session, e.target_asset_id)
            for col in targets:
                nxt = (e.target_asset_id, col)
                if nxt in seen:
                    continue
                seen.add(nxt)
                new_path = path + [{"asset_id": e.target_asset_id, "column": col, "relation": e.relation}]
                out.setdefault(e.target_asset_id, new_path)
                queue.append((nxt, new_path))
    for asset_id, _ in start:
        out.pop(asset_id, None)
    return out


def _all_columns(session: Session, asset_id: str) -> list[str]:
    from avelis.models import ColumnVersion

    asset = session.get(Asset, asset_id)
    if asset is None or not asset.current_version_id:
        return []
    return list(
        session.scalars(select(ColumnVersion.name).where(ColumnVersion.asset_version_id == asset.current_version_id))
    )


# --- 复核 -------------------------------------------------------------------------


def resolve_task(
    session: Session,
    actor: User,
    task: ReviewTask,
    resolution: str,
    note: str,
    linked_metric_version_id: str | None = None,
) -> ReviewTask:
    if task.status != "open":
        raise Conflict("复核任务已处理")
    if resolution not in RESOLUTIONS:
        raise Invalid(Msg("处理方式只能是：{resolutions}", resolutions="、".join(RESOLUTIONS)))
    if task.assignee_id != actor.id and not access.is_admin(session, actor):
        raise Forbidden("只有任务负责人可以处理")
    if not note:
        raise Invalid("必须填写处理理由")
    if task.object_type == "metric_version":
        _resolve_metric(session, actor, task, resolution, note, linked_metric_version_id)
    elif task.object_type == "join_path":
        _resolve_join_path(session, task, resolution)
    task.status = "resolved"
    task.resolution = resolution
    task.note = note
    task.resolved_by = actor.id
    task.resolved_at = utcnow()
    task.linked_metric_version_id = linked_metric_version_id
    session.flush()
    audit.record(
        session,
        actor,
        "review_task.resolve",
        "review_task",
        task.id,
        resolution=resolution,
        note=note,
        target_type=task.object_type,
        target_id=task.object_id,
        linked=linked_metric_version_id,
    )
    _maybe_close_change_sets(session)
    return task


def _resolve_metric(
    session: Session, actor: User, task: ReviewTask, resolution: str, note: str, linked_id: str | None
) -> None:
    version = session.get(MetricVersion, task.object_id)
    if version.status != "affected":
        raise Conflict(Msg("指标版本当前为 {status}，不是受影响状态", status=version.status))
    if resolution == "restored":
        drift = dependency_drift(session, version)
        if drift:
            raise Conflict(
                "当前定义仍与该版本不一致，不能按“已恢复”处理。请先在数据库恢复原定义并重新采集", drift=drift
            )
        if status_before_affected(session, version) != "published":
            # 受影响前尚未批准：只能回到待批准，由复核者按正式流程批准（含禁止自审与发布检查）
            transition(session, version, "pending_review", actor, f"复核：依赖已恢复，回到待批准。{note}")
            return
        transition(session, version, "published", actor, f"复核：已恢复原定义。{note}")
        _update_referencing_answers(session, [version.id], restored=True)
        return
    if resolution == "new_version":
        if not linked_id:
            raise Invalid("选择“发布新口径”时必须指定已发布的新指标版本")
        linked = session.get(MetricVersion, linked_id)
        if linked is None or linked.status != "published":
            raise Conflict("指定的新口径必须是已发布的指标版本")
        if linked.id == version.id:
            raise Invalid("新口径不能是受影响的版本本身")
    action = "改用新口径" if resolution == "new_version" else "停用"
    transition(session, version, "retired", actor, f"复核：{action}。{note}")
    audit.record(
        session,
        actor,
        "metric_version.invalidated",
        "metric_version",
        version.id,
        resolution=resolution,
        review_task_id=task.id,
        replacement_version_id=linked_id,
    )


def _resolve_join_path(session: Session, task: ReviewTask, resolution: str) -> None:
    path = session.get(JoinPath, task.object_id)
    if resolution == "restored":
        from avelis.governance.joins import drift

        if drift(session, path):
            raise Conflict("关联键当前推导仍与批准时不一致")
        path.status = "pending"  # 依据已恢复：仍须涉及的各业务域负责人重新批准
    else:
        path.status = "rejected"


def _maybe_close_change_sets(session: Session) -> None:
    """关闭没有未决复核的变更集：本组的任务都已处理，且本组影响的指标版本不再处于“受影响”。"""
    for cs in session.scalars(select(ChangeSet).where(ChangeSet.status == "open")):
        if session.scalar(
            select(ReviewTask.id).where(ReviewTask.change_set_id == cs.id, ReviewTask.status == "open").limit(1)
        ):
            continue
        affected = [
            i
            for i in session.scalars(
                select(Impact).where(Impact.change_set_id == cs.id, Impact.object_type == "metric_version")
            )
            if (v := session.get(MetricVersion, i.object_id)) is not None and v.status == "affected"
        ]
        if not affected:
            cs.status = "resolved"
            cs.resolved_at = utcnow()


def task_or_404(session: Session, task_id: str) -> ReviewTask:
    task = session.get(ReviewTask, task_id)
    if task is None:
        raise NotFound("复核任务不存在")
    return task
