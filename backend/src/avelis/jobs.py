"""后台任务：事实来源是 job 表，Redis 列表只负责唤醒 worker。

Redis 丢失时 worker 会定期扫描 job 表中排队过久的任务，任务不会丢；同一数据源的采集用 PostgreSQL 锁互斥。
每次认领写入进程标识与租约。扫描器回收过期尝试，采集与看板刷新最多执行三次。
接管的采集尝试（attempt > 1）若上一次尝试仍持有数据源锁（进程正在退出或失联但连接还在），先等一个租约周期，
仍拿不到就重新排队，尝试次数用尽才判失败；首次尝试遇到锁忙表示另一个采集作业在跑，立即失败。
定时采集：worker 按每个数据源的 collect_interval_minutes 轮询入队。
定时分析（M8）：到期的分析任务入队 analysis；单次分析为 analysis_run（与运行在同一事务中创建）。
wait=true 与“立即运行”同样创建 Job，在请求进程内领取并执行，中断时恢复器一样能回收。
分析类 Job 的执行与终态由 analysis.service 负责：执行权是 Job 的本次尝试（attempts），运行与 Job 的终态同一事务提交；
Job 的终态跟随分析的业务结果（失败 → failed，暂停或跳过 → skipped）。
Job 被判定放弃时，关联的分析运行一并处理（analysis.service.reconcile_abandoned）。
保留期清理：worker 每 AVELIS_HISTORY_PURGE_INTERVAL_HOURS 小时清理一次超期历史（ADR 0008）。
"""

from __future__ import annotations

import logging
import os
import signal
import socket
import sys
import threading
import time
import uuid
from collections.abc import Sequence
from datetime import timedelta, timezone
from importlib import metadata
from typing import Any

from sqlalchemy import func, or_, select, text, tuple_, update
from sqlalchemy.orm import Session

import avelis
from avelis import cache, events
from avelis.collect.service import CollectionFailed, run_collection
from avelis.config import get_settings
from avelis.db import advisory_lock, session_scope, utcnow
from avelis.models import CollectionRun, Datasource, ImportBatch, Job
from avelis.observability import METRICS, configure_logging, get_log_context, reset_request_context, set_request_context

log = logging.getLogger("avelis.worker")


def _enqueue(session: Session, kind: str, payload: dict[str, Any], actor_id: str | None) -> str:
    ctx = get_log_context()
    enriched = dict(payload)
    trace_meta = {k: ctx[k] for k in ("trace_id", "request_id") if k in ctx}
    if trace_meta and "_trace" not in enriched:
        enriched["_trace"] = trace_meta
    job = Job(kind=kind, payload=enriched, status="queued", created_by=actor_id)
    session.add(job)
    session.flush()
    return job.id


def _wake(job_id: str) -> None:
    try:
        cache.client().lpush(cache.JOB_QUEUE, job_id)
    except Exception:  # Redis 不可用：worker 会从 job 表扫描到
        log.warning("Redis 不可用，任务 %s 等待 worker 扫描", job_id)


def enqueue(kind: str, payload: dict[str, Any], actor_id: str | None) -> str:
    with session_scope() as session:
        job_id = _enqueue(session, kind, payload, actor_id)
    _wake(job_id)
    return job_id


ANALYSIS_KINDS = ("analysis", "analysis_run")
LONG_KINDS = ("collect", *ANALYSIS_KINDS, "import")
TERMINAL = ("succeeded", "failed", "skipped")
RETRY_ATTEMPTS = 3  # 采集与看板刷新最多执行的次数，回收和接管重排共用
Claim = tuple[str, str, dict[str, Any], str | None, int]


def lease_clock(session: Session):
    # 所有副本用同一 PostgreSQL 时钟。SQLite 单测沿用应用的 UTC 时钟。
    if session.get_bind().dialect.name == "postgresql":
        return func.timezone("UTC", func.statement_timestamp())
    return utcnow()


def _owner(job_id: str, attempt: int):
    return Job.id == job_id, Job.status == "running", Job.attempts == attempt, Job.worker_id == cache.worker_id()


