"""真实 PostgreSQL：并发槽、订阅保序、DNS 期限与第一轮健康投递。"""

import asyncio
import socket
import threading
import time
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import delete

from avelis import events
from avelis.config import build_settings
from avelis.db import new_id, session_scope, utcnow
from avelis.events import delivery
from avelis.models import EventOutbox, User, WebhookSubscription
from tests.db.test_events_concurrency import isolated_scans, world  # noqa: F401

pytestmark = pytest.mark.db

# 前 concurrency 次发送在屏障上会合，等不齐就判失败：调度器只要能同时放出这么多请求，重叠就一定发生，
# 不再指望固定睡眠窗口里恰好叠满（慢机器上 40 毫秒内只叠到 3 个，曾让 concurrency=4 偶发失败）。
_RENDEZVOUS_TIMEOUT_SECONDS = 10.0
# 每次发送仍停留片刻，只为让越过上限的调度有机会被看到；正确实现本就不会超过上限，
# 停留长短都不影响用例通过与否。
_OVER_LIMIT_WINDOW_SECONDS = 0.04
# 12 条投递完本轮即结束，预算只是兜底：机器再慢也不该因为一轮用完预算而少投。
_GENEROUS_BUDGET_SECONDS = 60.0


@pytest.fixture
def backlogs(world):
    created = []

    def create(counts):
        result = {}
        with session_scope() as session:
            actor = session.get(User, world[0])
            start = utcnow() - timedelta(minutes=5)
            for label, count in counts:
                subscription = WebhookSubscription(
                    id=new_id(),
                    name=label,
                    url=f"https://8.8.8.8/{label}",
                    event_types=[],
                    enabled=True,
                    secret_enc="offline-unused",
                    created_by=actor.id,
                )
                session.add(subscription)
                session.flush()
                created.append(subscription.id)
                ids = []
                for index in range(count):
                    row = events.enqueue_test(session, subscription, actor)
                    row.next_attempt_at = start + timedelta(seconds=len(result) * 10 + index)
                    ids.append(row.id)
                result[label] = subscription.id, ids
        return result

    yield create
    with session_scope() as session:
        session.execute(delete(EventOutbox).where(EventOutbox.subscription_id.in_(created)))
        session.execute(delete(WebhookSubscription).where(WebhookSubscription.id.in_(created)))


@pytest.mark.parametrize("concurrency", [1, 2, 4])
def test_postgresql_respects_concurrency_and_per_subscription_order(backlogs, monkeypatch, concurrency):
    rows = backlogs([(f"sub-{index}", 2) for index in range(6)])
    settings = build_settings(
        {"AVELIS_SECRET": "offline-v104-concurrency", "AVELIS_WEBHOOK_CONCURRENCY": str(concurrency)}
    )
    monkeypatch.setattr(delivery, "get_settings", lambda: settings)
    rendezvous = threading.Barrier(concurrency)
    lock = threading.Lock()
    active, sent, maximum, calls, problems = set(), {}, [0], [0], []

    def send(subscription, outbox, **kwargs):
        # 投递线程里的 AssertionError 会被当成事务失败吞掉，问题先记下来，回到测试线程再断言。
        with lock:
            if subscription.id in active:
                problems.append(f"{subscription.name} 被并发投递")
            active.add(subscription.id)
            maximum[0] = max(maximum[0], len(active))
            sent.setdefault(subscription.id, []).append(outbox.id)
            first_wave = calls[0] < concurrency
            calls[0] += 1
        try:
            if first_wave:
                rendezvous.wait(_RENDEZVOUS_TIMEOUT_SECONDS)
            time.sleep(_OVER_LIMIT_WINDOW_SECONDS)
        except threading.BrokenBarrierError:
            problems.append(f"前 {concurrency} 次发送没能同时在途")
        finally:
            with lock:
                active.discard(subscription.id)

    monkeypatch.setattr(delivery, "send_webhook", send)
    attempts = delivery.deliver_due(budget_seconds=_GENEROUS_BUDGET_SECONDS)
    assert not problems
    assert attempts == 12
    assert maximum[0] == concurrency and not active
    with session_scope() as session:
        for subscription_id, ids in rows.values():
            assert sent[subscription_id] == ids
            assert all(session.get(EventOutbox, identifier).status == "delivered" for identifier in ids)


