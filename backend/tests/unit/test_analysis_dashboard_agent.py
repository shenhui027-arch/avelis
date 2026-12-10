"""看板智能体的收尾、修订和预算，使用内存会话，无需模型。"""

import json
from dataclasses import replace
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from avelis.analysis import agent, tools
from avelis.analysis.tools import AnalysisToolbox, Budget, DashboardCardSpec, DashboardSectionSpec
from tests.unit.test_analysis_toolbox import make_box


def dashboard_box(monkeypatch, *, max_cards=4):
    base = make_box(monkeypatch=monkeypatch)
    base.run.deliverable = "dashboard"
    base.run.deliverable_options = {"max_cards": max_cards}
    budget = Budget.for_deliverable("dashboard", base.run.deliverable_options)
    return AnalysisToolbox(base.session, base.user, base.run, base.catalog, budget)


def section(refs):
    return {
        "title": "甲组",
        "cards": [{"dataset": ref, "presentation": {"components": ["table"]}, "title": f"结果 {ref}"} for ref in refs],
    }


@pytest.mark.parametrize(
    "override",
    [
        {"presentation": {"components": ["text"]}},
        {"size": "wide"},
        {"title": "甲" * 201},
        {"note": "乙" * 501},
    ],
)
def test_card_parameters_reject_invalid_values(override):
    with pytest.raises(ValidationError):
        DashboardCardSpec.model_validate(
            {"dataset": "D1", "title": "甲", "presentation": {"components": ["kpi"]}, **override}
        )


@pytest.mark.parametrize("invalid", [section([]), {**section(["D1"]), "title": "甲" * 81}])
def test_section_parameters_reject_invalid_values(invalid):
    with pytest.raises(ValidationError):
        DashboardSectionSpec.model_validate(invalid)


def test_dashboard_tool_reserve_and_snapshot(monkeypatch):
    report = make_box(monkeypatch=monkeypatch)
    box = dashboard_box(monkeypatch)
    report_tools = {tool.name for tool in report.tools()}
    dashboard_tools = {tool.name for tool in box.tools()}
    assert "submit_report" in report_tools and "submit_dashboard" not in report_tools
    assert "submit_dashboard" in dashboard_tools and "submit_report" not in dashboard_tools

    box.budget.used_tools = box.budget.tool_calls - box.budget.report_reserve
    for name in ["search_metrics", "submit_report"]:
        assert "submit_dashboard" in json.loads(box.dispatch(name, {}))["error"]
    assert box.budget.used_reports == 0
    invalid = {"title": "总览", "sections": [section([])]}
    assert "sections" in json.loads(box.dispatch("submit_dashboard", invalid))["error"]
    assert box.budget.used_reports == 1 and box.dashboard_spec is None
    data = {"title": "总览", "description": "概况", "sections": [section(["D1"])]}
    data["sections"][0]["cards"][0]["presentation"]["chart_kind"] = "unknown-kind"
    assert json.loads(box.dispatch("submit_dashboard", data)) == {"ok": True}
    assert box.budget.used_reports == 2
    assert box.session.added[-1].kind == "note" and box.session.added[-1].tool == "submit_dashboard"
    card = box.dashboard_spec["sections"][0]["cards"][0]
    assert card["presentation"].get("chart_kind") is None and card["size"] == "medium"
    assert box.dashboard_spec["description"] == "概况"
    restored = dashboard_box(monkeypatch)
    restored.restore(box.snapshot(), check_permissions=False)
    assert restored.dashboard_spec == box.dashboard_spec
    assert restored.budget.used_reports == 2


def test_dashboard_adds_query_capacity_to_the_total_budget(monkeypatch):
    settings = replace(tools.get_settings(), analysis_query_limit=20)
    monkeypatch.setattr(tools, "get_settings", lambda: settings)
    report = Budget.for_deliverable("report", None)
    for max_cards in [4, 30]:
        dashboard = Budget.for_deliverable("dashboard", {"max_cards": max_cards})
        expected = max(report.queries, max_cards + 4)
        assert dashboard.queries == expected
        assert dashboard.tool_calls == report.tool_calls + expected - report.queries
        assert dashboard.explore == report.explore


