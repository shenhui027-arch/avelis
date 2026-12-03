from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from avelis import cache
from avelis.api.app import create_app
from avelis.api.deps import current_user, get_session
from avelis.config import build_settings
from avelis.db import utcnow
from avelis.models import Job, User, UserRole
from tests.unit.test_m4d_observability import _sqlite_session


@pytest.mark.parametrize("online", [False, True])
def test_admin_status_keeps_queues_when_redis_unavailable(monkeypatch, online):
    engine, session = _sqlite_session()
    user = User(username="operator", display_name="operator", password_hash="x")
    try:
        session.add(user)
        session.flush()
        session.add(UserRole(user_id=user.id, role="analyst"))
        before = utcnow() - timedelta(days=1)
        session.add_all(
            [
                Job(kind="collect", status="queued", created_at=before),
                Job(kind="collect", status="running", lease_until=before),
                Job(kind="collect", status="running", lease_until=utcnow() + timedelta(days=1)),
                Job(kind="import", status="running"),
                Job(kind="done", status="failed"),
            ]
        )
        session.commit()
        reads = []

        def heartbeat(now):
            reads.append(now)
            if not online:
                raise ConnectionError("offline")
            return [
                {"id": "legacy", "last_seen": now},
                {
                    "id": "current",
                    "last_seen": now,
                    "host": "worker-a",
                    "pid": 7,
                    "slots": 2,
                    "long_slots": 1,
                    "version": "test",
                    "running": [{"job_id": "j", "kind": "collect", "started_at": now}],
                },
            ]

        monkeypatch.setattr(cache, "active_workers", heartbeat)
        settings = build_settings({"AVELIS_SECRET": "offline-status-test", "AVELIS_MCP_ENABLED": "false"})
        app = create_app(settings=settings)
        app.dependency_overrides[current_user] = lambda: user
        app.dependency_overrides[get_session] = lambda: session
        with TestClient(app) as client:
            assert client.get("/api/system/status").status_code == 403 and not reads
            session.add(UserRole(user_id=user.id, role="admin"))
            session.commit()
            response = client.get("/api/system/status")
        assert response.status_code == 200
        data = response.json()
        assert data["redis"] is online and data["expired_leases"] == 1
        assert [q["kind"] for q in data["queues"]] == ["collect", "import"]
        collect, imported = data["queues"]
        assert (collect["queued"], collect["running"]) == (1, 2)
        assert collect["oldest_queued_at"].startswith(before.isoformat())
        assert imported == {"kind": "import", "queued": 0, "running": 1, "oldest_queued_at": None}
        if online:
            worker, current = data["workers"]
            assert set(worker) == {"id", "last_seen"} and worker["id"] == "legacy"
            assert current["running"] == [{"job_id": "j", "kind": "collect", "started_at": current["last_seen"]}]
        else:
            assert data["workers"] == []
    finally:
        session.close()
        engine.dispose()
