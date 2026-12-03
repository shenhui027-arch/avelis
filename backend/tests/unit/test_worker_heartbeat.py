"""worker 心跳、Redis 降级、认领与退出，通过线程事件推进时间。"""

import threading
from datetime import timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from avelis import cache, jobs


@pytest.fixture
def worker(monkeypatch):
    handlers = {}
    settings = SimpleNamespace(worker_schedule_seconds=60, worker_slots=1, worker_shutdown_grace_seconds=2)
    redis = Mock()
    monkeypatch.setattr(jobs, "get_settings", lambda: settings)
    monkeypatch.setattr(jobs.signal, "signal", lambda signum, fn: handlers.update({signum: fn}))
    monkeypatch.setattr(jobs, "scan_once", Mock())
    monkeypatch.setattr(jobs, "_deliver_events_loop", lambda stop: stop.wait())
    monkeypatch.setattr(jobs, "_leases", jobs.LeaseKeeper())
    expire = Mock()
    monkeypatch.setattr(jobs._leases, "shutdown", expire)
    monkeypatch.setattr(cache, "client", lambda: redis)
    return SimpleNamespace(stop=lambda: handlers[jobs.signal.SIGINT](), redis=redis, settings=settings, expire=expire)


def test_worker_starts_heartbeat_before_scan_and_rechecks_db_after_pop(monkeypatch, worker):
    actions = []
    monkeypatch.setattr(cache, "record_worker_heartbeat", lambda *args: actions.append(("heartbeat", *args)))
    monkeypatch.setattr(cache, "remove_worker_heartbeat", lambda key: actions.append(("remove", key)))
    monkeypatch.setattr(jobs, "scan_once", lambda: actions.append(("scan",)))
    claim = ("from-db", "collect", {}, None, 1)
    next_job = Mock(side_effect=[None, claim])
    monkeypatch.setattr(jobs, "claim_next", next_job)
    worker.redis.brpop.return_value = (cache.JOB_QUEUE, "stale-redis-id")

    def execute(*args):
        actions.append(("execute", *args))
        worker.stop()

    monkeypatch.setattr(jobs, "_execute", execute)
    jobs.main()
    event, worker_id, now, info = actions[0]
    assert event == "heartbeat" and worker_id == cache.worker_id() and now.tzinfo == timezone.utc
    assert info["slots"] == info["long_slots"] == 1 and info["running"] == []
    assert info["pid"] > 0 and info["host"] and info["version"]
    worker.redis.brpop.assert_called_once_with([cache.JOB_QUEUE], timeout=5)
    assert next_job.call_count == 2 and ("execute", *claim) in actions
    assert actions[-1] == ("remove", worker_id)


@pytest.mark.parametrize("failure", [False, True])
def test_heartbeat_renews_while_job_is_blocked_and_retries_redis(monkeypatch, worker, failure):
    tick, renewed = threading.Event(), threading.Event()
    writes = []
    real_loop = jobs._heartbeat_loop

    def heartbeat(worker_id, info, stop, ready):
        class Clock:
            is_set = stop.is_set

            def wait(self, delay):
                assert delay == 20
                if len(writes) == 1:
                    assert tick.wait(2)
                else:
                    stop.wait(2)
                return stop.is_set()

        real_loop(worker_id, info, Clock(), ready)

    def write(worker_id, now, info):
        writes.append((threading.current_thread(), info["running"]))
        if len(writes) == 2:
            renewed.set()
        if failure:
            raise ConnectionError("offline")

    def execute(job_id, kind, payload, actor, attempt):
        jobs._leases.register(job_id, attempt, kind)
        try:
            tick.set()
            assert renewed.wait(2)
        finally:
            jobs._leases.unregister(job_id, attempt)
            worker.stop()

    worker.settings.worker_lease_seconds = 90
    monkeypatch.setattr(jobs, "_heartbeat_loop", heartbeat)
    monkeypatch.setattr(jobs, "claim_next", lambda *a, **kw: ("job-1", "collect", {}, None, 1))
    monkeypatch.setattr(jobs, "_execute", execute)
    monkeypatch.setattr(cache, "record_worker_heartbeat", write)
    try:
        jobs.main()
    finally:
        jobs._leases.stopped.set()
    assert len(writes) == 2 and writes[0][0] is writes[1][0]
    assert writes[0][0].daemon and not writes[0][0].is_alive()
    assert writes[0][1] == []
    [running] = writes[1][1]
    assert running["job_id"] == "job-1" and running["kind"] == "collect" and running["started_at"]


def test_redis_failure_waits_five_seconds_then_stops_without_more_claims(monkeypatch):
    stop = Mock()
    stop.is_set.return_value = False
    stop.wait.side_effect = lambda _: setattr(stop.is_set, "return_value", True)
    claim = Mock(return_value=None)
    monkeypatch.setattr(jobs, "claim_next", claim)
    monkeypatch.setattr(cache, "client", Mock(side_effect=ConnectionError("offline")))
    jobs._slot_loop(stop, threading.BoundedSemaphore(1))
    stop.wait.assert_called_once_with(5)
    claim.assert_called_once_with(None, short_only=False)


def test_zero_grace_expires_active_job_before_removing_heartbeat(monkeypatch, worker):
    release, done = threading.Event(), threading.Event()
    order = []
    worker.settings.worker_shutdown_grace_seconds = 0
    worker.settings.worker_lease_seconds = 90
    worker.expire.side_effect = lambda: order.append(("expire", jobs._leases.snapshot()))
    monkeypatch.setattr(cache, "remove_worker_heartbeat", lambda _: order.append(("remove",)))
    monkeypatch.setattr(jobs.os, "_exit", lambda code: order.append(("exit", code)))
    claim = Mock(return_value=("slow", "analysis", {}, None, 2))
    monkeypatch.setattr(jobs, "claim_next", claim)

    def execute(job_id, kind, payload, actor, attempt):
        jobs._leases.register(job_id, attempt, kind)
        try:
            worker.stop()
            release.wait(3)
        finally:
            jobs._leases.unregister(job_id, attempt)
            done.set()

    monkeypatch.setattr(jobs, "_execute", execute)
    try:
        jobs.main()
        assert order[0][0] == "expire" and order[0][1][0]["job_id"] == "slow"
        assert order[1:] == [("remove",), ("exit", 0)]
    finally:
        release.set()
        jobs._leases.stopped.set()
        assert done.wait(2)
    claim.assert_called_once()
