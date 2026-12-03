"""租约、并发认领与同步采集。只使用 meta_db 的 PostgreSQL 连接。"""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier, Event
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, select

from avelis import jobs
from avelis.analysis import service as analysis
from avelis.api import datasources
from avelis.db import new_id, session_scope, utcnow
from avelis.models import CollectionRun, Datasource, Job, User, hold_job

pytestmark = pytest.mark.db


@pytest.fixture
def queue(meta_db, monkeypatch):
    ids = []
    owner = new_id()
    keeper = jobs.LeaseKeeper()
    monkeypatch.setattr(jobs, "_leases", keeper)
    monkeypatch.setattr(jobs.cache, "worker_id", lambda: owner)
    monkeypatch.setattr(jobs, "_wake", lambda _: None)

    def add(kind, payload=None, **fields):
        with session_scope() as session:
            job = Job(kind=kind, payload=payload or {}, status=fields.pop("status", "queued"), **fields)
            session.add(job)
            session.flush()
            ids.append(job.id)
            return job.id

    yield add
    keeper.stopped.set()
    if keeper.thread:
        keeper.thread.join(2)
    with session_scope() as session:
        session.execute(delete(Job).where(Job.id.in_(ids)))


def test_parallel_claims_and_short_kind_filter(queue):
    kind = new_id()
    first, second = queue(kind), queue(kind)
    start = Barrier(2)

    def claim():
        start.wait(timeout=5)
        return jobs.claim_next([kind])

    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(claim) for _ in range(2)]
        claims = [f.result(timeout=10) for f in futures]
    assert {row[0] for row in claims} == {first, second}
    assert all(row[4] == 1 for row in claims)
    assert jobs.claim_next([kind]) is None
    long_id = queue("collect", created_at=utcnow() - timedelta(days=1))
    short_id = queue(kind)
    assert jobs.claim_next([kind])[0] == short_id
    with session_scope() as session:
        assert session.get(Job, long_id).status == "queued"


def test_three_collection_attempts_finish_each_linked_run_before_wake(queue, monkeypatch):
    with session_scope() as session:
        source = Datasource(name=new_id(), kind="postgres", host="offline.invalid", port=1)
        session.add(source)
        session.flush()
        source_id = source.id
    job_id = queue("collect", {"datasource_id": source_id})
    wakes = []

    def wake(key):
        with session_scope() as session:
            job = session.get(Job, key)
            assert job.status == "queued" and job.started_at is None
            assert job.worker_id is None and job.lease_until is None and "run_id" not in job.result
            runs = session.scalars(select(CollectionRun).where(CollectionRun.datasource_id == source_id)).all()
            assert len(runs) == job.attempts and all(r.status == "failed" for r in runs)
            assert all("作业已重新排队" in r.error for r in runs)
            wakes.append(job.attempts)

    monkeypatch.setattr(jobs, "_wake", wake)
    for attempt in (1, 2, 3):
        assert jobs._claim(job_id)[4] == attempt
        with session_scope() as session:
            job = session.get(Job, job_id)
            assert job.worker_id == jobs.cache.worker_id() and job.lease_until > job.started_at
            run = CollectionRun(datasource_id=source_id, status="running", trigger="manual")
            session.add(run)
            session.flush()
            job.result = {"run_id": run.id}
            job.lease_until = utcnow() - timedelta(seconds=1)
        assert job_id in jobs.abandoned_jobs()
    assert wakes == [1, 2]
    with session_scope() as session:
        job = session.get(Job, job_id)
        assert job.status == "failed" and job.result["abandoned_governance"] == "done"
        assert "执行它的进程已退出或失联，租约已到期" in job.error and job.lease_until is None
        assert session.get(CollectionRun, job.result["run_id"]).status == "failed"


def test_recovery_distinguishes_leased_and_legacy_jobs(queue, monkeypatch):
    past, future = utcnow() - timedelta(hours=2), utcnow() + timedelta(hours=2)
    legacy = queue("test", status="running", started_at=past)
    recent = queue("test", status="running", started_at=utcnow())
    healthy = queue("analysis", status="running", started_at=past, lease_until=future)
    expired = queue("analysis_run", status="running", started_at=utcnow(), lease_until=past)
    reconcile = Mock(wraps=analysis.reconcile_abandoned)
    monkeypatch.setattr(analysis, "reconcile_abandoned", reconcile)
    recovered = jobs.abandoned_jobs(older_than_seconds=60)
    assert {legacy, expired} <= set(recovered) and {recent, healthy}.isdisjoint(recovered)
    assert any(call.args[1].id == expired for call in reconcile.call_args_list)
    with session_scope() as session:
        assert session.get(Job, legacy).status == session.get(Job, expired).status == "failed"


