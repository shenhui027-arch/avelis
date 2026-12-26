"""分析运行、分析任务与定时（ADR 0007 第 2、7、11 点）。

- 分析需要真实模型（支持工具调用）且允许向模型发送查询结果；两者缺一时如实拒绝，不退化为“看不到数的分析”。
- 每次运行以发起人身份执行：开始时核对账号与查询角色，之后每次工具调用都按发起人当前的权限重新核对。
- 每次运行都经过 Job（异步由 worker 领取；wait=true 与“立即运行”在同一进程内领取并执行），恢复器只需扫描 Job。
- 执行权 = Job 的本次尝试（job_id:attempts，写在 run.budget.executor）：领取、每一步提交、终态写入都带执行权条件，
  失去执行权的执行者不能复活或改写运行。运行与 Job 的终态（及任务的暂停、通知）在同一事务提交；
  恢复器遇到运行已是终态时按运行的终态修正 Job。
- 定时任务按 cron（业务时区）由 worker 入队；消费时在任务锁下重新检查任务状态，已暂停的任务跳过。
  发起人停用、失去查询角色，或执行中被明确拒绝访问所需的口径或来源时，任务自动暂停并发站内通知。
"""

from __future__ import annotations

import calendar
import json
import logging
import re
from collections.abc import Callable
from datetime import date, datetime, timedelta
from datetime import time as dtime
from types import SimpleNamespace
from typing import Any, Literal
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from langgraph.types import Command
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session, aliased, load_only

from avelis import audit, modelcfg, usage
from avelis.analysis import agent as analysis_agent
from avelis.analysis import evidence, live
from avelis.analysis.tools import AnalysisToolbox, Budget, PermissionLost
from avelis.ask import service as ask_service
from avelis.ask.intent import business_today
from avelis.config import get_settings
from avelis.db import session_scope, utcnow
from avelis.events import EventType
from avelis.governance import access, experiences, joins
from avelis.governance.errors import Conflict, Forbidden, GovernanceError, Invalid, NotFound
from avelis.i18n import Msg, current_locale, gettext, locale_context, translate
from avelis.models import (
    AnalysisDataset,
    AnalysisMessage,
    AnalysisRun,
    AnalysisStep,
    AnalysisTask,
    Metric,
    Notification,
    User,
    WebhookSubscription,
)
from avelis.skills import service as skill_service
from avelis.skills.storage import SkillStorageError

log = logging.getLogger("avelis.analysis")
_GRAPH: dict[str, Any] = {}


def reset_graph_cache() -> None:
    _GRAPH.clear()


def _graph():
    from avelis.ask import agent as ask_agent

    saver = ask_agent.checkpointer()
    key = str(id(saver))
    if key not in _GRAPH:
        _GRAPH.clear()
        _GRAPH[key] = analysis_agent.build_graph(saver)
    return _GRAPH[key]


# --- 时间窗口 -----------------------------------------------------------------------


def _month(d: date, offset: int) -> tuple[date, date]:
    y, m = d.year, d.month + offset
    while m <= 0:
        y, m = y - 1, m + 12
    while m > 12:
        y, m = y + 1, m - 12
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])


def resolve_window(window: dict | None, today: date) -> dict[str, str]:
    """{"kind": "last_month"}：上个自然月对比再上个月；{"kind": "fixed", ...}：原样；空：不限定，由模型从问题中理解。"""
    if not window:
        return {}
    kind = window.get("kind")
    if kind == "last_month":
        (s, e), (cs, ce) = _month(today, -1), _month(today, -2)
    elif kind == "fixed":
        try:
            s, e = date.fromisoformat(window["start"]), date.fromisoformat(window["end"])
            cs = date.fromisoformat(window["compare_start"]) if window.get("compare_start") else None
            ce = date.fromisoformat(window["compare_end"]) if window.get("compare_end") else None
        except (KeyError, ValueError) as exc:
            raise Invalid(Msg("时间窗口不完整或日期格式错误：{error}", error=exc)) from None
        if s > e or (cs and ce and cs > ce):
            raise Invalid("时间窗口的开始日期晚于结束日期")
    else:
        raise Invalid(Msg("不支持的时间窗口类型：{kind}", kind=kind))
    out = {"kind": kind, "start": s.isoformat(), "end": e.isoformat()}
    if cs and ce:
        out.update(compare_start=cs.isoformat(), compare_end=ce.isoformat())
    return out


# --- cron（5 段：分 时 日 月 周，业务时区）-------------------------------------------------


def _field(spec: str, low: int, high: int) -> set[int]:
    out: set[int] = set()
    for part in spec.split(","):
        step = 1
        if "/" in part:
            part, s = part.split("/", 1)
            step = int(s)
        if part == "*":
            a, b = low, high
        elif "-" in part:
            a, b = (int(x) for x in part.split("-", 1))
        else:
            a = b = int(part)
        if a < low or b > high or a > b or step < 1:
            raise ValueError
        out.update(range(a, b + 1, step))
    return out


def parse_cron(expr: str) -> tuple[set[int], ...]:
    parts = expr.split()
    if len(parts) != 5:
        raise Invalid("cron 需要 5 段：分 时 日 月 周（如 0 9 1 * * 表示每月 1 日 9:00）")
    try:
        minute, hour, dom, month, dow = (
            _field(p, lo, hi) for p, (lo, hi) in zip(parts, ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7)))
        )
    except ValueError:
        raise Invalid(Msg("cron 表达式无效：{expr}", expr=expr)) from None
    if 7 in dow:
        dow = (dow - {7}) | {0}
    return minute, hour, dom, month, dow


CRON_SEARCH_DAYS = 366 * 8 + 2  # 覆盖完整的闰年周期（含 2100 年这类不闰的世纪年）：2 月 29 日的任务也能找到下一次


def next_run(expr: str, after: datetime) -> datetime:
    """after（UTC）之后的下一次触发时间（UTC）。日与周同时限定时按“任一满足”（与 cron 一致）。
    逐日查找；永远不会触发的表达式（如 2 月 30 日）判为无效。"""
    minute, hour, dom, month, dow = parse_cron(expr)
    tz = ZoneInfo(get_settings().business_timezone)
    start = after.replace(tzinfo=ZoneInfo("UTC")).astimezone(tz).replace(
        second=0, microsecond=0, tzinfo=None
    ) + timedelta(minutes=1)
    times = sorted((h, m) for h in hour for m in minute)
    dom_any, dow_any = len(dom) == 31, len(dow) == 7
    day = start.date()
    for _ in range(CRON_SEARCH_DAYS):
        cron_dow = (day.weekday() + 1) % 7
        day_ok = (
            (day.day in dom or cron_dow in dow) if not (dom_any or dow_any) else (day.day in dom and cron_dow in dow)
        )
        if day.month in month and day_ok:
            for h, m in times:
                candidate = datetime.combine(day, dtime(h, m))
                if candidate >= start:
                    return candidate.replace(tzinfo=tz).astimezone(ZoneInfo("UTC")).replace(tzinfo=None)
        day += timedelta(days=1)
    raise Invalid(Msg("cron 表达式不会触发（日期不存在，如 2 月 30 日）：{expr}", expr=expr))


# --- 运行 ---------------------------------------------------------------------------


def _resolve_analysis_model(
    session: Session,
    model_choice: dict | None = None,
    *,
    question: str | None = None,
    has_skills: bool = False,
    is_followup: bool = False,
) -> modelcfg.Resolved:
    if model_choice is not None:
        return require_analysis_model(session, model_choice)
    if question is not None and modelcfg.routing_config(session)["enabled"]:
        return require_analysis_model(session, question=question, has_skills=has_skills, is_followup=is_followup)
    return require_analysis_model(session)


def require_analysis_model(
    session: Session,
    model_choice: dict | None = None,
    *,
    question: str | None = None,
    has_skills: bool = False,
    is_followup: bool = False,
) -> modelcfg.Resolved:
    if not modelcfg.policy(session)["send_results"]:
        raise Conflict("分析模式需要允许向模型发送查询结果（模型配置 → 数据外发）。需保密请接入本地模型")
    if model_choice is not None:
        resolved = modelcfg.resolve_choice(session, **model_choice, temperature=0.2)
    elif question is not None and modelcfg.routing_config(session)["enabled"]:
        tier = modelcfg.classify_analysis_complexity(question, has_skills=has_skills, is_followup=is_followup)
        resolved = modelcfg.resolve_routed(session, "analysis", complexity=tier, temperature=0.2)
    else:
        resolved = modelcfg.resolve(session, "analysis", temperature=0.2)
    if resolved is None:
        raise Conflict("分析模式需要配置并检测通过一个支持工具调用的模型（模型配置 → 分析，未指定时沿用问数模型）")
    return resolved


def _validate_explicit_skills(session: Session, user: User, skills: list[str] | None) -> list[str]:
    explicit_skills = list(dict.fromkeys(skills or []))
    if len(explicit_skills) > 5:
        raise Invalid(Msg("最多引用 5 个技能"))
    if explicit_skills:
        enabled = {skill["name"] for skill in skill_service.enabled_catalog(session, user, names=explicit_skills)}
        for name in explicit_skills:
            if name not in enabled:
                raise Invalid(Msg("技能 {name} 未启用或未上架", name=name))
    return explicit_skills


def create_run(
    session: Session,
    user: User,
    question: str,
    window: dict | None,
    *,
    task: AnalysisTask | None = None,
    trigger: str = "manual",
    confirmation_mode: str = "auto",
    model: dict | None = None,
    reasoning_effort: str | None = None,
    _model_choice: dict | None = None,
    skills: list[str] | None = None,
    deliverable: str = "report",
    deliverable_options: dict | None = None,
    request_key: str | None = None,
    request_fingerprint: str | None = None,
    selections: list[Any] | None = None,
    page_context: dict[str, Any] | None = None,
) -> AnalysisRun:
    access.require_role(session, user, "analyst", "steward", "reviewer")
    if not question.strip():
        raise Invalid("请输入要分析的问题")
    from avelis.analysis.selections import resolve_selections

    resolved_selections = resolve_selections(session, user, selections)
    options = {}
    if deliverable == "dashboard":
        from avelis.dashboards.refresh import refresh_schedule

        requested = deliverable_options or {}
        cron, _ = refresh_schedule(requested.get("refresh_cron"))
        options = {"refresh_cron": cron, "max_cards": requested.get("max_cards", 12)}
    explicit_skills = _validate_explicit_skills(session, user, skills)
    choice = _model_choice
    if choice is not None:
        choice = {
            **modelcfg.analysis_model_choice(session, {key: choice[key] for key in ("provider_id", "model_id")}),
            "reasoning_effort": choice["reasoning_effort"],
        }
    elif model is not None or reasoning_effort is not None:
        choice = modelcfg.analysis_model_choice(session, model, reasoning_effort)
    _resolve_analysis_model(session, choice, question=question, has_skills=bool(explicit_skills))
    tz = get_settings().business_timezone
    initial_checkpoint: dict[str, Any] = {"request_locale": current_locale(), "explicit_skills": explicit_skills}
    if resolved_selections:
        initial_checkpoint["selections"] = resolved_selections
        initial_checkpoint["selection_refs"] = [
            ref.model_dump(exclude_none=True) if hasattr(ref, "model_dump") else dict(ref) for ref in (selections or [])
        ]
    if page_context:
        initial_checkpoint["page_context"] = dict(page_context)
    run = AnalysisRun(
        task_id=task.id if task else None,
        user_id=user.id,
        request_key=request_key,
        request_fingerprint=request_fingerprint,
        question=question.strip(),
        trigger=trigger,
        status="queued",
        window=resolve_window(window, business_today(tz)),
        deliverable=deliverable,
        deliverable_options=options,
        budget=Budget.for_deliverable(deliverable, options).view(),
        confirmation_mode=confirmation_mode,
        checkpoint=initial_checkpoint,
        model_choice=choice,
    )
    session.add(run)
    session.flush()
    audit.record(
        session, user, "analysis.create", "analysis_run", run.id, trigger=trigger, task_id=task.id if task else None
    )
    return run


def warm_up() -> None:
    """在写入任何数据之前建好会话状态表（见 devtools.reset_metadata_db 的说明），避免在本请求的事务中自锁。"""
    _graph()