class LeaseKeeper:
    def __init__(self):
        self.lock = threading.Lock()
        self.stopped = threading.Event()
        self.writes = threading.Lock()
        self.running: dict[str, tuple[int, str, str]] = {}
        self.thread: threading.Thread | None = None

    def register(self, job_id: str, attempt: int, kind: str) -> None:
        with self.lock:
            current = self.running.get(job_id)
            if current is None or current[0] <= attempt:
                self.running[job_id] = (attempt, kind, utcnow().replace(tzinfo=timezone.utc).isoformat())
            if self.thread is None:
                interval = get_settings().worker_lease_seconds / 3
                self.thread = threading.Thread(target=self._loop, args=(interval,), name="avelis-leases", daemon=True)
                self.thread.start()

    def unregister(self, job_id: str, attempt: int) -> None:
        with self.lock:
            if job_id in self.running and self.running[job_id][0] == attempt:
                del self.running[job_id]

    def snapshot(self) -> list[dict]:
        with self.lock:
            return [
                {"job_id": job_id, "kind": kind, "started_at": started}
                for job_id, (_, kind, started) in self.running.items()
            ]

    def _loop(self, interval: float) -> None:
        while not self.stopped.wait(interval):
            _guarded("续租作业", self.renew)

    def renew(self) -> None:
        with self.writes:
            with self.lock:
                attempts = [(key, value[0]) for key, value in self.running.items()]
            if not attempts or self.stopped.is_set():
                return
            with session_scope() as session:
                # FOR NO KEY UPDATE 与业务核对执行权的 FOR KEY SHARE 相容（见 models.hold_job），长事务期间照常续租；
                # 业务事务改过 Job 行（收尾）时跳过这一轮，不让它阻塞其他槽的续租。
                owned = (
                    select(Job.id)
                    .where(
                        tuple_(Job.id, Job.attempts).in_(attempts),
                        Job.worker_id == cache.worker_id(),
                        Job.status == "running",
                    )
                    .order_by(Job.id)
                    .with_for_update(skip_locked=True, key_share=True)
                    .correlate(None)
                )
                session.execute(
                    update(Job)
                    .where(Job.id.in_(owned))
                    .values(lease_until=lease_clock(session) + timedelta(seconds=get_settings().worker_lease_seconds))
                    .execution_options(synchronize_session=False)
                )

    def shutdown(self) -> None:
        self.stopped.set()
        owner = (Job.status == "running", Job.worker_id == cache.worker_id())
        with self.writes:
            with session_scope() as session:
                # 只让租约到期：仍在业务事务中的槽持有 FOR KEY SHARE，不挡这里；进程退出、事务回滚后由回收器接管。
                # 正在收尾、改过 Job 行的槽先跳过，其他槽立即交接，再单独等它一小会儿。
                unlocked = (
                    select(Job.id)
                    .where(*owner)
                    .order_by(Job.id)
                    .with_for_update(skip_locked=True, key_share=True)
                    .correlate(None)
                )
                release = (
                    update(Job)
                    .where(Job.id.in_(unlocked))
                    .values(lease_until=lease_clock(session))
                    .returning(Job.id)
                    .execution_options(synchronize_session=False)
                )
                released = set(session.scalars(release))
            with self.lock:
                remaining = self.running.keys() - released
            if remaining:
                with session_scope() as session:
                    if session.get_bind().dialect.name == "postgresql":
                        session.execute(text("SET LOCAL statement_timeout = '1s'"))
                    session.execute(
                        update(Job).where(*owner, Job.id.in_(remaining)).values(lease_until=lease_clock(session))
                    )


_leases = LeaseKeeper()


def run_and_wait(job_id: str, timeout_seconds: float) -> str | None:
    """同步入口：在本进程内领取并执行 Job；若已被扫描 worker 抢先领取，等它到终态（或超时）再返回 Job 状态。"""
    run_job(job_id)
    deadline = time.monotonic() + timeout_seconds
    while True:
        with session_scope() as session:
            status = session.scalar(select(Job.status).where(Job.id == job_id))
        if status in TERMINAL or status is None or time.monotonic() > deadline:
            return status
        time.sleep(1)


