"""保留期清理（ADR 0008 第 5 点）。

- 截止时间 = 现在 − AVELIS_HISTORY_RETENTION_DAYS（默认 1095 天；0 表示不清理）。
- 不删当前生效的版本、不删仍被非终态口径版本引用的版本、不删未处理的变更集。
- 专用路径：同一事务内 SET LOCAL avelis.history_purge = on，只追加触发器只在此标志下放行 DELETE（TRUNCATE 一律拒绝）。
- 先核验、后清理：链不完整就不清理，如实报告。
- 清理锚点：每批删除链上行时追加一条 history_anchor，登记本批形成或扩大的序号空洞及两端哈希，
  剩余的链仍可核验；清理写审计。
"""

from __future__ import annotations

import time
from collections import Counter, defaultdict
from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from avelis import audit
from avelis.config import get_settings
from avelis.db import advisory_lock, session_factory, utcnow
from avelis.governance.derived import MAX_DEPTH
from avelis.history import integrity
from avelis.i18n import gettext
from avelis.models import HistoryAnchor, User

ACTIVE_METRIC_STATUSES = ("draft", "pending_review", "published", "affected")


class PurgeRefused(Exception):
    """链核验未通过：不清理。report 为核验结果。"""

    def __init__(self, report: dict[str, Any]):
        super().__init__("历史哈希链核验未通过，未执行清理")
        self.report = report


BATCH = 2000
RETRIES = 5
ANCHOR_ID_LIMIT = 100
RETRY_STATES = {"55P03", "57014", "40P01", "40001", "23503"}

# 字典顺序即清理顺序。预览在同一快照内排除将被先删除的引用方，实际清理直接看当时仍存在的引用。
CANDIDATES = {
    "lineage_edge": "SELECT id FROM lineage_edge WHERE status = 'superseded' AND superseded_at < :cutoff",
    "grain": "SELECT id FROM grain WHERE superseded_at < :cutoff",
    "asset_version": """
        WITH RECURSIVE pinned(id, depth) AS (
               SELECT id, 0 FROM metric_version WHERE status = ANY(:statuses)
               UNION
               SELECT child.id, p.depth + 1 FROM pinned p
               JOIN metric_version parent ON parent.id = p.id
               CROSS JOIN LATERAL jsonb_array_elements(
                 CASE WHEN jsonb_typeof(parent.components) = 'array' THEN parent.components ELSE '[]'::jsonb END
               ) c
               JOIN metric_version child ON child.id = c->>'version_id'
               WHERE p.depth < {pin_depth}),
             protected_versions AS (
               SELECT e.value->>'version_id' AS version_id
               FROM metric_version r JOIN (SELECT DISTINCT id FROM pinned) p ON p.id = r.id,
                    jsonb_each(r.asset_versions) e
               WHERE jsonb_typeof(r.asset_versions) = 'object' AND e.value->>'version_id' IS NOT NULL)
        SELECT v.id FROM asset_version v
        WHERE v.superseded_at < :cutoff
          AND NOT EXISTS (SELECT 1 FROM asset a WHERE a.current_version_id = v.id)
          AND v.id NOT IN (SELECT version_id FROM protected_versions)
          AND NOT EXISTS (SELECT 1 FROM lineage_edge l WHERE l.target_asset_version_id = v.id {edges})
          AND NOT EXISTS (SELECT 1 FROM grain g WHERE g.asset_version_id = v.id {grains})""",
    "change_set": """
        SELECT cs.id FROM change_set cs WHERE cs.status = 'resolved' AND cs.window_end < :cutoff
          AND NOT EXISTS (SELECT 1 FROM review_task t WHERE t.change_set_id = cs.id AND t.status <> 'resolved')""",
    "audit_event": "SELECT id FROM audit_event WHERE at < :cutoff",
    "analysis_dataset": """
        SELECT d.id FROM analysis_dataset d JOIN analysis_run r ON r.id = d.run_id
        WHERE d.created_at < :cutoff AND r.finished_at < :cutoff""",
    "answer": """
        SELECT a.id FROM answer a WHERE a.asked_at < :cutoff
          AND NOT EXISTS (SELECT 1 FROM verified_query vq WHERE vq.source_answer_id = a.id)
          AND NOT EXISTS (SELECT 1 FROM analysis_dataset ad WHERE ad.answer_id = a.id {datasets})""",
    "metric_version_transition": """
        SELECT t.id FROM metric_version_transition t WHERE t.at < :cutoff
          AND t.id <> (SELECT l.id FROM metric_version_transition l WHERE l.metric_version_id = t.metric_version_id
                       ORDER BY l.at DESC, l.chain_seq DESC NULLS LAST, l.chain_shard DESC, l.id DESC LIMIT 1)""",
    "column_fingerprint": "SELECT id FROM column_fingerprint WHERE superseded_at < :cutoff",
    "identity_link": "SELECT id FROM identity_link WHERE superseded_at < :cutoff",
    "collection_run": """
        SELECT r.id FROM collection_run r WHERE r.finished_at < :cutoff
          AND NOT EXISTS (SELECT 1 FROM asset_version v WHERE v.observed_run_id = r.id {versions})
          AND NOT EXISTS (SELECT 1 FROM change_set cs WHERE cs.run_id = r.id {sets})
          AND r.id <> (SELECT l.id FROM collection_run l WHERE l.datasource_id = r.datasource_id
                       ORDER BY l.started_at DESC LIMIT 1)
          AND r.id NOT IN (SELECT l.id FROM collection_run l WHERE l.datasource_id = r.datasource_id
                           AND l.status = 'succeeded' ORDER BY l.started_at DESC LIMIT 1)""",
}
# 子行按从属关系展开；删除时逆序，确保 parse_result 先于 definition。
CHILDREN = {
    "asset_version": (
        ("column_version", "asset_version", "asset_version_id"),
        ("definition", "asset_version", "asset_version_id"),
        ("parse_result", "definition", "definition_id"),
    ),
    "change_set": (
        ("review_task", "change_set", "change_set_id"),
        ("impact", "change_set", "change_set_id"),
        ("change_event", "change_set", "change_set_id"),
    ),
}
LOCK_TABLES = {"asset_version": "asset, metric_version, lineage_edge, grain", "change_set": "review_task"}


