"""MCP 双模式（ADR 0023）：模式开关、设置接口、上下文工具与整次分析委派的契约。"""

import json
from datetime import date
from unittest.mock import Mock

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from avelis import jobs, usage
from avelis.analysis import service as analysis
from avelis.api import mcp_settings
from avelis.api.deps import current_user, get_session
from avelis.db import utcnow
from avelis.governance.errors import Forbidden, GovernanceError, Invalid, NotFound
from avelis.mcp import modes
from avelis.mcp.auth import TOOL_SCOPES
from avelis.mcp.tools import ToolService
from avelis.models import (
    AnalysisRun,
    AppSetting,
    AuditEvent,
    Datasource,
    Experience,
    ExperienceVersion,
    Job,
    User,
    UserRole,
    VerifiedQuery,
)
from tests.unit.test_analysis_hitl_api import api  # noqa: F401  复用等待确认的运行夹具
from tests.unit.test_mcp_tools import toolbox  # noqa: F401  复用离线库与可见/隐藏业务域夹具

# --- 模式开关 -------------------------------------------------------------------------------


def test_every_tool_belongs_to_exactly_one_mode_and_scope():
    assert set(modes.TOOL_MODES) == set(TOOL_SCOPES)
    assert {name for name in modes.WRITE_TOOLS if modes.TOOL_MODES[name] == "context"} == {
        "create_dashboard",
        "add_dashboard_card",
        "update_dashboard",
    }


def test_modes_default_on_and_ignore_malformed_values(toolbox):
    session = toolbox.session
    assert modes.load(session) == {"context": True, "delegation": True}
    session.add(AppSetting(key=modes.MODES_KEY, value={"context": "no", "delegation": False, "extra": True}))
    session.flush()
    assert modes.load(session) == {"context": True, "delegation": False}
    assert "start_analysis" not in modes.enabled_tools(session)
    assert modes.tool_enabled(session, "query_data") and not modes.tool_enabled(session, "unknown_tool")


def test_only_admin_can_change_modes_and_changes_are_audited(toolbox):
    session, user = toolbox.session, toolbox.user
    with pytest.raises(Forbidden):
        modes.update(session, user, {"delegation": False})
    session.add(UserRole(user_id=user.id, role="admin"))
    session.flush()
    for bad in ({"unknown": True}, {"context": "yes"}):
        with pytest.raises(Invalid):
            modes.update(session, user, bad)
    assert modes.update(session, user, {"delegation": False}) == {"context": True, "delegation": False}
    assert modes.update(session, user, {"context": False}) == {"context": False, "delegation": False}
    events = list(session.scalars(select(AuditEvent).where(AuditEvent.action == "mcp.settings.update")))
    assert len(events) == 2 and events[-1].detail["after"] == {"context": False, "delegation": False}


def _settings_client(toolbox):
    app = FastAPI()
    app.include_router(mcp_settings.router)

    @app.exception_handler(GovernanceError)
    async def governance_error(_: Request, exc: GovernanceError):
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})

    app.dependency_overrides[current_user] = lambda: toolbox.user
    app.dependency_overrides[get_session] = lambda: toolbox.session
    return TestClient(app)


def test_settings_api_lists_tools_and_only_admin_can_toggle(toolbox):
    client = _settings_client(toolbox)
    view = client.get("/api/mcp/settings").json()
    assert view["modes"] == {"context": True, "delegation": True} and view["can_edit"] is False
    tools = {tool["name"]: tool for tool in view["tools"]}
    assert set(tools) == set(modes.TOOL_MODES)
    assert tools["start_analysis"] == {
        "name": "start_analysis",
        "mode": "delegation",
        "scope": "analysis:run",
        "read_only": False,
        "enabled": True,
    }
    assert tools["query_data"]["scope"] == "query:execute" and tools["query_data"]["read_only"] is True
    assert client.put("/api/mcp/settings", json={"delegation": False}).status_code == 403
    toolbox.session.add(UserRole(user_id=toolbox.user.id, role="admin"))
    toolbox.session.flush()
    changed = client.put("/api/mcp/settings", json={"delegation": False})
    assert changed.status_code == 200, changed.text
    body = changed.json()
    assert body["modes"] == {"context": True, "delegation": False} and body["can_edit"] is True
    assert all(not tool["enabled"] for tool in body["tools"] if tool["mode"] == "delegation")
    assert client.put("/api/mcp/settings", json={"delegation": "off"}).status_code == 422