def _claim(identifier) -> Claim | None:
    with session_scope() as session:
        now = lease_clock(session)
        row = session.execute(
            update(Job)
            .where(Job.id == identifier, Job.status == "queued")
            .values(
                status="running",
                started_at=now,
                attempts=Job.attempts + 1,
                worker_id=cache.worker_id(),
                lease_until=now + timedelta(seconds=get_settings().worker_lease_seconds),
            )
            .returning(Job.id, Job.kind, Job.payload, Job.created_by, Job.attempts)
            .execution_options(synchronize_session=False)
        ).first()
    if row is None:
        return None
    _leases.register(row.id, row.attempts, row.kind)
    return row.id, row.kind, row.payload, row.created_by, row.attempts


def claim_next(kinds: Sequence[str] | None = None, *, short_only: bool = False) -> Claim | None:
    queued = select(Job.id).where(Job.status == "queued")
    if kinds is not None:
        queued = queued.where(Job.kind.in_(kinds))
    if short_only:
        queued = queued.where(Job.kind.not_in(LONG_KINDS))
    candidate = queued.order_by(Job.created_at, Job.id).limit(1).with_for_update(skip_locked=True)
    return _claim(candidate.correlate(None).scalar_subquery())


def run_job(job_id: str) -> None:
    claim = _claim(job_id)
    if claim:
        _execute(*claim)


def _execute(job_id: str, kind: str, payload: dict, actor: str | None, attempt: int) -> None:
    trace_meta = payload.get("_trace") if isinstance(payload.get("_trace"), dict) else {}
    trace_id = trace_meta.get("trace_id") or uuid.uuid4().hex
    req_id = trace_meta.get("request_id")
    tokens = set_request_context(
        trace_id=trace_id,
        span_id=uuid.uuid4().hex[:16],
        request_id=req_id,
        user_id=actor,
        job_id=job_id,
    )
    started = time.perf_counter()
    log.info(
        "任务开始：kind=%s job_id=%s attempt=%s", kind, job_id, attempt, extra={"event": "job.started", "kind": kind}
    )
    try:
        if kind in ANALYSIS_KINDS:
            _run_analysis_job(job_id, attempt, kind, payload)
            return
        if kind == "dashboard_refresh":
            _run_dashboard_job(job_id, attempt, payload)
            return
        result: dict[str, Any] = {}
        error = None
        try:
            if kind == "collect":
                result = {
                    "run_id": collect_now(
                        payload["datasource_id"],
                        trigger=payload.get("trigger", "manual"),
                        actor_id=actor,
                        job_id=job_id,
                        attempt=attempt,
                    )
                }
            elif kind == "import":
                from avelis.importer.batch import run_import

                result = run_import(payload["batch_id"], job_id=job_id, attempt=attempt)
            else:
                raise ValueError(f"未知任务类型 {kind}")
        except Exception as exc:  # noqa: BLE001 - 任务失败如实记录
            if kind == "collect" and isinstance(exc, cache.LockBusy) and 1 < attempt < RETRY_ATTEMPTS:
                _requeue_takeover(job_id, attempt)
                return
            log.exception("任务 %s 失败", job_id)
            error = f"{type(exc).__name__}: {exc}"
            if kind == "collect" and isinstance(exc, (cache.LockBusy, CollectionFailed)):
                result = {
                    "error_kind": "lock_busy" if isinstance(exc, cache.LockBusy) else "collection_failed",
                    "message": str(exc),
                }
        with session_scope() as session:
            job = session.get(Job, job_id)
            result = {**(job.result or {}), **result} if job is not None else result  # 保留执行中写入的关联
            finished = session.execute(
                update(Job)
                .where(*_owner(job_id, attempt))
                .values(
                    status="failed" if error else "succeeded",
                    error=error,
                    result=result,
                    finished_at=utcnow(),
                    lease_until=None,
                )
            )
            if not finished.rowcount:
                return
        elapsed = time.perf_counter() - started
        outcome = "failed" if error else "succeeded"
        METRICS.observe_job(kind, outcome, elapsed)
        log.info(
            "任务结束：kind=%s job_id=%s status=%s duration_ms=%.2f",
            kind,
            job_id,
            outcome,
            elapsed * 1000,
            extra={"event": "job.finished", "kind": kind, "status": outcome, "duration_ms": round(elapsed * 1000, 2)},
        )
    finally:
        _leases.unregister(job_id, attempt)
        reset_request_context(tokens)


