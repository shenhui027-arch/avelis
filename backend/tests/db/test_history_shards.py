"""迁移 0036、事务级分片锁与分批清理的 PostgreSQL 回归。"""

from datetime import timedelta

import pytest
from alembic import command
from sqlalchemy import event, inspect, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from avelis import audit
from avelis.db import session_scope, utcnow
from avelis.devtools import alembic_config
from avelis.history import integrity, retention
from avelis.models import Asset, AssetVersion, AuditEvent, CollectionRun, Datasource, HistoryAnchor, LineageEdge

pytestmark = pytest.mark.db


def _verify(engine):
    with Session(engine) as session:
        session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        report = integrity.verify(session)
        head = integrity.chain_head(session)
        if report["ok"]:
            assert report["head"] == {"seq": head["seq"], "hash": head["hash"]}
        return report


def _shard(session):
    return session.scalar(text("SELECT pg_current_xact_id()::text::bigint % :n"), {"n": integrity.SHARDS})


def _choose_shard(session, accept):
    for _ in range(integrity.SHARDS * 8):
        shard = _shard(session)
        if accept(shard):
            return shard
        session.rollback()
    pytest.fail("未取得所需的事务分片")


def test_migration_preserves_legacy_hash_and_only_clean_shards_can_downgrade(history_schema):
    engine = history_schema
    cfg = alembic_config()
    command.downgrade(cfg, "0035_ai_dashboards")
    with engine.begin() as conn:
        conn.execute(
            text("""
            INSERT INTO audit_event (id, at, actor_name, action, object_type, detail)
            VALUES ('legacy', now(), 'system', 'test.legacy', 'test', '{}')
        """)
        )
    with engine.connect() as conn:
        old = conn.execute(text("SELECT chain_seq, prev_hash, row_hash FROM audit_event WHERE id = 'legacy'")).one()
    command.upgrade(cfg, "head")
    with engine.connect() as conn:
        heads = conn.execute(text("SELECT id, last_seq, last_hash FROM history_chain_head ORDER BY id")).all()
        assert heads[0] == (0, old.chain_seq, old.row_hash)
        assert heads[1:] == [(k, 0, integrity.GENESIS) for k in range(1, integrity.SHARDS)]
        assert tuple(
            conn.execute(
                text("SELECT chain_shard, chain_seq, prev_hash, row_hash FROM audit_event WHERE id = 'legacy'")
            ).one()
        ) == (0, *old)
        inspector = inspect(conn)
        for t in integrity.TABLES:
            uniques = {u["name"]: u["column_names"] for u in inspector.get_unique_constraints(t.name)}
            assert uniques[f"uq_{t.name}_chain_shard_seq"] == ["chain_shard", "chain_seq"]
            assert f"uq_{t.name}_chain_seq" not in uniques
            triggers = conn.scalars(
                text("SELECT tgname FROM pg_trigger WHERE tgrelid = to_regclass(:name)"), {"name": t.name}
            )
            expected = {"avelis_chain_insert", "avelis_append_only", "avelis_no_truncate", "avelis_chain_seal"}
            assert expected <= set(triggers)
    assert _verify(engine)["ok"]
    command.downgrade(cfg, "0035_ai_dashboards")
    with engine.connect() as conn:
        restored = conn.execute(text("SELECT id, last_seq, last_hash FROM history_chain_head")).one()
        assert restored == (1, old.chain_seq, old.row_hash)
    command.upgrade(cfg, "head")
    with Session(engine) as s:
        _choose_shard(s, lambda k: k != 0)
        row = audit.record(s, None, "test.new", "test")
        s.commit()
        row_id = row.id
    with pytest.raises(RuntimeError, match="以外的历史行"):
        command.downgrade(cfg, "0035_ai_dashboards")
    assert _verify(engine)["ok"]
    with engine.begin() as conn:
        conn.execute(text("SET LOCAL session_replication_role = replica"))
        conn.execute(text("DELETE FROM audit_event WHERE id = :id"), {"id": row_id})
    with pytest.raises(RuntimeError, match="链头已离开起点"):
        command.downgrade(cfg, "0035_ai_dashboards")


@pytest.mark.parametrize("same", [False, True], ids=["different-shards", "same-shard"])
def test_only_writers_on_the_same_shard_wait(history_schema, same):
    with Session(history_schema) as a, Session(history_schema) as b:
        shard_a = _shard(a)
        shard_b = _choose_shard(b, lambda k: (k == shard_a) == same)
        row_a = audit.record(a, None, "test.lock.a", "test")
        a.flush()
        a.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        a.refresh(row_a)
        assert row_a.chain_shard == shard_a and row_a.chain_seq == 1
        b.execute(text("SET LOCAL lock_timeout = '1s'"))
        row_b = audit.record(b, None, "test.lock.b", "test")
        b.flush()
        if same:
            with pytest.raises(DBAPIError) as error:
                b.commit()
            assert error.value.orig.sqlstate == "55P03"
            b.rollback()
        else:
            b.commit()
            assert row_b.chain_shard == shard_b and row_b.chain_seq == 1
        a.commit()
    report = _verify(history_schema)
    assert report["ok"] and report["checked_rows"] == (1 if same else 2)