def _candidate_sql(table: str, *, preview: bool = False) -> str:
    return CANDIDATES[table].format(
        pin_depth=MAX_DEPTH + 1,
        edges="AND NOT (l.status = 'superseded' AND l.superseded_at < :cutoff)" if preview else "",
        grains="AND (g.superseded_at IS NULL OR g.superseded_at >= :cutoff)" if preview else "",
        datasets="AND ad.id NOT IN (SELECT id FROM eligible_analysis_dataset)" if preview else "",
        versions="AND v.id NOT IN (SELECT id FROM eligible_asset_version)" if preview else "",
        sets="AND cs.id NOT IN (SELECT id FROM eligible_change_set)" if preview else "",
    )


def _preview(session: Session, cutoff: datetime) -> dict[str, int]:
    queries = {}
    for table in CANDIDATES:
        queries[table] = _candidate_sql(table, preview=True)
        for child, parent, key in CHILDREN.get(table, ()):
            queries[child] = f"SELECT id FROM {child} WHERE {key} IN (SELECT id FROM eligible_{parent})"
    queries["history_mark"] = " UNION ALL ".join(
        f"SELECT m.id FROM history_mark m JOIN eligible_{t} e ON m.row_id = e.id WHERE m.table_name = '{t}'"
        for t in queries
        if t in integrity.BY_NAME
    )
    ctes = ", ".join(f"eligible_{t} AS ({query})" for t, query in queries.items())
    counts = " UNION ALL ".join(f"SELECT '{t}', count(*) FROM eligible_{t}" for t in queries)
    params = {"cutoff": cutoff, "statuses": list(ACTIVE_METRIC_STATUSES)}
    return {t: n for t, n in session.execute(text(f"WITH {ctes} {counts}"), params) if n}


def _ranges(seqs: list[int]) -> Iterator[tuple[int, int]]:
    """将本批序号折叠为不相交的连续区间。"""
    if not seqs:
        return
    ordered = sorted(seqs)
    start = end = ordered[0]
    for seq in ordered[1:]:
        if seq != end + 1:
            yield start, end
            start = seq
        end = seq
    yield start, end


