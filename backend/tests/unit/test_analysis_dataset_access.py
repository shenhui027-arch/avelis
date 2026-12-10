"""历史数据集撤权：真实 SQLite、来源闭包与 HTTP 读取，不连接外部服务。"""

import json
from copy import deepcopy

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from sqlalchemy import JSON, MetaData, create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from avelis.analysis import agent, service
from avelis.analysis.dataset_access import can_read_dataset, require_dataset_access
from avelis.analysis.dataset_projection import RESTRICTED_TEXT
from avelis.analysis.tools import AnalysisToolbox, Budget
from avelis.analysis.verify import ground_report
from avelis.api import analysis
from avelis.api.deps import current_user, get_session
from avelis.ask.service import Catalog
from avelis.db import Base
from avelis.governance.errors import Forbidden, GovernanceError
from avelis.models import (
    AnalysisDataset,
    AnalysisRun,
    AnalysisStep,
    Answer,
    Asset,
    Datasource,
    Domain,
    DomainMember,
    IdentityLink,
    LineageEdge,
    Metric,
    MetricVersion,
    User,
    UserRole,
)


@pytest.fixture
def dataset_db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    metadata = MetaData()
    for source in Base.metadata.tables.values():
        table = source.to_metadata(metadata)
        for column in table.columns:
            if isinstance(column.type, JSONB):
                column.type = JSON()
    metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as session:
        user = User(id="reader", username="reader", display_name="阅读者", password_hash="unused")
        session.add_all(
            [
                user,
                UserRole(user_id=user.id, role="analyst"),
                Domain(id="visible", code="visible", name="可见域", owner_id=user.id),
                Domain(id="hidden", code="hidden", name="其他域", owner_id=user.id),
                DomainMember(domain_id="visible", user_id=user.id, role="viewer"),
                Datasource(id="source", name="source", kind="fake", host="offline", port=1),
            ]
        )
        asset = Asset(
            id="asset",
            datasource_id="source",
            kind="table",
            catalog_name="local",
            db_name="data",
            name="facts",
            domain_id="visible",
        )
        metric = Metric(id="metric", code="m", name="指标", domain_id="visible", owner_id=user.id, created_by=user.id)
        version = MetricVersion(
            id="version",
            metric_id=metric.id,
            version_no=1,
            status="published",
            kind="base",
            base_asset_id=asset.id,
            description="测试口径",
            expression="SUM(value)",
            time_column="day",
            timezone="Asia/Shanghai",
            created_by=user.id,
        )
        run = AnalysisRun(
            id="run",
            user_id=user.id,
            question="查看数据",
            trigger="manual",
            status="succeeded",
            window={"start": "2026-01-01", "end": "2026-01-31"},
            model_adapter="offline",
        )
        dataset = AnalysisDataset(
            id="dataset",
            run_id=run.id,
            seq=1,
            kind="governed",
            title="指标数据",
            columns=["value"],
            rows=[[7], [9]],
            meta={"metric_version_ids": [version.id]},
        )
        session.add_all([asset, metric, version, run, dataset])
        session.commit()
        yield session, user, run, dataset, asset, metric, version
    engine.dispose()


