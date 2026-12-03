"""后台任务：事实来源是 job 表，Redis 列表只负责唤醒 worker。

Redis 丢失时 worker 会定期扫描 job 表中排队过久的任务，任务不会丢；同一数据源的采集用 PostgreSQL 锁互斥。
worker 在执行中退出时，任务会停在 running：超过 AVELIS_WORKER_RUNNING_TIMEOUT_SECONDS 仍未结束的任务如实记为失败
（不自动重跑），否则该数据源的定时采集会因“已有任务在跑”而一直被跳过。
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
import signal
import sys
import threading
import time
import uuid
from datetime import timedelta, timezone
from typing import Any

from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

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
TERMINAL = ("succeeded", "failed", "skipped")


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


def run_job(job_id: str) -> None:
    with session_scope() as session:
        claimed = session.execute(
            update(Job)
            .where(Job.id == job_id, Job.status == "queued")
            .values(status="running", started_at=utcnow(), attempts=Job.attempts + 1)
        ).rowcount
        if not claimed:
            return
        job = session.get(Job, job_id)
        kind, payload, actor, attempt = job.kind, dict(job.payload), job.created_by, job.attempts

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
            log.exception("任务 %s 失败", job_id)
            error = f"{type(exc).__name__}: {exc}"
        with session_scope() as session:
            job = session.get(Job, job_id)
            result = {**(job.result or {}), **result} if job is not None else result  # 保留执行中写入的关联
            session.execute(
                update(Job)
                .where(Job.id == job_id, Job.status == "running", Job.attempts == attempt)
                .values(status="failed" if error else "succeeded", error=error, result=result, finished_at=utcnow())
            )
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
        reset_request_context(tokens)


def _run_analysis_job(job_id: str, attempt: int, kind: str, payload: dict[str, Any]) -> None:
    """分析类 Job：终态由分析服务与运行在同一事务中写入。意外异常时（仍持有本次尝试才）把 Job 记为失败，
    并按恢复器同样的规则处理关联的运行，不留下 running 的运行。"""
    from avelis.analysis import service as analysis_service

    started = time.perf_counter()
    try:
        analysis_service.run_job(job_id, attempt, kind, payload)
        elapsed = time.perf_counter() - started
        METRICS.observe_job(kind, "succeeded", elapsed)
        log.info(
            "分析任务结束：kind=%s job_id=%s status=succeeded duration_ms=%.2f",
            kind,
            job_id,
            elapsed * 1000,
            extra={
                "event": "job.finished",
                "kind": kind,
                "status": "succeeded",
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
            job = session.scalar(
                select(Job).where(Job.id == job_id, Job.status == "running", Job.attempts == attempt).with_for_update()
            )
            if job is not None:
                job.status, job.error, job.finished_at = "failed", error, utcnow()
                analysis_service.reconcile_abandoned(session, job, error)


def _run_dashboard_job(job_id: str, attempt: int, payload: dict[str, Any]) -> None:
    from avelis.dashboards import refresh

    claim = (Job.id == job_id, Job.status == "running", Job.attempts == attempt)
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
            job.result, job.finished_at = result, utcnow()
            outcome = job.status
    except Exception as exc:  # noqa: BLE001 - 与通用 job 同样持久化本次尝试的失败
        log.exception("任务 %s 失败", job_id)
        outcome = "failed"
        with session_scope() as session:
            session.execute(
                update(Job).where(*claim).values(status=outcome, error=type(exc).__name__, finished_at=utcnow())
            )
    METRICS.observe_job("dashboard_refresh", outcome, time.perf_counter() - started)


def collect_now(
    datasource_id: str,
    *,
    trigger: str,
    actor_id: str | None,
    job_id: str | None = None,
    attempt: int | None = None,
) -> str:
    with advisory_lock(f"collect:{datasource_id}"):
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
    """把运行超时的任务记为失败，返回本次更新的任务 ID。"""
    older_than_seconds = (
        get_settings().worker_running_timeout_seconds if older_than_seconds is None else older_than_seconds
    )
    cutoff = utcnow() - timedelta(seconds=older_than_seconds)
    reason = f"运行超过 {older_than_seconds} 秒未结束，执行它的 worker 可能已退出；未自动重跑"
    with session_scope() as session:
        # 先按固定顺序锁定超时任务；跳过其他收尾事务持有的 Job，下一轮再回收。
        locked_ids = list(
            session.scalars(
                select(Job.id)
                .where(Job.status == "running", Job.started_at < cutoff)
                .order_by(Job.id)
                .with_for_update(skip_locked=True)
            )
        )
        rows = (
            list(
                session.execute(
                    update(Job)
                    .where(Job.id.in_(locked_ids), Job.status == "running", Job.started_at < cutoff)
                    .values(status="failed", finished_at=utcnow(), error=reason)
                    .returning(Job.id, Job.kind, Job.payload, Job.result)
                )
            )
            if locked_ids
            else []
        )
        for job_id, kind, _, _ in rows:  # 关联的分析运行一并处理：未结束的终结，已结束的按运行终态修正 Job
            if kind in ANALYSIS_KINDS:
                from avelis.analysis import service as analysis_service

                analysis_service.reconcile_abandoned(session, session.get(Job, job_id, populate_existing=True), reason)
            elif kind in ("collect", "import"):
                job = session.get(Job, job_id)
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
    ids = [row[0] for row in rows]
    for job_id, kind, payload, result, failure_reason in pending:
        _guarded(
            f"记录超时治理任务 {job_id}",
            lambda job_id=job_id, kind=kind, payload=payload, result=result, reason=failure_reason: (
                _record_abandoned_governance(job_id, kind, payload, result, reason)
            ),
        )
    for job_id in ids:
        log.warning("任务 %s 运行超时，已回收并核对业务终态", job_id)
    return ids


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
        kind, payload, result = job.kind, job.payload, job.result
        job.result = {**(job.result or {}), "abandoned_governance": "done"}
        if kind == "collect":
            datasource_id = payload.get("datasource_id")
            run_id = (result or job.result or {}).get("run_id")
            # 旧任务没有精确关联时只记任务失败，不能按同源/同操作者猜测并终结新任务的运行。
            run = (
                session.scalar(select(CollectionRun).where(CollectionRun.id == run_id).with_for_update())
                if run_id
                else None
            )
            if run is not None and run.datasource_id == datasource_id:
                if run.status == "succeeded":
                    job.status, job.error, job.finished_at = "succeeded", None, run.finished_at
                    job.result = {**(job.result or {}), "run_id": run.id}
                    return
                if run.status not in ("queued", "running"):
                    return
                run.status, run.finished_at, run.error = "failed", utcnow(), reason
            event_type, object_type, object_id = "collect.failed", "datasource", datasource_id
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
            event_type, object_type = "lineage_import.failed", "import_batch"
        if events.failure_already_recorded(session, event_type, object_id, job_id, job.attempts):
            return
        events.record_failure(
            session,
            job.created_by,
            event_type,
            object_type,
            object_id,
            error_code="WORKER_ABANDONED",
            error_reason="后台任务运行超时",
            job_id=job_id,
            attempt=job.attempts,
        )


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
    """一轮定时扫描：回收超时任务、入队到期任务、执行排队过久的任务、清理超期历史。每一项单独容错。"""
    from avelis.analysis import service as analysis_service
    from avelis.dashboards import refresh as dashboard_refresh
    from avelis.events.cleanup import purge as purge_events
    from avelis.oauth.cleanup import purge as purge_oauth

    _guarded("回收超时任务", abandoned_jobs)
    due = [
        *_guarded("定时采集入队", schedule_due, []),
        *_guarded("定时分析入队", analysis_service.schedule_due, []),
        *_guarded("定时看板刷新入队", dashboard_refresh.schedule_due, []),
        *_guarded("扫描排队任务", stale_jobs, []),
    ]
    for job_id in due:
        _guarded(f"执行任务 {job_id}", lambda job_id=job_id: run_job(job_id))
    _guarded("清理超期历史", purge_history_if_due)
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
    stop = False
    heartbeat_stop = threading.Event()
    heartbeat_ready = threading.Event()
    delivery_stop = threading.Event()

    def _stop(*_):
        nonlocal stop
        stop = True
        delivery_stop.set()

    signal.signal(signal.SIGINT, _stop)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _stop)

    # 心跳归属本 worker（#159）：多实例时一个 worker 正常退出不会删掉其他 worker 的心跳
    worker = cache.worker_id()

    def _heartbeat():
        while True:
            _guarded(
                "写入 worker 心跳",
                lambda: cache.record_worker_heartbeat(worker, utcnow().replace(tzinfo=timezone.utc)),
            )
            heartbeat_ready.set()
            if heartbeat_stop.wait(20):
                break

    heartbeat_thread = threading.Thread(target=_heartbeat, daemon=True)
    delivery_thread = threading.Thread(
        target=_deliver_events_loop, args=(delivery_stop,), name="avelis-webhooks", daemon=True
    )
    heartbeat_thread.start()
    delivery_thread.start()
    last_schedule = 0.0
    log.info("worker 已启动")
    try:
        heartbeat_ready.wait()  # 首次心跳写入尝试完成后，才开始可能耗时的扫描。
        while not stop:
            if time.monotonic() - last_schedule > get_settings().worker_schedule_seconds:
                last_schedule = time.monotonic()
                scan_once()
            try:
                item = cache.client().brpop([cache.JOB_QUEUE], timeout=min(5, get_settings().worker_schedule_seconds))
            except Exception:
                item = None
                time.sleep(5)
            if item:
                try:
                    run_job(item[1])
                except CollectionFailed:
                    pass
                except Exception:  # noqa: BLE001 - 单个任务的意外错误不能让 worker 退出
                    log.exception("任务 %s 执行异常", item[1])
    finally:
        delivery_stop.set()
        # DNS、HTTP 和数据库认领各受期限约束；退出最多等待一个单次请求期限。
        delivery_thread.join(timeout=5.0)
        heartbeat_stop.set()
        heartbeat_thread.join(timeout=1)
        _guarded("删除 worker 心跳", lambda: cache.remove_worker_heartbeat(worker))
    log.info("worker 已停止")


if __name__ == "__main__":
    sys.exit(main())
