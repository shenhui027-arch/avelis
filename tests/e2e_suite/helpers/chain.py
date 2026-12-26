"""Exercise append-only storage and the verifier without disabling DB guards."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError


def check_status(admin):
    from avelis.history import integrity

    response = admin.get("/api/history/status")
    assert response.status_code == 200
    status = response.json()
    head = status["chain_head"]
    shards = head["shards"]
    assert sorted(r["shard"] for r in shards) == list(range(integrity.SHARDS))
    values = [(r["shard"], r["seq"], r["hash"]) for r in shards]
    aggregate = integrity.combined_head(values)
    assert aggregate["seq"] == head["seq"] == status["chained_rows"] > 0
    assert head["hash"] == aggregate["hash"]
    assert isinstance(status["anchors"], list)
    verified = admin.get("/api/history/verify", timeout=120).json()
    assert verified["ok"] and verified["head"] == aggregate and verified["issue_count"] == 0
    assert verified["anchors"] >= len(status["anchors"])
    return verified


@contextmanager
def damaged_copy(server, monkeypatch, *, field="digest"):
    """Only the read result for this test's own row is different in memory."""
    from avelis import audit
    from avelis.history import integrity

    with server.db_handle.factory.begin() as session:
        event_id = audit.record(session, None, "acceptance.check", "history").id
    with server.db_handle.engine.connect() as conn:
        target = conn.execute(
            text("SELECT chain_shard, chain_seq FROM audit_event WHERE id = :id"), {"id": event_id}
        ).one()
    assert target.chain_seq > 0
    mutation = {
        "digest": "UPDATE audit_event SET action = 'changed' WHERE id = :id",
        "row_hash": "UPDATE audit_event SET row_hash = 'changed' WHERE id = :id",
    }[field]
    with pytest.raises(DBAPIError, match="avelis_history_append_only"), server.db_handle.engine.begin() as conn:
        conn.execute(text(mutation), {"id": event_id})

    original = integrity.iter_shard

    def read_snapshot(session, shard):
        for row in original(session, shard):
            if row.table == "audit_event" and row.row_id == event_id:
                row = replace(row, **{field: "invalid"})
            yield row

    with monkeypatch.context() as patch:
        patch.setattr(integrity, "iter_shard", read_snapshot)
        yield event_id, target.chain_shard, target.chain_seq


def assert_located(report, expected):
    assert not report["ok"] and report["issue_count"] >= 1
    issue = report["first_break"]
    assert issue["kind"] == "content_mismatch" and issue["table"] == "audit_event"
    assert (issue["row_id"], issue["shard"], issue["seq"]) == expected