# --- 上下文模式 -----------------------------------------------------------------------------


def test_search_assets_returns_only_readable_assets(toolbox):
    tool = toolbox.tool
    names = {row["qualified"] for row in tool.search_assets()}
    assert {"catalog.schema_a.asset", "catalog.schema_a.upstream"} <= names
    assert "catalog.schema_a.hidden_asset" not in names
    hit = tool.search_assets("value_a")
    assert hit and all("value_a" in row["matched_columns"] for row in hit)
    row = hit[0]
    for key in ("id", "qualified", "kind", "datasource", "domain", "comment", "matched_columns"):
        assert key in row
    assert tool.search_assets(domain_id="hidden") == []
    assert "catalog.schema_a.hidden_asset" not in {row["qualified"] for row in tool.search_assets("hidden_asset")}
    for limit in (0, 51):
        with pytest.raises(Invalid):
            tool.search_assets(limit=limit)
    assert len(tool.search_assets(limit=1)) == 1


def test_get_asset_by_id_or_qualified_name_hides_expressions(toolbox):
    tool = toolbox.tool
    by_id = tool.get_asset("asset")
    by_name = tool.get_asset("catalog.schema_a.asset")
    assert by_id["id"] == by_name["id"] == "asset"
    assert [c["name"] for c in by_id["columns"]][:3] == ["value_a", "day_a", "dim_a"]
    assert by_id["columns"][0]["type"] == "numeric" and by_id["columns_truncated"] is False
    assert [m["code"] for m in by_id["metrics"]] == ["metric_a"]
    assert "SUM(" not in json.dumps(by_id, ensure_ascii=False)
    for missing in ("hidden_asset", "catalog.schema_a.hidden_asset", "nope", "catalog.schema_a.nope"):
        with pytest.raises(NotFound):
            tool.get_asset(missing)


def _vqr(session, vqr_id, *, domain="visible", status="approved", codes=None, question="渠道甲的月度汇总"):
    session.add(
        VerifiedQuery(
            id=vqr_id,
            domain_id=domain,
            title=vqr_id,
            question=question,
            sql_text="SELECT 1",
            dialect="postgres",
            metric_codes=codes or [],
            notes="来源：报表甲",
            status=status,
            created_by="reader",
            approved_at=utcnow() if status == "approved" else None,
        )
    )


def test_search_verified_queries_only_returns_approved_and_fully_visible(toolbox):
    session = toolbox.session
    _vqr(session, "ok")
    _vqr(session, "draft", status="draft")
    _vqr(session, "hidden_domain", domain="hidden")
    _vqr(session, "hidden_metric", codes=["metric_b"])
    _vqr(session, "with_metric", codes=["metric_a"], question="另一个问题")
    session.flush()
    rows = toolbox.tool.search_verified_queries()
    assert {row["id"] for row in rows} == {"ok", "with_metric"}
    assert {row["id"] for row in toolbox.tool.search_verified_queries(metric="metric_a")} == {"with_metric"}
    assert [row["id"] for row in toolbox.tool.search_verified_queries("渠道甲")][0] == "ok"
    row = next(row for row in rows if row["id"] == "ok")
    assert row["sql"] == "SELECT 1" and row["dialect"] == "postgres" and row["domain"]["id"] == "visible"
    assert "review_note" not in row and "reviewed_by" not in row
    with pytest.raises(Invalid):
        toolbox.tool.search_verified_queries(limit=0)


def _experience(session, exp_id, *, owner="reader", scope="personal", domain=None, review="none", refs=None):
    session.add(
        Experience(
            id=exp_id,
            owner_id=owner,
            scope=scope,
            domain_id=domain,
            review_status=review,
            current_version=1,
            status="active",
        )
    )
    session.add(
        ExperienceVersion(
            id=exp_id + "-v1",
            experience_id=exp_id,
            version=1,
            kind="rule",
            content=f"经验 {exp_id}：按 dim_a 汇总",
            refs=refs if refs is not None else [{"object_type": "metric", "object_id": "metric"}],
            source={"run_id": "r1", "user_text": "原话"},
            confirmed_by=owner,
        )
    )