@pytest.mark.parametrize("choice", ["layout", "none", "wrong_tool", "invalid_layout"])
def test_lookup_model_chooses_show_ui_from_metadata_only_and_reuses_answer(dataset_db, choice):
    from avelis.analysis import conversation_context

    session, user, run, previous, _, _, version = dataset_db
    toolbox = AnalysisToolbox(session, user, run, Catalog([], {}), Budget())
    toolbox._datasets["D1"] = previous
    result = {
        "columns": ["region", "指标", "指标·占比"],
        "rows": [["private-member-east", 9001, "0.9000"], ["private-member-west", 1000, "0.1000"]],
        "column_roles": {
            "region": {"role": "dimension"},
            "指标": {"role": "measure"},
            "指标·占比": {"role": "measure", "label": "指标"},
        },
        "units": {"指标": {"kind": "level", "unit": "元", "additive": True}, "指标·占比": {"kind": "share"}},
    }
    answer = Answer(
        asked_by=user.id,
        status="answered",
        question="各地区销售额占比是多少？",
        model_adapter="test",
        intent={"metric_codes": ["m"], "group_by": ["region"], "share_by": ["region"]},
        metric_version_ids=[version.id],
        result=result,
    )
    session.add(answer)
    session.flush()

    class Model:
        def bind_tools(self, tools):
            assert [t.name for t in tools] == ["show_ui"]
            return self

        def invoke(self, messages):
            context = json.loads(messages[-1].content)
            assert context["dataset"] == "D2" and context["question"] == answer.question
            assert set(context) == {"question", "dataset", "columns", "chart_kinds", "components"}
            assert "private-member" not in str(messages) and "9001" not in str(messages)
            assert "ranking" in context["components"]
            assert context["columns"]["指标·占比"]["label"] == "指标·占比"
            assert "pie" in context["chart_kinds"]
            if choice == "none":
                return AIMessage(content="普通回答足够。")
            if choice == "wrong_tool":
                return AIMessage(content="", tool_calls=[{"name": "query_metric", "args": {}, "id": "wrong-tool"}])
            if choice == "invalid_layout":
                return AIMessage(
                    content="",
                    tool_calls=[
                        {"name": "show_ui", "args": {"dataset": "D2", "components": ["bogus"]}, "id": "invalid-layout"}
                    ],
                )
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "show_ui",
                        "args": {"dataset": "D2", "components": ["ranking", "table"]},
                        "id": "lookup-layout",
                    }
                ],
            )

    agent._offer_lookup_ui(toolbox, Model(), answer)
    assert toolbox.budget.used_queries == 0 and toolbox.budget.used_tools == int(choice != "none")
    if choice != "layout":
        assert set(toolbox.datasets()) == {"D1"}
        tool_steps = session.query(AnalysisStep).filter_by(run_id=run.id, kind="tool").all()
        assert [(s.tool, s.status) for s in tool_steps] == {
            "none": [],
            "wrong_tool": [("query_metric", "denied")],
            "invalid_layout": [("show_ui", "denied")],
        }[choice]
        return
    run.report = {"kind": "lookup", "answer_id": answer.id}
    session.commit()
    view = service.run_view(session, run, user=user)
    rendered = next(s for s in view["steps"] if s["tool"] == "show_ui")
    assert rendered["dataset"] == "D2" and "a2ui" not in view["answer"]
    tree = rendered["output"]["ui"][0]["createSurface"]["components"]
    assert tree[0]["children"] == [
        "lookupMeta",
        "ranking",
        "table",
        "lookupNarrative",
        "lookupEvidence",
        "lookupActions",
    ]
    assert [node["component"] for node in tree[1:]] == [
        "LookupMeta",
        "DatasetRanking",
        "DatasetTable",
        "LookupNarrative",
        "LookupEvidence",
        "LookupActions",
    ]
    assert next(d for d in view["datasets"] if d["ref"] == "D2")["rows"] == result["rows"]
    assert json.loads(toolbox.dispatch("show_ui", {"dataset": "D2", "components": ["table"]}))["ok"]
    replaced = [s for s in service.run_view(session, run, user=user)["steps"] if s["tool"] == "show_ui"]
    assert [s["status"] for s in replaced] == ["ok", "ok"]
    assert "ui" not in replaced[0]["output"]
    assert replaced[1]["output"]["ui"][0]["createSurface"]["components"][0]["children"] == [
        "lookupMeta",
        "table",
        "lookupNarrative",
        "lookupEvidence",
        "lookupActions",
    ]
    child = AnalysisRun(user_id=user.id, question="调整一下", trigger="manual", status="running")
    session.add(child)
    session.flush()
    conversation_context._copy_datasets(session, user, run, child)
    copies = conversation_context._datasets(session, child.id)
    assert len([d for d in copies.values() if d.answer_id == answer.id]) == 1
    assert conversation_context._chart_targets(session, user, run, copies)[0]["dataset"] == "D2"