def identity_problem(session: Session, user: User | None) -> str | None:
    """发起人账号与查询角色（执行入口与任务调度共用）。"""
    if user is None or not user.is_active:
        return "发起人账号不存在或已停用"
    if not access.roles_of(session, user) & {"analyst", "steward", "reviewer", "admin"}:
        return "发起人已没有查询角色"
    return None


JOB_STATUS = {"succeeded": "succeeded", "failed": "failed", "paused": "skipped", "skipped": "skipped"}


def _own_job(session: Session, job_id: str, attempt: int):
    """本次尝试仍持有的 Job（加锁）：状态为 running 且 attempts 一致；已被恢复器终结或重新领取时为 None。
    加锁顺序全局一致：Job → 运行 → 任务。"""
    from avelis.models import Job, hold_job

    return session.scalar(hold_job(Job.id == job_id, Job.status == "running", Job.attempts == attempt))


def _close_job(job, outcome: dict[str, Any]) -> dict[str, Any]:
    """在调用方的事务中写入 Job 终态（与运行、任务、通知同一事务提交）。"""
    job.status = JOB_STATUS[outcome["status"]]
    job.lease_until = None
    job.error = outcome.get("reason") if job.status == "failed" else None
    job.result = {
        **(job.result or {}),
        **{k: v for k, v in outcome.items() if k != "status"},
        "outcome": outcome["status"],
    }
    job.finished_at = utcnow()
    return outcome


def _claim_run(session: Session, run_id: str, job, attempt: int) -> str | None:
    """领取执行权：Job 由本次尝试持有、运行仍在排队时，条件更新为 running 并写入执行权标记；否则返回 None。
    已终结的运行不会被迟到的执行者重新改回 running。"""
    token = f"{job.id}:{attempt}"
    pending = session.get(AnalysisRun, run_id)
    saved = (pending.checkpoint or {}).get("snapshot") if pending else None
    # 恢复继承暂停前的预算；执行权仍只属于新 Job 的本次尝试。
    budget = (saved or {}).get("budget") or (
        Budget.for_deliverable(pending.deliverable, pending.deliverable_options).view() if pending else Budget().view()
    )
    claimed = session.execute(
        update(AnalysisRun)
        .where(AnalysisRun.id == run_id, AnalysisRun.status == "queued")
        .values(
            status="running",
            started_at=(pending.started_at if pending else None) or utcnow(),
            finished_at=None,
            error=None,
            budget={**budget, "executor": token, "job_id": job.id},
        )
    ).rowcount
    return token if claimed else None