def test_search_experiences_follows_recall_visibility(toolbox):
    session = toolbox.session
    session.add(User(id="other", username="other", display_name="用户乙", password_hash="unused"))
    _experience(session, "mine")
    _experience(session, "others_personal", owner="other")
    _experience(session, "domain_ok", owner="other", scope="domain", domain="visible", review="approved")
    _experience(session, "domain_pending", owner="other", scope="domain", domain="visible", review="pending")
    _experience(session, "domain_hidden", owner="other", scope="domain", domain="hidden", review="approved")
    _experience(session, "hidden_ref", refs=[{"object_type": "metric", "object_id": "hidden_metric"}])
    session.flush()
    found = {row["id"] for row in toolbox.tool.search_experiences("dim_a")}
    assert found == {"mine", "domain_ok"}
    assert {row["id"] for row in toolbox.tool.search_experiences(metric="metric_a")} == {"mine", "domain_ok"}
    row = next(row for row in toolbox.tool.search_experiences("dim_a") if row["id"] == "mine")
    assert row["scope"] == "personal" and row["content"].startswith("经验 mine") and row["version_no"] == 1
    assert "原话" not in json.dumps(row, ensure_ascii=False)


def test_query_data_validates_arguments(toolbox):
    for kwargs in (
        {"sql": "", "purpose": "目的"},
        {"sql": "SELECT 1", "purpose": ""},
        {"sql": "SELECT 1", "purpose": "目的", "max_rows": 0},
        {"sql": "SELECT 1", "purpose": "目的", "max_rows": 201},
        {"sql": "S" * 20001, "purpose": "目的"},
    ):
        with pytest.raises(Invalid):
            toolbox.tool.query_data(**kwargs)


def test_query_data_rejection_is_a_result_and_is_audited_without_reaching_the_database(toolbox, monkeypatch):
    session = toolbox.session
    session.get(Datasource, "ds").allow_exploration = True
    session.flush()
    result = toolbox.tool.query_data("DELETE FROM catalog.schema_a.asset", "清理")
    assert result["status"] == "rejected" and result["sent_to_database"] is False
    assert result["message"]
    events = list(session.scalars(select(AuditEvent).where(AuditEvent.action == "analysis.explore")))
    assert len(events) == 1
    assert events[0].object_type == "mcp_tool" and events[0].detail["channel"] == "mcp"
    assert events[0].detail["run_id"] is None
    assert not toolbox.calls


def test_query_data_only_validates_when_results_may_not_leave(toolbox, monkeypatch):
    from avelis.engines import base as engine_base

    session = toolbox.session
    session.get(Datasource, "ds").allow_exploration = True
    session.get(AppSetting, "model_policy").value = {"send_results": False, "send_code": True}
    session.flush()

    def no_connection(*args, **kwargs):
        raise AssertionError("数据外发关闭时不应建立业务连接")

    monkeypatch.setattr("avelis.engines.query_connector", no_connection, raising=False)
    monkeypatch.setattr(engine_base, "QUERY", engine_base.QUERY)
    result = toolbox.tool.query_data("SELECT b.dim_a FROM catalog.schema_a.asset AS b", "看取值")
    assert result["status"] in ("validated", "rejected"), result
    if result["status"] == "validated":
        assert result["data_returned"] is False and "rows" not in result and result["sql"]


# --- 整次分析委派 ---------------------------------------------------------------------------


def _delegate(api_fixture, **policy):
    from avelis.config import get_settings

    _, session, user, run, queued, wakes = api_fixture
    session.store[(AppSetting, "model_policy")] = AppSetting(
        key="model_policy", value={"send_results": True, "send_code": True, **policy}
    )
    service = ToolService(session, user, get_settings(), web_base="https://avelis.example")
    return service, session, user, run, queued, wakes


def test_get_analysis_returns_pending_items_and_link(api):  # noqa: F811
    tool, _, _, run, _, _ = _delegate(api)
    view = tool.get_analysis(run.id)
    assert view["status"] == "waiting" and view["run_id"] == run.id
    assert view["web_url"] == f"https://avelis.example/analysis/runs/{run.id}"
    pending = view["pending"]
    assert pending["kind"] == "assumptions" and pending["how_to_answer"]
    assert [item["item_id"] for item in pending["items"]] == ["P1"]
    assert pending["items"][0]["text"]
    assert view["report_markdown"] is None
    assert "ref_origins" not in json.dumps(view, ensure_ascii=False)
    for wait in (-1, 21):
        with pytest.raises(Invalid):
            tool.get_analysis(run.id, wait_seconds=wait)