def test_show_ui_model_retry_finish_and_replay_after_revocation(dataset_db):
    session, user, run, dataset, asset, _, _ = dataset_db
    dataset.columns = ["region", "value"]
    dataset.rows = [["East", 7], ["West", 9]]
    dataset.meta = {
        **dataset.meta,
        "intent": {"group_by": ["region"]},
        "units": {"value": {"kind": "level", "unit": "元", "additive": True}},
    }
    session.commit()
    toolbox = AnalysisToolbox(session, user, run, Catalog([], {}), Budget())
    toolbox._datasets["D1"] = dataset
    layout = {"dataset": "D1", "components": ["chart", "ranking", "compare", "table"]}

    class Model:
        def bind_tools(self, tools):
            assert "show_ui" in {tool.name for tool in tools}
            return self

        def invoke(self, messages):
            if not messages:
                name, args = "show_ui", {**layout, "chart_kind": "unsupported"}
            elif messages[-1].tool_call_id == "call-0":
                assert "pie" in json.loads(messages[-1].content)["error"]
                name, args = "show_ui", {**layout, "chart_kind": "pie"}
            else:
                assert json.loads(messages[-1].content) == {"ok": True, "dataset": "D1"}
                name, args = (
                    "submit_report",
                    {
                        "title": "指标",
                        "summary": "分组情况见卡片",
                        "claims": [],
                        "conclusion": "insufficient_evidence",
                    },
                )
            return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"call-{len(messages)}"}])

    state = {"messages": []}
    for _ in range(3):
        state["messages"].extend(agent._round(state, toolbox, Model()))
    assert toolbox.report and toolbox.budget.used_queries == 0
    run.report = toolbox.report
    session.commit()
    session.expire_all()
    view = service.run_view(session, run, user=user)
    failed, rendered = [step for step in view["steps"] if step["tool"] == "show_ui"]
    assert failed["status"] == "error" and "ui" not in failed["output"]
    assert rendered["status"] == "ok" and rendered["dataset"] == rendered["output"]["dataset"] == "D1"
    (message,) = rendered["output"]["ui"]
    assert message["version"] == "1.0"
    surface = message["createSurface"]
    assert surface["surfaceId"] == f"analysis-ui-{rendered['seq']}" and surface["catalogId"] == "avelis:analysis:v1"
    root, chart, ranking, compare, table = surface["components"]
    assert root == {"id": "root", "component": "AnalysisColumn", "children": layout["components"]}
    assert chart == {"id": "chart", "component": "DatasetChart", "kind": "pie"}
    assert [item["component"] for item in (ranking, compare, table)] == [
        "DatasetRanking",
        "DatasetCompare",
        "DatasetTable",
    ]
    (data,) = view["datasets"]
    assert data["rows"] == [["East", 7], ["West", 9]]
    assert any(chart["kind"] == "pie" for chart in data["charts"])

    asset.domain_id = "hidden"
    session.commit()
    revoked = service.run_view(session, run, user=user)
    assert revoked["datasets"][0]["rows"] == []
    assert next(step for step in revoked["steps"] if step["seq"] == rendered["seq"])["output"] == {
        "rows": [],
        "restricted": True,
    }
    assert json.loads(toolbox.dispatch("show_ui", layout))["status"] == "denied"


def test_show_ui_only_accepts_referenced_data_and_compatible_components(dataset_db):
    session, user, run, dataset, *_ = dataset_db
    dataset.rows = [[17]]
    dataset.meta = {**dataset.meta, "units": {"value": {"kind": "level"}}}
    session.commit()
    toolbox = AnalysisToolbox(session, user, run, Catalog([], {}), Budget())
    toolbox._datasets["D1"] = dataset
    for args in (
        {"dataset": "D2", "components": ["table"]},
        {"dataset": "D1", "components": ["table"], "rows": [[99]]},
        {"dataset": "D1", "components": ["ranking", "compare"]},
    ):
        assert "error" in json.loads(toolbox.dispatch("show_ui", args))
    assert json.loads(toolbox.dispatch("show_ui", {"dataset": "D1", "components": ["kpi", "table"]}))["ok"]
    view = service.run_view(session, run, user=user)
    layouts = [step["output"]["ui"] for step in view["steps"] if "ui" in step["output"]]
    assert len(layouts) == 1
    assert [c["component"] for c in layouts[0][0]["createSurface"]["components"]] == [
        "AnalysisColumn",
        "DatasetKpi",
        "DatasetTable",
    ]
    assert toolbox.budget.used_queries == 0