def _run_analysis_job(job_id: str, attempt: int, kind: str, payload: dict[str, Any]) -> None:
    """分析类 Job：终态由分析服务与运行在同一事务中写入。意外异常时（仍持有本次尝试才）把 Job 记为失败，
    并按恢复器同样的规则处理关联的运行，不留下 running 的运行。"""
    from avelis.analysis import service as analysis_service

    started = time.perf_counter()
    try:
        outcome = analysis_service.run_job(job_id, attempt, kind, payload)
        if outcome["status"] == "lost":
            return  # 失去执行权的尝试没有提交终态，只有持有者计一次。
        status = analysis_service.JOB_STATUS[outcome["status"]]
        elapsed = time.perf_counter() - started
        METRICS.observe_job(kind, status, elapsed)
        log.info(
            "分析任务结束：kind=%s job_id=%s status=%s duration_ms=%.2f",
            kind,
            job_id,
            status,
            elapsed * 1000,
            extra={
                "event": "job.finished",
                "kind": kind,
                "status": status,
                "duration_ms": round(elapsed * 1000, 2),
            },
        )
    except Exception as exc:  # noqa: BLE001 - 如实记录
        elapsed = time.perf_counter() - started
        log.exception("分析任务 %s 失败", job_id)
        METRICS.observe_job(kind, "failed", elapsed)
        log.error(
            "分析任务结束：kind=%s job_id=%s status=failed duration_ms=%.2f",
            kind,
            job_id,
            elapsed * 1000,
            extra={
                "event": "job.finished",
                "kind": kind,
                "status": "failed",
                "duration_ms": round(elapsed * 1000, 2),
            },
        )
        error = f"{type(exc).__name__}: {str(exc)[:500]}"
        with session_scope() as session:
            job = session.scalar(select(Job).where(*_owner(job_id, attempt)).with_for_update())
            if job is not None:
                job.status, job.error, job.finished_at = "failed", error, utcnow()
                job.lease_until = None
                analysis_service.reconcile_abandoned(session, job, error)


def _run_dashboard_job(job_id: str, attempt: int, payload: dict[str, Any]) -> None:
    from avelis.dashboards import refresh

    claim = _owner(job_id, attempt)
    started = time.perf_counter()
    try:
        with session_scope() as session:
            result = refresh.run_refresh(session, payload["dashboard_id"], trigger=payload["trigger"], job_id=job_id)
            job = session.scalar(select(Job).where(*claim).with_for_update())
            if job is None:
                session.rollback()
                return
            status = result["status"]
            job.status = {"failed": "failed", "paused": "skipped", "skipped": "skipped"}.get(status, "succeeded")
            job.error = "DASHBOARD_REFRESH_FAILED" if status == "failed" else None
            next_job_id = result.pop("next_job_id", None)
            job.result, job.finished_at = result, utcnow()
            job.lease_until = None
            outcome = job.status
    except Exception as exc:  # noqa: BLE001 - 与通用 job 同样持久化本次尝试的失败
        log.exception("任务 %s 失败", job_id)
        outcome = "failed"
        with session_scope() as session:
            session.execute(
                update(Job)
                .where(*claim)
                .values(status=outcome, error=type(exc).__name__, finished_at=utcnow(), lease_until=None)
            )
    else:
        if next_job_id is not None:
            _wake(next_job_id)
    METRICS.observe_job("dashboard_refresh", outcome, time.perf_counter() - started)


