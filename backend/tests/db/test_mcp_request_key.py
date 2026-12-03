"""用独立 PostgreSQL 事务验证 MCP 分析请求键的唯一约束与冲突回读。"""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import Mock

import pytest
from sqlalchemy import delete, select

from avelis import jobs, usage
from avelis.analysis import service as analysis
from avelis.config import get_settings
from avelis.db import session_scope
from avelis.governance.errors import Invalid
from avelis.mcp.tools import ToolService
from avelis.models import AnalysisRun, Job, User

pytestmark = pytest.mark.db


@pytest.fixture
def actor(factory):
    user_id = factory.user()
    yield user_id
    with session_scope() as session:
        session.execute(delete(Job).where(Job.created_by == user_id, Job.kind == "analysis_run"))
        session.execute(delete(AnalysisRun).where(AnalysisRun.user_id == user_id))


@pytest.mark.parametrize("second_question", ["检查变化", "检查收入"], ids=["same-arguments", "different-arguments"])
def test_concurrent_start_analysis_with_same_request_key(actor, monkeypatch, second_question):
    before_insert = Barrier(2)
    # 两个会话都已按键查空，才放行到真正的 INSERT，确保覆盖保存点冲突分支。
    monkeypatch.setattr(analysis, "warm_up", lambda: before_insert.wait(timeout=10))
    monkeypatch.setattr(analysis, "require_analysis_model", Mock())
    preflight, wake = Mock(), Mock()
    monkeypatch.setattr(usage, "enforce_llm_preflight", preflight)
    monkeypatch.setattr(jobs, "_wake", wake)

    def submit(question):
        with session_scope() as session:
            tool = ToolService(session, session.get(User, actor), get_settings(), web_base="https://avelis.example")
            result = tool.start_analysis(question, request_key="concurrent")
        for callback in tool.after_commit:
            callback()
        return result

    results, rejected = [], []
    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(submit, question) for question in ("检查变化", second_question)]
        for future in futures:
            try:
                results.append(future.result(timeout=20))
            except Invalid as exc:
                rejected.append(exc.message)

    with session_scope() as session:
        run = session.scalars(select(AnalysisRun).where(AnalysisRun.user_id == actor)).one()
        assert run.request_key == "concurrent"
        job = session.scalars(select(Job).where(Job.created_by == actor, Job.kind == "analysis_run")).one()
        assert job.payload["run_id"] == run.id
        preflight.assert_called_once()
        wake.assert_called_once_with(job.id)
        assert {result["run_id"] for result in results} == {run.id}
    if second_question == "检查变化":
        assert rejected == [] and results[0] == results[1]
    else:
        assert len(results) == 1 and rejected == ["该请求键已用于另一组参数，请换一个请求键"]
