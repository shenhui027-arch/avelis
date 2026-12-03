"""MCP 整次分析委派（ADR 0023 §3）：提交、查询、回答确认、取消。

每个工具都只调用 avelis.analysis.service 里网页接口用的同一批函数（create_run / visible_run / run_view /
resume_run / stop_run），不另写状态机。Job 的唤醒与实时通知必须在事务提交之后：方法把回调追加到
self.after_commit，由 server 在 session.commit() 之后依次调用。
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from datetime import date
from typing import Any, Literal

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from avelis import jobs, modelcfg, usage
from avelis.analysis import export, live
from avelis.analysis import service as analysis
from avelis.api.schemas import AnalysisAlignmentAnswerIn, AnalysisDecisionIn, AnalysisResumeIn
from avelis.connectors.base import sha256_json
from avelis.governance.errors import Invalid
from avelis.i18n import gettext, translate
from avelis.models import AnalysisRun, User

WAIT_MAX_SECONDS = 20  # get_analysis 单次最多等待
POLL_INTERVAL_SECONDS = 1.0
RUNNING = frozenset({"queued", "running"})


def _request_key_conflict(error: IntegrityError) -> bool:
    if getattr(error.orig, "sqlstate", None) == "23505":
        return error.orig.diag.constraint_name == "uq_analysis_run_request_key"
    return (
        getattr(error.orig, "sqlite_errorname", None) == "SQLITE_CONSTRAINT_UNIQUE"
        and str(error.orig) == "UNIQUE constraint failed: analysis_run.user_id, analysis_run.request_key"
    )


class DelegationTools:
    session: Session
    user: User
    web_base: str
    after_commit: list[Callable[[], None]]

    def _run_link(self, run_id: str) -> str:
        """网页里回看这次运行的地址：{web_base}/analysis/runs/{run_id}。"""
        return f"{self.web_base}/analysis/runs/{run_id}"

    def _start_view(self, run_id: str, status: str) -> dict:
        return {
            "run_id": run_id,
            "status": status,
            "web_url": self._run_link(run_id),
            "next_poll_seconds": 5 if status in RUNNING else None,
        }

    def _replay_start(self, request_key: str, fingerprint: str) -> dict | None:
        row = self.session.execute(
            select(AnalysisRun.id, AnalysisRun.status, AnalysisRun.request_fingerprint).where(
                AnalysisRun.user_id == self.user.id, AnalysisRun.request_key == request_key
            )
        ).one_or_none()
        if row is None:
            return None
        if row.request_fingerprint != fingerprint:
            raise Invalid("该请求键已用于另一组参数，请换一个请求键")
        return self._start_view(row.id, row.status)

    def start_analysis(
        self,
        question: str,
        start_date: date | None = None,
        end_date: date | None = None,
        compare_start: date | None = None,
        compare_end: date | None = None,
        confirmation_mode: Literal["auto", "always"] = "auto",
        provider_id: str | None = None,
        model_id: str | None = None,
        reasoning_effort: str | None = None,
        skills: list[str] | None = None,
        request_key: str | None = None,
    ) -> dict:
        """发起一次分析，等同 POST /api/analysis/runs（不带 wait）。

        - question 去空白后 2–2000 字符，否则 Invalid。
        - 时间窗口：start_date/end_date 要么都给要么都不给；对比期同理且必须和本期一起给；
          组装成 {"kind": "fixed", "start", "end", "compare_start"?, "compare_end"?} 交给 create_run 校验。
        - provider_id 与 model_id 要么都给要么都不给，组装成 model={"provider_id", "model_id"}。
        - 同一用户用同一请求键重试时校验参数指纹，返回首次创建的运行的当前状态。
        - 新运行通过配额预检后入队，提交后唤醒 worker。
        """
        question = question.strip()
        if not 2 <= len(question) <= 2000:
            raise Invalid("分析问题须为 2 到 2000 个字符")
        if (start_date is None) != (end_date is None):
            raise Invalid("本期的开始日期和结束日期必须同时提供")
        if (compare_start is None) != (compare_end is None) or (compare_start is not None and start_date is None):
            raise Invalid("对比期须提供完整日期，并同时提供本期日期")
        if (provider_id is None) != (model_id is None):
            raise Invalid("provider_id 和 model_id 必须同时提供")

        window = None
        if start_date is not None and end_date is not None:
            window = {"kind": "fixed", "start": start_date.isoformat(), "end": end_date.isoformat()}
            if compare_start is not None and compare_end is not None:
                window.update(compare_start=compare_start.isoformat(), compare_end=compare_end.isoformat())
        model = (
            {"provider_id": provider_id, "model_id": model_id}
            if provider_id is not None and model_id is not None
            else None
        )

        def create_and_enqueue(fingerprint: str | None = None) -> tuple[AnalysisRun, str]:
            analysis.warm_up()
            run = analysis.create_run(
                self.session,
                self.user,
                question,
                window,
                trigger="mcp",
                confirmation_mode=confirmation_mode,
                model=model,
                reasoning_effort=reasoning_effort,
                skills=skills,
                request_key=request_key,
                request_fingerprint=fingerprint,
            )
            if fingerprint is not None:
                # 插入成功才消耗限流次数。预检失败时保存点会一并撤销运行和创建审计。
                usage.enforce_llm_preflight(None, self.session, self.user, action="analysis")
            job_id = jobs._enqueue(self.session, "analysis_run", {"run_id": run.id}, self.user.id)
            return run, job_id

        if request_key is None:
            usage.enforce_llm_preflight(None, self.session, self.user, action="analysis")
            run, job_id = create_and_enqueue()
        else:
            request_key = request_key.strip()
            if not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", request_key):
                raise Invalid("请求键须为 1 到 128 个字符，只能包含英文字母、数字和 . _ : -")
            fingerprint = sha256_json(
                {
                    "question": question,
                    "window": window,
                    "confirmation_mode": confirmation_mode,
                    "model": model,
                    "reasoning_effort": reasoning_effort,
                    "skills": sorted(set(skills or [])),
                }
            )
            existing = self._replay_start(request_key, fingerprint)
            if existing is not None:
                return existing
            savepoint = self.session.begin_nested()
            try:
                with savepoint:
                    run, job_id = create_and_enqueue(fingerprint)
            except IntegrityError as exc:
                if not _request_key_conflict(exc):
                    raise
                existing = self._replay_start(request_key, fingerprint)
                if existing is None:
                    raise
                return existing

        self.after_commit.append(lambda: jobs._wake(job_id))
        return self._start_view(run.id, run.status)

    def get_analysis(self, run_id: str, wait_seconds: int = 0) -> dict:
        """查询一次分析。可见性用 analysis.visible_run（发起人或管理员；否则 NotFound）。

        - wait_seconds 0–WAIT_MAX_SECONDS，越界 Invalid。状态在 RUNNING 内且 wait_seconds>0 时，
          每 POLL_INTERVAL_SECONDS 用 session.expire_all() 后重读状态，直到离开 RUNNING 或超时。
        - 视图一律从 analysis.run_view(session, run, user=user) 投影出来（它已按当前权限隐去不可读数据集与
          受限内容），不直接读 run.report。
        - 返回：
          {"run_id", "status", "question", "title", "trigger", "created_at", "finished_at", "error", "verified",
           "pending": None | 见下, "report_markdown": str | None, "datasets": [{"ref", "title", "kind",
           "row_count", "truncated", "restricted"}], "data_returned": bool, "web_url",
           "next_poll_seconds": 5（仍在 RUNNING）| None}
        - pending（status == "waiting" 时）：
          * assumptions → {"kind": "assumptions", "items": [{"item_id", "text", "evidence": [可见依据的标签…]}],
            "how_to_answer": "用 answer_analysis 的 decisions 逐项 confirmed/rejected，可加 supplement"}
          * clarify → {"kind": "clarify", "question", "options": [候选…], "items": [筛选候选…],
            "how_to_answer": "用 answer_analysis 的 answer 回答"}
          字段从 run_view 的 pending 里取，不暴露 ref_origins 等内部字段。
        - report_markdown：status 为 succeeded 或 stopped、且 modelcfg.policy(session)["send_results"] 为真时，
          用 analysis.export.to_markdown(view, audience="brief")；导出前给数据集补 rows/meta 的逻辑与
          GET /api/analysis/runs/{id}/export 相同——把那段抽成 analysis/export.py 的公共函数，接口与 MCP 共用。
          数据外发关闭时 report_markdown=None、data_returned=False，datasets 仍给摘要（不含行）。
        """
        if not 0 <= wait_seconds <= WAIT_MAX_SECONDS:
            raise Invalid("wait_seconds 须为 0 到 20")
        run = analysis.visible_run(self.session, self.user, run_id)
        deadline = time.monotonic() + wait_seconds
        while run.status in RUNNING and (remaining := deadline - time.monotonic()) > 0:
            time.sleep(min(POLL_INTERVAL_SECONDS, remaining))
            self.session.expire_all()
            run = analysis.visible_run(self.session, self.user, run_id)

        view = analysis.run_view(self.session, run, user=self.user)
        status = view["status"]
        report_markdown = None
        if status in ("succeeded", "stopped") and modelcfg.policy(self.session)["send_results"]:
            export.attach_dataset_rows(self.session, self.user, run, view)
            report_markdown = export.to_markdown(view, audience="brief")
        datasets = [
            {
                **{key: dataset[key] for key in ("ref", "title", "kind", "row_count", "truncated")},
                "restricted": bool(dataset.get("restricted")),
            }
            for dataset in view["datasets"]
        ]
        return {
            "run_id": view["id"],
            **{key: view[key] for key in ("status", "question", "title", "trigger", "created_at", "finished_at")},
            "error": translate(view["error"]) if view["error"] else None,
            "verified": view["verified"],
            "pending": self._pending_view(view.get("pending")) if status == "waiting" else None,
            "report_markdown": report_markdown,
            "datasets": datasets,
            "data_returned": report_markdown is not None,
            "web_url": self._run_link(run_id),
            "next_poll_seconds": 5 if status in RUNNING else None,
        }

    @staticmethod
    def _pending_view(pending: dict[str, Any] | None) -> dict | None:
        if not pending:
            return None
        if pending["kind"] == "assumptions":
            return {
                "kind": "assumptions",
                "items": [
                    {
                        "item_id": item["id"],
                        "text": item["content"],
                        "evidence": [ref["label"] for ref in item.get("evidence", []) if ref.get("visible")],
                    }
                    for item in pending.get("items") or []
                ],
                "how_to_answer": gettext("用 answer_analysis 的 decisions 逐项 confirmed/rejected，可加 supplement"),
            }
        if pending["kind"] == "clarify":
            return {
                "kind": "clarify",
                "question": pending["question"],
                "options": pending.get("options") or [],
                "items": [
                    {key: item[key] for key in ("dimension", "original", "options") if key in item}
                    for item in pending.get("items") or []
                ],
                "how_to_answer": gettext("用 answer_analysis 的 answer 回答"),
            }
        return None

    def answer_analysis(
        self,
        run_id: str,
        decisions: list[AnalysisDecisionIn] | None = None,
        answer: str | list[AnalysisAlignmentAnswerIn] | None = None,
        supplement: str = "",
    ) -> dict:
        """回答等待中的确认，等同 POST /api/analysis/runs/{id}/resume。

        - 先 usage.enforce_llm_preflight（同 start_analysis）。
        - 组装 feedback = {"answer": answer or "", "decisions": [d.model_dump() …], "supplement": supplement}，
          调 analysis.resume_run(session, user, run_id, feedback)（只限发起人；不在等待时它抛 Conflict）。
        - after_commit 追加 jobs._wake(run.budget["job_id"]) 与 live.notify(run.id)。
        - 返回 {"run_id", "status", "web_url", "next_poll_seconds": 5}。
        """
        usage.enforce_llm_preflight(None, self.session, self.user, action="analysis")
        try:
            feedback = AnalysisResumeIn(answer=answer or "", decisions=decisions or [], supplement=supplement)
        except ValidationError:
            raise Invalid("分析确认参数无效") from None
        run = analysis.resume_run(self.session, self.user, run_id, feedback.model_dump())
        job_id = run.budget["job_id"]
        run_id = run.id
        self.after_commit.extend((lambda: jobs._wake(job_id), lambda: live.notify(run_id)))
        return {"run_id": run_id, "status": run.status, "web_url": self._run_link(run_id), "next_poll_seconds": 5}

    def cancel_analysis(self, run_id: str) -> dict:
        """停止一次分析，等同 POST /api/analysis/runs/{id}/stop（只限发起人；已结束抛 Conflict）。

        after_commit 追加 live.notify(run.id)。返回 {"run_id", "status", "web_url"}。
        """
        run = analysis.stop_run(self.session, self.user, run_id)
        run_id = run.id
        self.after_commit.append(lambda: live.notify(run_id))
        return {"run_id": run_id, "status": run.status, "web_url": self._run_link(run_id)}