def _requeue_takeover(job_id: str, attempt: int) -> None:
    """接管尝试等满一个租约周期仍拿不到数据源锁：放回队列，由下一次尝试再等。仍持有本次尝试才生效。"""
    with session_scope() as session:
        requeued = session.execute(
            update(Job)
            .where(*_owner(job_id, attempt))
            .values(status="queued", worker_id=None, started_at=None, lease_until=None, error=None, finished_at=None)
        ).rowcount
    if requeued:
        log.warning("任务 %s 第 %s 次尝试仍等不到数据源采集锁，已重新排队", job_id, attempt)
        _wake(job_id)


def _takeover_lock_wait() -> float:
    """接管尝试等上一次尝试释放数据源锁的时长：一个租约周期，覆盖正常停机的宽限期。"""
    return get_settings().worker_lease_seconds


def collect_now(
    datasource_id: str,
    *,
    trigger: str,
    actor_id: str | None,
    job_id: str | None = None,
    attempt: int | None = None,
) -> str:
    # 接管时上一次尝试可能还在退出、仍持有锁：等它释放，不立即判失败。它在新尝试认领后已无法提交。
    wait = _takeover_lock_wait() if attempt and attempt > 1 else 0
    with advisory_lock(f"collect:{datasource_id}", wait_seconds=wait):
        return run_collection(
            datasource_id,
            trigger=trigger,
            actor_id=actor_id,
            **({"job_id": job_id, "attempt": attempt} if job_id else {}),
        )


def schedule_due() -> list[str]:
    """为到期的数据源入队定时采集。"""
    queued = []
    with session_scope() as session:
        # 固定加锁顺序，避免多个调度器以相反顺序持有事务锁。
        for ds in session.scalars(select(Datasource).where(Datasource.status == "active").order_by(Datasource.id)):
            session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": f"schedule:collect:{ds.id}"}
            )
            last = session.scalar(
                select(CollectionRun.started_at)
                .where(CollectionRun.datasource_id == ds.id)
                .order_by(CollectionRun.started_at.desc())
                .limit(1)
            )
            pending = session.scalar(
                select(Job.id)
                .where(
                    Job.kind == "collect",
                    Job.status.in_(("queued", "running")),
                    Job.payload["datasource_id"].as_string() == ds.id,
                )
                .limit(1)
            )
            if pending:
                continue
            if last is None or utcnow() - last.replace(tzinfo=None) >= timedelta(minutes=ds.collect_interval_minutes):
                queued.append(_enqueue(session, "collect", {"datasource_id": ds.id, "trigger": "schedule"}, None))
    for job_id in queued:
        _wake(job_id)
    return queued


def stale_jobs(older_than_seconds: int | None = None) -> list[str]:
    older_than_seconds = get_settings().worker_stale_seconds if older_than_seconds is None else older_than_seconds
    cutoff = utcnow() - timedelta(seconds=older_than_seconds)
    with session_scope() as session:
        return list(session.scalars(select(Job.id).where(Job.status == "queued", Job.created_at < cutoff)))