def test_get_analysis_hides_other_users_runs(api):  # noqa: F811
    tool, _, _, run, _, _ = _delegate(api)
    run.user_id = "someone-else"
    with pytest.raises(NotFound):
        tool.get_analysis(run.id)


def test_answer_analysis_resumes_once_and_wakes_only_after_commit(api):  # noqa: F811
    from avelis.governance.errors import Conflict

    tool, _, _, run, queued, wakes = _delegate(api)
    result = tool.answer_analysis(run.id, decisions=[{"item_id": "P1", "decision": "confirmed"}], supplement="补充")
    assert result["status"] == "queued" and result["run_id"] == run.id
    assert len(queued) == 1 and wakes == []
    for callback in tool.after_commit:
        callback()
    assert wakes == ["job-resume"]
    with pytest.raises(Conflict):
        tool.answer_analysis(run.id, decisions=[{"item_id": "P1", "decision": "confirmed"}])


def test_cancel_analysis_stops_a_waiting_run(api):  # noqa: F811
    tool, _, _, run, _, _ = _delegate(api)
    result = tool.cancel_analysis(run.id)
    assert result["status"] == "stopped" and run.status == "stopped"
    assert result["web_url"].endswith(f"/analysis/runs/{run.id}")


def test_start_analysis_creates_an_mcp_run_and_defers_the_wake(api, monkeypatch):  # noqa: F811
    tool, session, _, _, queued, wakes = _delegate(api)
    for kwargs in (
        {"question": " "},
        {"question": "检查变化", "start_date": "2026-01-01"},
        {"question": "检查变化", "compare_start": "2026-01-01", "compare_end": "2026-01-31"},
        {"question": "检查变化", "provider_id": "p"},
    ):
        with pytest.raises(Invalid):
            tool.start_analysis(**kwargs)
    assert queued == []
    result = tool.start_analysis(
        "检查指标变化", start_date=date(2026, 1, 1), end_date=date(2026, 1, 31), confirmation_mode="always"
    )
    run = next(obj for obj in session.added if getattr(obj, "id", None) == result["run_id"])
    assert run.trigger == "mcp" and run.confirmation_mode == "always"
    assert run.window["kind"] == "fixed" and run.window["start"] == "2026-01-01"
    assert result["status"] == "queued" and result["web_url"].endswith(result["run_id"])
    assert len(queued) == 1 and wakes == []
    for callback in tool.after_commit:
        callback()
    assert len(wakes) == 1


@pytest.fixture
def submit_analysis(toolbox, monkeypatch):
    preflight, wake = Mock(), Mock()
    monkeypatch.setattr(usage, "enforce_llm_preflight", preflight)
    monkeypatch.setattr(jobs, "_wake", wake)
    monkeypatch.setattr(analysis, "warm_up", lambda: None)
    monkeypatch.setattr(analysis, "require_analysis_model", Mock())
    monkeypatch.setattr(analysis, "get_settings", lambda: toolbox.settings)

    def submit(question, *, user_id=toolbox.user.id, **arguments):
        # 每次调用独立创建会话和回调列表，和 MCP 工具入口的提交顺序一致。
        with Session(toolbox.session.get_bind()) as session:
            tool = ToolService(session, session.get(User, user_id), toolbox.settings, web_base="https://avelis.example")
            view = tool.start_analysis(question, **arguments)
            session.commit()
        for callback in tool.after_commit:
            callback()
        return view

    return submit, preflight, wake