def test_show_ui_stream_includes_readable_preview_and_its_derived_dataset(dataset_db):
    session, user, run, sample, asset, *_ = dataset_db
    sample.kind = "explore"
    sample.meta = {"preview": True, "tables": [{"asset_id": asset.id}]}
    toolbox = AnalysisToolbox(session, user, run, Catalog([], {}), Budget())
    toolbox._datasets["D1"] = sample
    derived = toolbox._dataset("calc", "汇总预览", ["total"], [[16]], inputs=["D1"])
    for ref in ("D1", f"D{derived.seq}"):
        assert json.loads(toolbox.dispatch("show_ui", {"dataset": ref, "components": ["table"]}))["ok"]
    session.commit()

    app = FastAPI()
    app.include_router(analysis.router)
    app.dependency_overrides[current_user] = lambda: user
    app.dependency_overrides[get_session] = lambda: session

    def streamed_steps(client):
        response = client.get(f"/api/analysis/runs/{run.id}/stream")
        assert response.status_code == 200
        return [
            json.loads(frame.split("data: ", 1)[1]) for frame in response.text.split("\n\n") if "event: step\n" in frame
        ]

    with TestClient(app) as client:
        source, calc = streamed_steps(client)
        assert source["dataset"]["ref"] == source["step"]["dataset"] == "D1"
        assert source["dataset"]["rows"] == [[7], [9]] and source["step"]["output"]["preview"]
        assert calc["dataset"]["ref"] == calc["step"]["dataset"] == "D2"
        assert calc["dataset"]["rows"] == [[16]] and calc["step"]["output"]["preview"]
        asset.domain_id = "hidden"
        session.commit()
        for event in streamed_steps(client):
            assert "dataset" not in event
            assert event["step"]["output"] == {"restricted": True, "rows": []}


@pytest.mark.parametrize("revoked", ["asset", "metric", "membership"])
def test_revocation_restricts_governed_calc_run_and_step_rows(dataset_db, revoked):
    session, user, run, dataset, asset, metric, _ = dataset_db
    calc = AnalysisDataset(
        id="calc",
        run_id=run.id,
        seq=2,
        kind="calc",
        title="计算结果",
        inputs=["D1"],
        columns=["value"],
        rows=[[16]],
        meta={"closure": ["D1"], "summary": {"total": 16}},
    )
    dataset.meta = {**dataset.meta, "sql": "SELECT value FROM local.data.facts"}
    step = AnalysisStep(
        run_id=run.id,
        seq=1,
        kind="tool",
        tool="query_metric",
        status="ok",
        dataset_id=dataset.id,
        args={"sql": dataset.meta["sql"]},
        output={"dataset": "D1", "columns": dataset.columns, "rows": dataset.rows, "summary": {"total": 16}},
    )
    session.add_all([calc, step])
    session.commit()
    assert can_read_dataset(session, user, dataset)
    assert can_read_dataset(session, user, calc)
    if revoked == "membership":
        session.query(DomainMember).filter_by(user_id=user.id).delete()
    else:
        (asset if revoked == "asset" else metric).domain_id = "hidden"
    session.commit()

    with pytest.raises(Forbidden, match="你已没有该数据的访问权限"):
        require_dataset_access(session, user, dataset)
    view = service.run_view(session, run, user=user)
    assert all(d["restricted"] and d["rows"] == [] for d in view["datasets"])
    assert all(d["summary"] is None and d["sql"] is None for d in view["datasets"])
    assert view["steps"][0]["output"] == {"rows": [], "restricted": True}
    assert "sql" not in view["steps"][0]["args"]
    assert service.run_view(session, run)["datasets"][0]["rows"] == [[7], [9]]


@pytest.mark.parametrize("stored", ["parts", "segments", "both"])
def test_legacy_title_dependencies_restrict_list_and_full_views(dataset_db, stored):
    session, user, run, _, asset, _, _ = dataset_db
    report, verification = ground_report(
        {
            "title": ["成员：", {"dataset": "D1", "label": "member"}, "；数值：", {"dataset": "D1", "column": "value"}],
        },
        {"D1": {"columns": ["member", "value"], "rows": [{"member": "受限成员甲", "value": 7654321}]}},
        {},
    )
    title = report["fields"]["title"]
    assert "refs" not in title  # 已保存的旧字段只有 parts / segments。
    if stored != "both":
        title.pop("segments" if stored == "parts" else "parts")
    original = deepcopy(report)
    run.report, run.verification = report, verification
    session.commit()
    for full in (False, True):
        assert service.run_view(session, run, full=full, user=user)["title"] == report["title"]

    asset.domain_id = "hidden"
    session.commit()
    for full in (False, True):
        projected = service.run_view(session, run, full=full, user=user)["title"]
        assert RESTRICTED_TEXT in projected
        assert "受限成员甲" not in projected
        assert "7654321" not in projected and "7,654,321" not in projected
    assert run.report == original


