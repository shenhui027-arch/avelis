"""分析智能体接口（M8，ADR 0007）：发起分析、查看步骤与数据集、导出报告、分析任务与定时、站内通知。"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import AsyncIterator
from typing import Any, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from avelis import audit, cache, charts, jobs, modelcfg, usage
from avelis.analysis import export, live
from avelis.analysis import service as analysis
from avelis.analysis.client_tools import (
    ClientActionResultIn,
    ClientActionResultOut,
    extract_client_action_from_step,
    record_client_action_result,
)
from avelis.analysis.dataset_access import require_dataset_access
from avelis.analysis.dataset_projection import build_column_roles, dataset_meta
from avelis.analysis.export import _export_metadata
from avelis.analysis.rerun import rerun_dataset
from avelis.analysis.selections import AvelisSelectionRef, PageContextIn
from avelis.api import schemas as S
from avelis.api.deps import ACCESS_COOKIE, current_user, get_session
from avelis.api.sse import KEEPALIVE_FRAME, format_sse, sse_response
from avelis.auth_sessions import session_user
from avelis.config import get_settings
from avelis.db import session_factory, utcnow
from avelis.governance import access, experience_conflicts, experiences
from avelis.governance.errors import Invalid, NotFound
from avelis.i18n import Msg, current_locale, translate
from avelis.models import (
    AnalysisDataset,
    AnalysisRun,
    AnalysisTask,
    Job,
    Notification,
    PersonalAccessToken,
    User,
)
from avelis.security import decode_access_token, hash_pat_token, issued_before

router = APIRouter(prefix="/api", tags=["analysis"])


class Window(BaseModel):
    kind: str = Field(description="last_month（上个自然月对比再上个月）或 fixed")
    start: str | None = None
    end: str | None = None
    compare_start: str | None = None
    compare_end: str | None = None


class DashboardDeliverableIn(BaseModel):
    refresh_cron: str | None = Field(default=None, max_length=64)
    max_cards: int = Field(default=12, ge=4, le=30)


class RunCreate(BaseModel):
    question: str = Field(min_length=2, max_length=2000)
    skills: list[str] | None = None
    window: Window | None = None
    confirmation_mode: Literal["auto", "always"] = "auto"
    model: S.AnalysisModelIn | None = None
    reasoning_effort: str | None = None
    deliverable: Literal["report", "dashboard"] = "report"
    dashboard: DashboardDeliverableIn | None = None
    selections: list[AvelisSelectionRef] | None = None
    context: PageContextIn | None = None


class TaskCreate(BaseModel):
    title: str = ""
    question: str = Field(min_length=2, max_length=2000)
    window: Window | None = None
    schedule_cron: str | None = Field(None, description="5 段 cron（业务时区），如 0 9 1 * *；为空表示只手动运行")
    skills: list[str] | None = None
    model: S.AnalysisModelIn | None = None
    reasoning_effort: str | None = None
    delivery: S.TaskDeliveryIn | None = None

    @field_validator("question")
    @classmethod
    def validate_question(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("请输入要分析的问题")
        return cleaned


class TaskPatch(BaseModel):
    title: str | None = None
    question: str | None = Field(default=None, min_length=2, max_length=2000)
    window: Window | None = None
    schedule_cron: str | None = None
    skills: list[str] | None = None
    model: S.AnalysisModelIn | None = None
    reasoning_effort: str | None = None
    status: str | None = None
    reason: str | None = None
    delivery: S.TaskDeliveryIn | None = None

    @field_validator("question")
    @classmethod
    def validate_question(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("请输入要分析的问题")
        return cleaned


class ConversationPatch(BaseModel):
    display_title: str

    @field_validator("display_title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        value = value.strip()
        if len(value) > 80:
            raise ValueError("对话显示名最多 80 字")
        return value


def _window(w: Window | None) -> dict | None:
    return w.model_dump(exclude_none=True) if w else None


SYNC_WAIT_SECONDS: int | None = None  # 同步入口最长等待；None = 分析时长预算（默认 300 秒）+ 120 秒余量


def _sync_wait_seconds() -> int:
    return SYNC_WAIT_SECONDS if SYNC_WAIT_SECONDS is not None else get_settings().analysis_seconds + 120


@router.get("/analysis/models", response_model=S.AnalysisModelsOut)
def list_analysis_models(user: User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    access.require_role(session, user, "analyst", "steward", "reviewer")
    return modelcfg.analysis_models_view(session)


@router.post("/analysis/runs", status_code=201, response_model=S.AnalysisRunOut)
def create_run(
    body: RunCreate,
    request: Request,
    wait: bool = False,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    """发起一次分析。wait=true 时在本次请求内执行完再返回（演示与验收用）；否则交给 worker，前端轮询或 SSE 订阅。"""
    usage.enforce_llm_preflight(request, session, user, action="analysis")
    analysis.warm_up()
    run = analysis.create_run(
        session,
        user,
        body.question,
        _window(body.window),
        skills=body.skills,
        confirmation_mode=body.confirmation_mode,
        model=body.model.model_dump() if body.model else None,
        reasoning_effort=body.reasoning_effort,
        deliverable=body.deliverable,
        deliverable_options=body.dashboard.model_dump() if body.deliverable == "dashboard" and body.dashboard else None,
        selections=body.selections,
        page_context=body.context.model_dump(exclude_none=True) if body.context else None,
    )
    # 运行与 Job 同一事务提交，之后才执行或唤醒 worker：不会留下没有 Job、恢复器回收不到的分析
    job_id = jobs._enqueue(session, "analysis_run", {"run_id": run.id}, user.id)
    session.commit()
    if wait:  # 在本进程内领取并执行同一个 Job（被 worker 抢先领取时等它结束）；进程中断时由恢复器按 Job 回收
        jobs.run_and_wait(job_id, _sync_wait_seconds())
        session.expire_all()
    else:
        jobs._wake(job_id)
    return analysis.run_view(session, session.get(AnalysisRun, run.id), user=user)


@router.get("/analysis/runs", response_model=list[S.AnalysisRunOut])
def list_runs(user: User = Depends(current_user), session: Session = Depends(get_session)) -> list[dict]:
    runs = session.scalars(
        select(AnalysisRun).where(AnalysisRun.user_id == user.id).order_by(AnalysisRun.created_at.desc()).limit(100)
    )
    return [analysis.run_view(session, r, full=False, user=user) for r in runs]


@router.get("/analysis/conversations", response_model=list[S.AnalysisConversationOut])
def list_conversations(
    archived: bool = False, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> list[dict]:
    return analysis.list_conversations(session, user, archived=archived)


@router.get("/analysis/conversations/archived-count")
def archived_conversation_count(user: User = Depends(current_user), session: Session = Depends(get_session)) -> int:
    return analysis.archived_conversation_count(session, user)


@router.get("/analysis/conversations/{conversation_id}", response_model=S.AnalysisConversationDetailOut)
def get_conversation(
    conversation_id: str, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    return analysis.get_conversation(session, user, conversation_id)


@router.patch("/analysis/conversations/{conversation_id}", response_model=S.AnalysisConversationDetailOut)
def rename_conversation(
    conversation_id: str,
    body: ConversationPatch,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    data = analysis.rename_conversation(session, user, conversation_id, body.display_title)
    session.commit()
    return data


@router.post("/analysis/conversations/{conversation_id}/archive", response_model=S.AnalysisConversationDetailOut)
def archive_conversation(
    conversation_id: str, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    data = analysis.archive_conversation(session, user, conversation_id, archived=True)
    session.commit()
    return data


@router.post("/analysis/conversations/{conversation_id}/restore", response_model=S.AnalysisConversationDetailOut)
def restore_conversation(
    conversation_id: str, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    data = analysis.archive_conversation(session, user, conversation_id, archived=False)
    session.commit()
    return data


@router.delete("/analysis/conversations/{conversation_id}", status_code=204)
def delete_conversation(
    conversation_id: str, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> Response:
    analysis.delete_conversation(session, user, conversation_id)
    session.commit()
    return Response(status_code=204)


_ANALYSIS_TERMINAL = frozenset({"succeeded", "failed", "stopped", "clarify", "waiting"})


@router.get("/analysis/runs/{run_id}", response_model=S.AnalysisRunOut)
def get_run(run_id: str, user: User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    return analysis.run_view(session, analysis.visible_run(session, user, run_id), user=user)


@router.get(
    "/analysis/runs/{run_id}/stream",
    responses={200: {"content": {"text/event-stream": {"schema": {"type": "string"}}}}},
)
def stream_run(
    run_id: str,
    request: Request,
    after_seq: int = Query(0, ge=0),
    protocol: Literal["v1", "v2"] = Query("v1"),
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
):
    """SSE 实时推送分析运行进度。

    - protocol=v1（默认，向后兼容）：step / status / thinking / delta / error / done
    - protocol=v2（Picus 对齐标准事件流）：start / step_start / step_end / thinking / text /
      dataset / ui_preview / client_action / notice / retry / done
    """
    last_event_id = request.headers.get("last-event-id", "").strip()
    if after_seq == 0 and last_event_id.isdigit():
        after_seq = int(last_event_id)

    initial_run = analysis.visible_run(session, user, run_id)
    initial_view = analysis.run_view(session, initial_run, user=user)
    user_id = user.id
    auth_header = request.headers.get("authorization", "")
    raw_token: str | None = None
    if auth_header.lower().startswith("bearer "):
        raw_token = auth_header[7:].strip() or None
    if not raw_token:
        raw_token = request.cookies.get(ACCESS_COOKIE)
    auth_overridden = current_user in request.app.dependency_overrides
    override = request.app.dependency_overrides.get(get_session)
    if override is None and hasattr(session, "close"):
        # 立即释放请求级连接池连接，避免长连接 SSE 占用数据库连接池
        session.close()

    def _check_stream_auth(tick_session: Session) -> User:
        claims = None
        if not auth_overridden and raw_token and not raw_token.startswith("pat_"):
            try:
                claims = decode_access_token(raw_token)
            except Exception as exc:
                raise HTTPException(status_code=401, detail="访问令牌无效或已过期") from exc
            if claims["sub"] != user_id or cache.is_revoked(claims["jti"]):
                raise HTTPException(status_code=401, detail="访问令牌已注销")
            u = session_user(tick_session, claims)
        else:
            u = tick_session.get(User, user_id, populate_existing=True)
        if u is None or not u.is_active or u.must_change_password:
            raise HTTPException(status_code=401, detail="会话已失效")
        if auth_overridden or not raw_token:
            return u
        if raw_token.startswith("pat_"):
            pat = tick_session.scalar(
                select(PersonalAccessToken).where(PersonalAccessToken.token_hash == hash_pat_token(raw_token))
            )
            now = utcnow()
            if (
                pat is None
                or pat.revoked_at is not None
                or (pat.expires_at is not None and pat.expires_at.replace(tzinfo=None) <= now.replace(tzinfo=None))
            ):
                raise HTTPException(status_code=401, detail="个人访问令牌无效或已吊销")
            return u
        assert claims is not None
        if u.sessions_valid_after is not None and issued_before(claims, u.sessions_valid_after):
            raise HTTPException(status_code=401, detail="会话已失效，请重新登录")
        return u

    def _poll_view() -> dict[str, Any]:
        if override is not None:
            gen = override()
            tick_session = next(gen)
            try:
                u = _check_stream_auth(tick_session)
                r = analysis.visible_run(tick_session, u, run_id)
                return analysis.run_view(tick_session, r, user=u)
            finally:
                try:
                    next(gen)
                except StopIteration:
                    pass
        with session_factory()() as tick_session:
            u = _check_stream_auth(tick_session)
            r = analysis.visible_run(tick_session, u, run_id)
            return analysis.run_view(tick_session, r, user=u)

    def _diff_events(view: dict[str, Any], state: dict[str, Any]) -> list[tuple[str, dict[str, Any], int | None]]:
        events: list[tuple[str, dict[str, Any], int | None]] = []
        v2 = protocol == "v2"
        if v2 and not state["started"]:
            state["started"] = True
            events.append(
                (
                    "start",
                    {
                        "run_id": run_id,
                        "conversation_id": view.get("conversation_id"),
                        "status": view.get("status"),
                        "after_seq": state["last_seq"],
                    },
                    None,
                )
            )

        for step in view.get("steps") or []:
            seq = step.get("seq")
            if isinstance(seq, int) and seq > state["last_seq"]:
                state["last_seq"] = seq
                payload = {"step": step}
                if step.get("tool") == "show_ui" and step["status"] == "ok" and step["output"].get("ui"):
                    dataset = next((d for d in view["datasets"] if d["ref"] == step["dataset"]), None)
                    if dataset and not dataset.get("restricted"):
                        payload["dataset"] = dataset
                events.append(("step_end" if v2 else "step", payload, seq))
                if v2:
                    client_action = extract_client_action_from_step(step)
                    if client_action and client_action["action_id"] not in state["seen_client_actions"]:
                        state["seen_client_actions"].add(client_action["action_id"])
                        events.append(("client_action", {"run_id": run_id, **client_action}, None))
                if v2 and step.get("kind") == "model" and (step.get("output") or {}).get("failover_from"):
                    events.append(
                        (
                            "retry",
                            {
                                "run_id": run_id,
                                "seq": seq,
                                "from": step["output"].get("failover_from"),
                                "adapter": step["output"].get("adapter"),
                            },
                            None,
                        )
                    )

        if v2:
            for ds in view.get("datasets") or []:
                ref = ds.get("ref")
                if isinstance(ref, str) and not ds.get("restricted") and ref not in state["seen_datasets"]:
                    state["seen_datasets"].add(ref)
                    events.append(("dataset", {"run_id": run_id, "dataset": ds}, None))

        status_val = view.get("status")
        live_state = view.get("live") if isinstance(view.get("live"), dict) else None
        if status_val != state["last_status"]:
            state["last_status"] = status_val
            if not v2:
                events.append(
                    (
                        "status",
                        {
                            "run_id": run_id,
                            "status": status_val,
                            "phase": live_state.get("phase") if live_state else None,
                            "after_seq": state["last_seq"],
                        },
                        None,
                    )
                )

        if live_state is not None and (live_state.get("after_seq") or 0) >= state["last_seq"]:
            live_key = (
                live_state.get("phase"),
                live_state.get("after_seq"),
                live_state.get("started_at"),
                live_state.get("tool"),
            )
            if live_key != state["last_live_key"]:
                state["last_live_key"] = live_key
                state["last_thinking"] = ""
                state["last_text"] = ""
                if v2:
                    if live_state.get("phase") == "tool" and live_state.get("tool"):
                        events.append(
                            (
                                "step_start",
                                {
                                    "run_id": run_id,
                                    "after_seq": live_state.get("after_seq"),
                                    "tool": live_state.get("tool"),
                                    "args": live_state.get("args"),
                                    "started_at": live_state.get("started_at"),
                                    "restricted": bool(live_state.get("restricted")),
                                },
                                None,
                            )
                        )
                else:
                    events.append(
                        (
                            "status",
                            {
                                "run_id": run_id,
                                "status": status_val,
                                "phase": live_state.get("phase"),
                                "after_seq": live_state.get("after_seq"),
                                "tool": live_state.get("tool"),
                                "args": live_state.get("args"),
                                "restricted": bool(live_state.get("restricted")),
                            },
                            None,
                        )
                    )
            if not live_state.get("restricted"):
                cur_thinking = live_state.get("thinking") or ""
                if cur_thinking and cur_thinking != state["last_thinking"]:
                    prev_t = state["last_thinking"]
                    delta_t = cur_thinking[len(prev_t) :] if cur_thinking.startswith(prev_t) else cur_thinking
                    state["last_thinking"] = cur_thinking
                    events.append(
                        (
                            "thinking",
                            {
                                "delta": delta_t,
                                "content": cur_thinking,
                                "phase": live_state.get("phase"),
                                "after_seq": live_state.get("after_seq"),
                            },
                            None,
                        )
                    )
                cur_text = live_state.get("text") or ""
                if cur_text and cur_text != state["last_text"]:
                    prev_x = state["last_text"]
                    delta_x = cur_text[len(prev_x) :] if cur_text.startswith(prev_x) else cur_text
                    state["last_text"] = cur_text
                    events.append(
                        (
                            "text" if v2 else "delta",
                            {
                                "delta": delta_x,
                                "content": cur_text,
                                "phase": live_state.get("phase"),
                                "after_seq": live_state.get("after_seq"),
                            },
                            None,
                        )
                    )
                if v2:
                    cur_preview = live_state.get("ui_preview")
                    if isinstance(cur_preview, dict) and cur_preview != state["last_ui_preview"]:
                        state["last_ui_preview"] = cur_preview
                        events.append(
                            (
                                "ui_preview",
                                {
                                    "run_id": run_id,
                                    "after_seq": live_state.get("after_seq"),
                                    "preview": cur_preview,
                                },
                                None,
                            )
                        )
                    cur_notices = live_state.get("notices") or []
                    if isinstance(cur_notices, list) and len(cur_notices) > state["notice_count"]:
                        for item in cur_notices[state["notice_count"] :]:
                            if isinstance(item, dict):
                                ev_name = "retry" if item.get("kind") == "retry" else "notice"
                                events.append((ev_name, {"run_id": run_id, **item}, None))
                        state["notice_count"] = len(cur_notices)
                    cur_client_actions = live_state.get("client_actions") or []
                    if isinstance(cur_client_actions, list):
                        for item in cur_client_actions:
                            if not isinstance(item, dict):
                                continue
                            act_id = item.get("action_id")
                            if isinstance(act_id, str) and act_id and act_id not in state["seen_client_actions"]:
                                state["seen_client_actions"].add(act_id)
                                events.append(("client_action", {"run_id": run_id, **item}, None))

        if status_val in _ANALYSIS_TERMINAL:
            if status_val == "failed":
                events.append(("error", {"code": "analysis_failed", "message": view.get("error") or ""}, None))
            events.append(("done", view, None))
            state["done"] = True
        return events

    async def event_stream() -> AsyncIterator[str]:
        loop = asyncio.get_running_loop()
        state: dict[str, Any] = {
            "started": False,
            "last_seq": after_seq,
            "last_status": None,
            "last_live_key": None,
            "last_thinking": "",
            "last_text": "",
            "last_ui_preview": None,
            "notice_count": 0,
            "seen_datasets": set(),
            "seen_client_actions": set(),
            "done": False,
        }
        view = initial_view
        last_sent = time.monotonic()
        known_gen = live.acquire_waiter(run_id)
        try:
            while True:
                emitted = False
                for ev, payload, ev_id in _diff_events(view, state):
                    emitted = True
                    last_sent = time.monotonic()
                    yield format_sse(ev, payload, event_id=ev_id)
                if state["done"]:
                    break
                if await request.is_disconnected():
                    break
                known_gen = await loop.run_in_executor(
                    None, live.wait_for_update, run_id, known_gen, 0.25 if emitted else 1.5
                )
                if await request.is_disconnected():
                    break
                if not emitted and time.monotonic() - last_sent >= 15.0:
                    last_sent = time.monotonic()
                    yield KEEPALIVE_FRAME
                view = await loop.run_in_executor(None, _poll_view)
        except HTTPException as exc:
            if not state["done"]:
                yield format_sse(
                    "error",
                    {"code": "unauthorized" if exc.status_code == 401 else "stream_error", "message": str(exc.detail)},
                )
        except Exception as exc:  # noqa: BLE001
            if not state["done"]:
                yield format_sse("error", {"code": "stream_error", "message": type(exc).__name__})
        finally:
            live.release_waiter(run_id)

    return sse_response(event_stream())


@router.post("/analysis/runs/{run_id}/resume", response_model=S.AnalysisRunOut)
def resume_run(
    run_id: str,
    body: S.AnalysisResumeIn,
    request: Request,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    """确认本次提议并原子领取，重复提交不会创建第二个 Job。"""
    usage.enforce_llm_preflight(request, session, user, action="analysis")
    run = analysis.resume_run(session, user, run_id, body.model_dump())
    job_id = run.budget["job_id"]
    session.commit()
    jobs._wake(job_id)
    live.notify(run.id)
    return analysis.run_view(session, run, user=user)


@router.post("/analysis/runs/{run_id}/messages", status_code=201, response_model=S.AnalysisMessageOut)
def add_message(
    run_id: str, body: S.AnalysisMessageIn, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    """记录插话；只在下一次模型调用前生效，等待确认期间不消费。"""
    message = analysis.add_message(session, user, run_id, body.text)
    session.commit()
    return analysis.message_view(message)


@router.post("/analysis/runs/{run_id}/steer", status_code=201, response_model=S.AnalysisSteerOut)
def steer_run(
    run_id: str, body: S.AnalysisMessageIn, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    """运行中追加指令（对齐 Picus steer 语义，复用 AnalysisMessage 队列并在下一次模型调用前消费）。"""
    message = analysis.add_message(session, user, run_id, body.text)
    session.commit()
    live.notify(run_id)
    view = analysis.message_view(message)
    return {**view, "run_id": run_id, "accepted": True}


@router.post("/analysis/runs/{run_id}/retry", status_code=201, response_model=S.AnalysisRunOut)
def retry_run(
    run_id: str,
    request: Request,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    """对失败、已停止或已完成的运行重新发起执行。"""
    usage.enforce_llm_preflight(request, session, user, action="analysis")
    analysis.warm_up()
    run = analysis.retry_run(session, user, run_id)
    job_id = jobs._enqueue(session, "analysis_run", {"run_id": run.id}, user.id)
    session.commit()
    jobs._wake(job_id)
    return analysis.run_view(session, run, user=user)


@router.get("/analysis/runs/{run_id}/steps/{step_id}/thinking", response_model=S.AnalysisStepThinkingOut)
def get_step_thinking(
    run_id: str,
    step_id: str,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    """懒加载单步已落库的推理思考内容（遵循与 run_view 一致的受限来源权限投影）。"""
    return analysis.step_thinking(session, user, run_id, step_id)


@router.post("/analysis/runs/{run_id}/feedback", response_model=S.AnalysisRunOut)
def run_feedback(
    run_id: str,
    body: S.AnalysisFeedbackIn,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    """提交或清除对已完成分析运行的点赞/踩反馈。"""
    run = analysis.set_run_feedback(session, user, run_id, body.rating, body.note)
    session.commit()
    return analysis.run_view(session, run, user=user)


@router.post("/analysis/runs/{run_id}/a2ui-action", response_model=S.AnalysisA2uiActionOut)
def run_a2ui_action(
    run_id: str,
    body: S.AnalysisA2uiActionIn,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    """处理受治理 HITL 控件白名单动作（澄清选择、窗口重跑、确定性下钻、筛选追问、提议确认、固定看板）。"""
    result = analysis.handle_a2ui_action(
        session,
        user,
        run_id,
        action=body.action,
        component_id=body.component_id,
        surface_id=body.surface_id,
        payload=body.payload,
    )
    job_id = None
    notify_ids = [run_id]
    if body.action in ("clarify_select", "confirm_proposal"):
        run = session.get(AnalysisRun, run_id)
        if run is not None:
            job_id = (run.budget or {}).get("job_id")
    elif body.action == "apply_filter" and isinstance(result.get("run"), dict):
        next_run_id = result["run"]["id"]
        job_id = jobs._enqueue(session, "analysis_run", {"run_id": next_run_id}, user.id)
        notify_ids.append(next_run_id)
    session.commit()
    if job_id:
        jobs._wake(job_id)
        for target_id in notify_ids:
            live.notify(target_id)
    return result


@router.post("/analysis/runs/{run_id}/client-action-result", response_model=ClientActionResultOut)
def submit_client_action_result(
    run_id: str,
    body: ClientActionResultIn,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    """记录前端白名单协同动作的执行/拒绝/撤销回执并写入审计轨迹。"""
    result = record_client_action_result(session, user, run_id, body)
    session.commit()
    live.notify(run_id)
    return result


@router.post("/analysis/runs/{run_id}/convert", response_model=S.AnalysisConvertOut)
def convert_run(
    run_id: str,
    body: S.AnalysisConvertIn,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    """一键转化分析结果为报告导出契约、看板候选卡片或定时分析任务。"""
    result = analysis.convert_run(
        session,
        user,
        run_id,
        target=body.target,
        title=body.title,
        schedule_cron=body.schedule_cron,
    )
    session.commit()
    return result


@router.post("/analysis/runs/{run_id}/stop", response_model=S.AnalysisRunOut)
def stop_run(run_id: str, user: User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    """请求在下一个安全点停止；等待确认的运行立即结束。"""
    run = analysis.stop_run(session, user, run_id)
    session.commit()
    live.notify(run.id)
    return analysis.run_view(session, run, user=user)


@router.post("/analysis/runs/{run_id}/compact", response_model=S.AnalysisRunOut)
def compact_run(run_id: str, user: User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    """请求在下一次模型调用前压缩上下文；等待确认期间保留请求。"""
    run = analysis.compact_run(session, user, run_id)
    session.commit()
    return analysis.run_view(session, run, user=user)


@router.post("/analysis/runs/{run_id}/followup", status_code=201, response_model=S.AnalysisRunOut)
def followup_run(
    run_id: str,
    body: S.AnalysisFollowupIn,
    request: Request,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    """对已完成报告发起新运行，继承已确认的范围与假设。"""
    usage.enforce_llm_preflight(request, session, user, action="analysis")
    analysis.warm_up()
    run = analysis.followup_run(
        session,
        user,
        run_id,
        body.text,
        confirmation_mode=body.confirmation_mode,
        skills=body.skills,
        model=body.model.model_dump() if body.model else None,
        reasoning_effort=body.reasoning_effort,
        selections=body.selections,
        page_context=body.context.model_dump(exclude_none=True) if body.context else None,
    )
    job_id = jobs._enqueue(session, "analysis_run", {"run_id": run.id}, user.id)
    session.commit()
    jobs._wake(job_id)
    return analysis.run_view(session, run, user=user)


# --- 个人经验 -----------------------------------------------------------------------


@router.get("/analysis/experiences", response_model=list[S.ExperienceOut])
def list_experiences(
    scope: Literal["personal", "domain", "all"] = "personal",
    domain_id: str | None = None,
    review_status: Literal["none", "pending", "approved", "rejected"] | None = None,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> list[dict]:
    return experiences.list_experiences(session, user, scope=scope, domain_id=domain_id, review_status=review_status)


# 裁决路由定义在 /analysis/experiences/{experience_id}/... 之前，固定路径不会被路径参数吞掉（ADR 0024）
@router.get("/analysis/experiences/conflicts", response_model=S.ExperienceConflictsOut)
def list_experience_conflicts(
    scope: Literal["personal", "domain"] = "personal",
    domain_id: str | None = None,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    return experience_conflicts.list_candidates(session, user, scope=scope, domain_id=domain_id)


@router.post("/analysis/experiences/conflicts/resolve", response_model=S.ExperienceArbitrationOut)
def resolve_experience_conflict(
    body: S.ExperienceArbitrateIn, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    result = experience_conflicts.resolve(session, user, **body.model_dump())
    session.commit()
    return result


@router.post("/analysis/experiences", status_code=201, response_model=S.ExperienceOut)
def save_experience(
    body: S.ExperienceCandidate, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    """仅在用户明确提交保存时持久化。候选确认与长期保存分开。"""
    return experiences.save_experience(session, user, **body.model_dump(exclude_none=True))


@router.post("/analysis/experiences/{experience_id}/revoke", response_model=S.ExperienceOut)
def revoke_experience(
    experience_id: str,
    body: S.ExperienceRevokeIn,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    return experiences.revoke_experience(session, user, experience_id, reason=body.reason)


@router.post("/analysis/experiences/{experience_id}/replace", response_model=S.ExperienceOut)
def replace_experience(
    experience_id: str,
    body: S.ExperienceCandidate,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    return experiences.replace_experience(session, user, experience_id, **body.model_dump(exclude_none=True))


@router.post("/analysis/experiences/{experience_id}/submit", response_model=S.ExperienceOut)
def submit_experience(
    experience_id: str,
    body: S.ExperienceSubmitIn,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    result = experiences.submit_experience(session, user, experience_id, domain_id=body.domain_id)
    session.commit()
    return result


@router.post("/analysis/experiences/{experience_id}/approve", response_model=S.ExperienceOut)
def approve_experience(
    experience_id: str,
    body: S.ExperienceApproveIn,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    result = experiences.approve_experience(session, user, experience_id, note=body.note)
    session.commit()
    return result


@router.post("/analysis/experiences/{experience_id}/reject", response_model=S.ExperienceOut)
def reject_experience(
    experience_id: str,
    body: S.ExperienceRejectIn,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    result = experiences.reject_experience(session, user, experience_id, note=body.note)
    session.commit()
    return result


@router.post("/analysis/experiences/{experience_id}/to-join-path", response_model=S.JoinPathOut)
def experience_to_join_path(
    experience_id: str, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    from avelis.api.governance import join_path_view

    path = experiences.to_join_path(session, user, experience_id)
    session.commit()  # 先提交再返回：前端收到后立即刷新经验列表
    return join_path_view(session, path)


def _dataset(session: Session, run: AnalysisRun, seq: int) -> AnalysisDataset:
    d = session.scalar(select(AnalysisDataset).where(AnalysisDataset.run_id == run.id, AnalysisDataset.seq == seq))
    if d is None:
        raise NotFound("数据集不存在")
    return d


def _dataset_seq(ref: str) -> int:
    if not re.fullmatch(r"D[1-9][0-9]*", ref):
        raise NotFound("数据集不存在")
    return int(ref[1:])


def _dataset_detail(
    d: AnalysisDataset, *, offset: int = 0, limit: int = 100, session: Session | None = None
) -> dict[str, Any]:
    meta = dataset_meta(session, d) if session is not None else d.meta or {}
    source = meta.get("rerun_of")
    roles = build_column_roles(d.columns, meta)
    from avelis.analysis.figures import report_chart_preference

    run_id = getattr(d, "run_id", None)
    run = session.get(AnalysisRun, run_id) if session is not None and run_id is not None else None
    return {
        "ref": f"D{d.seq}",
        "kind": d.kind,
        "title": d.title,
        "columns": d.columns,
        "row_count": len(d.rows),
        "truncated": d.truncated,
        "inputs": d.inputs,
        "sql": meta.get("sql"),
        "metric_version_ids": meta.get("metric_version_ids", []),
        "metric_codes": meta.get("metric_codes", []),
        "window": meta.get("window", {}),
        "time_column": meta.get("time_column"),
        "units": meta.get("units", {}),
        "polarity": meta.get("polarity", {}),
        "column_roles": roles,
        "charts": charts.recommend(
            d.columns,
            d.rows,
            roles,
            meta.get("units") or {},
            meta.get("polarity") or {},
            meta.get("intent"),
            preference=report_chart_preference(run.report or {}, f"D{d.seq}") if run is not None else None,
        ),
        "summary_units": meta.get("summary_units", {}),
        "purpose": meta.get("purpose"),
        "answer_id": d.answer_id,
        "created_at": d.created_at.isoformat(),
        "explore": bool(meta.get("explore")),
        "assumption": bool(meta.get("assumption")),
        "partial": bool(meta.get("partial")),
        "rerunnable": d.kind == "governed" and bool(meta.get("intent")),
        "source": {"run_id": source["run_id"], "ref": source["ref"]} if source else None,
        "meta": meta,
        "offset": offset,
        "limit": limit,
        "rows": d.rows[offset : offset + limit],
        "total": len(d.rows),
    }


@router.get(
    "/analysis/runs/{run_id}/datasets/{ref}", response_model=S.AnalysisDatasetDetailOut | S.AnalysisDatasetLegacyOut
)
def get_dataset(
    run_id: str,
    ref: str,
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """D 编号返回分页详情；数字序号保留原有全行结构。"""
    legacy = bool(re.fullmatch(r"[0-9]+", ref))
    seq = int(ref) if legacy else _dataset_seq(ref)
    d = _dataset(session, analysis.visible_run(session, user, run_id), seq)
    require_dataset_access(session, user, d)
    if legacy:
        meta = dataset_meta(session, d)
        return {
            "ref": f"D{d.seq}",
            "kind": d.kind,
            "title": d.title,
            "columns": d.columns,
            "rows": d.rows,
            "truncated": d.truncated,
            "meta": meta,
            "inputs": d.inputs,
            "answer_id": d.answer_id,
            "column_roles": build_column_roles(d.columns, meta),
        }
    return _dataset_detail(d, offset=offset, limit=limit, session=session)


@router.post("/analysis/runs/{run_id}/datasets/{ref}/rerun", response_model=S.AnalysisDatasetDetailOut)
def rerun(
    run_id: str,
    ref: str,
    body: S.AnalysisDatasetRerunIn,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    run = analysis.visible_run(session, user, run_id)
    d = _dataset(session, run, _dataset_seq(ref))
    result = rerun_dataset(session, user, run, d, body.window.model_dump(mode="json", exclude_none=True))
    session.commit()
    return _dataset_detail(result, session=session)


@router.get("/analysis/runs/{run_id}/datasets/{seq}/csv")
def dataset_csv(
    run_id: str, seq: int, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> Response:
    d = _dataset(session, analysis.visible_run(session, user, run_id), seq)
    require_dataset_access(session, user, d)
    audit.record(
        session,
        user,
        "analysis.export",
        "analysis_run",
        run_id,
        format="csv",
        dataset=f"D{d.seq}",
        row_count=len(d.rows),
    )
    if hasattr(session, "commit"):
        session.commit()
    return Response(
        export.to_csv(d.columns, d.rows),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="analysis-{run_id}-D{d.seq}.csv"'},
    )


@router.get("/analysis/runs/{run_id}/surfaces/{step_seq}/export", response_class=Response)
def export_surface(
    run_id: str,
    step_seq: int,
    format: Literal["html", "feishu", "dingtalk", "wecom", "slack", "teams"] = "html",
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> Response:
    """Download one authorized surface. Scheduled webhooks remain status-only (ADR 0024)."""
    from avelis.analysis.ui import CATALOG_V2
    from avelis.delivery import compile_surface_card

    run = analysis.visible_run(session, user, run_id)
    if run.status != "succeeded":
        raise HTTPException(409, "分析尚未完成，不能导出")
    view = analysis.run_view(session, run, user=user)
    step = next((s for s in view.get("steps", []) if s["seq"] == step_seq), None)
    if not step or step["tool"] != "show_ui" or step["status"] != "ok":
        raise HTTPException(404, "找不到可导出的交互视图")
    output = step.get("output") or {}
    refs = output.get("datasets") or []
    if output.get("restricted") or output.get("preview") or output.get("catalog") != CATALOG_V2 or not output.get("ui"):
        raise HTTPException(404, "找不到可导出的交互视图")
    selected = {d["ref"]: d for d in view["datasets"] if d["ref"] in refs and not d.get("restricted")}
    if not selected or set(selected) != set(refs):
        raise HTTPException(404, "找不到可导出的交互视图")

    # The API view has only a 50-row preview. Re-read just the referenced rows,
    # retaining column roles and units without passing SQL or internal metadata.
    for ref, data in selected.items():
        dataset = _dataset(session, run, _dataset_seq(ref))
        require_dataset_access(session, user, dataset)
        selected[ref] = {
            k: data[k]
            for k in (
                "ref",
                "title",
                "columns",
                "units",
                "column_roles",
                "column_labels",
                "truncated",
                "row_count",
                "metric_version_ids",
                "window",
                "kind",
            )
            if k in data
        }
        selected[ref]["rows"] = dataset.rows
    options = {
        "title": selected[refs[0]].get("title"),
        "public_url": get_settings().public_url,
        "callback_path": f"/analysis/runs/{run.id}",
        "locale": current_locale(),
    }
    if format == "html":
        content = export.surface_to_html(output["ui"], selected, **options)
        media_type = "text/html"
        extension = "html"
    else:
        card = compile_surface_card(format, output["ui"], selected, **options)
        content = json.dumps(card.payload, ensure_ascii=False, indent=2, allow_nan=False)
        media_type = "application/json"
        extension = f"{format}.json"
    audit.record(
        session, user, "analysis.export", "analysis_run", run_id, format=format, step_seq=step_seq, datasets=refs
    )
    session.commit()
    return Response(
        content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="analysis-{run.id}-step-{step_seq}.{extension}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/analysis/runs/{run_id}/export")
def export_run(
    run_id: str,
    format: str = "pdf",
    audience: Literal["brief", "full"] | None = None,
    appendix: bool | None = None,
    datasets: str | None = None,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> Response:
    run = analysis.visible_run(session, user, run_id)
    if run.status != "succeeded":
        raise HTTPException(409, "分析尚未完成，不能导出")
    resolved_audience = export.resolve_audience(audience, appendix)
    view = analysis.run_view(session, run, user=user)
    saved = {f"D{d.seq}": d for d in session.scalars(select(AnalysisDataset).where(AnalysisDataset.run_id == run.id))}
    selected = None
    if datasets is not None:
        selected = list(dict.fromkeys(ref.strip() for ref in datasets.split(",")))
        if any(not re.fullmatch(r"D[1-9][0-9]*", ref) or ref not in saved for ref in selected):
            raise HTTPException(422, "datasets 只能包含本次运行已有的 D 编号，以逗号分隔")
    if format not in ("md", "pdf", "html", "csv"):
        raise HTTPException(422, "format 只能是 pdf、html、md 或 csv")
    audit.record(
        session,
        user,
        "analysis.export",
        "analysis_run",
        run_id,
        format=format,
        audience=resolved_audience,
        datasets=selected,
    )
    if hasattr(session, "commit"):
        session.commit()
    if format in ("md", "pdf", "html"):
        export.attach_dataset_rows(session, user, run, view, saved=saved, metadata_for=_export_metadata)
    if format == "md":
        return Response(
            export.to_markdown(view, audience=resolved_audience, datasets=selected).encode("utf-8"),
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="analysis-{run_id}.md"'},
        )
    if format == "pdf":
        return Response(
            export.to_pdf(view, audience=resolved_audience, datasets=selected),
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="analysis-{run_id}.pdf"'},
        )
    if format == "html":
        return Response(
            export.to_html(view, audience=resolved_audience, datasets=selected).encode("utf-8"),
            media_type="text/html; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="analysis-{run_id}.html"'},
        )
    return Response(
        export.sources_csv(view),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="analysis-{run_id}-sources.csv"'},
    )


# --- 任务 ---------------------------------------------------------------------------


@router.get("/analysis/cron/preview", response_model=S.CronPreviewOut)
def preview_cron(
    expr: str,
    count: int = Query(5, ge=1, le=10),
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    """按 worker 的业务时区规则预览后续触发时间；表达式错误留给选择器展示。"""
    access.require_role(session, user, "analyst", "steward", "reviewer")
    timezone = get_settings().business_timezone
    tz = ZoneInfo(timezone)
    runs, error = [], None
    try:
        analysis.parse_cron(expr)
        after = utcnow()
        for _ in range(count):
            after = analysis.next_run(expr, after)
            runs.append(after.replace(tzinfo=ZoneInfo("UTC")).astimezone(tz).isoformat())
    except Invalid as exc:
        runs, error = [], translate(exc.message)
    return {"expr": expr, "timezone": timezone, "runs": runs, "error": error}


def _task(session: Session, user: User, task_id: str) -> AnalysisTask:
    from avelis.governance import access

    t = session.get(AnalysisTask, task_id)
    if t is None or (t.owner_id != user.id and not access.is_admin(session, user)):
        raise NotFound("分析任务不存在或不属于当前用户")
    return t


@router.post("/analysis/tasks", status_code=201, response_model=S.AnalysisTaskOut)
def create_task(body: TaskCreate, user: User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    return analysis.task_view(
        analysis.create_task(
            session,
            user,
            body.title,
            body.question,
            _window(body.window),
            body.schedule_cron,
            skills=body.skills,
            model=body.model.model_dump() if body.model else None,
            reasoning_effort=body.reasoning_effort,
            delivery=body.delivery.model_dump() if body.delivery else None,
        )
    )


@router.get("/analysis/delivery-targets", response_model=list[S.DeliveryTargetOut])
def list_delivery_targets(
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
    event: Literal["analysis.report_ready", "dashboard.refreshed"] = "analysis.report_ready",
) -> list[dict]:
    """定时任务可选的投递目标：只给订阅编号与名称（ADR 0024）。"""
    return analysis.delivery_targets(session, user, event=event)


@router.get("/analysis/tasks", response_model=list[S.AnalysisTaskOut])
def list_tasks(user: User = Depends(current_user), session: Session = Depends(get_session)) -> list[dict]:
    return [
        analysis.task_view(t)
        for t in session.scalars(
            select(AnalysisTask).where(AnalysisTask.owner_id == user.id).order_by(AnalysisTask.created_at.desc())
        )
    ]


@router.patch("/analysis/tasks/{task_id}", response_model=S.AnalysisTaskOut)
def patch_task(
    task_id: str, body: TaskPatch, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    changes = body.model_dump(exclude_unset=True)
    if "window" in changes:
        changes["window"] = _window(body.window)
    return analysis.task_view(analysis.update_task(session, user, _task(session, user, task_id), changes))


@router.delete("/analysis/tasks/{task_id}", status_code=204)
def delete_task(task_id: str, user: User = Depends(current_user), session: Session = Depends(get_session)) -> None:
    analysis.delete_task(session, user, _task(session, user, task_id))


@router.post("/analysis/tasks/{task_id}/run", response_model=S.AnalysisRunOut)
def run_task_now(
    task_id: str,
    request: Request,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    """立即运行一次（与定时同一路径：重新检查发起人权限，完成后发站内通知）。在本次请求内执行。"""
    usage.enforce_llm_preflight(request, session, user, action="analysis")
    task = _task(session, user, task_id)
    job_id = jobs._enqueue(
        session, "analysis", {"task_id": task.id, "trigger": "manual", "request_locale": current_locale()}, user.id
    )
    session.commit()
    status = jobs.run_and_wait(job_id, _sync_wait_seconds())  # 与定时同一路径，在本进程内领取并执行
    session.expire_all()
    job = session.get(Job, job_id)
    result = job.result or {}
    run_id = result.get("analysis_run_id")
    if run_id is None:
        if status not in jobs.TERMINAL:
            raise HTTPException(409, "运行尚未开始（已由后台 worker 领取），请稍后在任务页查看")
        task_now = session.get(AnalysisTask, task.id)
        reason = result.get("reason") or job.error or (task_now.paused_reason if task_now else None) or Msg("未知原因")
        label = "任务已暂停" if result.get("outcome") == "paused" else "未运行"
        raise HTTPException(409, Msg("{label}：{reason}", label=Msg(label), reason=reason))
    return analysis.run_view(session, session.get(AnalysisRun, run_id), user=user)


@router.get("/analysis/tasks/{task_id}/runs", response_model=list[S.AnalysisRunOut])
def task_runs(task_id: str, user: User = Depends(current_user), session: Session = Depends(get_session)) -> list[dict]:
    task = _task(session, user, task_id)
    return [
        analysis.run_view(session, r, full=False, user=user)
        for r in session.scalars(
            select(AnalysisRun).where(AnalysisRun.task_id == task.id).order_by(AnalysisRun.created_at.desc()).limit(50)
        )
    ]


# --- 通知 ---------------------------------------------------------------------------


@router.get("/notifications", response_model=list[S.NotificationOut])
def list_notifications(
    unread: bool = False, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> list[dict]:
    stmt = select(Notification).where(Notification.user_id == user.id)
    if unread:
        stmt = stmt.where(Notification.read_at.is_(None))
    return [
        {
            "id": n.id,
            "kind": n.kind,
            "title": n.title,
            "body": n.body,
            "link": n.link,
            "read_at": n.read_at.isoformat() if n.read_at else None,
            "created_at": n.created_at.isoformat(),
        }
        # 未读优先：未读数与列表里能看到、能标为已读的条目一致
        for n in session.scalars(
            stmt.order_by(Notification.read_at.is_(None).desc(), Notification.created_at.desc()).limit(100)
        )
    ]


@router.post("/notifications/{notification_id}/read", status_code=204)
def read_notification(
    notification_id: str, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> Response:
    n = session.get(Notification, notification_id)
    if n is None or n.user_id != user.id:
        raise NotFound("通知不存在")
    n.read_at = n.read_at or utcnow()
    return Response(status_code=204)