def abandoned_jobs(older_than_seconds: int | None = None) -> list[str]:
    """锁住过期尝试并重新排队或收尾，返回本轮回收的任务 ID。"""
    older_than_seconds = (
        get_settings().worker_running_timeout_seconds if older_than_seconds is None else older_than_seconds
    )
    ids, retry = [], []
    with session_scope() as session:
        now = lease_clock(session)
        expired = or_(
            Job.lease_until < now,
            Job.lease_until.is_(None) & (Job.started_at < now - timedelta(seconds=older_than_seconds)),
        )
        locked = select(Job).where(Job.status == "running", expired).order_by(Job.id).with_for_update(skip_locked=True)
        for job in session.scalars(locked):
            ids.append(job.id)
            reason = (
                "执行它的进程已退出或失联，租约已到期"
                if job.lease_until is not None
                else f"旧作业运行超过 {older_than_seconds} 秒，执行它的进程已退出"
            )
            job.lease_until = None
            if job.kind in ("collect", "dashboard_refresh") and job.attempts < RETRY_ATTEMPTS:
                if job.kind == "collect":
                    _finish_abandoned_collection(session, job, f"{reason}，作业已重新排队", retry=True)
                    job.result = {key: value for key, value in (job.result or {}).items() if key != "run_id"}
                job.status, job.worker_id, job.started_at = "queued", None, None
                job.error, job.finished_at = None, None
                retry.append(job.id)
                continue
            job.status, job.finished_at, job.error = "failed", utcnow(), reason
            if job.kind in ANALYSIS_KINDS:
                from avelis.analysis import service as analysis_service

                analysis_service.reconcile_abandoned(session, job, reason)
            elif job.kind in ("collect", "import"):
                job.result = {**(job.result or {}), "abandoned_governance": "pending"}
        # 待收尾标记与超时终态一起提交；独立收尾失败后，下轮仍能找到它。
        pending = list(
            session.execute(
                select(Job.id, Job.kind, Job.payload, Job.result, Job.error)
                .where(
                    Job.status == "failed",
                    Job.kind.in_(("collect", "import")),
                    Job.result["abandoned_governance"].as_string() == "pending",
                )
                .order_by(Job.id)
            )
        )
    for job_id in retry:
        _wake(job_id)
    for job_id, kind, payload, result, failure_reason in pending:
        _guarded(
            f"记录超时治理任务 {job_id}",
            lambda job_id=job_id, kind=kind, payload=payload, result=result, reason=failure_reason: (
                _record_abandoned_governance(job_id, kind, payload, result, reason)
            ),
        )
    for job_id in ids:
        log.warning("任务 %s 租约到期或运行超时，已回收并核对业务终态", job_id)
    return ids


def _abandoned_event(session: Session, job: Job, event_type: str, object_type: str, object_id: str | None) -> None:
    if not events.failure_already_recorded(session, event_type, object_id, job.id, job.attempts):
        events.record_failure(
            session,
            job.created_by,
            event_type,
            object_type,
            object_id,
            error_code="WORKER_ABANDONED",
            error_reason="后台任务运行超时",
            job_id=job.id,
            attempt=job.attempts,
        )


def _finish_abandoned_collection(session: Session, job: Job, reason: str, *, retry: bool) -> None:
    datasource_id = job.payload.get("datasource_id")
    run_id = (job.result or {}).get("run_id")
    run = session.scalar(select(CollectionRun).where(CollectionRun.id == run_id).with_for_update()) if run_id else None
    if run is not None and run.datasource_id == datasource_id:
        if run.status == "succeeded" and not retry:
            job.status, job.error, job.finished_at = "succeeded", None, run.finished_at
            return
        if run.status not in (("running",) if retry else ("queued", "running")):
            return
        run.status, run.finished_at, run.error = "failed", utcnow(), reason
    elif retry:
        return
    _abandoned_event(session, job, "collect.failed", "datasource", datasource_id)


def _record_abandoned_governance(job_id: str, kind: str, payload: dict, result: dict | None, reason: str) -> None:
    """任务状态已提交后，用短事务收尾关联对象并写入受哈希链保护的失败审计。

    谁把关联对象改成 failed，谁在同一事务写失败事件；guard 只兜底。
    已 failed 表示状态和事件已一起提交，回收方只核对 Job 终态与收尾标记。
    没有精确关联对象时，仍由回收方记录任务失败。
    """
    with session_scope() as session:
        job = session.scalar(select(Job).where(Job.id == job_id).with_for_update())
        if (
            job is None
            or job.status != "failed"
            or job.error != reason
            or (job.result or {}).get("abandoned_governance") == "done"
        ):
            return
        # 与采集/导入统一先锁 Job，再写 CollectionRun/ImportBatch，避免反向加锁死锁。
        # 标记、业务终态、审计和发件箱必须一起提交或一起回滚。
        # pending 快照可能来自较早一次扫描，关联对象必须以加锁后的 Job 为准。
        kind, payload = job.kind, job.payload
        job.result = {**(job.result or {}), "abandoned_governance": "done"}
        if kind == "collect":
            _finish_abandoned_collection(session, job, reason, retry=False)
        else:
            object_id = payload.get("batch_id")
            imported = (
                session.scalar(select(ImportBatch).where(ImportBatch.id == object_id).with_for_update())
                if object_id
                else None
            )
            if imported is not None and imported.status not in ("queued", "running", "failed"):
                job.status, job.error, job.finished_at = "succeeded", None, imported.updated_at
                job.result = {**(job.result or {}), "batch_id": imported.id, "status": imported.status}
                return
            if imported is not None and imported.status in ("queued", "running"):
                imported.status, imported.updated_at, imported.error = "failed", utcnow(), reason
                imported.progress = {**(imported.progress or {}), "phase": "failed", "current_file": None}
            elif imported is not None:
                return
            _abandoned_event(session, job, "lineage_import.failed", "import_batch", object_id)


