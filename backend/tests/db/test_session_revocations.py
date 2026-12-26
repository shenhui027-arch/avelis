"""Use a real metadata DB to verify the session revocation transaction and expiry boundary."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from time import time
from uuid import uuid4

import pytest
from alembic import command
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from avelis import auth_sessions
from avelis.db import session_scope
from avelis.devtools import alembic_config
from avelis.models import SessionRevocation, User

pytestmark = pytest.mark.db


def test_only_one_worker_can_retire_a_session_and_purge_preserves_valid_markers(factory):
    uid = factory.user()
    now = int(time())
    claims = {"sub": uid, "jti": uuid4().hex, "exp": now + 600}
    other = {**claims, "jti": uuid4().hex}
    expired = {**claims, "jti": uuid4().hex, "exp": now - 60}
    ready = Barrier(2, timeout=10)

    def consume():
        with session_scope() as session:
            assert auth_sessions.session_user(session, claims).id == uid
            ready.wait()
            return auth_sessions.retire(session, claims)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(consume) for _ in range(2)]
        assert sorted(f.result(timeout=20) for f in results) == [False, True]

    with session_scope() as session:
        assert auth_sessions.retire(session, expired)
        assert auth_sessions.session_user(session, claims) is None
        assert auth_sessions.session_user(session, other).id == uid
    auth_sessions.purge_expired()
    with session_scope() as session:
        assert session.get(SessionRevocation, expired["jti"]) is None
        assert session.get(SessionRevocation, claims["jti"]) is not None
        assert auth_sessions.session_user(session, claims) is None


def test_session_revocation_migration_preserves_existing_users(history_schema, factory):
    config = alembic_config()
    previous = "0043_client_action_receipts"
    command.downgrade(config, previous)
    uid = factory.user()
    for revision in ("head", previous, "head"):
        if revision == "head":
            command.upgrade(config, revision)
        else:
            command.downgrade(config, revision)
        inspector = inspect(history_schema)
        assert inspector.has_table("session_revocation") == (revision == "head")
        if revision == "head":
            indexes = inspector.get_indexes("session_revocation")
            assert any(index["column_names"] == ["expires_at"] for index in indexes)
        with Session(history_schema) as session:
            assert session.get(User, uid).is_active


def test_downgrade_does_not_reactivate_retired_sessions(history_schema):
    cfg = alembic_config()
    previous = "0043_client_action_receipts"
    jti = uuid4().hex
    with session_scope() as session:
        assert auth_sessions.retire(session, {"jti": jti, "exp": int(time()) + 600})

    with pytest.raises(DBAPIError, match="Cannot downgrade while revoked sessions are unexpired"):
        command.downgrade(cfg, previous)

    with Session(history_schema) as session:
        assert session.scalar(text("SELECT version_num FROM alembic_version")) == "0044_session_revocations"
        marker = session.get(SessionRevocation, jti)
        assert marker is not None
        marker.expires_at = session.scalar(text("SELECT (now() AT TIME ZONE 'UTC') - interval '1 minute'"))
        session.commit()

    command.downgrade(cfg, previous)
    assert not inspect(history_schema).has_table("session_revocation")