def _neighbor_sql(*, previous: bool) -> str:
    # 每张表按复合唯一索引只取一个邻居，再从最多十行里取最近的一个。
    bound = "chain_seq < d.start_seq" if previous else "chain_seq > d.end_seq AND chain_seq <= :head"
    order = "DESC" if previous else "ASC"
    column = "row_hash" if previous else "prev_hash"
    parts = [
        f"(SELECT chain_seq, {column} AS hash FROM {t.name} WHERE chain_shard = :shard AND {bound} "
        f"ORDER BY chain_seq {order} LIMIT 1)"
        for t in integrity.TABLES
    ]
    return f"SELECT * FROM ({' UNION ALL '.join(parts)}) neighbors ORDER BY chain_seq {order} LIMIT 1"


def _holes(session: Session, deleted: dict[int, list[int]]) -> list[dict]:
    """按连续段找两侧最近的存留行，一次 SQL 往返处理一个分片的所有段。"""
    sql = text(f"""
        WITH holes AS (
            SELECT DISTINCT coalesce(p.chain_seq + 1, 1) AS start_seq, coalesce(n.chain_seq - 1, :head) AS end_seq,
                            coalesce(p.hash, :genesis) AS before_hash, coalesce(n.hash, :head_hash) AS last_hash
            FROM unnest(CAST(:starts AS bigint[]), CAST(:ends AS bigint[])) d(start_seq, end_seq)
            LEFT JOIN LATERAL ({_neighbor_sql(previous=True)}) p ON true
            LEFT JOIN LATERAL ({_neighbor_sql(previous=False)}) n ON true
        )
        SELECT * FROM holes
        EXCEPT
        SELECT (g->>'from_seq')::bigint, (g->>'to_seq')::bigint, g->>'before_hash', g->>'last_hash'
        FROM history_anchor a, jsonb_array_elements(a.gaps) g WHERE coalesce((g->>'shard')::int, 0) = :shard
        ORDER BY 1, 2
    """)
    gaps = []
    for shard, seqs in sorted(deleted.items()):
        if not seqs:
            continue
        head, head_hash = session.execute(
            text("SELECT last_seq, last_hash FROM history_chain_head WHERE id = :shard"), {"shard": shard}
        ).one()
        starts, ends = zip(*_ranges(seqs), strict=True)
        params = dict(
            shard=shard, head=head, head_hash=head_hash, genesis=integrity.GENESIS, starts=list(starts), ends=list(ends)
        )
        for start, end, before, last in session.execute(sql, params):
            gaps.append(dict(shard=shard, from_seq=start, to_seq=end, before_hash=before, last_hash=last))
    return gaps


def _delete_batch(
    session: Session, table: str, cutoff: datetime, days: int, actor: User | None
) -> tuple[dict[str, int], str | None]:
    session.execute(text("SET LOCAL lock_timeout = '2s'"))
    session.execute(text("SET LOCAL statement_timeout = '60s'"))
    session.execute(text("SET LOCAL avelis.history_purge = 'on'"))
    params = {"batch": BATCH, "cutoff": cutoff, "statuses": list(ACTIVE_METRIC_STATUSES)}
    candidates = _candidate_sql(table)
    if table in LOCK_TABLES:
        # 空类别无需挡住写入。真正的候选在取得锁后重新选择。
        if not session.scalar(text(f"SELECT EXISTS ({candidates})"), params):
            return {}, None
        session.execute(text(f"LOCK TABLE {LOCK_TABLES[table]} IN SHARE MODE"))
    ids = list(session.scalars(text(candidates + " ORDER BY id LIMIT :batch"), params))
    if not ids:
        return {}, None
    selected = {table: ids}
    for child, parent, key in CHILDREN.get(table, ()):
        selected[child] = list(
            session.scalars(text(f"SELECT id FROM {child} WHERE {key} = ANY(:ids)"), {"ids": selected[parent]})
        )
    marks = []
    for name, keys in selected.items():
        if keys and name in integrity.BY_NAME:
            marks.extend(
                session.scalars(
                    text("SELECT id FROM history_mark WHERE table_name = :name AND row_id = ANY(:ids)"),
                    {"name": name, "ids": keys},
                )
            )
    selected["history_mark"] = marks

    counts = {}
    deleted = defaultdict(list)
    for name, keys in reversed(selected.items()):
        if not keys:
            continue
        returning = "id, chain_shard, chain_seq" if name in integrity.BY_NAME else "id, NULL, NULL"
        rows = session.execute(text(f"DELETE FROM {name} WHERE id = ANY(:ids) RETURNING {returning}"), {"ids": keys})
        removed = 0
        for _, shard, seq in rows:
            removed += 1
            if seq is not None:
                deleted[shard].append(seq)
        if removed != len(keys):
            raise RuntimeError(
                gettext(
                    "{table} 选中 {expected} 行，实际删除 {removed} 行，本批已回滚，请核验历史",
                    table=name,
                    expected=len(keys),
                    removed=removed,
                )
            )
        counts[name] = removed
    if not deleted:
        return counts, None
    anchor = HistoryAnchor(
        kind="purge",
        cutoff=cutoff,
        retention_days=days,
        counts=counts,
        gaps=_holes(session, deleted),
        actor_name=actor.username if actor else audit.SYSTEM,
    )
    session.add(anchor)
    session.flush()
    return counts, anchor.id


