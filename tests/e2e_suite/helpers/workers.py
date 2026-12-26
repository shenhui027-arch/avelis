"""Drive public liveness and role-protected queue status with the real heartbeat format."""

from datetime import datetime, timedelta, timezone

from avelis import cache
from helpers.client import AvelisClient
from helpers.server import ServerHandle


def check_worker_health(server: ServerHandle, *, exercise_slots: bool) -> None:
    with AvelisClient(server.base_url) as anonymous, AvelisClient(server.base_url) as admin:
        assert anonymous.get("/api/system/status").status_code == 401
        assert admin.login(*server.admin_creds).status_code == 200

        def status():
            response = admin.get("/api/system/status")
            assert response.status_code == 200
            body = response.json()
            assert body["redis"] is True and isinstance(body["queues"], list)
            return {instance["id"]: instance for instance in body["workers"]}

        def health():
            response = anonymous.get("/api/health/worker")
            assert response.status_code == 200
            body = response.json()
            assert set(body) == {"alive", "last_seen"}
            return body

        now = datetime.now(timezone.utc)
        assert health() == {"alive": False, "last_seen": None}
        cache.record_worker_heartbeat("expired", now - timedelta(seconds=cache.WORKER_HEARTBEAT_TTL + 10))
        cache.record_worker_heartbeat("older", now - timedelta(seconds=2), {"slots": 3, "long_slots": 1})
        cache.record_worker_heartbeat("recent", now, {"slots": 5, "long_slots": 2})
        current = status()
        assert set(current) == {"older", "recent"}
        if exercise_slots:
            assert (current["older"]["slots"], current["older"]["long_slots"]) == (3, 1)
            assert (current["recent"]["slots"], current["recent"]["long_slots"]) == (5, 2)
        assert health()["alive"] is True
        cache.remove_worker_heartbeat("recent")
        assert set(status()) == {"older"}
        assert health()["alive"] is True
        cache.remove_worker_heartbeat("older")
        assert not status()