def test_verification_revises_once_then_retains_only_eligible_cards(monkeypatch):
    box = dashboard_box(monkeypatch)
    governed = SimpleNamespace(kind="governed", meta={"intent": {"metric_codes": ["m"]}})
    datasets = {
        "D1": governed,
        "D2": SimpleNamespace(kind="explore", meta={"standard_sql": "SELECT a FROM d.t"}),
        "D3": SimpleNamespace(kind="calc", meta={}),
        "D4": SimpleNamespace(kind="explore", meta={"standard_sql": "SELECT a FROM d.t", "preview": True}),
        "D5": SimpleNamespace(kind="explore", meta={}),
        "D6": governed,
        "D7": governed,
        "D8": governed,
    }
    monkeypatch.setattr(box, "readable_datasets", lambda: datasets)
    config = {"configurable": {"toolbox": box, "model": None}}
    refs = ["D1", "D2", "D3", "D4", "D5", "D9", "D1", "D6", "D7", "D8"]
    args = {"title": "总览", "sections": [section(refs[:5]), section(refs[5:])]}
    assert json.loads(box.dispatch("submit_dashboard", args)) == {"ok": True}
    assert agent.verify({}, config)["phase"] == "revise"
    feedback = agent.revise({}, config)["messages"][-1].content
    for ref in ["D3", "D4", "D5", "D9", "D1", "D8"]:
        assert ref in feedback
    assert json.loads(box.dispatch("submit_dashboard", args)) == {"ok": True}
    assert agent.verify({"revised": True}, config)["phase"] == "done"
    spec = box.dashboard_spec
    assert [card["dataset"] for group in spec["sections"] for card in group["cards"]] == ["D1", "D2", "D6", "D7"]
    skipped = spec["skipped"]
    assert sorted(item["dataset"] for item in skipped) == ["D1", "D3", "D4", "D5", "D8", "D9"]
    assert all(item["reason"] and item["title"] for item in skipped)


def test_verification_requires_at_least_one_eligible_card(monkeypatch):
    box = dashboard_box(monkeypatch)
    args = {"title": "总览", "sections": [section(["D42"])]}
    assert json.loads(box.dispatch("submit_dashboard", args)) == {"ok": True}
    config = {"configurable": {"toolbox": box, "model": None}}
    assert agent.verify({}, config)["phase"] == "revise"
    assert agent.verify({"revised": True}, config)["phase"] == "done"
    assert not any(group["cards"] for group in box.dashboard_spec["sections"])
    assert [item["dataset"] for item in box.dashboard_spec["skipped"]] == ["D42"]


def test_reason_retains_first_submission_if_revision_does_not_submit(monkeypatch):
    box = dashboard_box(monkeypatch)
    dataset = SimpleNamespace(kind="governed", meta={"intent": {"metric_codes": ["m"]}})
    monkeypatch.setattr(box, "readable_datasets", lambda: {"D1": dataset})
    monkeypatch.setattr(box, "record_context_pack", lambda: "D1")
    calls = []

    def act(state, config):
        calls.append(state["revised"])
        if not state["revised"]:
            assert "submit_dashboard" in state["messages"][0].content
            assert "submit_report" not in state["messages"][0].content
            assert "max_cards=4" in state["messages"][1].content
            args = {"title": "总览", "sections": [section(["D1", "D2"])]}
            assert json.loads(box.dispatch("submit_dashboard", args)) == {"ok": True}
        return {"messages": state["messages"], "notes": []}

    monkeypatch.setattr(agent, "act", act)
    config = {"configurable": {"toolbox": box, "model": None}}
    state = agent.initial_state("总览", "2026-01-01", "UTC", None, deliverable="dashboard")
    assert agent.reason(state, config)["phase"] == "done"
    assert calls == [False, True]
    assert [card["dataset"] for card in box.dashboard_spec["sections"][0]["cards"]] == ["D1"]
    assert [item["dataset"] for item in box.dashboard_spec["skipped"]] == ["D2"]


@pytest.mark.parametrize("question_type", ["lookup", "chart"])
def test_graph_routes_dashboard_through_precheck(monkeypatch, question_type):
    calls = []

    def understand(state):
        calls.append("understand")
        return {"phase": "precheck", "scope": {"question_type": question_type}}

    def node(name):
        def record(state):
            calls.append(name)
            return {"phase": name}

        return record

    monkeypatch.setattr(agent, "understand", understand)
    for name in ["precheck", "propose", "checkpoint", "reason", "lookup", "chart_edit"]:
        monkeypatch.setattr(agent, name, node(name))
    state = agent.initial_state("总览", "2026-01-01", "UTC", None, deliverable="dashboard")
    agent.build_graph(None).invoke(state)
    assert calls == ["understand", "precheck", "propose", "checkpoint", "reason"]