@pytest.mark.parametrize(
    ("sql", "index", "kind"),
    [
        ("UPDATE audit_event SET action = 'changed' WHERE id = :id", 1, "content_mismatch"),
        ("DELETE FROM audit_event WHERE id = :id", 1, "gap_unregistered"),
        ("DELETE FROM audit_event WHERE id = :id", 2, "head_mismatch"),
    ],
)
def test_unregistered_changes_are_located_within_shard(history_schema, sql, index, kind):
    with session_scope() as s:
        shard = _shard(s)
        ids = [audit.record(s, None, f"test.{i}", "test").id for i in range(3)]
    with history_schema.begin() as conn:
        conn.execute(text("SET LOCAL session_replication_role = replica"))
        conn.execute(text(sql), {"id": ids[index]})
    issue = _verify(history_schema)["first_break"]
    assert (issue["kind"], issue["shard"]) == (kind, shard)


@pytest.mark.parametrize("id_limit", [2, 3])
def test_purge_batches_allow_a_concurrent_audit_commit(history_schema, monkeypatch, id_limit):
    now = utcnow() + timedelta(days=2)
    with session_scope() as s:
        for i in range(8):
            audit.record(s, None, f"test.old.{i}", "test")
    monkeypatch.setattr(retention, "BATCH", 3)
    monkeypatch.setattr(retention, "ANCHOR_ID_LIMIT", id_limit)
    concurrent = []
    holes = retention._holes

    def write_during_delete(session, deleted):
        # 此时清理事务已 DELETE，尚未写锚点、尚未提交。
        if not concurrent:
            with Session(history_schema) as other:
                other.execute(text("SET LOCAL lock_timeout = '1s'"))
                row = audit.record(other, None, "test.live", "test")
                row.at = now
                other.commit()
                concurrent.append(row.id)
        return holes(session, deleted)

    monkeypatch.setattr(retention, "_holes", write_during_delete)
    dry = retention.purge(retention_days=1, now=now, dry_run=True)
    assert dry["counts"] == {"audit_event": 8} and not concurrent
    result = retention.purge(retention_days=1, now=now)
    assert result["status"] == "purged" and result["counts"] == dry["counts"]
    assert result["batches"] == 3
    with Session(history_schema) as s:
        assert s.get(AuditEvent, concurrent[0]).action == "test.live"
        anchors = list(s.scalars(select(HistoryAnchor).order_by(HistoryAnchor.at)))
        if id_limit < 3:
            assert "anchors" not in result and result["anchor_count"] == 3
            assert result["last_anchor_id"] == anchors[-1].id
        else:
            assert result["anchors"] == [a.id for a in anchors]
        assert [a.counts["audit_event"] for a in anchors] == [3, 3, 2]
        assert all(a.gaps and all("shard" in g for g in a.gaps) for a in anchors)
        detail = s.scalar(select(AuditEvent.detail).where(AuditEvent.action == "history.purge"))
        assert detail["batches"] == detail["anchors"] == 3
    assert _verify(history_schema)["ok"]