def test_postgresql_three_unreachable_receivers_allow_healthy_delivery_in_first_round(backlogs, monkeypatch):
    rows = backlogs([(f"down-{index}", 2) for index in range(3)] + [("healthy", 1)])
    monkeypatch.setattr(delivery, "decrypt_secret", lambda encrypted: "offline-signing-secret")
    timeline = []

    async def receive(request):
        timeline.append(("received", request.url.path))
        if request.url.path == "/healthy":
            return httpx.Response(204)
        try:
            await asyncio.sleep(30)  # 不可达：只会被本轮期限切断。
        except asyncio.CancelledError:
            timeline.append(("cut", request.url.path))
            raise
        return httpx.Response(204)

    # 不可达请求会一直占着槽到本轮期限，用例时长就是这个预算；2 秒足够四次认领和健康投递在期限内完成。
    assert delivery.deliver_due(budget_seconds=2.0, transport=httpx.MockTransport(receive)) == 4
    # 不量墙钟：三个不可达请求都在返回前被本轮期限切断，而不是等它们自己结束；
    # 健康订阅在任何一个被切断之前就已收到，说明第一轮里没有等不可达订阅腾出并发槽。
    kinds = [kind for kind, _path in timeline]
    assert sorted(path for kind, path in timeline if kind == "cut") == ["/down-0", "/down-1", "/down-2"]
    assert timeline.index(("received", "/healthy")) < kinds.index("cut")
    with session_scope() as session:
        assert session.get(EventOutbox, rows["healthy"][1][0]).status == "delivered"
        for index in range(3):
            assert session.get(EventOutbox, rows[f"down-{index}"][1][1]).attempts == 0


def test_postgresql_blocked_dns_times_out_without_blocking_healthy_subscription(backlogs, monkeypatch):
    rows = backlogs([("dns", 1), ("healthy", 1)])
    # 请求期限同样约束健康订阅（建客户端、发请求都在里面），0.5 秒给它留足余量；用例时长约等于这个期限。
    monkeypatch.setattr(delivery, "_REQUEST_TIMEOUT_SECONDS", 0.5)
    with session_scope() as session:
        session.get(WebhookSubscription, rows["dns"][0]).url = "https://blocked-dns.example.test/hook"
    release, resolving, resolved, healthy = (threading.Event() for _ in range(4))
    original = socket.getaddrinfo

    def resolve(hostname, *args, **kwargs):
        if hostname == "blocked-dns.example.test":
            resolving.set()
            release.wait(30)  # 测试结束时放行；30 秒只是兜底，防止残留线程。
            resolved.set()
            return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("8.8.8.8", 443))]
        return original(hostname, *args, **kwargs)

    def receive(request):
        assert request.url.path == "/healthy"
        healthy.set()
        return httpx.Response(204)

    monkeypatch.setattr(delivery.socket, "getaddrinfo", resolve)
    monkeypatch.setattr(delivery, "decrypt_secret", lambda encrypted: "offline-signing-secret")
    try:
        # 本轮在 DNS 超时、健康订阅投递完后即结束，预算放宽不拖慢用例，只让认领不再受机器快慢影响。
        assert delivery.deliver_due(budget_seconds=5.0, transport=httpx.MockTransport(receive)) == 2
        # 不量墙钟：解析确实被调用并卡住，本轮返回时它仍未返回，说明 DNS 只按请求期限计时，没有挡住本轮和健康订阅。
        assert resolving.wait(5) and not resolved.is_set() and healthy.is_set()
        with session_scope() as session:
            blocked = session.get(EventOutbox, rows["dns"][1][0])
            assert blocked.status == "pending" and blocked.last_error == "timeout" and blocked.attempts == 1
            assert session.get(EventOutbox, rows["healthy"][1][0]).status == "delivered"
    finally:
        release.set()


@pytest.mark.parametrize("concurrency", [1, 4])
def test_postgresql_deferred_backlog_waits_for_a_full_deadline_without_dead_lettering(
    backlogs, monkeypatch, concurrency
):
    rows = backlogs([("healthy", 2)])
    identifiers = rows["healthy"][1]
    settings = build_settings(
        {
            "AVELIS_SECRET": "offline-v104-concurrency",
            "AVELIS_WEBHOOK_CONCURRENCY": str(concurrency),
            "AVELIS_WEBHOOK_MAX_ATTEMPTS": "1",
        }
    )
    monkeypatch.setattr(delivery, "get_settings", lambda: settings)
    with session_scope() as session:
        for identifier in identifiers:
            session.get(EventOutbox, identifier).last_error = delivery.BUDGET_TIMEOUT
    clock = [100.0]
    monkeypatch.setattr(delivery, "monotonic", lambda: clock[0])
    sent = []

    def receive(_subscription, outbox, **kwargs):
        sent.append((outbox.id, kwargs["timeout_seconds"]))
        # 保留原复现的 5 秒/3 秒比例及真实 PG 认领、订阅锁与结果事务，时钟可控以免测试变慢。
        elapsed = min(3.0, kwargs["timeout_seconds"])
        clock[0] += elapsed
        if elapsed < 3.0:
            raise delivery.DeliveryError("timeout")

    monkeypatch.setattr(delivery, "send_webhook", receive)
    assert delivery.deliver_due(budget_seconds=5.0) == 1
    with session_scope() as session:
        first, second = (session.get(EventOutbox, identifier) for identifier in identifiers)
        assert first.status == "delivered" and first.attempts == 1
        assert second.status == "pending" and second.attempts == 0 and second.dead_at is None
        assert second.last_error == delivery.BUDGET_TIMEOUT
    assert delivery.deliver_due(budget_seconds=5.0) == 1
    with session_scope() as session:
        second = session.get(EventOutbox, identifiers[1])
        assert second.status == "delivered" and second.attempts == 1 and second.dead_at is None
    assert sent == [(identifier, 5.0) for identifier in identifiers]