def test_old_executor_cannot_finish_reclaimed_attempt(queue, monkeypatch):
    job_id = queue("collect", {"datasource_id": new_id()})
    first = jobs._claim(job_id)
    second = new_id()

    def collect(*args, **kwargs):
        with session_scope() as session:
            session.get(Job, job_id).lease_until = utcnow() - timedelta(seconds=1)
        assert job_id in jobs.abandoned_jobs()
        with monkeypatch.context() as patch:
            patch.setattr(jobs.cache, "worker_id", lambda: second)
            assert jobs._claim(job_id)[4] == 2
        return "late-run"

    monkeypatch.setattr(jobs, "collect_now", collect)
    jobs._execute(*first)
    with session_scope() as session:
        job = session.get(Job, job_id)
        assert (job.status, job.attempts, job.worker_id, job.result) == ("running", 2, second, {})


def test_renew_and_shutdown_only_affect_owned_running_attempts(queue):
    me = jobs.cache.worker_id()
    initial = utcnow() + timedelta(seconds=5)
    mine, foreign, superseded, done = [
        queue("test", status=status, worker_id=owner, lease_until=initial, attempts=attempt)
        for status, owner, attempt in [
            ("running", me, 2),
            ("running", new_id(), 2),
            ("running", me, 3),
            ("succeeded", me, 2),
        ]
    ]
    keeper = jobs.LeaseKeeper()
    try:
        for key in (mine, foreign, superseded, done):
            keeper.register(key, 2, "test")
        keeper.renew()
        with session_scope() as session:
            assert session.get(Job, mine).lease_until.replace(tzinfo=None) > initial
            for key in (foreign, superseded, done):
                assert session.get(Job, key).lease_until.replace(tzinfo=None) == initial
        keeper.shutdown()
        keeper.renew()
        with session_scope() as session:
            for key in (mine, superseded):
                assert session.get(Job, key).lease_until.replace(tzinfo=None) <= utcnow()
            for key in (foreign, done):
                assert session.get(Job, key).lease_until.replace(tzinfo=None) == initial
    finally:
        keeper.stopped.set()


def test_attempt_lock_held_by_long_business_transaction_allows_renewal_and_handoff(queue):
    """采集写入、导入落库等长事务持有执行权锁期间：续租照常，停机能交还租约，回收器等事务结束才接管。"""
    me = jobs.cache.worker_id()
    initial = utcnow() + timedelta(seconds=5)
    job_id = queue("collect", status="running", worker_id=me, lease_until=initial, attempts=1, started_at=utcnow())
    keeper = jobs.LeaseKeeper()
    try:
        keeper.register(job_id, 1, "collect")
        with session_scope() as business:
            assert business.scalar(hold_job(Job.id == job_id)) is not None
            keeper.renew()
            with session_scope() as session:
                assert session.get(Job, job_id).lease_until.replace(tzinfo=None) > initial
            keeper.shutdown()
            with session_scope() as session:
                assert session.get(Job, job_id).lease_until.replace(tzinfo=None) <= utcnow()
            # 租约已到期，但执行者仍在事务中：回收器跳过它，不会与仍在写入的尝试并行
            assert job_id not in jobs.abandoned_jobs()
            business.rollback()  # 相当于进程退出时事务回滚
        assert job_id in jobs.abandoned_jobs()
        with session_scope() as session:
            job = session.get(Job, job_id)
            assert (job.status, job.worker_id, job.lease_until) == ("queued", None, None)
    finally:
        keeper.stopped.set()


def test_collect_wait_persists_job_view_and_conflicting_attempt(factory, monkeypatch):
    actor = factory.user(("steward",))
    with session_scope() as session:
        ds = Datasource(name=new_id(), kind="postgres", host="offline.invalid", port=1)
        session.add(ds)
        session.flush()
        source_id = ds.id
    started, release = Event(), Event()

    def run(source, *, job_id, attempt, **kwargs):
        with session_scope() as session:
            job = session.get(Job, job_id)
            assert job.kind == "collect" and job.attempts == attempt == 1
            assert job.status == "running" and job.lease_until and job.worker_id
        started.set()
        assert release.wait(10)
        with session_scope() as session:
            run = CollectionRun(datasource_id=source, status="succeeded", trigger="manual", stats={"tables": 2})
            session.add(run)
            session.flush()
            return run.id

    def request():
        with session_scope() as session:
            return datasources.collect(source_id, wait=True, user=session.get(User, actor), session=session)

    monkeypatch.setattr(jobs, "run_collection", run)
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(request)
        try:
            assert started.wait(5)
            with pytest.raises(HTTPException) as busy:
                request()
            assert busy.value.status_code == 409
        finally:
            release.set()
        view = future.result(timeout=10)
    assert view["status"] == "succeeded" and view["stats"] == {"tables": 2}
    with session_scope() as session:
        saved = {j.status: j for j in session.scalars(select(Job).where(Job.created_by == actor))}
        assert saved["failed"].result["error_kind"] == "lock_busy"
        assert saved["succeeded"].result["run_id"] == view["id"]
        assert all(j.lease_until is None for j in saved.values())