def test_asset_lock_timeout_preserves_previous_batches(history_schema, monkeypatch):
    old = utcnow() - timedelta(days=10)
    with session_scope() as s:
        ds = Datasource(name="test", kind="fake", host="unused", port=0, is_test_adapter=True)
        s.add(ds)
        s.flush()
        asset = Asset(datasource_id=ds.id, catalog_name="c", db_name="db", name="t", kind="table")
        run = CollectionRun(datasource_id=ds.id, trigger="manual", status="succeeded", finished_at=old)
        s.add_all([asset, run])
        s.flush()
        v = AssetVersion(
            asset_id=asset.id,
            version_no=1,
            observed_run_id=run.id,
            last_seen_run_id=run.id,
            kind="table",
            catalog_name="c",
            db_name="db",
            name="t",
            content_hash="v",
            superseded_at=old,
        )
        edge = LineageEdge(
            origin="manual", source_ref="t", relation="value_direct", status="superseded", superseded_at=old
        )
        s.add_all([v, edge])
        s.flush()
        version_id, edge_id = v.id, edge.id
    timeouts = []

    def capture_lock_timeout(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("LOCK TABLE asset,"):
            cursor.execute("SHOW lock_timeout")
            timeouts.append(cursor.fetchone()[0])

    waits = []
    monkeypatch.setattr(retention.time, "sleep", waits.append)
    with history_schema.connect() as other:
        other.execute(text("LOCK TABLE asset IN ROW EXCLUSIVE MODE"))
        event.listen(history_schema, "before_cursor_execute", capture_lock_timeout)
        try:
            result = retention.purge(retention_days=1)
        finally:
            event.remove(history_schema, "before_cursor_execute", capture_lock_timeout)
    assert timeouts == ["2s"] * 5
    assert waits == [2, 4, 6, 8]
    assert result["status"] == "partial" and "55P03" in result["reason"] and "asset_version" in result["reason"]
    assert result["counts"] == {"lineage_edge": 1} and len(result["anchors"]) == result["batches"] == 1
    with Session(history_schema) as s:
        assert s.get(AssetVersion, version_id) and s.get(LineageEdge, edge_id) is None
        detail = s.scalar(select(AuditEvent.detail).where(AuditEvent.action == "history.purge"))
        assert detail["status"] == "partial" and detail["counts"] == result["counts"]
        assert detail["reason"] == result["reason"]
    assert _verify(history_schema)["ok"]
    assert retention.purge(retention_days=1)["counts"]["asset_version"] == 1
    assert _verify(history_schema)["ok"]


def test_delete_count_mismatch_rolls_back_and_audits(history_schema):
    with session_scope() as s:
        for action in ("test.skip", "test.delete"):
            audit.record(s, None, action, "test").at = utcnow() - timedelta(days=10)
    # 本测试的临时 schema 中跳过一条 DELETE，验证 RETURNING 计数与整批回滚。
    with history_schema.begin() as conn:
        conn.execute(
            text("""
            CREATE FUNCTION skip_one_delete() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RETURN NULL; END $$
        """)
        )
        conn.execute(
            text("""
            CREATE TRIGGER skip_one_delete BEFORE DELETE ON audit_event FOR EACH ROW
            WHEN (OLD.action = 'test.skip') EXECUTE FUNCTION skip_one_delete()
        """)
        )
    with pytest.raises(RuntimeError, match="实际删除 1 行"):
        retention.purge(retention_days=1)
    with Session(history_schema) as s:
        assert set(s.scalars(select(AuditEvent.action))) == {"test.skip", "test.delete", "history.purge"}
        detail = s.scalar(select(AuditEvent.detail).where(AuditEvent.action == "history.purge"))
        assert detail["status"] == "partial" and detail["counts"] == {} and detail["batches"] == 0
    assert _verify(history_schema)["ok"]


def test_unsealed_rows_count_beyond_issue_limit(history_schema):
    with history_schema.begin() as conn:
        conn.execute(text("SET LOCAL session_replication_role = replica"))
        conn.execute(
            text("""
            INSERT INTO audit_event (id, at, actor_name, action, object_type, detail)
            SELECT i::text, now(), 'system', 'test.unsealed', 'test', '{}' FROM generate_series(1, :n) i
        """),
            {"n": integrity.ISSUE_LIMIT + 7},
        )
    report = _verify(history_schema)
    assert report["checked_rows"] == 0
    assert report["tables"]["audit_event"] == report["issue_count"] == integrity.ISSUE_LIMIT + 7
    assert len(report["issues"]) == integrity.ISSUE_LIMIT
    assert report["first_break"] == report["issues"][0]
    assert all(i["kind"] == "unsealed" and i["shard"] is None for i in report["issues"])


def test_purge_expands_a_legacy_gap_only_once(history_schema):
    cfg = alembic_config()
    command.downgrade(cfg, "0035_ai_dashboards")
    now = utcnow()
    with history_schema.begin() as conn:
        for seq in range(1, 6):
            conn.execute(
                text("""
                INSERT INTO audit_event (id, at, actor_name, action, object_type, detail)
                VALUES (:id, :at, 'system', 'test.legacy', 'test', '{}')
            """),
                {"id": str(seq), "at": now - timedelta(days=10) if seq <= 4 else now},
            )
    with history_schema.begin() as conn:
        hashes = dict(conn.execute(text("SELECT chain_seq, row_hash FROM audit_event")).all())
        conn.execute(text("SET LOCAL avelis.history_purge = 'on'"))
        conn.execute(text("DELETE FROM audit_event WHERE chain_seq BETWEEN 2 AND 3"))
        conn.execute(
            text("""
            INSERT INTO history_anchor (id, kind, at, cutoff, retention_days, counts, gaps, actor_name)
            VALUES ('old-anchor', 'purge', :now, :now, 1, '{"audit_event": 2}',
                    jsonb_build_array(jsonb_build_object('from_seq', 2, 'to_seq', 3,
                        'before_hash', CAST(:before AS text), 'last_hash', CAST(:last AS text))), 'system')
        """),
            {"now": now, "before": hashes[1], "last": hashes[3]},
        )
    command.upgrade(cfg, "head")
    assert _verify(history_schema)["ok"]
    result = retention.purge(retention_days=1, now=now)
    assert result["counts"] == {"audit_event": 2} and len(result["anchors"]) == 1
    with Session(history_schema) as s:
        anchor = s.get(HistoryAnchor, result["anchors"][0])
        assert anchor.gaps == [dict(shard=0, from_seq=1, to_seq=4, before_hash=integrity.GENESIS, last_hash=hashes[4])]
    assert _verify(history_schema)["ok"]