def purge_history_if_due() -> None:
    from avelis.history import retention

    try:
        if retention.purge_due():
            result = retention.purge()
            if result["status"] == "partial":
                log.warning("保留期清理部分完成：%s", {k: result[k] for k in ("cutoff", "counts", "batches", "reason")})
            else:
                log.info("保留期清理：%s", {k: result.get(k) for k in ("status", "cutoff", "counts", "batches")})
    except retention.PurgeRefused as exc:
        log.error("历史哈希链核验未通过，未清理：%s", exc.report["first_break"])
    except Exception:  # noqa: BLE001 - 清理失败不影响采集
        log.exception("保留期清理失败")


def _guarded(name: str, fn, default=None):
    try:
        return fn()
    except Exception:  # noqa: BLE001 - 记录后继续：一次扫描失败（如死锁被中止）不能让 worker 主循环退出
        log.exception("%s 失败，下一轮重试", name)
        return default


def scan_once() -> None:
    """回收过期作业、入队、补发唤醒和清理。每一项单独容错。"""
    from avelis.analysis import service as analysis_service
    from avelis.auth_sessions import purge_expired
    from avelis.dashboards import refresh as dashboard_refresh
    from avelis.events.cleanup import purge as purge_events
    from avelis.oauth.cleanup import purge as purge_oauth

    _guarded("回收超时任务", abandoned_jobs)
    _guarded("定时采集入队", schedule_due)
    _guarded("定时分析入队", analysis_service.schedule_due)
    _guarded("定时看板刷新入队", dashboard_refresh.schedule_due)
    for job_id in _guarded("扫描排队任务", stale_jobs, []):
        _wake(job_id)
    _guarded("清理超期历史", purge_history_if_due)
    _guarded("清理过期会话吊销记录", purge_expired)
    _guarded("清理 OAuth 过期记录", purge_oauth)
    _guarded("清理治理事件发件箱", purge_events)


def _deliver_events_loop(stop: threading.Event) -> None:
    """每个 worker 只有一个投递循环，不受同步业务任务或历史清理耗时影响。"""
    from avelis.events.delivery import deliver_due

    while not stop.is_set():
        started = time.monotonic()
        _guarded("投递治理事件", deliver_due)
        # 单轮投递同步完成后才可能开始下一轮；慢请求不会产生重叠线程或积压任务。
        interval = max(1, get_settings().worker_schedule_seconds)
        if stop.wait(max(0, started + interval - time.monotonic())):
            break


def _schedule_loop(stop: threading.Event) -> None:
    while not stop.is_set():
        started = time.monotonic()
        _guarded("扫描后台作业", scan_once)
        stop.wait(max(0, started + max(1, get_settings().worker_schedule_seconds) - time.monotonic()))


def _expire_claim(job_id: str, attempt: int) -> None:
    try:
        with session_scope() as session:
            session.execute(update(Job).where(*_owner(job_id, attempt)).values(lease_until=lease_clock(session)))
    finally:
        _leases.unregister(job_id, attempt)