def test_start_analysis_replays_committed_run_after_lost_response(toolbox, submit_analysis, monkeypatch):
    submit, preflight, wake = submit_analysis
    monkeypatch.setattr(
        analysis.skill_service, "enabled_catalog", lambda session, user, *, names: [{"name": name} for name in names]
    )
    key = "A._:-9".ljust(128, "x")
    # 提交已经成功，但调用方没有拿到返回值。数据库里的状态在重试前已经改变。
    submit("  检查指标变化  ", request_key=f" {key}\t", skills=["b", "a", "b"])
    session = toolbox.session
    run = session.scalars(select(AnalysisRun)).one()
    assert run.request_key == key and len(run.request_fingerprint) == 64
    run.status = "succeeded"
    session.commit()
    preflight.assert_called_once()
    wake.assert_called_once()
    preflight.side_effect = AssertionError("重试不应再次预检")
    wake.side_effect = AssertionError("重试不应再次唤醒")
    retry = submit("检查指标变化", request_key=key, skills=["a", "b"])
    assert retry == {
        "run_id": run.id,
        "status": "succeeded",
        "web_url": f"https://avelis.example/analysis/runs/{run.id}",
        "next_poll_seconds": None,
    }
    assert session.scalars(select(AnalysisRun.id)).one() == run.id
    job = session.scalars(select(Job).where(Job.kind == "analysis_run")).one()
    assert job.payload["run_id"] == run.id
    wake.assert_called_once_with(job.id)


def test_start_analysis_rejects_changed_arguments(submit_analysis, monkeypatch):
    submit, preflight, wake = submit_analysis
    monkeypatch.setattr(
        analysis.modelcfg, "analysis_model_choice", lambda session, model, effort: {**model, "reasoning_effort": effort}
    )
    arguments = {
        "question": "检查变化",
        "request_key": "jan",
        "start_date": date(2026, 1, 1),
        "end_date": date(2026, 1, 31),
        "compare_start": date(2025, 12, 1),
        "compare_end": date(2025, 12, 31),
        "provider_id": "p1",
        "model_id": "m1",
        "reasoning_effort": "low",
    }
    submit(**arguments)
    for change in (
        {"question": "检查收入"},
        {"start_date": date(2026, 1, 2)},
        {"end_date": date(2026, 1, 30)},
        {"compare_start": date(2025, 12, 2)},
        {"compare_end": date(2025, 12, 30)},
        {"confirmation_mode": "always"},
        {"provider_id": "p2"},
        {"model_id": "m2"},
        {"reasoning_effort": "high"},
        {"skills": ["another"]},
    ):
        with pytest.raises(Invalid, match="该请求键已用于另一组参数"):
            submit(**(arguments | change))
    preflight.assert_called_once()
    wake.assert_called_once()


def test_start_analysis_scopes_keys_to_each_user_and_allows_unkeyed_calls(toolbox, submit_analysis):
    submit, preflight, wake = submit_analysis
    session = toolbox.session
    session.add(User(id="other", username="other", display_name="用户乙", password_hash="unused"))
    session.add(UserRole(user_id="other", role="analyst"))
    session.commit()
    question = "检查指标变化"
    runs = [
        submit(question, request_key="key-1"),
        submit(question, request_key="key-2"),
        submit(question, request_key="key-1", user_id="other"),
        submit(question),
        submit(question),
    ]
    ids = {run["run_id"] for run in runs}
    assert len(ids) == 5 and ids == set(session.scalars(select(AnalysisRun.id)))
    assert set(session.scalars(select(AnalysisRun.id).where(AnalysisRun.request_fingerprint.is_(None)))) == {
        runs[3]["run_id"],
        runs[4]["run_id"],
    }
    assert preflight.call_count == wake.call_count == 5


@pytest.mark.parametrize("key", ["", "  ", "a" * 129, "a b", "中文"])
def test_start_analysis_rejects_invalid_request_keys(api, key):
    tool, _, _, _, queued, wakes = _delegate(api)
    with pytest.raises(Invalid, match="请求键须为 1 到 128 个字符"):
        tool.start_analysis("检查变化", request_key=key)
    assert queued == wakes == tool.after_commit == []


def test_start_analysis_quota_failure_releases_request_key(toolbox, submit_analysis):
    submit, preflight, wake = submit_analysis
    preflight.side_effect = HTTPException(429)
    with pytest.raises(HTTPException) as error:
        submit("检查变化", request_key="retry")
    assert error.value.status_code == 429
    session = toolbox.session
    assert session.scalar(select(AnalysisRun.id)) is None
    assert session.scalar(select(Job.id)) is None
    assert session.scalar(select(AuditEvent.id).where(AuditEvent.action == "analysis.create")) is None
    wake.assert_not_called()

    preflight.side_effect = None
    result = submit("检查变化", request_key="retry")
    assert session.scalars(select(AnalysisRun.id)).one() == result["run_id"]
    wake.assert_called_once()