def test_revocation_hides_model_and_unattributed_outputs_but_keeps_interjections(dataset_db):
    session, user, run, dataset, asset, _, _ = dataset_db
    visible = AnalysisDataset(
        id="visible-dataset",
        run_id=run.id,
        seq=2,
        kind="context",
        title="可见数据",
        columns=["value"],
        rows=[[4321]],
        meta={"asset_ids": ["visible-asset"]},
    )
    visible_asset = Asset(
        id="visible-asset",
        datasource_id="source",
        kind="table",
        catalog_name="local",
        db_name="data",
        name="visible_facts",
        domain_id="visible",
    )
    model_output = {"text": "模型复述 7654321", "thinking": "推理包含受限成员甲", "input_tokens": 100}
    interjection = {"text": "用户自己写的 7654321", "messages": [{"id": "message", "text": "受限成员甲"}]}
    specs = [
        ("model", "model", None, model_output),
        ("plan", "understand", None, {"text": "范围 7654321"}),
        ("note", "submit_report", None, {"thinking": "结论 7654321"}),
        ("tool", "query_metric", dataset.id, {"rows": [[7654321]], "summary": {"total": 7654321}}),
        ("tool", "query_sql", None, {"preview": [[7654321]]}),
        ("tool", "query_sql", "missing-dataset", {"rows": [[7654321]]}),
        ("tool", "query_sql", visible.id, {"rows": [[4321]]}),
        ("user", "message", None, interjection),
    ]
    steps = [
        AnalysisStep(
            run_id=run.id, seq=i, kind=kind, tool=tool, dataset_id=dataset_id, status="ok", args={}, output=output
        )
        for i, (kind, tool, dataset_id, output) in enumerate(specs, 1)
    ]
    session.add_all([visible_asset, visible, *steps])
    session.commit()
    assert [s["output"] for s in service.run_view(session, run, user=user)["steps"]] == [s.output for s in steps]

    asset.domain_id = "hidden"
    session.commit()
    outputs = [s["output"] for s in service.run_view(session, run, user=user)["steps"]]
    assert outputs[:3] == [{"restricted": True}] * 3
    assert outputs[3:6] == [{"rows": [], "restricted": True}] * 3
    assert outputs[6] == {"rows": [[4321]]}
    assert outputs[7] == interjection
    assert steps[0].output == model_output  # 读取投影不改写保存的模型原文。
    assert service.run_view(session, run)["steps"][0]["output"] == model_output


@pytest.mark.parametrize(
    "kind,association",
    [
        ("tool", "restricted"),
        ("tool", "readable"),
        ("tool", None),
        ("model", None),
        ("plan", None),
        ("note", None),
        ("context", None),
        ("user", None),
    ],
)
def test_revocation_projects_all_step_args_and_reasons(dataset_db, kind, association):
    session, user, run, dataset, asset, _, _ = dataset_db
    visible_asset = Asset(
        id="visible-asset",
        datasource_id="source",
        kind="table",
        catalog_name="local",
        db_name="data",
        name="visible_facts",
        domain_id="visible",
    )
    visible = AnalysisDataset(
        id="visible-dataset",
        run_id=run.id,
        seq=2,
        kind="context",
        title="可见数据",
        columns=["value"],
        rows=[[4321]],
        meta={"asset_ids": [visible_asset.id]},
    )
    args = {
        "metric_codes": ["m"],
        "metric_code": "m",
        "code": "m",
        "start_date": "2026-01-01",
        "end_date": "2026-01-31",
        "compare_start": "2025-12-01",
        "compare_end": "2025-12-31",
        "dataset": "D1",
        "ref": "D2",
        "window": {"start": "2026-01-01", "end": "2026-01-31", "member": "受限成员甲"},
        "filters": [{"dimension": "member", "op": "eq", "values": ["受限成员甲"]}],
        "purpose": "分析受限成员甲的 7654321",
        "question": "受限成员甲为何变化",
        "sql": "SELECT * FROM facts WHERE member = '受限成员甲'",
        "match": {"member": "受限成员甲"},
        "label": "受限成员甲",
        "unknown": {"value": 7654321},
    }
    reason = "受限成员甲贡献 7654321，继续查询"
    step = AnalysisStep(
        run_id=run.id,
        seq=1,
        kind=kind,
        tool="query_metric",
        status="ok",
        dataset_id={"restricted": dataset.id, "readable": visible.id}.get(association),
        args=deepcopy(args),
        reason=reason,
        output={},
    )
    session.add_all([visible_asset, visible, step])
    session.commit()
    full_step = service.run_view(session, run, user=user)["steps"][0]
    assert full_step["args"] == args and full_step["reason"] == reason

    asset.domain_id = "hidden"
    session.commit()
    projected = service.run_view(session, run, user=user)["steps"][0]
    if kind == "user":
        assert projected == full_step
    else:
        assert projected["tool"] == "query_metric"
        assert projected["args"] == {
            key: value
            for key, value in args.items()
            if key
            in {
                "metric_codes",
                "metric_code",
                "code",
                "start_date",
                "end_date",
                "compare_start",
                "compare_end",
                "dataset",
                "ref",
            }
        } | {"window": {"start": "2026-01-01", "end": "2026-01-31"}}
        assert projected["reason"] is None
        assert "受限成员甲" not in str(projected["args"])
        assert "7654321" not in str(projected["args"])
    assert step.args == args and step.reason == reason
    assert service.run_view(session, run)["steps"][0] == full_step