def _slot_loop(stop: threading.Event, long_slots: threading.BoundedSemaphore) -> None:
    while not stop.is_set():
        # 先预留名额再认领，避免两个槽同时认为自己可以领取最后一个长作业。
        reserved = long_slots.acquire(blocking=False)
        try:
            if stop.is_set():
                return
            claim = _guarded("认领作业", lambda: claim_next(None, short_only=not reserved))
            if claim:
                if stop.is_set():
                    _guarded("释放刚认领的作业", lambda: _expire_claim(claim[0], claim[4]))
                    return
                if reserved and claim[1] not in LONG_KINDS:
                    long_slots.release()
                    reserved = False
                _guarded(f"执行任务 {claim[0]}", lambda: _execute(*claim))
                continue
        finally:
            if reserved:
                long_slots.release()
        if not stop.is_set():
            try:
                cache.client().brpop([cache.JOB_QUEUE], timeout=5)
            except Exception:
                stop.wait(5)


def _worker_version() -> str:
    if version := getattr(avelis, "__version__", None):
        return version
    try:
        return metadata.version("avelis")
    except metadata.PackageNotFoundError:
        return "unknown"


def _heartbeat_loop(worker: str, info: dict, stop: threading.Event, ready: threading.Event) -> None:
    while not stop.is_set():
        _guarded(
            "写入 worker 心跳",
            lambda: cache.record_worker_heartbeat(
                worker, utcnow().replace(tzinfo=timezone.utc), {**info, "running": _leases.snapshot()}
            ),
        )
        ready.set()
        if stop.wait(20):
            return


def main() -> None:
    from avelis.config import ConfigError, report_config_error

    try:
        settings = get_settings()
    except ConfigError as exc:
        report_config_error(exc)
        raise SystemExit(2) from None
    configure_logging(
        getattr(settings, "log_level", "info"),
        getattr(settings, "log_format", "text"),
        service="avelis-worker",
        env=getattr(settings, "environment", "production"),
    )
    stop = threading.Event()
    heartbeat_stop = threading.Event()
    heartbeat_ready = threading.Event()

    def _stop(*_):
        stop.set()

    signal.signal(signal.SIGINT, _stop)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _stop)

    # 心跳归属本 worker（#159）：多实例时一个 worker 正常退出不会删掉其他 worker 的心跳
    worker = cache.worker_id()
    slots = settings.worker_slots
    long_capacity = max(1, slots - 1)
    permits = threading.BoundedSemaphore(long_capacity)
    info = {
        "host": socket.gethostname(),
        "pid": os.getpid(),
        "slots": slots,
        "long_slots": long_capacity,
        "version": _worker_version(),
    }
    heartbeat_thread = threading.Thread(
        target=_heartbeat_loop,
        args=(worker, info, heartbeat_stop, heartbeat_ready),
        name="avelis-heartbeat",
        daemon=True,
    )
    delivery_thread = threading.Thread(target=_deliver_events_loop, args=(stop,), name="avelis-webhooks", daemon=True)
    scheduler = threading.Thread(target=_schedule_loop, args=(stop,), name="avelis-scheduler", daemon=True)
    threads = [
        threading.Thread(target=_slot_loop, args=(stop, permits), name=f"avelis-slot-{i}", daemon=True)
        for i in range(slots)
    ]
    heartbeat_thread.start()
    log.info("worker 已启动")
    try:
        heartbeat_ready.wait()  # 首次心跳写入尝试完成后，才开始可能耗时的扫描。
        for thread in (delivery_thread, scheduler, *threads):
            thread.start()
        while not stop.wait(1):
            pass
    finally:
        stop.set()
        deadline = time.monotonic() + settings.worker_shutdown_grace_seconds
        for thread in threads:
            thread.join(timeout=max(0, deadline - time.monotonic()))
        _guarded("释放 worker 租约", _leases.shutdown)
        delivery_thread.join(timeout=min(5.0, max(0, deadline - time.monotonic())))
        scheduler.join(timeout=max(0, deadline - time.monotonic()))
        heartbeat_stop.set()
        heartbeat_thread.join()
        _guarded("删除 worker 心跳", lambda: cache.remove_worker_heartbeat(worker))
    log.info("worker 已停止")
    if _leases.snapshot():
        # 第三方执行器可能还持有非守护线程，不能让解释器等待它们重新拖住退出。
        os._exit(0)


if __name__ == "__main__":
    sys.exit(main())