def purge(
    *, retention_days: int | None = None, now: datetime | None = None, actor: User | None = None, dry_run: bool = False
) -> dict[str, Any]:
    days = get_settings().history_retention_days if retention_days is None else retention_days
    if days <= 0:
        return {"status": "disabled", "retention_days": days}
    cutoff = (now or utcnow()) - timedelta(days=days)
    with advisory_lock("history_purge"):
        return _purge_once(cutoff, days, actor, dry_run)


def _purge_once(cutoff: datetime, days: int, actor: User | None, dry_run: bool) -> dict[str, Any]:
    base = {"cutoff": cutoff.isoformat(), "retention_days": days}
    factory = session_factory()
    with factory() as snap:
        snap.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        snap.execute(text("SET TRANSACTION READ ONLY"))
        report = integrity.verify(snap)
        if report["ok"] and dry_run:
            return {"status": "dry_run", **base, "counts": _preview(snap, cutoff)}
    if not report["ok"]:
        _record_refusal(actor, cutoff, days, report)
        raise PurgeRefused(report)

    totals: Counter[str] = Counter()
    batches = anchor_count = 0
    anchors = []
    last_anchor = None

    def finish(status: str, **detail: Any) -> dict[str, Any]:
        result = dict(status=status, **base, counts=dict(totals), batches=batches, **detail)
        with factory.begin() as session:
            audit.record(
                session,
                actor,
                "history.purge",
                "history",
                None,
                **result,
                anchors=anchor_count,
                last_anchor_id=last_anchor,
            )
        if anchor_count <= ANCHOR_ID_LIMIT:
            result["anchors"] = anchors
        else:
            result.update(anchor_count=anchor_count, last_anchor_id=last_anchor)
        return result

    for table in CANDIDATES:
        failures = 0
        while True:
            try:
                with factory.begin() as session:
                    counts, anchor = _delete_batch(session, table, cutoff, days, actor)
            except DBAPIError as exc:
                state = getattr(exc.orig, "sqlstate", None)
                if state not in RETRY_STATES:
                    raise
                failures += 1
                if failures == RETRIES:
                    return finish(
                        "partial",
                        reason=gettext(
                            "清理 {table} 连续 {attempts} 批失败（SQLSTATE {state}）",
                            table=table,
                            attempts=failures,
                            state=state,
                        ),
                    )
                time.sleep(min(2 * failures, 10))
                continue
            except RuntimeError as exc:
                finish("partial", reason=str(exc))
                raise
            if not counts:
                break
            failures = 0
            batches += 1
            totals.update(counts)
            if anchor:
                anchor_count += 1
                last_anchor = anchor
                if anchor_count <= ANCHOR_ID_LIMIT:
                    anchors.append(anchor)
    return finish("purged" if batches else "nothing")


def _record_refusal(actor: User | None, cutoff: datetime, days: int, report: dict[str, Any]) -> None:
    session = session_factory()()
    try:
        audit.record(
            session,
            actor,
            "history.purge_refused",
            "history",
            None,
            cutoff=cutoff.isoformat(),
            retention_days=days,
            first_break=report["first_break"],
            issue_count=report["issue_count"],
        )
        session.commit()
    finally:
        session.close()


def purge_due() -> bool:
    """worker 用：保留期开启，且距上次清理（以审计为准，含被拒绝的）已超过 AVELIS_HISTORY_PURGE_INTERVAL_HOURS。"""
    settings = get_settings()
    if settings.history_retention_days <= 0:
        return False
    session = session_factory()()
    try:
        last = session.execute(
            text("SELECT max(at) FROM audit_event WHERE action IN ('history.purge', 'history.purge_refused')")
        ).scalar()
    finally:
        session.close()
    return last is None or utcnow() - last >= timedelta(hours=settings.history_purge_interval_hours)