def test_revocation_omits_unvalidated_values_in_structural_step_args(dataset_db):
    session, user, run, dataset, asset, _, _ = dataset_db
    args = {
        "code": {"member": "受限成员甲"},
        "metric_code": "受限成员甲",
        "metric_codes": ["m", {"value": 7654321}],
        "start_date": {"value": 7654321},
        "end_date": "2026-01-31",
        "compare_start": "受限成员甲",
        "compare_end": "2026-02-30",
        "dataset": {"member": "受限成员甲"},
        "ref": "受限成员甲",
        "window": {"start": "受限成员甲", "end": "2026-01-31", "compare_start": [7654321]},
    }
    step = AnalysisStep(
        run_id=run.id,
        seq=1,
        kind="tool",
        tool="query_metric",
        status="error",
        dataset_id=dataset.id,
        args=deepcopy(args),
        reason="受限成员甲 7654321",
        output={},
    )
    session.add(step)
    session.commit()
    assert service.run_view(session, run, user=user)["steps"][0]["args"] == args

    asset.domain_id = "hidden"
    session.commit()
    projected = service.run_view(session, run, user=user)["steps"][0]
    assert projected["args"] == {"end_date": "2026-01-31", "window": {"end": "2026-01-31"}}
    assert projected["reason"] is None
    assert step.args == args


def test_derived_components_and_historical_versions_are_checked(dataset_db):
    session, user, _, dataset, asset, metric, version = dataset_db
    derived = Metric(
        id="derived", code="derived", name="组合指标", domain_id="visible", owner_id=user.id, created_by=user.id
    )
    dv = MetricVersion(
        id="derived-version",
        metric_id=derived.id,
        version_no=1,
        status="published",
        kind="derived",
        components=[{"metric_id": metric.id, "version_id": version.id}],
        description="组合口径",
        expression="m * 2",
        time_column="day",
        timezone="Asia/Shanghai",
        created_by=user.id,
    )
    session.add_all([derived, dv])
    dataset.meta = {"metric_version_ids": [dv.id]}
    session.commit()
    assert can_read_dataset(session, user, dataset)
    metric.domain_id = "hidden"
    session.commit()
    assert not can_read_dataset(session, user, dataset)
    metric.domain_id = "visible"
    replacement = Asset(
        id="new-source",
        datasource_id="source",
        kind="table",
        catalog_name="local",
        db_name="data",
        name="new_facts",
        domain_id="visible",
    )
    current = MetricVersion(
        id="new-version",
        metric_id=metric.id,
        version_no=2,
        status="published",
        kind="base",
        base_asset_id=replacement.id,
        description="新口径",
        expression="SUM(value)",
        time_column="day",
        timezone="Asia/Shanghai",
        created_by=user.id,
    )
    session.add_all([replacement, current])
    asset.domain_id = "hidden"
    session.commit()
    assert not can_read_dataset(session, user, dataset)  # 最新版本可见不能替代旧版本的来源权限


