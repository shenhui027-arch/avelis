import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from avelis import jobs
from avelis.config import ConfigError, build_settings


def test_short_job_uses_second_slot_while_next_long_job_waits(monkeypatch):
    stop, first_started, short_finished, release = (threading.Event() for _ in range(4))
    pending = [("first", "collect"), ("next", "import"), ("short", "dashboard_refresh")]
    order = []
    lock = threading.Lock()

    def claim(_, *, short_only):
        with lock:
            for index, (job_id, kind) in enumerate(pending):
                if not short_only or kind not in jobs.LONG_KINDS:
                    pending.pop(index)
                    return job_id, kind, {}, None, 1
        return None

    def execute(job_id, *args):
        order.append(job_id)
        if job_id == "first":
            first_started.set()
            release.wait(3)
        elif job_id == "short":
            short_finished.set()
        else:
            stop.set()

    monkeypatch.setattr(jobs, "claim_next", claim)
    monkeypatch.setattr(jobs, "_execute", execute)
    monkeypatch.setattr(jobs.cache, "client", lambda: SimpleNamespace(brpop=lambda *a, **kw: stop.wait(0.01)))
    permits = threading.BoundedSemaphore(1)
    threads = [threading.Thread(target=jobs._slot_loop, args=(stop, permits)) for _ in range(2)]
    threads[0].start()
    try:
        assert first_started.wait(1)
        threads[1].start()
        assert short_finished.wait(1)
        assert order == ["first", "short"]
        release.set()
        assert stop.wait(1)
    finally:
        stop.set()
        release.set()
        for thread in threads:
            if thread.ident is not None:
                thread.join(2)
    assert order == ["first", "short", "next"]
    assert all(not t.is_alive() for t in threads)


def test_signal_during_claim_expires_it_without_starting_work(monkeypatch):
    stop = threading.Event()
    expire, execute = Mock(), Mock()

    def claim(*args, **kwargs):
        stop.set()
        return "in-flight", "collect", {}, None, 2

    monkeypatch.setattr(jobs, "claim_next", claim)
    monkeypatch.setattr(jobs, "_expire_claim", expire)
    monkeypatch.setattr(jobs, "_execute", execute)
    jobs._slot_loop(stop, threading.BoundedSemaphore(1))
    expire.assert_called_once_with("in-flight", 2)
    execute.assert_not_called()


@pytest.mark.parametrize(
    "key, field, default, low, high",
    [
        ("AVELIS_WORKER_SLOTS", "worker_slots", 2, 1, 16),
        ("AVELIS_WORKER_LEASE_SECONDS", "worker_lease_seconds", 90, 30, 600),
        ("AVELIS_WORKER_SHUTDOWN_GRACE_SECONDS", "worker_shutdown_grace_seconds", 30, 0, 600),
    ],
)
def test_worker_settings_ranges(key, field, default, low, high):
    env = {"AVELIS_SECRET": "offline-worker-settings"}
    assert getattr(build_settings(env), field) == default
    for value in (low, high):
        assert getattr(build_settings({**env, key: str(value)}), field) == value
    for value in (low - 1, high + 1, "invalid"):
        with pytest.raises(ConfigError, match=key):
            build_settings({**env, key: str(value)})
