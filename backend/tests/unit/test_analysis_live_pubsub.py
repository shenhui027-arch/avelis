import json
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

from avelis.analysis import live


def test_only_remote_message_wakes_matching_waiter_and_shares_subscription(monkeypatch):
    run_id = "run-with-two-streams"
    subscribed, finish = threading.Event(), threading.Event()
    starts = []

    def subscribe():
        starts.append(threading.get_ident())
        subscribed.set()
        finish.wait(5)

    def deliver(origin, key):
        live._receive({"type": "message", "data": json.dumps({"origin": origin, "run_id": key})})

    monkeypatch.setattr(live, "_subscriber", None)
    monkeypatch.setattr(live, "_subscribe", subscribe)
    monkeypatch.setattr(live.cache, "worker_id", lambda: "local")
    assert live.acquire_waiter(run_id) == live.acquire_waiter(run_id) == 0
    try:
        with ThreadPoolExecutor(2) as pool:
            futures = [pool.submit(live.wait_for_update, run_id, 0, 4) for _ in range(2)]
            assert subscribed.wait(1)
            deliver("local", run_id)
            deliver("remote", "absent")
            assert live.generation(run_id) == 0 and "absent" not in live._WAITERS
            deliver("remote", run_id)
            assert [f.result(timeout=1) for f in futures] == [1, 1]
        live.release_waiter(run_id)
        deliver("remote", run_id)
        assert live.generation(run_id) == 2 and len(starts) == 1
    finally:
        live.release_waiter(run_id)
        finish.set()
        if live._subscriber:
            live._subscriber.join(2)
    assert run_id not in live._WAITERS


def test_publish_without_local_waiter_and_backoff_keeps_local_notifications(monkeypatch, caplog):
    now, redis = [100.0], Mock()
    monkeypatch.setattr(live, "_publish_after", 0.0)
    monkeypatch.setattr(live, "_client", lambda: redis)
    monkeypatch.setattr(live.cache, "worker_id", lambda: "local")
    monkeypatch.setattr(live.time, "monotonic", lambda: now[0])
    live.notify("no-listeners")
    channel, raw = redis.publish.call_args.args
    assert channel == "avelis:live" and json.loads(raw) == {"run_id": "no-listeners", "origin": "local"}
    redis.publish.reset_mock()
    redis.publish.side_effect = ConnectionError("offline")
    live.acquire_waiter("active")
    try:
        live.notify("active")
        now[0] += live.BACKOFF_SECONDS - 1
        live.notify("active")
        assert redis.publish.call_count == 1 and live.generation("active") == 2
        assert sum("发布分析进度失败" in r.getMessage() for r in caplog.records) == 1
        now[0] += 1
        redis.publish.side_effect = None
        live.notify("active")
        assert redis.publish.call_count == 2 and live.generation("active") == 3
    finally:
        live.release_waiter("active")