@pytest.mark.parametrize("link", ["lineage", "identity"])
def test_upstream_sources_are_rechecked(dataset_db, link):
    session, user, _, dataset, asset, _, _ = dataset_db
    upstream = Asset(
        id="upstream",
        datasource_id="source",
        kind="table",
        catalog_name="local",
        db_name="data",
        name="upstream",
        domain_id="visible",
    )
    session.add(upstream)
    if link == "lineage":
        session.add(
            LineageEdge(
                origin="manual",
                target_asset_id=asset.id,
                source_asset_id=upstream.id,
                source_ref="local.data.upstream",
                relation="value",
            )
        )
    else:
        session.add(
            IdentityLink(source_asset_id=asset.id, target_asset_id=upstream.id, status="confirmed", method="manual")
        )
    session.commit()
    assert can_read_dataset(session, user, dataset)
    upstream.domain_id = "hidden"
    session.commit()
    assert not can_read_dataset(session, user, dataset)


@pytest.mark.parametrize(
    "kind,meta,columns,rows",
    [
        ("explore", {"tables": [{"asset_id": "asset"}]}, ["value"], [[7]]),
        ("context", {"asset_ids": ["asset"]}, ["value"], [[7]]),
        ("context", {}, ["base_asset"], [["local.data.facts"]]),
        ("context", {}, ["type", "object"], [["元数据变更", "local.data.facts"]]),
    ],
)
def test_explore_and_current_and_legacy_context_sources(dataset_db, kind, meta, columns, rows):
    session, user, _, dataset, asset, _, _ = dataset_db
    dataset.kind, dataset.meta, dataset.columns, dataset.rows = kind, meta, columns, rows
    session.commit()
    assert can_read_dataset(session, user, dataset)
    asset.domain_id = "hidden"
    session.commit()
    assert not can_read_dataset(session, user, dataset)


def test_lookup_answer_is_withheld_after_source_revocation(dataset_db):
    session, user, run, _, asset, _, version = dataset_db
    answer = Answer(
        id="answer",
        question="查询",
        asked_by=user.id,
        status="answered",
        model_adapter="offline",
        metric_version_ids=[version.id],
        result={"columns": ["value"], "rows": [[7]]},
    )
    session.add(answer)
    run.report = {"kind": "lookup", "answer_id": answer.id}
    session.commit()
    assert service.run_view(session, run, user=user)["answer"]["result"]["rows"] == [[7]]
    asset.domain_id = "hidden"
    session.commit()
    assert "answer" not in service.run_view(session, run, user=user)


def test_answer_keeps_historical_actual_source_checks(dataset_db):
    session, user, _, dataset, _, _, version = dataset_db
    former_source = Asset(
        id="former-source",
        datasource_id="source",
        kind="table",
        catalog_name="local",
        db_name="data",
        name="former_source",
        domain_id="visible",
    )
    answer = Answer(
        id="saved-answer",
        question="查询",
        asked_by=user.id,
        status="answered",
        model_adapter="offline",
        metric_version_ids=[version.id],
        evidence={"sources": [{"asset_id": former_source.id}]},
    )
    session.add_all([former_source, answer])
    dataset.answer_id = answer.id
    session.commit()
    assert can_read_dataset(session, user, dataset)
    former_source.domain_id = "hidden"
    session.commit()
    assert not can_read_dataset(session, user, dataset)


def test_nonempty_context_with_no_traceable_source_is_restricted(dataset_db):
    session, user, _, dataset, _, _, _ = dataset_db
    dataset.kind = "context"
    dataset.meta = {"asset_ids": [], "metric_version_ids": []}
    session.commit()
    assert not can_read_dataset(session, user, dataset)


def test_dataset_http_reads_return_forbidden_after_revocation(dataset_db):
    session, user, run, _, asset, _, _ = dataset_db
    app = FastAPI()
    app.include_router(analysis.router)
    app.dependency_overrides[current_user] = lambda: user
    app.dependency_overrides[get_session] = lambda: session

    @app.exception_handler(GovernanceError)
    async def governance_error(_: Request, exc: GovernanceError):
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})

    with TestClient(app) as client:
        assert client.get(f"/api/analysis/runs/{run.id}/datasets/1").status_code == 200
        asset.domain_id = "hidden"
        session.commit()
        for suffix in ("1", "1/csv", "D1"):
            response = client.get(f"/api/analysis/runs/{run.id}/datasets/{suffix}")
            assert response.status_code == 403, response.text
            assert response.json()["detail"] == "你已没有该数据的访问权限"
