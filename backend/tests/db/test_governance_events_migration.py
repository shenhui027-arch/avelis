"""真实 PostgreSQL 的事件迁移往返与失败留底哈希链。

仅显式设置 AVELIS_EVENTS_TEST_DATABASE_URL 时运行；在随机独立 schema 中建表、迁移并清理，
不读取 .env，不使用现有 meta_db 夹具，也不重置任何已有数据库或 schema。
"""

from __future__ import annotations

import os
import uuid
from contextlib import contextmanager
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from avelis import audit, events
from avelis.history import integrity
from avelis.models import AuditEvent, EventOutbox, User, WebhookSubscription

pytestmark = pytest.mark.db


@pytest.fixture
def isolated_event_schema():
    url = os.environ.get("AVELIS_EVENTS_TEST_DATABASE_URL")
    if not url:
        pytest.skip("未显式设置 AVELIS_EVENTS_TEST_DATABASE_URL；不连接现有元数据库")
    assert make_url(url).get_backend_name() == "postgresql"
    schema = f"events_{uuid.uuid4().hex}"
    admin = create_engine(url, connect_args={"connect_timeout": 3})
    engine = None
    created = False
    try:
        with admin.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        created = True
        engine = create_engine(
            url, connect_args={"options": f"-csearch_path={schema} -ctimezone=UTC", "connect_timeout": 3}
        )
        yield engine
    finally:
        if engine is not None:
            engine.dispose()
        if created:
            # schema 只由本夹具的固定前缀和随机十六进制后缀构成，且本次确实创建成功。
            assert schema.startswith("events_") and len(schema) == 39
            with admin.begin() as connection:
                connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


def migrate(engine, revision, *, downgrade=False):
    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    # 不预先开事务：由 alembic 自己开启，迁移里的 autocommit_block（CREATE INDEX CONCURRENTLY）才能提交前序事务。
    with engine.connect() as connection:
        config.attributes["connection"] = connection
        if downgrade:
            command.downgrade(config, revision)
        else:
            command.upgrade(config, revision)
        connection.commit()


def assert_history(engine, expected_hash):
    with engine.connect() as connection:
        # 0019/0020 仍用 0007 的单链表结构与摘要。
        from avelis.history import legacy_v1

        digest = legacy_v1.digest_sql(legacy_v1.BY_NAME["audit_event"])
        row = connection.execute(
            text(f"SELECT prev_hash, chain_seq, row_hash, {digest} FROM audit_event x WHERE id = 'old-audit'")
        ).one()
        recomputed = legacy_v1.chain_hash(row.prev_hash, row.chain_seq, "audit_event", row[3])
        assert row.row_hash == expected_hash == recomputed
        head = connection.execute(text("SELECT last_seq, last_hash FROM history_chain_head WHERE id = 1")).one()
        assert head == (row.chain_seq, expected_hash)


def audit_columns(connection):
    return [
        (column["name"], str(column["type"]), column["nullable"])
        for column in inspect(connection).get_columns("audit_event")
    ]


def test_events_migration_preserves_old_hash_and_independent_failure_is_sealed(isolated_event_schema, monkeypatch):
    engine = isolated_event_schema
    migrate(engine, "0019_metric_ai_context")
    with engine.begin() as conn:
        same_transaction = conn.execute(
            text("""
            INSERT INTO audit_event (id, at, actor_name, action, object_type, detail)
            VALUES ('old-audit', now(), 'system', 'historical.baseline', 'system', '{"safe": "old unchanged detail"}')
            RETURNING inserted_xact = pg_current_xact_id()
        """)
        ).scalar_one()
        assert same_transaction is True
    with engine.connect() as conn:
        old_hash, old_seq = conn.execute(
            text("SELECT row_hash, chain_seq FROM audit_event WHERE id = 'old-audit'")
        ).one()
        assert old_hash is not None and old_seq == 1
    assert_history(engine, old_hash)
    with engine.connect() as connection:
        old_columns = audit_columns(connection)
        assert ("inserted_xact", "xid8", True) in old_columns

    migrate(engine, "0020_governance_events")
    assert_history(engine, old_hash)
    with engine.connect() as connection:
        assert audit_columns(connection) == old_columns
        assert {"event_outbox", "webhook_subscription"} <= set(inspect(connection).get_table_names())
    migrate(engine, "0019_metric_ai_context", downgrade=True)
    assert_history(engine, old_hash)
    with engine.connect() as connection:
        assert audit_columns(connection) == old_columns
        assert {"event_outbox", "webhook_subscription"}.isdisjoint(inspect(connection).get_table_names())
    migrate(engine, "0020_governance_events")
    assert_history(engine, old_hash)

    # Runtime models follow the current schema, including the dead_at column.
    # Keep the 0020 round-trip checks above separate from current failure writes.
    migrate(engine, "head")
    with engine.connect() as connection:
        assert ("inserted_xact", "xid8", True) in audit_columns(connection)
    with Session(engine) as session:
        session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        assert session.get(AuditEvent, "old-audit").chain_shard == 0
        assert session.get(AuditEvent, "old-audit").row_hash == old_hash
        assert integrity.verify(session)["ok"]

    @contextmanager
    def independent_scope():
        with Session(engine) as session:
            with session.begin():
                yield session

    monkeypatch.setattr(events, "session_scope", independent_scope)
    with Session(engine) as session:
        session.add(
            WebhookSubscription(
                id="failure-subscription",
                name="失败订阅",
                url="https://example.invalid/events",
                event_types=[events.EventType.METRIC_VERSION_PUBLISHED.value],
                outcomes=["failure"],
                secret_enc="offline-encrypted-secret",
            )
        )
        session.commit()
    original = RuntimeError("business failure")
    with Session(engine) as business:
        with pytest.raises(RuntimeError) as caught:
            with events.failure_guard(
                events.EventType.METRIC_VERSION_PUBLISHED, None, "metric_version", "version", session=business
            ):
                business.add(User(id="rolled-back", username="rolled-back", display_name="回滚用户", password_hash="x"))
                audit.record(business, None, "metric_version.approve", "metric_version", "version")
                business.flush()
                raise original
        assert caught.value is original
    with Session(engine) as session:
        assert session.get(User, "rolled-back") is None
        rows = list(session.scalars(select(AuditEvent).where(AuditEvent.id != "old-audit")))
        assert len(rows) == 1
        failure = rows[0]
        assert failure.detail["_governance"]["outcome"] == "failure"
        assert failure.chain_seq == (old_seq + 1 if failure.chain_shard == 0 else 1)
        assert failure.prev_hash == (old_hash if failure.chain_shard == 0 else integrity.GENESIS)
        assert failure.row_hash is not None
        delivery = session.scalars(select(EventOutbox)).one()
        assert delivery.event_id == failure.id
        assert delivery.payload["outcome"] == "failure"
    with Session(engine) as session:
        session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        assert integrity.verify(session)["ok"]