def execute(
    session: Session,
    run_id: str,
    job_id: str,
    attempt: int,
    finish: Callable[[Session, AnalysisRun], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """恢复运行保存的请求语言，再执行 Job 管线。"""
    run = session.get(AnalysisRun, run_id)
    locale = (run.checkpoint or {}).get("request_locale", "zh-CN") if run is not None else "zh-CN"
    with locale_context(locale):
        return _execute(session, run_id, job_id, attempt, finish)


def _execute(
    session: Session,
    run_id: str,
    job_id: str,
    attempt: int,
    finish: Callable[[Session, AnalysisRun], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """执行一次分析（worker 与同步入口都经过 Job，见 jobs.run_job）。
    - 领取：Job 与运行都满足条件才写 running；
    - 中间写入：每一步提交前核对执行权（toolbox._step），失去执行权即停止、不再写入；
    - 终态：再次核对执行权，运行、Job（及 finish 写入的任务与通知）在同一事务提交。
    返回 {"status": succeeded | failed | paused | skipped | lost, ...}；lost 表示执行权已失去，什么都没写。"""
    warm_up()
    job = _own_job(session, job_id, attempt)
    if job is None:
        session.rollback()
        return {"status": "lost", "reason": "Job 已不由本次尝试持有"}
    token = _claim_run(session, run_id, job, attempt)
    if token is None:
        outcome = _close_job(
            job, {"status": "skipped", "analysis_run_id": run_id, "reason": "分析不存在或已不在排队状态"}
        )
        session.commit()
        return outcome
    session.commit()
    run = session.get(AnalysisRun, run_id, populate_existing=True)
    user = session.get(User, run.user_id, populate_existing=True)
    checkpoint = dict(run.checkpoint or {})
    saved = checkpoint.get("snapshot") or {}
    budget = (
        Budget.restore(saved["budget"])
        if saved.get("budget")
        else Budget.for_deliverable(run.deliverable, run.deliverable_options)
    )
    status, error, plan, report, verification, adapter, toolbox = "failed", None, {}, {}, {}, None, None
    effective = None  # 实际生效的思考强度（ADR 0012）
    try:
        if not checkpoint.get("resume_pending"):
            problem = identity_problem(session, user)
            if problem:
                raise PermissionLost(problem)
        resolved = _resolve_analysis_model(
            session,
            run.model_choice,
            question=run.question,
            has_skills=bool(checkpoint.get("explicit_skills")),
            is_followup=bool(run.parent_run_id or checkpoint.get("inherited")),
        )
        adapter, effective = resolved.adapter, getattr(resolved, "effective_effort", None)
        if getattr(resolved, "routing_tier", None):
            checkpoint["routing_tier"] = resolved.routing_tier
        toolbox = AnalysisToolbox(
            session,
            user,
            run,
            ask_service.Catalog([], {}),
            budget,
            executor=token,
            adapter=adapter,
            explicit_skills=checkpoint.get("explicit_skills"),
            skill_catalog=None if checkpoint.get("resume_pending") else skill_service.enabled_catalog(session, user),
        )
        if checkpoint.get("resume_pending"):
            toolbox.restore(saved)
            budget = toolbox.budget
        settings = get_settings()
        example = analysis_agent.prompt_example(ask_service.visible_catalog(session, user, with_values=False))
        config = {
            "configurable": {"thread_id": f"analysis:{run.id}", "toolbox": toolbox, "model": resolved},
            "recursion_limit": 50,
        }
        graph = _graph()
        if checkpoint.get("resume_pending"):
            if not graph.get_state(config).next:
                raise Conflict("分析检查点不存在或已经恢复")
            result = graph.invoke(Command(resume=checkpoint["feedback"]), config)
        else:
            result = graph.invoke(
                analysis_agent.initial_state(
                    run.question,
                    business_today(settings.business_timezone),
                    settings.business_timezone,
                    run.window,
                    example,
                    inherited=checkpoint.get("inherited"),
                    confirmation_mode=run.confirmation_mode,
                    unattended=run.trigger == "schedule",
                    request_locale=checkpoint.get("request_locale", "zh-CN"),
                    deliverable=run.deliverable or "report",
                ),
                config,
            )
        state = graph.get_state(config).values
        plan, verification = toolbox.plan or {}, dict(toolbox.verification or {})
        report = {**(toolbox.report or {}), "notes": state.get("notes", [])}
        if toolbox.user_stopped:
            status, error = "stopped", "用户停止"
        elif toolbox.aborted:
            error = toolbox.aborted
        elif toolbox.permission_lost:
            error = f"分析中发起人权限失效：{toolbox.permission_lost}；之后的取数全部被拒绝"
        elif result.get("__interrupt__"):
            status = "waiting"
            checkpoint.update(
                pending=result["__interrupt__"][0].value,
                proposal=state.get("proposal") or {},
                snapshot=toolbox.snapshot(),
                resume_pending=False,
            )
            report = {"title": gettext("等待确认"), "incomplete": True, "notes": state.get("notes", [])}
        elif toolbox.clarification:  # 待澄清：用户可见的短问题与可恢复的上下文（问题、范围、已用预算）
            status = "clarify"
            report = {
                "title": gettext("需要澄清"),
                "summary": toolbox.clarification["question"],
                "clarification": toolbox.clarification,
                "incomplete": True,
                "notes": state.get("notes", []),
            }
        else:
            status = "succeeded"
        checkpoint.update(
            confirmed_scope=state.get("confirmed_scope") or checkpoint.get("confirmed_scope") or {},
            confirmed_items=state.get("confirmed_items") or checkpoint.get("confirmed_items") or [],
            proposal=state.get("proposal") or checkpoint.get("proposal") or {},
        )
        if "inherited" in state:
            checkpoint["inherited"] = state["inherited"]
        if status != "waiting":
            checkpoint.pop("pending", None)
            checkpoint["resume_pending"] = False
            checkpoint["snapshot"] = toolbox.snapshot()
    except PermissionLost as exc:
        error = f"发起人权限不足：{exc.message}"
        report = {"permission": {"lost": exc.message, "denials": []}}
    except SkillStorageError as exc:
        error = translate(exc.message)
    except Exception as exc:  # noqa: BLE001 - 模型、网络或治理错误如实记录
        log.exception("分析 %s 失败", run_id)
        error = f"{type(exc).__name__}: {modelcfg.redact_error(str(exc))[:500]}"
    # 异常路径同样带上已记录的权限拒绝：定时任务据此暂停
    if toolbox is not None and (toolbox.permission_lost or toolbox.denials):
        report = {**report, "permission": {"lost": toolbox.permission_lost, "denials": toolbox.denials}}
    if toolbox is not None:
        if refs := toolbox.skill_version_refs():
            report["skill_versions"] = refs
        report["evidence"] = {
            **(report.get("evidence") or {}),
            "filter_alignment": list(toolbox.filter_alignment),
            **(
                {"filter_alignment_unknown": list(toolbox.filter_alignment_unknown)}
                if toolbox.filter_alignment_unknown
                else {}
            ),
        }
    session.rollback()  # 丢弃未提交的半步写入；已完成的步骤与数据集已逐步提交
    live.clear(run_id)  # 运行中的实时过程到此为止（只影响显示；键本身也会过期）
    # 加锁顺序全局一致：Job → 运行 → 任务（恢复器、领取、任务路径相同），并发收尾不会互等
    job = _own_job(session, job_id, attempt)
    run = session.get(AnalysisRun, run_id, with_for_update=True, populate_existing=True)
    if run.status != "running" or (run.budget or {}).get("executor") != token or job is None:
        log.warning("分析 %s 的执行权已失去（运行 %s），不写入本次结果", run_id, run.status)
        session.rollback()
        return {"status": "lost", "analysis_run_id": run_id, "reason": "执行权已失去"}
    # 插话在执行过程中独立提交；不能被执行入口时复制的旧 checkpoint 覆盖。
    candidates = list((run.checkpoint or {}).get("candidates") or [])
    for candidate in checkpoint.get("candidates") or []:
        if candidate not in candidates:
            candidates.append(candidate)
    # 停止请求与最终完成竞争时，以本次行锁读取的标记为准，不再请求模型或执行工具。
    if run.stop_requested:
        if toolbox is None:
            toolbox = AnalysisToolbox(session, user, run, ask_service.Catalog([], {}), budget)
            toolbox.restore(saved, check_permissions=False)
            budget = toolbox.budget
        status, error = "stopped", "用户停止"
        report, verification = _stopped_report(toolbox, notes=report.get("notes"))
        plan = toolbox.plan or plan
        checkpoint.pop("pending", None)
        checkpoint["resume_pending"] = False
        checkpoint["snapshot"] = toolbox.snapshot()
    elif status == "succeeded" and run.deliverable == "dashboard":
        from avelis.dashboards.generate import create_from_run
        from avelis.dashboards.service import _current

        datasets = {
            f"D{ds.seq}": ds for ds in session.scalars(select(AnalysisDataset).where(AnalysisDataset.run_id == run.id))
        }
        try:
            with session.begin_nested():
                dashboard, skipped = create_from_run(session, user, run, toolbox.dashboard_spec or {}, datasets)
                card_count = len(_current(session, dashboard).cards)
                run.dashboard_id = dashboard.id
        except GovernanceError as exc:
            status, error = "failed", translate(exc.message)
            report["skipped"] = exc.detail.get("skipped", [])
            verification["ok"] = False
        else:
            report.update(
                title=dashboard.title,
                summary=[dashboard.description] if dashboard.description else [],
                dashboard={
                    "id": dashboard.id,
                    "title": dashboard.title,
                    "card_count": card_count,
                    "skipped": skipped,
                    "refresh_cron": dashboard.refresh_cron,
                },
            )
    run.status, run.error, run.plan, run.report, run.verification = status, error, plan, report, verification
    if candidates:
        # 等理解阶段结束后补引用，避免连续追问时丢掉前一轮回答；仍无引用的理解和插话候选不提供保存。
        if status != "waiting" or checkpoint["pending"]["kind"] != "clarify":
            for candidate in candidates:
                if candidate["source"]["checkpoint"] in ("understand", "interject") and not candidate["refs"]:
                    candidate["refs"] = _scope_metric_refs(session, checkpoint)
            candidates = [
                c for c in candidates if c["refs"] or c["source"]["checkpoint"] not in ("understand", "interject")
            ]
        checkpoint["candidates"] = candidates
    run.checkpoint = checkpoint
    run.model_adapter = toolbox.adapter if toolbox is not None and toolbox.adapter else adapter
    run.reasoning_effort = effective
    run.budget = budget.view()
    run.finished_at = None if status == "waiting" else utcnow()
    session.flush()
    outcome = (
        finish(session, run) if finish else _finish_task(session, run.task_id, run) if run.task_id else _outcome(run)
    )
    _close_job(job, {**outcome, "analysis_run_id": run.id})
    audit.record(
        session,
        user,
        "analysis.wait" if status == "waiting" else "analysis.finish",
        "analysis_run",
        run.id,
        status=run.status,
        verified=(run.verification or {}).get("ok"),
        queries=budget.used_queries,
    )
    session.commit()
    live.notify(run.id)
    return {**outcome, "analysis_run_id": run.id}


def _outcome(run: AnalysisRun) -> dict[str, Any]:
    """等待回答时本次执行正常结束，用户主动停止时按跳过收尾，保留运行终态。"""
    if run.status == "stopped":
        return {"status": "skipped", "reason": run.error, "run_status": run.status}
    if run.status in ("clarify", "waiting"):
        return {"status": "succeeded", "reason": None, "run_status": run.status}
    return {"status": "succeeded" if run.status == "succeeded" else "failed", "reason": run.error}


def run_job(job_id: str, attempt: int, kind: str, payload: dict[str, Any]) -> dict[str, Any]:
    """analysis_run / analysis 两类 Job（jobs.run_job 领取之后调用）。"""
    if kind == "analysis_run":
        with session_scope() as session:
            return execute(session, payload["run_id"], job_id, attempt)
    with locale_context(payload.get("request_locale", "zh-CN")):
        return run_task(payload["task_id"], payload.get("trigger", "schedule"), job_id, attempt)


def reconcile_abandoned(session: Session, job, reason: str) -> None:
    """恢复器判定 Job 被放弃时调用（与把 Job 记为失败同一事务）：
    - 关联的运行仍在排队或运行中：记为失败并收回执行权，定时任务补发失败通知；
    - 关联的运行已是终态（终态已提交、Job 尚未收尾）：按运行的终态修正 Job，并补发应有的任务通知。"""
    run_id = (job.payload or {}).get("run_id") or (job.result or {}).get("analysis_run_id")
    run = session.get(AnalysisRun, run_id, with_for_update=True, populate_existing=True) if run_id else None
    if run is None:
        return
    already = run.status not in ("queued", "running")
    if not already:
        run.status, run.error, run.finished_at = "failed", reason, utcnow()
        run.budget = {k: v for k, v in (run.budget or {}).items() if k != "executor"}  # 收回执行权
    outcome = _outcome(run)
    if job.kind == "analysis" and run.task_id:
        if not (already and _task_notified(session, run)):
            outcome = _finish_task(session, run.task_id, run)
        elif _paused_by(run):  # 已暂停且已通知：保留 paused 的结果（Job 记为 skipped），不再重复通知
            outcome = {"status": "paused", "run_status": run.status, "reason": _paused_by(run)}
    _close_job(job, {**outcome, "analysis_run_id": run.id})


def visible_run(session: Session, user: User, run_id: str) -> AnalysisRun:
    run = session.get(AnalysisRun, run_id)
    if run is None or (run.user_id != user.id and not access.is_admin(session, user)):
        raise NotFound("分析不存在或不属于当前用户")
    return run


def _live_run(session: Session, user: User, run_id: str) -> AnalysisRun:
    """运行交互只属于发起人；管理员读取权限不包含代为交互。"""
    run = session.get(AnalysisRun, run_id, with_for_update=True, populate_existing=True)
    if run is None or run.user_id != user.id:
        raise NotFound("分析不存在或不属于当前用户")
    if run.status not in ("queued", "running", "waiting"):
        raise Conflict("分析已经结束，不能插话、停止或压缩上下文")
    return run


def add_message(session: Session, user: User, run_id: str, text: str) -> AnalysisMessage:
    run = _live_run(session, user, run_id)
    if not text.strip():
        raise Invalid("请输入插话内容")
    message = AnalysisMessage(run_id=run.id, user_id=user.id, text=text)
    session.add(message)
    session.flush()
    audit.record(session, user, "analysis.message", "analysis_run", run.id, message_id=message.id, text=message.text)
    return message


def _stopped_report(toolbox: AnalysisToolbox, *, notes: list[str] | None = None) -> tuple[dict, dict]:
    """沿用预算截止的后端未完成报告与核验路径；停止不调用模型、不增加步骤。"""
    toolbox.user_stopped = True
    toolbox.report = None
    try:
        toolbox.check_copied_permissions()
    except PermissionLost:
        pass  # 停止只记录失权；核验与 run_view 仍按当前权限投影历史证据。
    if getattr(toolbox.run, "deliverable", None) != "dashboard":
        analysis_agent.verify({}, {"configurable": {"toolbox": toolbox, "model": None}})
    stop_notes = list(notes or [])
    if "分析停止：用户停止" not in stop_notes:
        stop_notes.append("分析停止：用户停止")
    report = {**(toolbox.report or {"incomplete": True}), "notes": stop_notes}
    if refs := toolbox.skill_version_refs():
        report["skill_versions"] = refs
    if toolbox.permission_lost or toolbox.denials:
        report["permission"] = {"lost": toolbox.permission_lost, "denials": toolbox.denials}
    return report, dict(toolbox.verification or {})


def stop_run(session: Session, user: User, run_id: str) -> AnalysisRun:
    run = _live_run(session, user, run_id)
    run.stop_requested = True
    if run.status == "waiting":
        checkpoint = dict(run.checkpoint or {})
        saved = checkpoint.get("snapshot") or {}
        toolbox = AnalysisToolbox(session, user, run, ask_service.Catalog([], {}), Budget())
        toolbox.restore(saved, check_permissions=False)
        run.report, run.verification = _stopped_report(toolbox, notes=(run.report or {}).get("notes"))
        run.plan = toolbox.plan or run.plan
        run.status, run.error, run.finished_at = "stopped", "用户停止", utcnow()
        checkpoint.pop("pending", None)
        checkpoint["resume_pending"] = False
        checkpoint["snapshot"] = toolbox.snapshot()
        run.checkpoint = checkpoint
    audit.record(session, user, "analysis.stop", "analysis_run", run.id, status=run.status)
    session.flush()
    return run


def compact_run(session: Session, user: User, run_id: str) -> AnalysisRun:
    run = _live_run(session, user, run_id)
    run.compact_requested = True
    audit.record(session, user, "analysis.compact", "analysis_run", run.id, status=run.status)
    session.flush()
    return run


def message_view(message: AnalysisMessage) -> dict[str, Any]:
    return {
        "id": message.id,
        "text": message.text,
        "created_at": message.created_at.isoformat(),
        "consumed_at": message.consumed_at.isoformat() if message.consumed_at else None,
    }


def _feedback(proposal: dict, feedback: dict) -> dict:
    """每项必须明确确认或否决；补充文字不隐式确认任何提议。"""
    expected = {item["id"] for item in proposal.get("items") or []}
    decisions = feedback.get("decisions") or []
    supplied = [d.get("item_id") for d in decisions]
    if len(supplied) != len(set(supplied)) or set(supplied) != expected:
        raise Invalid("请逐项确认或否决，且不要重复提交同一项")
    return {
        "decisions": [{"item_id": d["item_id"], "decision": d["decision"]} for d in decisions],
        "supplement": (feedback.get("supplement") or "").strip(),
    }


def _scope_metric_refs(session: Session, checkpoint: dict) -> list[dict]:
    from avelis.governance.metrics import latest_governed_version

    scope = (checkpoint.get("snapshot") or {}).get("scope") or checkpoint.get("confirmed_scope") or {}
    refs = []
    for code in scope.get("metric_codes") or []:
        metric = session.scalar(select(Metric).where(Metric.code == code))
        version = latest_governed_version(session, metric) if metric else None
        if version is not None:
            refs.append({"object_type": "metric_version", "object_id": version.id, "version": version.version_no})
    return refs


def _propose_confirmed_joins(session: Session, user: User, run: AnalysisRun, checkpoint: dict, feedback: dict) -> None:
    confirmed = {d["item_id"] for d in feedback["decisions"] if d["decision"] == "confirmed"}
    proposal = dict(checkpoint.get("proposal") or {})
    proposal["items"] = [dict(item) for item in proposal.get("items") or []]
    candidates = list(checkpoint.get("join_candidates") or [])
    warnings = list(checkpoint.get("warnings") or [])
    for item in proposal["items"]:
        if item["id"] not in confirmed or item.get("kind") != "join" or item.get("source") != "inferred":
            continue
        assets = analysis_agent.validate_proposal_join(session, user, item)
        if assets is None:
            warning = "这条关联缺少结构，无法提议为关联路径"
            if warning not in warnings:
                warnings.append(warning)
            continue
        spec = item["join"]
        try:
            path = joins.propose(
                session,
                user,
                left_asset_id=assets[0].id,
                left_columns=spec["left_columns"],
                right_asset_id=assets[1].id,
                right_columns=spec["right_columns"],
                source={"run_id": run.id, "checkpoint": "assumptions", "user_text": item["content"]},
            )
        except GovernanceError as exc:
            warning = f"这条关联没能提议为关联路径：{exc}"
            if warning not in warnings:
                warnings.append(warning)
            continue
        candidate = {"item_id": item["id"], "id": path.id, "status": path.status}
        if candidate not in candidates:
            candidates.append(candidate)
    checkpoint.update(proposal=proposal, join_candidates=candidates, warnings=warnings)


def _clarification_answer(pending: dict, answer: Any) -> str | list[dict[str, str]]:
    if isinstance(answer, str):
        answer = answer.strip()
        if answer:
            return answer
        raise Invalid("请回答追问后继续分析")
    if not isinstance(answer, list) or not answer or len(answer) > 100:
        raise Invalid("请按待确认项提交筛选候选")
    items = {
        (item.get("dimension"), item.get("original")): item.get("options") or []
        for item in pending.get("items") or []
        if isinstance(item, dict)
    }
    selections, seen = [], set()
    for selection in answer:
        if not isinstance(selection, dict) or any(
            not isinstance(selection.get(field), str) or not selection[field]
            for field in ("dimension", "original", "value")
        ):
            raise Invalid("请按待确认项提交筛选候选")
        key = (selection["dimension"], selection["original"])
        if key not in items or key in seen or selection["value"] not in items[key]:
            raise Invalid("筛选回答包含未知、重复的待确认项或无效候选")
        seen.add(key)
        selections.append({field: selection[field] for field in ("dimension", "original", "value")})
    return selections


def resume_run(session: Session, user: User, run_id: str, feedback: dict) -> AnalysisRun:
    """只领取一次暂停；新 Job、反馈、状态转换与审计由 API 在同一事务提交。"""
    from avelis import jobs

    run = session.get(AnalysisRun, run_id, with_for_update=True, populate_existing=True)
    if run is None or run.user_id != user.id:
        raise NotFound("分析不存在或不属于当前用户")
    if run.status != "waiting":
        raise Conflict("这次确认已提交，或分析当前不在等待确认")
    checkpoint = dict(run.checkpoint or {})
    pending = checkpoint["pending"]
    if pending["kind"] == "clarify":
        answer = _clarification_answer(pending, feedback.get("answer", ""))
        feedback = {"answer": answer}
        answer_text = answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)
        candidates = experiences.candidates_from_feedback(
            run_id=run.id,
            proposal={},
            feedback={"supplement": f"问题：{pending['question']} 回答：{answer_text}"},
            refs=_scope_metric_refs(session, checkpoint),
            checkpoint="understand",
        )
    else:
        feedback = _feedback(checkpoint.get("proposal") or {}, feedback)
        _propose_confirmed_joins(session, user, run, checkpoint, feedback)
        candidates = experiences.candidates_from_feedback(
            run_id=run.id,
            proposal=checkpoint.get("proposal") or {},
            feedback=feedback,
            refs=_scope_metric_refs(session, checkpoint),
        )
    checkpoint.pop("pending")
    checkpoint.update(feedback=feedback, resume_pending=True, resume_kind=pending["kind"])
    checkpoint["candidates"] = [*(checkpoint.get("candidates") or []), *candidates]
    claimed = session.execute(
        update(AnalysisRun)
        .where(AnalysisRun.id == run.id, AnalysisRun.status == "waiting")
        .values(status="queued", checkpoint=checkpoint, finished_at=None)
    ).rowcount
    if not claimed:
        raise Conflict("这次确认已提交")
    job_id = jobs._enqueue(session, "analysis_run", {"run_id": run.id}, user.id)
    run.status, run.checkpoint = "queued", checkpoint
    run.budget = {**(run.budget or {}), "job_id": job_id}
    run.finished_at = None
    audit.record(session, user, "analysis.resume", "analysis_run", run.id, feedback=feedback, job_id=job_id)
    session.flush()
    return run


def followup_run(
    session: Session,
    user: User,
    run_id: str,
    text: str,
    confirmation_mode: str = "auto",
    *,
    model: dict | None = None,
    reasoning_effort: str | None = None,
    skills: list[str] | None = None,
    selections: list[Any] | None = None,
    page_context: dict[str, Any] | None = None,
) -> AnalysisRun:
    parent = visible_run(session, user, run_id)
    if parent.user_id != user.id:
        raise Forbidden("只有发起人可以继续分析")
    # 与归档、删除共用根运行锁，不能在对话检查结束后再插入新轮次。
    _owned_conversation(session, user, parent.conversation_id or parent.id)
    if parent.status != "succeeded":
        raise Conflict("只有已完成的分析可以发起续问")
    text = text.strip()
    saved = parent.checkpoint or {}
    lookup = (parent.report or {}).get("kind") == "lookup"
    scope = (
        (parent.plan or {}).get("scope") if lookup else saved.get("confirmed_scope") or (parent.plan or {}).get("scope")
    ) or {}
    if (parent.report or {}).get("kind") == "chart" or scope.get("question_type") == "chart":
        # 改图轮次的范围只描述呈现，不是确认过的分析范围：下一轮重新理解，需要新数据时才能取数。
        scope = {}
    window = {**parent.window, "kind": "fixed"} if not lookup and (parent.window or {}).get("start") else None
    inherited_choice = None
    if model is None and reasoning_effort is None and parent.model_choice is not None:
        # 未核实思考档位时也能继承模型；隐含默认值不作为用户新提交的档位校验。
        inherited_choice = dict(parent.model_choice)
    elif model is None and parent.model_choice is not None:
        model = {key: parent.model_choice[key] for key in ("provider_id", "model_id")}
    run = create_run(
        session,
        user,
        text if lookup or not scope else parent.question,
        window,
        confirmation_mode=confirmation_mode,
        model=model,
        reasoning_effort=reasoning_effort,
        _model_choice=inherited_choice,
        skills=skills,
        selections=selections,
        page_context=page_context,
    )
    run.parent_run_id = parent.id
    run.conversation_id = parent.conversation_id or parent.id
    inherited = {
        "user_text": text,
        "previous_question": parent.question,
        "previous_scope": scope,
        "previous_window": parent.window or {},
    }
    if not lookup:
        inherited.update(scope=scope, items=saved.get("confirmed_items") or [])
    from avelis.analysis.conversation_context import build_followup_context

    inherited["conversation"] = build_followup_context(session, user, parent, run)
    run.checkpoint = {
        **(run.checkpoint or {}),
        "inherited": inherited,
        "candidates": experiences.candidates_from_feedback(
            run_id=run.id,
            proposal={},
            feedback={"challenge": text},
            refs=_scope_metric_refs(session, saved),
            checkpoint="conclusion",
        ),
    }
    audit.record(session, user, "analysis.followup", "analysis_run", run.id, parent_run_id=parent.id, user_text=text)
    session.flush()
    return run


def _retry_selection_refs(saved: dict[str, Any]) -> list[Any] | None:
    """Reconstruct coordinate-only AvelisSelectionRef list for retry without copying stale materialized rows."""
    from avelis.analysis.selections import AvelisSelectionRef

    raw_refs = saved.get("selection_refs")
    if isinstance(raw_refs, list) and raw_refs:
        return [AvelisSelectionRef.model_validate(item) for item in raw_refs]
    legacy = saved.get("selections")
    if not isinstance(legacy, list) or not legacy:
        return None
    allowed_keys = {
        "run_id",
        "answer_id",
        "dataset_ref",
        "component_id",
        "kind",
        "dimension",
        "members",
        "time_from",
        "time_to",
        "quote",
        "label",
    }
    reconstructed = []
    for item in legacy:
        if not isinstance(item, dict):
            continue
        coords = {k: v for k, v in item.items() if k in allowed_keys and v is not None}
        if coords.get("kind") in ("rows", "cells"):
            # Legacy materialized items lacked row indices; force fail-closed dataset re-check.
            coords["kind"] = "dataset"
        reconstructed.append(AvelisSelectionRef.model_validate(coords))
    return reconstructed or None


def retry_run(session: Session, user: User, run_id: str) -> AnalysisRun:
    """对失败、已停止或已完成的运行重新发起同参数执行（保持在同一会话链中）；选区必须按当前权限重新鉴权解析。"""
    origin = visible_run(session, user, run_id)
    if origin.user_id != user.id:
        raise Forbidden("只有发起人可以重试分析")
    if origin.status in ("queued", "running", "waiting"):
        raise Conflict("运行尚未结束，无需重试")
    _owned_conversation(session, user, origin.conversation_id or origin.id)
    saved = origin.checkpoint or {}
    window = {**origin.window, "kind": "fixed"} if (origin.window or {}).get("start") else None
    inherited_choice = dict(origin.model_choice) if origin.model_choice is not None else None
    retry_sels = _retry_selection_refs(saved)
    run = create_run(
        session,
        user,
        origin.question,
        window,
        confirmation_mode=origin.confirmation_mode,
        _model_choice=inherited_choice,
        skills=saved.get("explicit_skills") or None,
        deliverable=origin.deliverable,
        deliverable_options=origin.deliverable_options or None,
        selections=retry_sels,
        page_context=saved.get("page_context"),
    )
    run.parent_run_id = origin.parent_run_id
    run.conversation_id = origin.conversation_id or origin.id
    if saved.get("inherited"):
        run.checkpoint = {**(run.checkpoint or {}), "inherited": dict(saved["inherited"])}
    run.checkpoint = {**(run.checkpoint or {}), "retry_of": origin.id}
    audit.record(session, user, "analysis.retry", "analysis_run", run.id, retry_of=origin.id)
    session.flush()
    return run


def set_run_feedback(
    session: Session, user: User, run_id: str, rating: str | None, note: str | None = None
) -> AnalysisRun:
    """记录或清除分析运行的点赞/踩反馈（存在独立键 checkpoint.user_feedback，不与 resume_run 的 feedback 冲突）。"""
    run = visible_run(session, user, run_id)
    if run.user_id != user.id:
        raise Forbidden("只有发起人可以提交反馈")
    if run.status in ("queued", "running", "waiting", "clarify"):
        raise Conflict("运行尚未完成，暂不支持反馈")
    cp = dict(run.checkpoint or {})
    if rating is None:
        cp.pop("user_feedback", None)
    else:
        cp["user_feedback"] = {
            "rating": rating,
            "note": (note or "").strip() or None,
            "at": utcnow().isoformat(),
            "by": user.id,
        }
    run.checkpoint = cp
    audit.record(session, user, "analysis.feedback", "analysis_run", run.id, rating=rating)
    session.flush()
    return run


def _run_has_restricted_sources(
    session: Session,
    user: User | None,
    run: AnalysisRun,
    steps: list[AnalysisStep],
    datasets: list[AnalysisDataset],
) -> bool:
    """与 run_view() 完全一致的运行级受限判定（覆盖 dataset、lookup、filter_alignment 与 clarification candidates）。"""
    from avelis.analysis.dataset_access import can_read_dataset
    from avelis.models import Answer

    checkpoint = run.checkpoint or {}
    report = run.report or {}
    _, candidates_restricted = ask_service.project_alignment_clarifications(session, user, checkpoint)
    _, report_candidates_restricted = ask_service.project_alignment_clarifications(session, user, report)
    candidates_restricted |= report_candidates_restricted

    filter_alignment = (
        (report.get("evidence") or {}).get("filter_alignment")
        or (checkpoint.get("snapshot") or {}).get("state", {}).get("filter_alignment")
        or []
    )
    alignment_restricted = candidates_restricted or (
        user is not None and ask_service.filter_alignment_restricted(session, user, filter_alignment)
    )

    lookup_restricted = False
    if user is not None and report.get("kind") == "lookup":
        source = session.get(Answer, report.get("answer_id"))
        if source is not None:
            alignment_restricted = alignment_restricted or ask_service.filter_alignment_restricted(
                session, user, (source.evidence or {}).get("filter_alignment") or []
            )
        lookup_restricted = source is None or not can_read_dataset(
            session,
            user,
            AnalysisDataset(
                kind="governed", answer_id=source.id, meta={"metric_version_ids": source.metric_version_ids}
            ),
        )

    for step in steps:
        _, hidden = ask_service.project_alignment_clarifications(session, user, step.output or {})
        candidates_restricted |= hidden
    alignment_restricted |= candidates_restricted
    if user is not None:
        alignment_restricted = alignment_restricted or ask_service.filter_alignment_restricted(
            session,
            user,
            [entry for step in steps for entry in (step.output or {}).get("filter_alignment") or []],
        )

    known = {f"D{d.seq}": d for d in datasets}
    restricted = {d.id for d in datasets if user is not None and not can_read_dataset(session, user, d, known)}
    return bool(restricted or lookup_restricted or alignment_restricted)


def step_thinking(session: Session, user: User, run_id: str, step_id: str) -> dict[str, Any]:
    """懒加载单步已落库的推理思考内容；使用与 run_view() 完全一致的受限来源判定。"""
    run = visible_run(session, user, run_id)
    steps = list(session.scalars(select(AnalysisStep).where(AnalysisStep.run_id == run.id).order_by(AnalysisStep.seq)))
    step = next((s for s in steps if s.id == step_id or (step_id.isdigit() and s.seq == int(step_id))), None)
    if step is None:
        raise NotFound("步骤不存在")
    datasets = list(session.scalars(select(AnalysisDataset).where(AnalysisDataset.run_id == run.id)))
    has_restricted = _run_has_restricted_sources(session, user, run, steps, datasets)
    raw_thinking = (step.output or {}).get("thinking")
    thinking = None if has_restricted else (raw_thinking if isinstance(raw_thinking, str) else None)
    return {
        "run_id": run.id,
        "step_id": step.id,
        "seq": step.seq,
        "thinking": thinking,
        "restricted": has_restricted,
    }


def handle_a2ui_action(
    session: Session,
    user: User,
    run_id: str,
    *,
    action: str,
    component_id: str,
    surface_id: str | None = None,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """处理受治理 HITL 控件动作（仅白名单事件，严禁任意 SQL 或 URL 跳转）。"""
    from avelis.analysis.ui import ALLOWED_A2UI_ACTIONS

    if action not in ALLOWED_A2UI_ACTIONS:
        raise Invalid(f"不支持的 A2UI 动作：{action}")
    run = visible_run(session, user, run_id)
    if run.user_id != user.id:
        raise Forbidden("只有发起人可以执行交互动作")
    body = payload or {}
    if any(k in {"url", "href", "openUrl", "sql"} for k in body):
        raise Invalid("动作载荷禁止包含 url/openUrl/sql 字段")

    audit.record(
        session,
        user,
        "analysis.a2ui_action",
        "analysis_run",
        run.id,
        ui_action=action,
        component_id=component_id,
        surface_id=surface_id,
    )

    if action in ("clarify_select", "confirm_proposal"):
        resumed = resume_run(session, user, run.id, body)
        return {"action": action, "status": "ok", "run": run_view(session, resumed, user=user)}

    if action == "rerun_window":
        from avelis.analysis.rerun import rerun_dataset

        ref = body.get("dataset_ref") or body.get("dataset")
        window = body.get("window")
        if not isinstance(ref, str) or not re.fullmatch(r"D[1-9]\d*", ref) or not isinstance(window, dict):
            raise Invalid("rerun_window 需要提供有效的 dataset_ref 和 window")
        ds = session.scalar(
            select(AnalysisDataset).where(AnalysisDataset.run_id == run.id, AnalysisDataset.seq == int(ref[1:]))
        )
        if ds is None:
            raise NotFound("数据集不存在")
        rerun_ds = rerun_dataset(session, user, run, ds, window)
        return {
            "action": action,
            "status": "ok",
            "dataset_ref": f"D{rerun_ds.seq}",
            "row_count": len(rerun_ds.rows),
        }

    if action == "drill_member":
        from avelis.api.ask import answer_view
        from avelis.ask.selection import SelectionIn, select_member

        sel = SelectionIn.model_validate(body)
        ans = select_member(session, user, sel, daily=True)
        return {"action": action, "status": "ok", "answer": answer_view(ans, session, user=user, include_surface=False)}

    if action == "apply_filter":
        from avelis.analysis.selections import AvelisSelectionRef

        text = str(body.get("text") or "按已选条件重新分析").strip()
        raw_sels = body.get("selections")
        sel_models = [AvelisSelectionRef.model_validate(s) for s in raw_sels] if isinstance(raw_sels, list) else None
        next_run = followup_run(session, user, run.id, text, selections=sel_models)
        return {"action": action, "status": "ok", "run": run_view(session, next_run, user=user)}

    if action == "pin_to_dashboard":
        from avelis.analysis.dataset_access import can_read_dataset
        from avelis.dashboards.service import pinnable_dataset_source

        ref = body.get("dataset_ref") or body.get("dataset")
        if not isinstance(ref, str) or not re.fullmatch(r"D[1-9]\d*", ref):
            raise Invalid("pin_to_dashboard 需要提供有效的 dataset_ref")
        ds = session.scalar(
            select(AnalysisDataset).where(AnalysisDataset.run_id == run.id, AnalysisDataset.seq == int(ref[1:]))
        )
        if ds is None or not can_read_dataset(session, user, ds):
            raise NotFound("数据集不存在或无权访问")
        pin_kind = pinnable_dataset_source(ds)
        if not pin_kind:
            raise Invalid("当前数据集不支持固定到看板")
        return {
            "action": action,
            "status": "ok",
            "pinnable_source": {"type": pin_kind, "run_id": run.id, "dataset_seq": ds.seq},
        }

    raise Invalid(f"未处理的 A2UI 动作：{action}")


def convert_run(
    session: Session,
    user: User,
    run_id: str,
    *,
    target: Literal["report", "dashboard", "schedule"],
    title: str | None = None,
    schedule_cron: str | None = None,
) -> dict[str, Any]:
    """一键将分析会话/运行转化为报告导出契约、看板草稿源或定时分析任务。"""
    run = visible_run(session, user, run_id)
    if run.user_id != user.id:
        raise Forbidden("只有发起人可以转化分析结果")
    if target == "schedule":
        task = create_task(
            session,
            user,
            title or _run_title(run.report or {}) or run.question[:60],
            run.question,
            {**run.window, "kind": "fixed"} if (run.window or {}).get("start") else None,
            schedule_cron,
            skills=(run.checkpoint or {}).get("explicit_skills") or None,
            model={k: run.model_choice[k] for k in ("provider_id", "model_id")} if run.model_choice else None,
            reasoning_effort=run.reasoning_effort,
        )
        audit.record(session, user, "analysis.convert", "analysis_run", run.id, target="schedule", task_id=task.id)
        return {"target": "schedule", "task": task_view(task)}
    if target == "report":
        if run.status != "succeeded":
            raise Conflict("分析尚未完成，不能导出报告")
        audit.record(session, user, "analysis.convert", "analysis_run", run.id, target="report")
        return {
            "target": "report",
            "run_id": run.id,
            "title": title or _run_title(run.report or {}) or run.question,
            "export_urls": {
                fmt: f"/api/analysis/runs/{run.id}/export?format={fmt}" for fmt in ("pdf", "html", "md", "csv")
            },
        }
    # dashboard: collect all pinnable governed/explore datasets in this run
    from avelis.analysis.dataset_access import can_read_dataset
    from avelis.dashboards.service import pinnable_dataset_source

    datasets = list(
        session.scalars(select(AnalysisDataset).where(AnalysisDataset.run_id == run.id).order_by(AnalysisDataset.seq))
    )
    known = {f"D{d.seq}": d for d in datasets}
    sources = []
    for d in datasets:
        if can_read_dataset(session, user, d, known) and (kind := pinnable_dataset_source(d)):
            sources.append(
                {
                    "type": kind,
                    "run_id": run.id,
                    "dataset_seq": d.seq,
                    "ref": f"D{d.seq}",
                    "title": d.title,
                }
            )
    audit.record(session, user, "analysis.convert", "analysis_run", run.id, target="dashboard", count=len(sources))
    return {
        "target": "dashboard",
        "run_id": run.id,
        "title": title or _run_title(run.report or {}) or run.question,
        "sources": sources,
    }


def _conversation_runs(session: Session, root: AnalysisRun) -> list[AnalysisRun]:
    return list(
        session.scalars(
            select(AnalysisRun)
            .where(AnalysisRun.conversation_id == root.id)
            .order_by(AnalysisRun.parent_run_id.is_not(None), AnalysisRun.created_at, AnalysisRun.id)
        )
    )


def visible_conversation(session: Session, user: User, conversation_id: str) -> AnalysisRun:
    root = visible_run(session, user, conversation_id)
    if root.conversation_id != root.id:
        raise NotFound("对话不存在")
    return root


def _owned_conversation(session: Session, user: User, conversation_id: str) -> AnalysisRun:
    root = visible_conversation(session, user, conversation_id)
    root = session.get(AnalysisRun, root.id, with_for_update=True, populate_existing=True)
    if root is None:
        raise NotFound("对话不存在")
    if root.user_id != user.id:
        raise Forbidden("只有发起人可以修改对话")
    return root


def conversation_view(
    session: Session, root: AnalysisRun, latest: AnalysisRun, turn_count: int, *, user: User
) -> dict[str, Any]:
    title = root.display_title or _visible_run_title(session, root, user)
    activity = latest.finished_at or latest.started_at or latest.created_at
    return {
        "id": root.id,
        "title": title or root.question,
        "display_title": root.display_title,
        "question": root.question,
        "trigger": root.trigger,
        "latest_run_id": latest.id,
        "status": latest.status,
        "turn_count": turn_count,
        "archived_at": root.archived_at.isoformat() if root.archived_at else None,
        "created_at": root.created_at.isoformat(),
        "updated_at": activity.isoformat(),
        "started_at": latest.started_at.isoformat() if latest.started_at else None,
        "finished_at": latest.finished_at.isoformat() if latest.finished_at else None,
    }


def _conversation_roots(user: User, archived: bool):
    return select(AnalysisRun.id).where(
        AnalysisRun.user_id == user.id,
        AnalysisRun.conversation_id == AnalysisRun.id,
        AnalysisRun.archived_at.is_not(None) if archived else AnalysisRun.archived_at.is_(None),
    )


def archived_conversation_count(session: Session, user: User) -> int:
    return session.scalar(select(func.count()).select_from(_conversation_roots(user, True).subquery())) or 0


def list_conversations(session: Session, user: User, *, archived: bool = False) -> list[dict[str, Any]]:
    # 先取最近 100 个对话，再按原有轮次顺序找末轮。只读列表字段，不逐条加载完整检查点和报告。
    activity = func.coalesce(AnalysisRun.finished_at, AnalysisRun.started_at, AnalysisRun.created_at)
    groups = (
        select(AnalysisRun.conversation_id, func.max(activity).label("activity"), func.count().label("turn_count"))
        .where(AnalysisRun.conversation_id.in_(_conversation_roots(user, archived)))
        .group_by(AnalysisRun.conversation_id)
        .order_by(func.max(activity).desc(), AnalysisRun.conversation_id)
        .limit(100)
        .subquery()
    )
    latest_id = (
        select(AnalysisRun.id)
        .where(AnalysisRun.conversation_id == groups.c.conversation_id)
        .order_by(AnalysisRun.parent_run_id.is_not(None).desc(), AnalysisRun.created_at.desc(), AnalysisRun.id.desc())
        .limit(1)
        .correlate(groups)
        .scalar_subquery()
    )
    root, latest = aliased(AnalysisRun), aliased(AnalysisRun)
    rows = session.execute(
        select(root, latest, groups.c.turn_count)
        .select_from(groups)
        .join(root, root.id == groups.c.conversation_id)
        .join(latest, latest.id == latest_id)
        .options(
            load_only(
                root.id, root.display_title, root.report, root.question, root.trigger, root.archived_at, root.created_at
            ),
            load_only(latest.id, latest.status, latest.created_at, latest.started_at, latest.finished_at),
        )
        .order_by(groups.c.activity.desc(), groups.c.conversation_id)
    )
    return [conversation_view(session, first, last, count, user=user) for first, last, count in rows]


def get_conversation(session: Session, user: User, conversation_id: str) -> dict[str, Any]:
    root = visible_conversation(session, user, conversation_id)
    runs = _conversation_runs(session, root)
    return {
        **conversation_view(session, root, runs[-1], len(runs), user=user),
        "runs": [run_view(session, run, full=False, user=user) for run in runs],
    }


def rename_conversation(session: Session, user: User, conversation_id: str, display_title: str) -> dict[str, Any]:
    root = _owned_conversation(session, user, conversation_id)
    display_title = display_title.strip()
    if len(display_title) > 80:
        raise Invalid("对话显示名最多 80 字")
    previous_title = root.display_title
    root.display_title = display_title or None
    audit.record(
        session,
        user,
        "analysis.conversation.rename",
        "analysis_run",
        root.id,
        previous_title=previous_title,
        display_title=root.display_title,
    )
    session.flush()
    return get_conversation(session, user, root.id)


def _inactive_conversation_runs(session: Session, root: AnalysisRun) -> list[AnalysisRun]:
    runs = list(
        session.scalars(
            select(AnalysisRun)
            .where(AnalysisRun.conversation_id == root.id)
            .order_by(AnalysisRun.created_at, AnalysisRun.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    if any(run.status in {"queued", "running", "waiting"} for run in runs):
        raise Conflict("对话中有正在运行或等待确认的分析，请先停止再操作")
    return runs


def archive_conversation(session: Session, user: User, conversation_id: str, *, archived: bool) -> dict[str, Any]:
    root = _owned_conversation(session, user, conversation_id)
    if archived:
        _inactive_conversation_runs(session, root)
    root.archived_at = (root.archived_at or utcnow()) if archived else None
    action = "archive" if archived else "restore"
    audit.record(session, user, f"analysis.conversation.{action}", "analysis_run", root.id)
    session.flush()
    return get_conversation(session, user, root.id)


def delete_conversation(session: Session, user: User, conversation_id: str) -> None:
    """删除运行及其附属内容；治理对象、执行记录与历史审计独立保留。由请求事务统一提交。"""
    from avelis.ask import agent as ask_agent

    root = _owned_conversation(session, user, conversation_id)
    runs = _inactive_conversation_runs(session, root)
    run_ids = [run.id for run in runs]
    # 检查点独立自动提交，先清理可在失败时保留完整的应用数据供重试。
    saver = ask_agent.checkpointer()
    for run_id in run_ids:
        saver.delete_thread(f"analysis:{run_id}")
    title = root.display_title or _visible_run_title(session, root, user) or root.question
    audit.record(
        session,
        user,
        "analysis.conversation.delete",
        "analysis_run",
        root.id,
        conversation_id=root.id,
        turn_count=len(runs),
        checkpoint_threads=len(run_ids),
        title=title,
    )
    session.execute(update(AnalysisTask).where(AnalysisTask.last_run_id.in_(run_ids)).values(last_run_id=None))
    links = [f"/analysis/runs/{run_id}" for run_id in run_ids]
    links.append(f"/analysis/conversations/{root.id}")
    session.execute(update(Notification).where(Notification.link.in_(links)).values(link=None))
    for model in (AnalysisMessage, AnalysisStep, AnalysisDataset):
        session.execute(delete(model).where(model.run_id.in_(run_ids)))
    # 同一条语句删除整条链，满足父子关系与根运行自身的外键约束。
    session.execute(delete(AnalysisRun).where(AnalysisRun.id.in_(run_ids)))
    session.flush()


# --- 任务与定时 ---------------------------------------------------------------------


def create_task(
    session: Session,
    user: User,
    title: str,
    question: str,
    window: dict | None,
    schedule_cron: str | None,
    *,
    skills: list[str] | None = None,
    model: dict | None = None,
    reasoning_effort: str | None = None,
    delivery: dict | None = None,
) -> AnalysisTask:
    access.require_role(session, user, "analyst", "steward", "reviewer")
    resolve_window(window, date.today())  # 先校验
    explicit_skills = _validate_explicit_skills(session, user, skills)
    cleaned_question = question.strip()
    if not cleaned_question:
        raise Invalid("请输入要分析的问题")
    choice = modelcfg.analysis_model_choice(session, model, reasoning_effort)
    targets = _validate_delivery(session, (delivery or {}).get("webhook_ids"))
    task = AnalysisTask(
        title=title.strip() or cleaned_question[:60],
        question=cleaned_question,
        owner_id=user.id,
        window=window or {},
        schedule_cron=schedule_cron or None,
        skills=explicit_skills,
        model_choice=choice,
        reasoning_effort=choice["reasoning_effort"] if choice else reasoning_effort,
        status="active",
        delivery=targets,
    )
    if task.schedule_cron:
        task.next_run_at = next_run(task.schedule_cron, utcnow())
    session.add(task)
    session.flush()
    audit.record(
        session,
        user,
        "analysis_task.create",
        "analysis_task",
        task.id,
        cron=task.schedule_cron,
        delivery=targets.get("webhook_ids", []),
    )
    return task


def delivery_targets(
    session: Session, user: User, *, event: str = EventType.ANALYSIS_REPORT_READY
) -> list[dict[str, str]]:
    """按事件筛选可选投递目标，只返回编号与名称。"""
    access.require_role(session, user, "analyst", "steward", "reviewer")
    rows = sorted(_selectable_subscriptions(session, event=event), key=lambda row: (row.name, row.id))
    return [{"id": row.id, "name": row.name} for row in rows]


def _selectable_subscriptions(
    session: Session, ids: list[str] | None = None, *, event: str = EventType.ANALYSIS_REPORT_READY
) -> list[WebhookSubscription]:
    stmt = select(WebhookSubscription).where(
        WebhookSubscription.enabled.is_(True), WebhookSubscription.task_selectable.is_(True)
    )
    if ids is not None:
        stmt = stmt.where(WebhookSubscription.id.in_(ids))
    # event_types 是 JSON 列表：在 Python 里判断，不依赖数据库的 JSON 包含运算
    return [row for row in session.scalars(stmt) if event in (row.event_types or [])]


def _validate_delivery(
    session: Session, webhook_ids: list[str] | None, *, event: str = EventType.ANALYSIS_REPORT_READY
) -> dict:
    """投递目标必须已启用、可供选择且订阅对应事件；空列表表示不投递。"""
    ids = list(dict.fromkeys(str(item) for item in webhook_ids or []))
    if not ids:
        return {}
    found = {row.id for row in _selectable_subscriptions(session, ids, event=event)}
    if any(item not in found for item in ids):
        if event == EventType.DASHBOARD_REFRESHED:
            raise Invalid("投递目标不存在或不可供看板选择")
        raise Invalid("投递目标不存在或不可供定时任务选择")
    return {"webhook_ids": ids}


def update_task(session: Session, user: User, task: AnalysisTask, changes: dict) -> AnalysisTask:
    if task.owner_id != user.id and not access.is_admin(session, user):
        raise Forbidden("只有任务发起人或管理员可以修改")
    if "delivery" in changes:  # 先校验，不合法时不改动任务
        delivery = _validate_delivery(session, (changes["delivery"] or {}).get("webhook_ids"))
    if "window" in changes:
        resolve_window(changes["window"], date.today())
        task.window = changes["window"] or {}
    if "schedule_cron" in changes:
        task.schedule_cron = changes["schedule_cron"] or None
    if "question" in changes and changes["question"] is not None:
        cleaned_question = changes["question"].strip()
        if not cleaned_question:
            raise Invalid("请输入要分析的问题")
        task.question = cleaned_question
    if "skills" in changes:
        task.skills = _validate_explicit_skills(session, user, changes["skills"])
    if "model" in changes or "reasoning_effort" in changes:
        if "model" in changes and changes["model"] is None and changes.get("reasoning_effort") is None:
            task.model_choice = None
            task.reasoning_effort = None
        else:
            next_model = (
                changes["model"]
                if "model" in changes
                else (
                    {"provider_id": task.model_choice["provider_id"], "model_id": task.model_choice["model_id"]}
                    if task.model_choice
                    else None
                )
            )
            next_effort = changes["reasoning_effort"] if "reasoning_effort" in changes else task.reasoning_effort
            choice = modelcfg.analysis_model_choice(session, next_model, next_effort)
            task.model_choice = choice
            task.reasoning_effort = choice["reasoning_effort"] if choice else next_effort
    if "status" in changes:
        if changes["status"] not in ("active", "paused"):
            raise Invalid("状态只能是 active 或 paused")
        task.status = changes["status"]
        task.paused_reason = None if task.status == "active" else (changes.get("reason") or "手动暂停")
    if "title" in changes and changes["title"] is not None:
        cleaned_title = changes["title"].strip()
        if cleaned_title:
            task.title = cleaned_title
    if "delivery" in changes:
        task.delivery = delivery
    task.next_run_at = (
        next_run(task.schedule_cron, utcnow()) if task.schedule_cron and task.status == "active" else None
    )
    task.updated_at = utcnow()
    recorded = {k: v for k, v in changes.items() if k in ("status", "schedule_cron")}
    if "delivery" in changes:
        recorded["delivery"] = list((task.delivery or {}).get("webhook_ids") or [])  # 只记订阅编号
    audit.record(session, user, "analysis_task.update", "analysis_task", task.id, **recorded)
    return task


def delete_task(session: Session, user: User, task: AnalysisTask) -> None:
    if task.owner_id != user.id and not access.is_admin(session, user):
        raise Forbidden("只有任务发起人或管理员可以删除")
    session.execute(update(AnalysisRun).where(AnalysisRun.task_id == task.id).values(task_id=None))
    audit.record(session, user, "analysis_task.delete", "analysis_task", task.id, title=task.title)
    session.delete(task)
    session.flush()


def _notify(session: Session, user_id: str, kind: str, title: str, body: str | None, link: str | None) -> None:
    session.add(Notification(user_id=user_id, kind=kind, title=title[:255], body=body, link=link))


TASKS_LINK = "/analysis/tasks"


def _report_ready(
    session: Session, task: AnalysisTask, *, status: str, trigger: str, run: AnalysisRun | None = None
) -> None:
    """报告就绪事件（ADR 0024）：只带运行与任务编号、状态、触发方式和链接，不带报告、结果、SQL 或报错原文。

    status：succeeded | unverified | failed | paused。可供任务选择的订阅只收选中它的任务的事件。"""
    path = f"/analysis/runs/{run.id}" if run is not None else TASKS_LINK
    base = (get_settings().public_url or "").rstrip("/")
    audit.record(
        session,
        None,
        "analysis.report_ready",
        "analysis_task",
        task.id,
        run_id=run.id if run is not None else None,
        task_id=task.id,
        status=status,
        trigger=trigger,
        link=f"{base}{path}",
        delivery_targets=list((task.delivery or {}).get("webhook_ids") or []),
    )


def _pause(session: Session, task: AnalysisTask, reason: str, *, trigger: str, run: AnalysisRun | None = None) -> None:
    task.status, task.paused_reason, task.next_run_at = "paused", reason, None
    task.updated_at = utcnow()
    _notify(session, task.owner_id, "analysis_paused", f"分析任务已暂停：{task.title}", reason, TASKS_LINK)
    audit.record(session, None, "analysis_task.pause", "analysis_task", task.id, reason=reason)
    _report_ready(session, task, status="paused", trigger=trigger, run=run)


def _paused_by(run: AnalysisRun) -> str | None:
    """运行中明确的权限拒绝或失去权限（任务因此暂停）的原因。"""
    permission = (run.report or {}).get("permission") or {}
    return permission.get("lost") or "；".join(d["message"] for d in (permission.get("denials") or [])[:3]) or None


def _finish_task(session: Session, task_id: str, run: AnalysisRun) -> dict[str, Any]:
    """任务运行的收尾（在运行终态的同一事务中）：明确的权限拒绝 → 暂停并通知；否则发完成 / 失败通知。"""
    task = session.get(AnalysisTask, task_id, with_for_update=True, populate_existing=True)
    if task is None:
        return _outcome(run)
    verification = run.verification or {}
    reason = _paused_by(run)
    if reason:
        # 明确的权限拒绝：不能用“还能看到别的口径”代替“有执行这个任务的权限”
        _pause(session, task, f"执行中被拒绝访问：{reason}", trigger=run.trigger, run=run)
        return {"status": "paused", "run_status": run.status, "reason": reason}
    if run.status in ("waiting", "stopped"):
        return _outcome(run)
    if run.status == "clarify":  # 定时任务无人回答追问：暂停任务并通知，等任务所有者改写问题后再启用
        question = (run.report or {}).get("summary") or "问题需要澄清"
        _pause(session, task, f"需要澄清：{question}", trigger=run.trigger, run=run)
        return {"status": "paused", "run_status": run.status, "reason": question}
    # 站内通知只写状态，不放报告摘要：报告在运行页按访问者权限查看（ADR 0024）
    if run.status != "succeeded":
        title, body, status = f"分析运行失败：{task.title}", run.error, "failed"
    elif not verification.get("ok", False):
        unverified = verification.get("unverified", 0)
        title = f"分析完成，有 {unverified} 条结论未核实：{task.title}"
        body, status = f"报告已生成，有 {unverified} 条结论未核实，请打开运行页查看。", "unverified"
    else:
        title, body, status = f"分析完成：{task.title}", "报告已生成，请打开运行页查看。", "succeeded"
    _report_ready(session, task, status=status, trigger=run.trigger, run=run)
    _notify(
        session,
        task.owner_id,
        "analysis_finished" if run.status == "succeeded" else "analysis_failed",
        title,
        body,
        f"/analysis/runs/{run.id}",
    )
    return {"status": "succeeded" if run.status == "succeeded" else "failed", "reason": run.error}


def _task_notified(session: Session, run: AnalysisRun) -> bool:
    if session.scalar(select(Notification.id).where(Notification.link == f"/analysis/runs/{run.id}").limit(1)):
        return True
    task = session.get(AnalysisTask, run.task_id)
    return bool(
        task
        and task.status == "paused"
        and task.last_run_id == run.id
        and task.updated_at >= (run.finished_at or run.created_at)
    )


def run_task(task_id: str, trigger: str, job_id: str, attempt: int) -> dict[str, Any]:
    """执行一次分析任务（定时或手动，都经过 Job），返回明确的结果：
    {"status": succeeded | failed | paused | skipped | lost, "analysis_run_id", "reason"}。
    - 关联 Job 时检查它仍由本次尝试持有（状态与 attempt），否则什么都不做；
    - 定时触发在任务锁下重新检查任务状态：已暂停（或已删除）的任务跳过，不创建运行，也不改下次运行时间；
    - 发起人失去账号或角色、执行中被明确拒绝访问所需的口径或来源时，暂停任务并通知；
    - 运行与 Job 的关联在创建运行的同一事务中写入；任务的暂停与通知与运行、Job 的终态同一事务提交。"""
    with session_scope() as session:
        job = _own_job(session, job_id, attempt)
        if job is None:
            return {"status": "lost", "reason": "Job 已不由本次尝试持有"}
        task = session.get(AnalysisTask, task_id, with_for_update=True, populate_existing=True)
        if task is None:
            return _close_job(job, {"status": "skipped", "reason": "任务不存在"})
        if trigger == "schedule" and task.status != "active":
            return _close_job(job, {"status": "skipped", "reason": f"任务已暂停：{task.paused_reason or '—'}"})
        owner = session.get(User, task.owner_id, populate_existing=True)
        problem = identity_problem(session, owner)
        if problem:
            _pause(session, task, problem, trigger=trigger)
            return _close_job(job, {"status": "paused", "reason": problem})
        try:
            usage.check_quota(session, owner)
        except HTTPException as exc:
            detail = exc.detail.get("detail") if isinstance(exc.detail, dict) else exc.detail
            reason = str(detail or "已达到模型用量配额上限")
            if trigger == "schedule":
                _pause(session, task, reason, trigger=trigger)
                return _close_job(job, {"status": "paused", "reason": reason})
            return _close_job(job, {"status": "failed", "reason": reason})
        warm_up()
        try:
            run = create_run(
                session,
                owner,
                task.question,
                task.window,
                task=task,
                trigger=trigger,
                skills=task.skills or None,
                _model_choice=task.model_choice,
                reasoning_effort=task.reasoning_effort,
            )
        except GovernanceError as exc:
            _pause(session, task, exc.message, trigger=trigger)
            return _close_job(job, {"status": "paused", "reason": exc.message})
        task.last_run_id = run.id
        if task.schedule_cron and trigger == "schedule":
            task.next_run_at = next_run(task.schedule_cron, utcnow())
        job.result = {**(job.result or {}), "analysis_run_id": run.id}
        run_id = run.id
    with session_scope() as session:
        return execute(session, run_id, job_id, attempt, finish=lambda s, r: _finish_task(s, task_id, r))


def schedule_due() -> list[str]:
    """到期的分析任务入队（worker 调用）。同一任务有排队或运行中的分析时跳过。"""
    from avelis import jobs
    from avelis.models import Job

    queued = []
    with session_scope() as session:
        now = utcnow()
        for task in session.scalars(
            select(AnalysisTask)
            .where(
                AnalysisTask.status == "active", AnalysisTask.next_run_at.is_not(None), AnalysisTask.next_run_at <= now
            )
            .order_by(AnalysisTask.id)
            .with_for_update(skip_locked=True)
        ):
            pending = session.scalar(
                select(Job.id)
                .where(
                    Job.kind == "analysis",
                    Job.status.in_(("queued", "running")),
                    Job.payload["task_id"].as_string() == task.id,
                )
                .limit(1)
            )
            task.next_run_at = next_run(task.schedule_cron, now)
            if pending:
                continue
            queued.append(
                jobs._enqueue(session, "analysis", {"task_id": task.id, "trigger": "schedule"}, task.owner_id)
            )
    for job_id in queued:
        jobs._wake(job_id)
    return queued


def _without_ref_origins(value: Any) -> Any:
    """从对外副本移除内部来源字段，包括步骤和报告里嵌套的提议项。查询结果行原样保留（列名可能恰好同名，也避免逐行复制）。"""
    if isinstance(value, dict):
        return {
            key: item if key == "rows" else _without_ref_origins(item)
            for key, item in value.items()
            if key != "ref_origins"
        }
    if isinstance(value, list):
        return [_without_ref_origins(item) for item in value]
    return value


def _run_title(report: dict) -> str | None:
    """未完成运行（等待确认、待澄清、预算内未提交报告）的报告标题只是占位文字，不作为运行与对话的标题；
    调用方回退到问题本身，避免多条对话同名。"""
    return None if report.get("incomplete") else report.get("title")


def _visible_run_title(session: Session, run: AnalysisRun, user: User | None) -> str | None:
    """列表与详情共用标题的来源授权，普通标题不需要加载数据集、工具步骤或待确认项。"""
    from avelis.analysis.dataset_access import can_read_dataset
    from avelis.analysis.dataset_projection import record_refs, restrict_report
    from avelis.models import AnalysisDataset

    report = run.report or {}
    refs = record_refs((report.get("fields") or {}).get("title") or {})
    if report.get("kind") == "chart" and report.get("dataset"):
        refs.add(report["dataset"])
    if user is not None and refs:
        datasets = session.scalars(select(AnalysisDataset).where(AnalysisDataset.run_id == run.id))
        known = {f"D{d.seq}": d for d in datasets}
        restricted = {ref for ref in refs if ref in known and not can_read_dataset(session, user, known[ref], known)}
        report = restrict_report(report, restricted)
    return _run_title(report)


def run_view(session: Session, run: AnalysisRun, *, full: bool = True, user: User | None = None) -> dict[str, Any]:
    from avelis.analysis.dataset_access import can_read_dataset
    from avelis.analysis.dataset_projection import (
        build_column_roles,
        dataset_meta,
        report_dimension_labels,
        restrict_report,
        restrict_verification,
    )
    from avelis.analysis.figures import report_chart_preference
    from avelis.analysis.verify import with_notices
    from avelis.charts import recommend
    from avelis.models import AnalysisDataset, AnalysisStep, Answer

    checkpoint = run.checkpoint or {}
    dashboard = (run.report or {}).get("dashboard")
    dashboard_id = getattr(run, "dashboard_id", None)
    if dashboard and dashboard_id is None:
        dashboard = {**dashboard, "deleted": True}
    conversation_id = run.conversation_id or run.id
    turn = (
        1
        if conversation_id == run.id
        else 1
        + session.scalar(
            select(func.count())
            .select_from(AnalysisRun)
            .where(
                AnalysisRun.conversation_id == conversation_id,
                AnalysisRun.parent_run_id.is_not(None),
                or_(
                    AnalysisRun.created_at < run.created_at,
                    (AnalysisRun.created_at == run.created_at) & (AnalysisRun.id <= run.id),
                ),
            )
        )
    )
    raw_budget = {k: v for k, v in (run.budget or {}).items() if k != "executor"}
    budget_used = raw_budget.get("used") if isinstance(raw_budget.get("used"), dict) else {}
    budget_usage = raw_budget.get("usage") if isinstance(raw_budget.get("usage"), dict) else {}
    usage_parts = budget_usage.get("parts") if isinstance(budget_usage.get("parts"), dict) else {}
    feedback_info = checkpoint.get("user_feedback") if isinstance(checkpoint.get("user_feedback"), dict) else {}
    data = {
        "id": run.id,
        "task_id": run.task_id,
        "parent_run_id": run.parent_run_id,
        "conversation_id": conversation_id,
        "turn": turn,
        "confirmation_mode": run.confirmation_mode,
        "question": run.question,
        "skills": checkpoint.get("explicit_skills") or [],
        "trigger": run.trigger,
        "deliverable": getattr(run, "deliverable", None) or "report",
        # 产出看板的运行：刷新计划与卡片数量，前端“重试”沿用
        "deliverable_options": (getattr(run, "deliverable_options", None) or None)
        if getattr(run, "deliverable", None) == "dashboard"
        else None,
        "dashboard_id": dashboard_id,
        "dashboard": dashboard,
        "status": run.status,
        "window": run.window,
        "pending": checkpoint.get("pending"),
        "budget": raw_budget,
        "usage": {
            "input_tokens": int(budget_usage.get("input_tokens", budget_used.get("input_tokens") or 0)),
            "output_tokens": int(budget_usage.get("output_tokens", budget_used.get("output_tokens") or 0)),
            "context_window": budget_usage.get("context_window"),
            "parts": {key: int(usage_parts.get(key) or 0) for key in ("system", "tools", "history", "tool_results")},
        },
        "feedback_rating": feedback_info.get("rating"),
        "feedback_note": feedback_info.get("note"),
        "feedback_at": feedback_info.get("at"),
        "selections": [
            {k: v for k, v in item.items() if k != "rows"}
            for item in (checkpoint.get("selections") or [])
            if isinstance(item, dict)
        ],
        "page_context": checkpoint.get("page_context"),
        "model_adapter": run.model_adapter,
        "reasoning_effort": run.reasoning_effort,
        "model_choice": run.model_choice,
        "error": run.error,
        "created_at": run.created_at.isoformat(),
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "title": _run_title(run.report or {}),
        "verified": (run.verification or {}).get("ok"),
        "messages": [],
        "filter_alignment": (run.report or {}).get("evidence", {}).get("filter_alignment")
        or (checkpoint.get("snapshot") or {}).get("state", {}).get("filter_alignment")
        or [],
    }
    checkpoint, candidates_restricted = ask_service.project_alignment_clarifications(session, user, checkpoint)
    projected_report, report_candidates_restricted = ask_service.project_alignment_clarifications(
        session, user, run.report or {}
    )
    candidates_restricted |= report_candidates_restricted
    pending = checkpoint.get("pending")
    # 只有待确认的提议项带依据；澄清等其他待办的 items 是候选取值，原样返回。
    if user is not None and isinstance(pending, dict) and pending.get("kind") == "assumptions":
        items = pending.get("items")
        if items is None:
            items = (checkpoint.get("proposal") or {}).get("items")
        if isinstance(items, list):
            projected_items = []
            for item in items:
                projected = dict(item)
                refs = projected.get("refs") or []
                origins = projected.pop("ref_origins", None)
                if not isinstance(origins, list) or len(origins) != len(refs):
                    origins = [
                        {
                            "found_by": (
                                "published_metric"
                                if ref.get("object_type") in ("metric", "metric_version")
                                else "model_inferred"
                            )
                        }
                        for ref in refs
                    ]
                annotated_refs = [{**ref, **origin} for ref, origin in zip(refs, origins)]
                projected["evidence"] = evidence.describe_refs(session, user, annotated_refs)
                projected_items.append(projected)
            pending = {**pending, "items": projected_items}
    data["pending"] = pending
    alignment_restricted = (
        candidates_restricted
        or user is not None
        and ask_service.filter_alignment_restricted(session, user, data["filter_alignment"])
    )
    if not full:
        data["filter_alignment"] = []
        data["title"] = _visible_run_title(session, run, user)
        return _without_ref_origins(data)
    lookup_restricted = False
    lookup_answer = None
    if user is not None and (run.report or {}).get("kind") == "lookup":
        from avelis.api.ask import answer_view

        source = session.get(Answer, run.report.get("answer_id"))
        if source is not None:
            alignment_restricted = alignment_restricted or ask_service.filter_alignment_restricted(
                session, user, (source.evidence or {}).get("filter_alignment") or []
            )
        lookup_restricted = source is None or not can_read_dataset(
            session,
            user,
            AnalysisDataset(
                kind="governed", answer_id=source.id, meta={"metric_version_ids": source.metric_version_ids}
            ),
        )
        if not lookup_restricted:
            lookup_answer = session.scalar(
                select(Answer).where(Answer.id == run.report.get("answer_id"), Answer.asked_by == user.id)
            )
    steps = list(session.scalars(select(AnalysisStep).where(AnalysisStep.run_id == run.id).order_by(AnalysisStep.seq)))
    for step in steps:
        _, hidden = ask_service.project_alignment_clarifications(session, user, step.output or {})
        candidates_restricted |= hidden
    alignment_restricted |= candidates_restricted
    if candidates_restricted:
        # 早期澄清步骤也可能被后续报告复述；没有逐段来源信息的正文保守隐藏。
        safe_clarification, hidden = ask_service.project_alignment_clarifications(
            session, user, (run.report or {}).get("clarification") or {}
        )
        projected_report = restrict_report(projected_report, set(), lookup_restricted=True)
        projected_report.pop("title", None)
        if hidden:
            projected_report["clarification"] = safe_clarification
    if user is not None:
        alignment_restricted = alignment_restricted or ask_service.filter_alignment_restricted(
            session,
            user,
            [entry for step in steps for entry in (step.output or {}).get("filter_alignment") or []],
        )
    datasets = list(
        session.scalars(select(AnalysisDataset).where(AnalysisDataset.run_id == run.id).order_by(AnalysisDataset.seq))
    )
    known = {f"D{d.seq}": d for d in datasets}
    restricted = {d.id for d in datasets if user is not None and not can_read_dataset(session, user, d, known)}
    readable = {d.id for d in datasets} - restricted
    can_pin_surface = (
        user is not None
        and run.user_id == user.id
        and any(step.tool == "show_ui" and step.status == "ok" and step.dataset_id in readable for step in steps)
        and identity_problem(session, user) is None
    )
    lookup_ui_step = None
    if lookup_answer is not None:
        answer_data = {d.id for d in datasets if d.id in readable and d.answer_id == lookup_answer.id}
        lookup_ui_step = next(
            (s for s in reversed(steps) if s.tool == "show_ui" and s.status == "ok" and s.dataset_id in answer_data),
            None,
        )
        data["answer"] = answer_view(lookup_answer, session=session, user=user, include_surface=lookup_ui_step is None)
    report = restrict_report(
        projected_report,
        {f"D{d.seq}" for d in datasets if d.id in restricted},
        lookup_restricted=lookup_restricted or (alignment_restricted and (run.report or {}).get("kind") == "lookup"),
    )
    report = report_dimension_labels(session, report, [d for d in datasets if d.id in readable])
    metadata = {d.id: dataset_meta(session, d) for d in datasets if d.id in readable}
    has_restricted = bool(restricted or lookup_restricted or alignment_restricted)
    if has_restricted:
        data["filter_alignment"] = []
        if report.get("evidence"):
            report = {
                **report,
                "evidence": {
                    key: value
                    for key, value in report["evidence"].items()
                    if key not in {"filter_alignment", "filter_alignment_unknown"}
                },
            }

    def is_metric_code(value) -> bool:
        return isinstance(value, str) and re.fullmatch(r"[a-z0-9_]{1,64}", value) is not None

    def is_window_date(value) -> bool:
        if not isinstance(value, str):
            return False
        try:
            return date.fromisoformat(value).isoformat() == value
        except ValueError:
            return False

    def step_args(step) -> dict:
        args = dict(step.args)
        if not has_restricted or step.kind == "user" and not candidates_restricted:
            return args
        # 后续步骤可能复述任意来源的数据，只保留明确的结构字段。
        projected = {
            key: value for key, value in args.items() if key in {"code", "metric_code"} and is_metric_code(value)
        }
        codes = args.get("metric_codes")
        if isinstance(codes, list) and all(is_metric_code(code) for code in codes):
            projected["metric_codes"] = codes
        projected.update(
            {
                key: value
                for key, value in args.items()
                if key in {"start_date", "end_date", "compare_start", "compare_end"} and is_window_date(value)
            }
        )
        projected.update(
            {key: args[key] for key in ("dataset", "ref") if isinstance(args.get(key), str) and args[key] in known}
        )
        if isinstance(args.get("window"), dict):
            projected["window"] = {
                key: value
                for key, value in args["window"].items()
                if key in {"start", "end", "compare_start", "compare_end"} and is_window_date(value)
            }
        return projected

    from avelis.analysis.client_tools import action_receipts

    receipts = action_receipts(session, run.id, steps)

    def step_output(step) -> dict:
        if not has_restricted and step.tool == "propose_ui_action" and step.status == "ok":
            action = (step.output or {}).get("client_action")
            if isinstance(action, dict) and isinstance(action.get("action_id"), str):
                receipt = receipts.get(action["action_id"])
                if receipt is not None and receipt.tool == action.get("tool"):
                    return {**step.output, "client_action": {**action, "status": receipt.status}}
        if step.tool == "show_ui" and step.status == "ok":
            from avelis.analysis.ui import is_v2_args, referenced_datasets, surface_messages
            from avelis.dashboards.service import pinnable_dataset_source

            refs = referenced_datasets(step.args or {})
            if is_v2_args(step.args or {}):
                if not refs or any(ref not in known or known[ref].id not in readable for ref in refs):
                    return {"rows": [], "restricted": True}
                ds_map = {ref: known[ref] for ref in refs}
                meta_map = {ref: metadata[known[ref].id] for ref in refs}
                primary_ref = refs[0]
                primary_ds = ds_map[primary_ref]
                if (
                    lookup_ui_step is not None
                    and step is not lookup_ui_step
                    and primary_ds.answer_id == lookup_answer.id
                ):
                    return step.output
                ui_msgs = surface_messages(
                    step.seq,
                    step.args,
                    lookup=step is lookup_ui_step,
                    datasets_by_ref=ds_map,
                    meta_by_ref=meta_map,
                )
                output = {
                    "dataset": primary_ref,
                    "datasets": refs,
                    "catalog": "avelis:ui:v2",
                    "ui": ui_msgs,
                    **({"panel_id": step.args["panel_id"]} if isinstance(step.args.get("panel_id"), str) else {}),
                }
                if any(
                    known[src].meta.get("preview")
                    for ref in refs
                    for src in [ref, *known[ref].inputs, *(known[ref].meta.get("closure") or [])]
                    if src in known
                ):
                    output["preview"] = True
                elif can_pin_surface and (pin_source := pinnable_dataset_source(primary_ds)):
                    output["pinnable_source"] = pin_source
                return output
            if step.dataset_id in readable:
                ref = step.args["dataset"]
                ds = known[ref]
                sources = [ref, *ds.inputs, *(ds.meta.get("closure") or [])]
                if lookup_ui_step is not None and step is not lookup_ui_step and ds.answer_id == lookup_answer.id:
                    return step.output  # Retain the earlier audit step; only the final layout renders the answer.
                output = {"dataset": ref, "ui": surface_messages(step.seq, step.args, lookup=step is lookup_ui_step)}
                if any(known[source].meta.get("preview") for source in sources if source in known):
                    output["preview"] = True
                elif can_pin_surface and (pin_source := pinnable_dataset_source(ds)):
                    output["pinnable_source"] = pin_source
                return output
        if not has_restricted or step.kind == "user" and not candidates_restricted:
            return step.output
        if step.kind == "clarify" and candidates_restricted and not restricted and not lookup_restricted:
            return ask_service.project_alignment_clarifications(session, user, step.output)[0]
        if step.kind == "tool" and step.dataset_id in readable:
            return (
                {
                    key: value
                    for key, value in step.output.items()
                    if key not in {"filter_alignment", "filter_alignment_unknown"}
                }
                if alignment_restricted
                else step.output
            )
        # 模型与其他步骤可能复述任意来源；工具只有明确关联可读数据集时才保留输出。
        return {"rows": [], "restricted": True} if step.kind == "tool" else {"restricted": True}

    messages = session.scalars(
        select(AnalysisMessage)
        .where(AnalysisMessage.run_id == run.id)
        .order_by(AnalysisMessage.created_at, AnalysisMessage.id)
    )
    data.update(
        plan=run.plan,
        report=report,
        title=_run_title(report),
        # 核验问题原文是给模型的修订提示；页面只显示按界面语言渲染的 notices
        verification=with_notices(restrict_verification(run.verification or {}, report)),
        messages=[] if candidates_restricted else [message_view(message) for message in messages],
        proposal=checkpoint.get("proposal"),
        experience_candidates=checkpoint.get("candidates") or [],
        join_candidates=checkpoint.get("join_candidates") or [],
        checkpoint_warnings=checkpoint.get("warnings") or [],
        confirmed_scope=checkpoint.get("confirmed_scope") or {},
        confirmed_items=checkpoint.get("confirmed_items") or [],
        steps=[
            {
                "id": s.id,
                "seq": s.seq,
                "kind": s.kind,
                "tool": s.tool,
                "args": step_args(s),
                "reason": None if has_restricted and (s.kind != "user" or candidates_restricted) else s.reason,
                "status": s.status,
                "output": step_output(s),
                "dataset": _ref(session, s.dataset_id),
                "duration_ms": s.duration_ms,
                "at": s.created_at.isoformat(),
            }
            for s in steps
        ],
        datasets=[
            {
                "ref": f"D{d.seq}",
                "seq": d.seq,
                "kind": d.kind,
                "title": d.title,
                "answer_id": d.answer_id,
                "inputs": d.inputs,
                "columns": d.columns,
                "rows": [] if d.id in restricted else d.rows[:50],
                "row_count": len(d.rows),
                **({"restricted": True} if d.id in restricted else {}),
                "truncated": d.truncated,
                "summary": None if d.id in restricted else d.meta.get("summary"),
                "sql": None if d.id in restricted else d.meta.get("sql"),
                "metric_version_ids": d.meta.get("metric_version_ids", []),
                "time_column": d.meta.get("time_column"),
                "window": None if d.id in restricted else d.meta.get("window"),
                "compare": None if d.id in restricted else (d.meta.get("intent") or {}).get("compare"),
                "time_grain": None if d.id in restricted else (d.meta.get("intent") or {}).get("time_grain"),
                "share_by": [] if d.id in restricted else (d.meta.get("intent") or {}).get("share_by") or [],
                "units": metadata[d.id].get("units", {}) if d.id in readable else {},
                "polarity": metadata[d.id].get("polarity", {}) if d.id in readable else {},
                "column_roles": build_column_roles(d.columns, metadata[d.id]) if d.id in readable else {},
                "charts": recommend(
                    d.columns,
                    d.rows,
                    build_column_roles(d.columns, metadata[d.id]),
                    metadata[d.id].get("units") or {},
                    metadata[d.id].get("polarity") or {},
                    metadata[d.id].get("intent"),
                    preference=report_chart_preference(report, f"D{d.seq}"),
                )
                if d.id in readable
                else [],
            }
            for d in datasets
        ],
    )
    # 运行中的实时过程与步骤记录同一套当前权限投影：有来源不可读时不返回推理文字，工具参数只留结构字段
    data["live"] = (
        live.view(
            live.read(run.id),
            restricted=has_restricted,
            project_args=lambda args: step_args(SimpleNamespace(kind="tool", args=args)),
        )
        if full and run.status == "running"
        else None
    )
    from avelis.analysis.figures import report_figures

    data["figures"] = report_figures(
        {
            "report": report,
            "datasets": [
                {
                    "ref": f"D{d.seq}",
                    "kind": d.kind,
                    "title": d.title,
                    "columns": d.columns,
                    "rows": d.rows,
                    "meta": metadata[d.id],
                }
                for d in datasets
                if d.id in readable
            ],
        }
    )
    if "figures" in report:
        refs = {figure["ref"] for figure in data["figures"]}
        # 保留显式选择的存在性，避免全部失效时被导出当作旧报告重新选图。
        data["report"] = {
            **report,
            "figures": [
                f if f.get("dataset") in refs else {"dataset": f.get("dataset"), "kind": f.get("kind")}
                for f in report["figures"]
            ],
        }
    return _without_ref_origins(data)


def _ref(session: Session, dataset_id: str | None) -> str | None:
    from avelis.models import AnalysisDataset

    if not dataset_id:
        return None
    d = session.get(AnalysisDataset, dataset_id)
    return f"D{d.seq}" if d else None


def task_view(task: AnalysisTask) -> dict[str, Any]:
    return {
        "id": task.id,
        "title": task.title,
        "question": task.question,
        "owner_id": task.owner_id,
        "window": task.window,
        "schedule_cron": task.schedule_cron,
        "skills": task.skills or [],
        "model_choice": task.model_choice,
        "reasoning_effort": task.reasoning_effort,
        "status": task.status,
        "paused_reason": task.paused_reason,
        "last_run_id": task.last_run_id,
        "next_run_at": task.next_run_at.isoformat() if task.next_run_at else None,
        "created_at": task.created_at.isoformat(),
        "delivery": {"webhook_ids": list((task.delivery or {}).get("webhook_ids") or [])},
    }
