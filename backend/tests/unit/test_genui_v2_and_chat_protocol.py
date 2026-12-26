"""Unit tests for avelis:ui:v2 catalog, streaming v2 protocol, selections/context, HITL actions, and GenUI ops."""

from __future__ import annotations

import json
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from pydantic import ValidationError
from sqlalchemy import JSON, MetaData, create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from avelis import cache, jobs, usage
from avelis.analysis import live
from avelis.analysis import service as analysis_service
from avelis.analysis.selections import (
    MAX_SELECTED_ROWS,
    MAX_SELECTIONS,
    AvelisSelectionRef,
    PageContextIn,
    format_selections_for_prompt,
    resolve_selections,
    validate_selection_budget,
)
from avelis.analysis.tools import Budget
from avelis.analysis.ui import (
    CATALOG_V2,
    ShowUiArgs,
    build_provenance,
    preview_surface_v2,
    surface_messages,
    surface_messages_v2,
    validate_show_ui_v2,
)
from avelis.api import analysis as analysis_api
from avelis.api import ask as ask_api
from avelis.api.deps import current_user, get_session
from avelis.ask import selection as ask_selection
from avelis.ask import service as ask_service
from avelis.ask.a2ui import answer_surface, answer_surface_v2
from avelis.dashboards.widget_layout import split_card
from avelis.db import utcnow
from avelis.governance.errors import Conflict, GovernanceError, Invalid
from avelis.models import (
    AnalysisDataset,
    AnalysisRun,
    AnalysisStep,
    Answer,
    Asset,
    Base,
    Datasource,
    Domain,
    DomainMember,
    Metric,
    MetricVersion,
    User,
    UserRole,
)


def _ds(seq: int, *, kind="governed", columns=None, rows=None, truncated=False, title=None, meta=None):
    return SimpleNamespace(
        seq=seq,
        kind=kind,
        title=title or f"Dataset {seq}",
        columns=columns or ["region", "value"],
        rows=rows if rows is not None else [["north", 120], ["south", 80]],
        truncated=truncated,
        meta=meta or {"metric_version_ids": [f"mv-{seq}"], "window": {"start": "2026-01-01", "end": "2026-01-31"}},
    )


def _parse_sse(raw: str) -> list[dict]:
    events = []
    for block in raw.strip().split("\n\n"):
        if not block.strip():
            continue
        lines = block.splitlines()
        if all(line.startswith(":") for line in lines):
            continue
        ev: dict = {"event": "message", "data": None, "id": None}
        data_lines = []
        for line in lines:
            if line.startswith("event:"):
                ev["event"] = line[6:].strip()
            elif line.startswith("id:"):
                ev["id"] = line[3:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
        raw_data = "\n".join(data_lines)
        try:
            ev["data"] = json.loads(raw_data)
        except ValueError:
            ev["data"] = raw_data
        events.append(ev)
    return events


def _setup_sqlite_app():
    cache.clear_local_fallbacks()
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    meta = MetaData()
    for src_table in Base.metadata.tables.values():
        table = src_table.to_metadata(meta)
        for col in table.columns:
            if isinstance(col.type, JSONB):
                col.type = JSON()
    meta.create_all(engine)
    with Session(engine) as s:
        u = User(id="u1", username="analyst", display_name="Analyst", password_hash="x", is_active=True)
        other = User(id="u2", username="other", display_name="Other", password_hash="x", is_active=True)
        dom = Domain(id="dom1", code="sales", name="Sales", owner_id="u1")
        ds_src = Datasource(id="src1", name="Warehouse", kind="postgres", host="localhost", port=5432)
        asset = Asset(
            id="asset1",
            datasource_id="src1",
            domain_id="dom1",
            catalog_name="default",
            db_name="dw",
            name="sales_daily",
            kind="table",
            status="active",
        )
        metric = Metric(
            id="m1", code="sales_amt", name="Sales Amount", domain_id="dom1", owner_id="u1", created_by="u1"
        )
        mv = MetricVersion(
            id="mv-1",
            metric_id="m1",
            version_no=1,
            status="published",
            description="Sales amount",
            kind="base",
            base_asset_id="asset1",
            expression="SUM(amount)",
            time_column="day",
            timezone="UTC",
            dimensions=[{"name": "region", "column": "region"}],
            created_by="u1",
        )
        s.add_all(
            [
                u,
                other,
                UserRole(user_id="u1", role="analyst"),
                UserRole(user_id="u2", role="analyst"),
                dom,
                DomainMember(domain_id="dom1", user_id="u1", role="analyst"),
                ds_src,
                asset,
                metric,
                mv,
            ]
        )
        s.commit()

    app = FastAPI()
    app.include_router(ask_api.router)
    app.include_router(analysis_api.router)

    @app.exception_handler(GovernanceError)
    async def _gov(_: Request, exc: GovernanceError):
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.message, **exc.detail})

    def _session():
        with Session(engine) as s:
            yield s
            s.commit()

    def _user():
        with Session(engine) as s:
            return s.get(User, "u1")

    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[current_user] = _user
    return engine, app


# --- 1. avelis:ui:v2 Catalog, Multi-Dataset & Provenance -------------------------------------------


def test_v2_multi_dataset_catalog_and_provenance_binding():
    args = ShowUiArgs.model_validate(
        {
            "panel_id": "exec-overview",
            "datasets": ["D1", "D2", "D3", "D4"],
            "nodes": [
                {"id": "root", "component": "Grid", "columns": 2, "children": ["sec1", "tabs1", "hitl"]},
                {
                    "id": "sec1",
                    "component": "Section",
                    "title": "核心结论",
                    "children": ["sum1", "kpi1", "warn1", "steps1"],
                },
                {"id": "sum1", "component": "Summary", "title": "总览", "tone": "info"},
                {"id": "kpi1", "component": "KpiStrip", "dataset": "D1"},
                {"id": "warn1", "component": "Callout", "text": "部分数据截断", "tone": "warn"},
                {"id": "steps1", "component": "Steps", "steps": [{"title": "取数 D1", "state": "done"}]},
                {
                    "id": "tabs1",
                    "component": "Tabs",
                    "tabs": [
                        {"title": "图表", "child": "chart1"},
                        {"title": "排行", "child": "bar1"},
                        {"title": "对比", "child": "cmp1"},
                        {"title": "明细", "child": "tbl1"},
                        {"title": "归因", "child": "attr1"},
                        {"title": "治理", "child": "gov1"},
                    ],
                },
                {"id": "chart1", "component": "Chart", "dataset": "D2", "kind": "bar"},
                {"id": "bar1", "component": "BarList", "dataset": "D2", "limit": 5, "order": "desc"},
                {"id": "cmp1", "component": "CompareMatrix", "dataset": "D3"},
                {"id": "tbl1", "component": "DataTable", "dataset": "D3"},
                {"id": "attr1", "component": "AttributionCard", "dataset": "D4"},
                {"id": "gov1", "component": "GovernanceImpactCard", "dataset": "D4"},
                {"id": "hitl", "component": "Grid", "columns": 2, "children": ["pick1", "date1", "flt1", "act1"]},
                {
                    "id": "pick1",
                    "component": "ChoicePicker",
                    "bind_path": "/filter/region",
                    "options": [{"label": "华东", "value": "east"}],
                },
                {"id": "date1", "component": "DateRangePicker", "bind_path": "/window"},
                {
                    "id": "flt1",
                    "component": "FilterBar",
                    "options": [{"label": "渠道", "value": "channel"}],
                },
                {
                    "id": "act1",
                    "component": "ActionBar",
                    "actions": [{"name": "rerun_window", "label": "重跑窗口", "dataset": "D1"}],
                },
            ],
            "data_model": {"filter": {"region": "east"}},
        }
    )

    datasets = {f"D{i}": _ds(i, truncated=(i == 2)) for i in range(1, 5)}
    datasets["D1"] = _ds(1, columns=["value"], rows=[[42]])
    metas = {
        ref: {
            "metric_version_ids": [f"mv-{ref}"],
            "intent": {} if ref == "D1" else {"group_by": ["region"]},
            "units": {"value": {"kind": "level"}},
            "window": {"start": "2026-01-01", "end": "2026-01-31"},
        }
        for ref in datasets
    }
    provenance = validate_show_ui_v2(args, datasets, metas)
    assert set(provenance) == {"kpi1", "chart1", "bar1", "cmp1", "tbl1", "attr1", "gov1"}
    assert provenance["chart1"]["dataset_ref"] == "D2"
    assert provenance["chart1"]["truncated"] is True
    assert provenance["chart1"]["metric_version_ids"] == ["mv-D2"]

    # Truncated pie/donut sets denominator_ok=False
    pie_prov = build_provenance(datasets["D2"], metas["D2"], ref="D2", chart_kind="pie")
    assert pie_prov["denominator_ok"] is False

    msgs = surface_messages(1, args.model_dump(exclude_none=True), datasets_by_ref=datasets, meta_by_ref=metas)
    assert msgs[0]["createSurface"]["catalogId"] == CATALOG_V2
    assert msgs[0]["createSurface"]["surfaceId"] == "analysis-panel-exec-overview"
    assert msgs[1]["updateDataModel"]["value"]["provenance"]["kpi1"]["dataset_ref"] == "D1"
    assert msgs[1]["updateDataModel"]["value"]["filter"]["region"] == "east"

    # Incremental updateComponents diff when previous frame is provided
    updated = args.model_dump(exclude_none=True)
    updated["nodes"][2]["title"] = "修订总览"
    diff_msgs = surface_messages_v2(
        1, updated, datasets_by_ref=datasets, meta_by_ref=metas, previous=args.model_dump(exclude_none=True)
    )
    assert "updateComponents" in diff_msgs[0]
    assert [c["id"] for c in diff_msgs[0]["updateComponents"]["components"]] == ["sum1"]


@pytest.mark.parametrize(
    "bad_payload",
    [
        # Inline business numbers on data components are strictly forbidden
        {
            "dataset": "D1",
            "nodes": [
                {"id": "root", "component": "Grid", "children": ["k1"]},
                {"id": "k1", "component": "KpiStrip", "dataset": "D1", "value": 99999},
            ],
        },
        {
            "dataset": "D1",
            "nodes": [
                {"id": "root", "component": "Grid", "children": ["t1"]},
                {"id": "t1", "component": "DataTable", "dataset": "D1", "rows": [["fake", 1]]},
            ],
        },
        {
            "dataset": "D1",
            "nodes": [
                {"id": "root", "component": "Grid", "children": ["b1"]},
                {"id": "b1", "component": "BarList", "dataset": "D1", "items": [{"label": "A", "value": 10}]},
            ],
        },
        # Exceeds 4 datasets
        {
            "datasets": ["D1", "D2", "D3", "D4", "D5"],
            "nodes": [{"id": "root", "component": "Summary", "title": "x"}],
        },
        # Unsafe bind_path
        {
            "dataset": "D1",
            "nodes": [
                {"id": "root", "component": "Grid", "children": ["p1"]},
                {"id": "p1", "component": "DateRangePicker", "bind_path": "/__proto__/evil"},
            ],
        },
        # Forbidden openUrl / sql in action payload
        {
            "dataset": "D1",
            "nodes": [
                {"id": "root", "component": "Grid", "children": ["a1"]},
                {
                    "id": "a1",
                    "component": "ActionBar",
                    "actions": [{"name": "rerun_window", "label": "x", "payload": {"openUrl": "https://evil.com"}}],
                },
            ],
        },
        # Cycle in component tree
        {
            "dataset": "D1",
            "nodes": [
                {"id": "root", "component": "Grid", "children": ["g1"]},
                {"id": "g1", "component": "Grid", "children": ["root"]},
            ],
        },
    ],
)
def test_v2_rejects_inline_numbers_and_security_violations(bad_payload):
    with pytest.raises(ValidationError):
        ShowUiArgs.model_validate(bad_payload)


def test_preview_surface_v2_extracts_safe_closed_nodes_only():
    readable = {"D1": _ds(1)}
    metas = {
        "D1": {
            "metric_version_ids": ["mv-1"],
            "column_roles": {"region": {"role": "dimension"}, "value": {"role": "measure"}},
        }
    }
    # Streaming prefix: root + kpi closed, chart still half-typed, action bar stripped
    prefix = (
        '{"datasets":["D1"],"nodes":['
        '{"id":"root","component":"Grid","columns":2,"children":["k1","act1","c1"]},'
        '{"id":"k1","component":"KpiStrip","dataset":"D1"},'
        '{"id":"act1","component":"ActionBar","actions":[{"name":"rerun_window","label":"x"}]},'
        '{"id":"c1","component":"Chart","dataset":"D'
    )
    frame = preview_surface_v2(prefix, readable, metas)
    assert frame is not None
    assert frame["catalogId"] == CATALOG_V2 and frame["preview"] is True
    assert [c["id"] for c in frame["components"]] == ["root", "k1"]
    assert frame["components"][0]["children"] == ["k1"]
    assert frame["provenance"]["k1"]["dataset_ref"] == "D1"


def test_ask_a2ui_v2_and_dashboard_split_surface_v2():
    ans = {
        "id": "ans-1",
        "question": "各区域表现",
        "status": "answered",
        "metric_version_ids": ["mv-1"],
        "intent": {"start_date": "2026-01-01", "end_date": "2026-01-31"},
        "evidence": {},
        "explanation": None,
        "explanation_source": None,
        "result": {
            "columns": ["region", "value"],
            "rows": [["east", 100], ["west", 50]],
            "column_roles": {"region": {"role": "dimension"}, "value": {"role": "measure"}},
            "charts": [{"kind": "bar"}],
        },
    }
    # v1 remains default and unchanged
    v1 = answer_surface(ans)
    assert v1[0]["createSurface"]["catalogId"] == "avelis:ask:v1"
    # v2 produces avelis:ui:v2 with server provenance
    v2 = answer_surface_v2(ans)
    assert v2[0]["createSurface"]["catalogId"] == CATALOG_V2
    assert v2[1]["updateDataModel"]["value"]["provenance"]["chart"]["dataset_ref"] == "answer:ans-1"

    # Multi-dataset v2 surface splits cleanly into positioned dashboard cards
    card = {
        "id": "card-root",
        "title": "经营分析",
        "width": 12,
        "height": 6,
        "source": {"type": "dataset", "run_id": "r1", "dataset_seq": 1},
        "presentation": {
            "datasets": ["D1", "D2"],
            "nodes": [
                {"id": "root", "component": "Grid", "children": ["sec", "kpi", "chart", "tbl"]},
                {"id": "sec", "component": "Section", "title": "总览", "children": ["kpi"]},
                {"id": "kpi", "component": "KpiStrip", "dataset": "D1", "title": "核心KPI"},
                {"id": "chart", "component": "Chart", "dataset": "D2", "kind": "line", "title": "趋势"},
                {"id": "tbl", "component": "DataTable", "dataset": "D2"},
            ],
            "provenance": {"kpi": {"dataset_ref": "D1"}, "chart": {"dataset_ref": "D2"}},
        },
    }
    sources = {
        "D1": {"type": "dataset", "run_id": "r1", "dataset_seq": 1},
        "D2": {"type": "dataset", "run_id": "r1", "dataset_seq": 2},
    }
    split = split_card(card, dataset_sources=sources)
    assert len(split) == 4
    assert split[0]["presentation"]["components"] == ["text"] and split[0]["width"] == 12
    assert split[1]["dataset"] == "D1" and split[1]["source"]["dataset_seq"] == 1
    assert (
        split[2]["dataset"] == "D2"
        and split[2]["source"]["dataset_seq"] == 2
        and split[2]["presentation"]["chart_kind"] == "line"
    )
    assert split[3]["presentation"]["components"] == ["table"] and split[3]["width"] == 12


# --- 2. Usage Parts (ContextRing), Selections, Streaming v2 & New Chat Endpoints -------------------


def test_budget_usage_parts_context_ring_and_restore():
    b = Budget()
    msgs = [
        SystemMessage("You are a governed analyst." * 20),
        HumanMessage("Analyze metric A."),
        AIMessage("Calling query tool"),
        ToolMessage('{"rows": [[1, 2], [3, 4]]}' * 10, tool_call_id="tc1"),
    ]
    b.used_input_tokens = 1000
    b.used_output_tokens = 200
    b.remember_model_input(msgs, 1000, context_window=128000)
    view = b.view()
    assert view["usage"]["context_window"] == 128000
    parts = view["usage"]["parts"]
    assert sum(parts.values()) == 1000
    assert parts["system"] > 0 and parts["history"] > 0 and parts["tool_results"] > 0

    restored = Budget.restore(view)
    assert restored.context_window == 128000
    assert restored.context_parts == parts


def test_selections_reject_client_numbers_and_enforce_budget_and_permissions():
    # Client-supplied numeric fields rejected by extra="forbid"
    with pytest.raises(ValidationError):
        AvelisSelectionRef.model_validate(
            {"run_id": "r1", "dataset_ref": "D1", "kind": "rows", "rows": [0], "values": [999]}
        )

    # Whole-request budget rejection (>32 selections, >256 rows)
    with pytest.raises(Invalid):
        validate_selection_budget(
            [
                AvelisSelectionRef(run_id="r1", dataset_ref="D1", kind="rows", rows=[0])
                for _ in range(MAX_SELECTIONS + 1)
            ]
        )
    with pytest.raises(Invalid):
        validate_selection_budget(
            [AvelisSelectionRef(run_id="r1", dataset_ref="D1", kind="rows", rows=list(range(MAX_SELECTED_ROWS + 1)))]
        )

    engine, _ = _setup_sqlite_app()
    try:
        with Session(engine) as s:
            u1 = s.get(User, "u1")
            u2 = s.get(User, "u2")
            run = AnalysisRun(id="r1", user_id="u1", question="Q", trigger="manual", status="succeeded")
            s.add(run)
            s.flush()
            ds = AnalysisDataset(
                run_id="r1",
                seq=1,
                kind="governed",
                title="Sales by day",
                columns=["day", "region", "value"],
                rows=[["2026-01-01", "north", 10], ["2026-01-02", "south", 25], ["2026-01-03", "east", 40]],
                meta={
                    "time_column": "day",
                    "column_roles": {
                        "day": {"role": "time"},
                        "region": {"role": "dimension"},
                        "value": {"role": "measure"},
                    },
                    "metric_version_ids": ["mv-1"],
                },
            )
            s.add(ds)
            s.commit()

            resolved = resolve_selections(
                s,
                u1,
                [
                    AvelisSelectionRef(run_id="r1", dataset_ref="D1", kind="rows", rows=[0, 2]),
                    AvelisSelectionRef(
                        run_id="r1", dataset_ref="D1", kind="time_range", time_from="2026-01-02", time_to="2026-01-03"
                    ),
                    AvelisSelectionRef(
                        run_id="r1", dataset_ref="D1", kind="members", dimension="region", members=["south"]
                    ),
                ],
            )
            assert resolved[0]["rows"] == [["2026-01-01", "north", 10], ["2026-01-03", "east", 40]]
            assert resolved[1]["rows"] == [["2026-01-02", "south", 25], ["2026-01-03", "east", 40]]
            assert resolved[2]["rows"] == [["2026-01-02", "south", 25]]

            prompt = format_selections_for_prompt(
                resolved,
                PageContextIn(
                    kind="metric", id="m1", name="GMV", from_date="2026-01-01", to_date="2026-01-31"
                ).model_dump(exclude_none=True),
            )
            assert "GMV" in prompt and "2026-01-03" in prompt

            # Another user cannot read u1's run selections
            with pytest.raises(GovernanceError):
                resolve_selections(s, u2, [AvelisSelectionRef(run_id="r1", dataset_ref="D1", kind="rows", rows=[0])])
    finally:
        engine.dispose()


def test_failed_retry_keeps_original_conversation_and_revalidates_configuration(monkeypatch):
    choice = {"provider_id": "provider", "model_id": "model", "reasoning_effort": "high"}
    context = {"kind": "dashboard_card", "id": "c1", "name": "Selected card"}
    enabled = [{"name": "review-skill"}]
    monkeypatch.setattr(analysis_service.skill_service, "enabled_catalog", lambda *a, **k: enabled)
    monkeypatch.setattr(analysis_service.modelcfg, "analysis_model_choice", lambda _s, model: dict(model))
    monkeypatch.setattr(analysis_service, "_resolve_analysis_model", lambda *a, **k: SimpleNamespace())
    monkeypatch.setattr(analysis_service, "warm_up", lambda: None)
    monkeypatch.setattr(usage, "enforce_llm_preflight", lambda *a, **k: None)
    wakes = []
    monkeypatch.setattr(jobs, "_wake", wakes.append)
    engine, app = _setup_sqlite_app()
    try:
        with Session(engine) as s:
            s.add(
                AnalysisRun(
                    id="original-failed",
                    user_id="u1",
                    question="Compare changes",
                    trigger="manual",
                    status="failed",
                    window={"start": "2026-01-01", "end": "2026-01-31"},
                    confirmation_mode="always",
                    model_choice=choice,
                    checkpoint={"explicit_skills": ["review-skill"], "page_context": context},
                )
            )
            s.commit()
        with TestClient(app) as client:
            path = "/api/analysis/runs/original-failed/retry"
            response = client.post(path)
            assert response.status_code == 201, response.text
            with Session(engine) as s:
                retry = s.get(AnalysisRun, response.json()["id"])
                assert retry.conversation_id == retry.checkpoint["retry_of"] == "original-failed"
                assert retry.question == "Compare changes" and retry.confirmation_mode == "always"
                assert retry.model_choice == choice
                assert retry.window["start"] == "2026-01-01" and retry.window["end"] == "2026-01-31"
                assert retry.checkpoint["explicit_skills"] == ["review-skill"]
                assert retry.checkpoint["page_context"] == context
            enabled.clear()
            assert client.post(path).status_code == 422
            assert len(wakes) == 1
    finally:
        engine.dispose()


def test_chat_v2_stream_and_new_endpoints(monkeypatch):
    monkeypatch.setattr(live, "_subscriber", threading.current_thread())
    monkeypatch.setattr(live, "_client", lambda: Mock(get=lambda _: None))
    monkeypatch.setattr(analysis_service, "_resolve_analysis_model", lambda *a, **k: SimpleNamespace())
    monkeypatch.setattr(analysis_service, "warm_up", lambda: None)
    monkeypatch.setattr(usage, "enforce_llm_preflight", lambda *a, **k: None)
    monkeypatch.setattr(jobs, "_wake", lambda *a, **k: None)

    engine, app = _setup_sqlite_app()
    try:
        with Session(engine) as s:
            run = AnalysisRun(
                id="run-v2",
                user_id="u1",
                question="分析波动",
                trigger="manual",
                status="running",
                window={"start": "2026-01-01", "end": "2026-01-31"},
                plan={},
                report={},
                verification={},
                budget={
                    "usage": {
                        "input_tokens": 500,
                        "output_tokens": 100,
                        "context_window": 64000,
                        "parts": {"system": 200, "tools": 100, "history": 100, "tool_results": 100},
                    }
                },
            )
            s.add(run)
            s.flush()
            s.add(
                AnalysisStep(
                    id="step-model-1",
                    run_id="run-v2",
                    seq=1,
                    kind="model",
                    args={},
                    status="ok",
                    output={
                        "text": "初判",
                        "thinking": "深度推理细节",
                        "failover_from": "backup-a",
                        "adapter": "primary-b",
                    },
                )
            )
            s.add(
                AnalysisDataset(
                    run_id="run-v2",
                    seq=1,
                    kind="governed",
                    title="日趋势",
                    columns=["day", "value"],
                    rows=[["2026-01-01", 10], ["2026-01-02", 20]],
                    meta={
                        "metric_version_ids": ["mv-1"],
                        "column_roles": {"day": {"role": "time"}, "value": {"role": "measure"}},
                    },
                )
            )
            s.commit()

        client = TestClient(app)

        # 1. Lazy-load thinking by step_id and by seq
        r_think = client.get("/api/analysis/runs/run-v2/steps/step-model-1/thinking")
        assert r_think.status_code == 200
        assert r_think.json()["thinking"] == "深度推理细节"
        assert client.get("/api/analysis/runs/run-v2/steps/1/thinking").json()["step_id"] == "step-model-1"

        # 2. Steer running run
        r_steer = client.post("/api/analysis/runs/run-v2/steer", json={"text": "重点看华东区"})
        assert r_steer.status_code == 201 and r_steer.json()["accepted"] is True

        # 3. SSE protocol=v2 emits start, step_end, retry, dataset, step_start, thinking, text, ui_preview, notice, done
        live_snap = {
            "phase": "tool",
            "after_seq": 1,
            "started_at": utcnow().isoformat(),
            "tool": "show_ui",
            "args": {"dataset": "D1"},
            "thinking": "正在构造卡片",
            "text": "即将呈现",
            "ui_preview": {
                "catalogId": CATALOG_V2,
                "preview": True,
                "components": [{"id": "root", "component": "Grid"}],
            },
            "notices": [{"kind": "info", "message": "已采纳追加指令"}],
        }
        monkeypatch.setattr(live, "read", lambda rid: live_snap if rid == "run-v2" else None)

        def finish():
            time.sleep(0.15)
            with Session(engine) as s:
                r = s.get(AnalysisRun, "run-v2")
                r.status = "succeeded"
                r.report = {"title": "波动报告"}
                s.commit()
            live.notify("run-v2")

        t = threading.Thread(target=finish, daemon=True)
        t.start()
        r_sse = client.get("/api/analysis/runs/run-v2/stream?protocol=v2")
        t.join(timeout=3)
        assert r_sse.status_code == 200
        evs = _parse_sse(r_sse.text)
        ev_names = [e["event"] for e in evs]
        for expected in (
            "start",
            "step_end",
            "retry",
            "dataset",
            "step_start",
            "thinking",
            "text",
            "ui_preview",
            "notice",
            "done",
        ):
            assert expected in ev_names, f"missing {expected} in {ev_names}"
        assert ev_names[0] == "start" and ev_names[-1] == "done"
        assert evs[-1]["data"]["usage"]["parts"]["system"] == 200

        # 4. Feedback on completed run
        r_fb = client.post("/api/analysis/runs/run-v2/feedback", json={"rating": "up", "note": "很清晰"})
        assert r_fb.status_code == 200
        assert r_fb.json()["feedback_rating"] == "up" and r_fb.json()["feedback_note"] == "很清晰"

        # 5. Convert to report & schedule
        r_conv_rep = client.post("/api/analysis/runs/run-v2/convert", json={"target": "report"})
        assert r_conv_rep.status_code == 200 and "pdf" in r_conv_rep.json()["export_urls"]
        r_conv_sched = client.post(
            "/api/analysis/runs/run-v2/convert", json={"target": "schedule", "schedule_cron": "0 9 * * 1"}
        )
        assert r_conv_sched.status_code == 200 and r_conv_sched.json()["task"]["schedule_cron"] == "0 9 * * 1"

        # 6. Retry run
        r_retry = client.post("/api/analysis/runs/run-v2/retry")
        assert r_retry.status_code == 201 and r_retry.json()["conversation_id"] == "run-v2"

        # 7. Followup with selections[] and page context
        r_fu = client.post(
            "/api/analysis/runs/run-v2/followup",
            json={
                "text": "解释这两天变化",
                "selections": [{"run_id": "run-v2", "dataset_ref": "D1", "kind": "rows", "rows": [0, 1]}],
                "context": {"kind": "metric", "id": "m-gmv", "name": "核心指标"},
            },
        )
        assert r_fu.status_code == 201
        assert len(r_fu.json()["selections"]) == 1 and r_fu.json()["page_context"]["id"] == "m-gmv"

        # 8. Whitelisted A2UI action (apply_filter) vs rejected invalid action
        r_act = client.post(
            "/api/analysis/runs/run-v2/a2ui-action",
            json={
                "action": "apply_filter",
                "component_id": "flt1",
                "payload": {
                    "text": "仅看首行",
                    "selections": [{"run_id": "run-v2", "dataset_ref": "D1", "kind": "rows", "rows": [0]}],
                },
            },
        )
        assert r_act.status_code == 200 and r_act.json()["status"] == "ok" and r_act.json()["run"]["id"]

        r_bad_act = client.post(
            "/api/analysis/runs/run-v2/a2ui-action",
            json={"action": "openUrl", "component_id": "btn1", "payload": {"url": "https://evil.com"}},
        )
        assert r_bad_act.status_code == 422
    finally:
        engine.dispose()
        cache.clear_local_fallbacks()


# --- 3. Fast-Lane Deterministic Drill Expansion (ask/selection.py) --------------------------------


def test_selection_in_validation_and_expanded_drill_modes(monkeypatch):
    # Validation: supports week/month, multi-member values, and drill_dimension
    s_week = ask_selection.SelectionIn(answer_id="a1", dimension="region", value="north", time_grain="week")
    assert s_week.time_grain == "week" and s_week.selected_values == ["north"]

    s_cmp = ask_selection.SelectionIn(answer_id="a1", dimension="region", values=["north", "south"], time_grain="month")
    assert s_cmp.selected_values == ["north", "south"]

    s_dim = ask_selection.SelectionIn(answer_id="a1", dimension="region", value="north", drill_dimension="channel")
    assert s_dim.drill_dimension == "channel"

    # Rejects same drill_dimension, duplicates, or supplying both value & values
    with pytest.raises(ValidationError):
        ask_selection.SelectionIn(answer_id="a1", dimension="region", value="north", drill_dimension="region")
    with pytest.raises(ValidationError):
        ask_selection.SelectionIn(answer_id="a1", dimension="region", values=["north", "north"])
    with pytest.raises(ValidationError):
        ask_selection.SelectionIn(answer_id="a1", dimension="region", value="north", values=["north", "south"])

    # End-to-end deterministic drill execution (mocking service.fulfil to inspect generated Intent)
    captured_intents = []
    source_ans = Answer(
        id="a1",
        thread_id="t1",
        question="按区域看指标",
        asked_by="u1",
        asked_at=utcnow(),
        status="answered",
        origin="ask",
        model_adapter="fake",
        intent={
            "metric_code": "sales",
            "metric_codes": ["sales"],
            "start_date": "2026-01-01",
            "end_date": "2026-03-31",
            "group_by": ["region"],
            "filters": [],
        },
        plan={},
        metric_version_ids=["mv-1"],
        result={
            "columns": ["region", "value"],
            "rows": [["north", 100], ["south", 80]],
            "column_roles": {"region": {"role": "dimension"}, "value": {"role": "measure"}},
        },
        evidence={},
        freshness={},
        cache_hit=False,
        steps=[],
    )
    user = SimpleNamespace(id="u1", is_active=True)
    version = SimpleNamespace(
        id="mv-1",
        status="published",
        data_grain="week",
        dimensions=[{"name": "region"}, {"name": "channel"}],
    )

    class FakeSession:
        def get(self, model, pk):
            return source_ans if model is Answer and pk == "a1" else None

        def scalar(self, *a, **k):
            return None

    def fake_fulfil(session, u, intent, target, catalog):
        captured_intents.append(intent)
        target.status = "answered"
        target.metric_version_ids = ["mv-1"]
        target.intent = intent.model_dump()
        target.result = source_ans.result
        target.evidence = {}

    monkeypatch.setattr(ask_selection, "can_read_dataset", lambda *a, **k: True)
    monkeypatch.setattr(
        ask_service, "visible_catalog", lambda *a, **k: SimpleNamespace(versions={"sales": (None, version)})
    )
    monkeypatch.setattr(
        ask_service,
        "_scratch",
        lambda src, u: Answer(
            id="tmp",
            question=src.question,
            asked_by=u.id,
            asked_at=utcnow(),
            status="pending",
            model_adapter="x",
            intent={},
            plan={},
            metric_version_ids=[],
            result={},
            evidence={},
            freshness={},
            cache_hit=False,
            steps=[],
        ),
    )
    monkeypatch.setattr(
        ask_service,
        "start_answer",
        lambda s, u, q, *a, **k: Answer(
            id="drill-ans",
            question=q,
            asked_by=u.id,
            asked_at=utcnow(),
            status="pending",
            model_adapter="x",
            intent={},
            plan={},
            metric_version_ids=[],
            result={},
            evidence={},
            freshness={},
            cache_hit=False,
            steps=[],
        ),
    )
    monkeypatch.setattr(ask_service, "finish_answer", lambda s, u, ans, started: ans)
    monkeypatch.setattr(ask_service, "fulfil", fake_fulfil)

    # 1. Grain hierarchy: data_grain=week forbids time_grain=day
    with pytest.raises(Conflict):
        ask_selection.select_member(
            FakeSession(),
            user,
            ask_selection.SelectionIn(answer_id="a1", dimension="region", value="north", time_grain="day"),
            daily=True,
        )

    # 2. Weekly single-member drill succeeds
    captured_intents.clear()
    out_week = ask_selection.select_member(FakeSession(), user, s_week, daily=True)
    assert out_week.status == "answered"
    assert captured_intents[-1].time_grain == "week"
    assert captured_intents[-1].filters[0].values == ["north"]

    # 3. Multi-member monthly compare succeeds
    captured_intents.clear()
    out_cmp = ask_selection.select_member(FakeSession(), user, s_cmp, daily=True, mode="compare")
    assert out_cmp.status == "answered"
    assert captured_intents[-1].time_grain == "month"
    assert captured_intents[-1].group_by == ["region"]
    assert captured_intents[-1].filters[0].values == ["north", "south"]

    # 4. Further dimension drill-down into allowed dimension 'channel' succeeds; disallowed dimension fails
    captured_intents.clear()
    out_dim = ask_selection.select_member(FakeSession(), user, s_dim, daily=True)
    assert out_dim.status == "answered"
    assert captured_intents[-1].group_by == ["channel"]
    assert captured_intents[-1].filters[0].dimension == "region"

    with pytest.raises(Conflict):
        ask_selection.select_member(
            FakeSession(),
            user,
            ask_selection.SelectionIn(
                answer_id="a1", dimension="region", value="north", drill_dimension="unauthorized_dim"
            ),
            daily=True,
        )


# --- 4. Verifier Regression Guards (feedback key isolation, retry re-auth, step_thinking alignment/lookup, cells) ---


def test_verifier_security_and_consistency_fixes(monkeypatch):
    # Minor #1: kind="cells" must require non-empty rows
    with pytest.raises(ValidationError):
        AvelisSelectionRef.model_validate({"run_id": "r1", "dataset_ref": "D1", "kind": "cells"})

    monkeypatch.setattr(analysis_service, "_resolve_analysis_model", lambda *a, **k: SimpleNamespace())
    monkeypatch.setattr(analysis_service, "warm_up", lambda: None)
    monkeypatch.setattr(usage, "enforce_llm_preflight", lambda *a, **k: None)
    notified: list[str] = []
    monkeypatch.setattr(jobs, "_wake", lambda *a, **k: None)
    monkeypatch.setattr(live, "notify", lambda rid: notified.append(rid))

    engine, app = _setup_sqlite_app()
    try:
        with Session(engine) as s:
            run = AnalysisRun(
                id="run-guard",
                user_id="u1",
                question="检验安全边界",
                trigger="manual",
                status="succeeded",
                window={"start": "2026-01-01", "end": "2026-01-31"},
                plan={},
                report={"title": "报告", "evidence": {}},
                verification={},
                budget={},
                checkpoint={"feedback": {"decisions": [{"item_id": "P1", "decision": "confirmed"}]}},
            )
            s.add(run)
            s.flush()
            s.add(
                AnalysisDataset(
                    run_id="run-guard",
                    seq=1,
                    kind="governed",
                    title="受治理数据",
                    columns=["region", "value"],
                    rows=[["north", 100], ["south", 200]],
                    meta={"metric_version_ids": ["mv-1"]},
                )
            )
            s.add(
                AnalysisStep(
                    id="step-guard-1",
                    run_id="run-guard",
                    seq=1,
                    kind="model",
                    args={},
                    status="ok",
                    output={"thinking": "敏感推理"},
                )
            )
            s.commit()

        client = TestClient(app)

        # Must-fix #1: setting & clearing user feedback must NOT overwrite or delete resume checkpoint["feedback"]
        r_set = client.post("/api/analysis/runs/run-guard/feedback", json={"rating": "up", "note": "好"})
        assert r_set.status_code == 200 and r_set.json()["feedback_rating"] == "up"
        r_clr = client.post("/api/analysis/runs/run-guard/feedback", json={"rating": None})
        assert r_clr.status_code == 200 and r_clr.json()["feedback_rating"] is None
        with Session(engine) as s:
            saved_cp = s.get(AnalysisRun, "run-guard").checkpoint
            assert saved_cp["feedback"] == {"decisions": [{"item_id": "P1", "decision": "confirmed"}]}
            assert "user_feedback" not in saved_cp

        # Minor #2: apply_filter notifies both old run_id and new next_run_id
        notified.clear()
        r_act = client.post(
            "/api/analysis/runs/run-guard/a2ui-action",
            json={
                "action": "apply_filter",
                "component_id": "flt1",
                "payload": {
                    "text": "筛选华北",
                    "selections": [{"run_id": "run-guard", "dataset_ref": "D1", "kind": "rows", "rows": [0]}],
                },
            },
        )
        assert r_act.status_code == 200
        next_id = r_act.json()["run"]["id"]
        assert "run-guard" in notified and next_id in notified

        # Must-fix #3: step_thinking must match run_view restriction for lookup_restricted and alignment_restricted
        with Session(engine) as s:
            r = s.get(AnalysisRun, "run-guard")
            # Simulate lookup report whose underlying Answer is missing -> lookup_restricted=True
            r.report = {"kind": "lookup", "answer_id": "missing-answer"}
            s.commit()
        r_think_lookup = client.get("/api/analysis/runs/run-guard/steps/step-guard-1/thinking")
        assert r_think_lookup.status_code == 200
        assert r_think_lookup.json()["restricted"] is True and r_think_lookup.json()["thinking"] is None

        # Simulate filter_alignment_restricted=True on steps[].output
        with Session(engine) as s:
            r = s.get(AnalysisRun, "run-guard")
            r.report = {"title": "报告"}
            st = s.get(AnalysisStep, "step-guard-1")
            st.output = {
                "thinking": "敏感推理",
                "filter_alignment": [{"dimension": "region", "asset_id": "forbidden-asset"}],
            }
            s.commit()
        monkeypatch.setattr(ask_service, "filter_alignment_restricted", lambda s, u, entries: bool(entries))
        r_think_align = client.get("/api/analysis/runs/run-guard/steps/step-guard-1/thinking")
        assert r_think_align.status_code == 200
        assert r_think_align.json()["restricted"] is True and r_think_align.json()["thinking"] is None
        monkeypatch.setattr(ask_service, "filter_alignment_restricted", lambda s, u, entries: False)

        # Must-fix #2: retry_run MUST re-verify selection permissions instead of copying stale materialized rows
        r_fu = client.post(
            "/api/analysis/runs/run-guard/followup",
            json={
                "text": "继续分析",
                "selections": [{"run_id": "run-guard", "dataset_ref": "D1", "kind": "rows", "rows": [0]}],
            },
        )
        assert r_fu.status_code == 201
        fu_id = r_fu.json()["id"]
        with Session(engine) as s:
            fu_run = s.get(AnalysisRun, fu_id)
            fu_run.status = "failed"
            # Revoke u1's domain access to dom1
            s.query(DomainMember).filter(DomainMember.user_id == "u1").delete()
            s.commit()
        r_retry = client.post(f"/api/analysis/runs/{fu_id}/retry")
        assert r_retry.status_code == 403
    finally:
        engine.dispose()
        cache.clear_local_fallbacks()


# --- Wave 6: Governed WhatIfSimulator, OperationView, ScalarViews, SafeExpr & Security --------------


def test_genui_ops_safe_expr_parity_and_guards():
    from avelis.analysis.genui_ops import (
        MAX_EXPR_LENGTH,
        evaluate_safe_expr,
        validate_safe_expr,
        validate_surface_text_safety,
    )

    vars_map = {"price": 100.0, "qty": 20.0, "rate": 0.15, "cost": 60.0}
    allowed = set(vars_map)

    assert validate_safe_expr("(price - cost) * qty", allowed) is True
    assert evaluate_safe_expr("(price - cost) * qty", vars_map) == 800.0
    assert evaluate_safe_expr("clamp(round(price * (1 + rate), 1), 0, 110)", vars_map) == 110.0
    assert evaluate_safe_expr("min(price, cost) + abs(cost - price)", vars_map) == 100.0
    assert evaluate_safe_expr("pow(2, 3) + floor(1.9) + ceil(1.1)", vars_map) == 11.0

    # Div-by-zero, overflow, invalid syntax, code injection, prototype access
    assert evaluate_safe_expr("price / 0", vars_map) is None
    assert evaluate_safe_expr("price / (qty - 20)", vars_map) is None
    assert evaluate_safe_expr("pow(10, 400)", vars_map) is None
    for bad in ("__proto__", "constructor", "eval(1)", "price; qty", "min()", "1.", "1.2.3", "unknown + 1"):
        assert validate_safe_expr(bad, allowed) is False
        assert evaluate_safe_expr(bad, vars_map) is None

    too_long = "1+" * (MAX_EXPR_LENGTH // 2 + 1) + "1"
    assert validate_safe_expr(too_long, allowed) is False
    too_deep = "(" * 40 + "1" + ")" * 40
    assert validate_safe_expr(too_deep, allowed) is False

    # Text safety guardrails
    assert validate_surface_text_safety("销售额敏感性推演") is True
    assert validate_surface_text_safety("<script>alert(1)</script>") is False
    assert validate_surface_text_safety("javascript:alert(1)") is False


def test_v2_23_components_whatif_operation_and_scalars():
    from avelis.analysis.ui import V2_ALL_COMPONENTS

    assert len(V2_ALL_COMPONENTS) == 26

    args = ShowUiArgs.model_validate(
        {
            "panel_id": "wave6-panel",
            "datasets": ["D1", "D2"],
            "nodes": [
                {
                    "id": "root",
                    "component": "Grid",
                    "children": ["sg1", "kv1", "pl1", "tl1", "op1", "wf1"],
                },
                {"id": "sg1", "component": "StatGrid", "dataset": "D1", "title": "核心指标"},
                {"id": "kv1", "component": "KeyValue", "dataset": "D1", "title": "基准详情"},
                {
                    "id": "pl1",
                    "component": "ProgressList",
                    "dataset": "D1",
                    "dimension": "region",
                    "measure": "revenue",
                },
                {"id": "tl1", "component": "Timeline", "dataset": "D2", "time_column": "day", "measure": "revenue"},
                {
                    "id": "op1",
                    "component": "OperationView",
                    "dataset": "D1",
                    "measure": "revenue",
                    "dimension": "region",
                    "operation": {"sort_by": "revenue", "order": "desc", "limit": 10, "derived_mode": "share"},
                },
                {
                    "id": "wf1",
                    "component": "WhatIfSimulator",
                    "dataset": "D1",
                    "title": "价格与成本敏感性推演",
                    "whatif_controls": [
                        {"key": "base_rev", "label": "基准营收", "column": "revenue", "row_index": 0, "unit": "元"},
                        {"key": "lift_pct", "label": "转化提升", "min": -20, "max": 50, "default": 0, "unit": "%"},
                    ],
                    "whatif_metrics": [
                        {
                            "label": "预计营收",
                            "expr": "base_rev * (1 + lift_pct / 100)",
                            "unit": "元",
                            "warn_at": 100,
                            "invert_tone": True,
                        },
                    ],
                },
            ],
        }
    )

    d1 = _ds(
        1,
        columns=["region", "revenue"],
        rows=[["华东", 200.0], ["华北", 150.0]],
        truncated=True,
    )
    d2 = _ds(
        2,
        columns=["day", "revenue"],
        rows=[["2026-01-01", 100.0], ["2026-01-02", 120.0]],
        truncated=False,
    )
    datasets = {"D1": d1, "D2": d2}
    metas = {
        "D1": {"metric_version_ids": ["mv-1"], "intent": {"group_by": ["region"]}},
        "D2": {"metric_version_ids": ["mv-2"], "intent": {"time_grain": "day"}},
    }

    prov = validate_show_ui_v2(args, datasets, metas)
    assert set(prov.keys()) == {"sg1", "kv1", "pl1", "tl1", "op1", "wf1"}

    msgs = surface_messages_v2(
        1, args.model_dump(exclude_none=True), datasets_by_ref=datasets, meta_by_ref=metas, provenance=prov
    )
    data_model = next(m["updateDataModel"]["value"] for m in msgs if "updateDataModel" in m)
    # Server deterministically projected What-If baseline from D1 row 0 ("revenue" = 200.0)
    assert data_model["whatif"]["wf1"]["controls"][0]["baseline"] == 200.0
    assert data_model["whatif"]["wf1"]["metrics"][0]["baseline"] == 200.0
    # Truncated D1 disables share derivation in OperationView
    assert data_model["operations"]["op1"]["allow_share"] is False

    # Reject inline business numbers on new data components
    with pytest.raises(ValidationError):
        ShowUiArgs.model_validate(
            {
                "dataset": "D1",
                "nodes": [{"id": "root", "component": "StatGrid", "dataset": "D1", "values": [999]}],
            }
        )

    # Reject unsafe HTML/script in node text
    with pytest.raises(ValidationError):
        ShowUiArgs.model_validate(
            {
                "dataset": "D1",
                "nodes": [{"id": "root", "component": "Summary", "title": "<script>alert(1)</script>"}],
            }
        )

    # Reject WhatIf formula with division by zero at baseline or unknown variable
    bad_whatif = ShowUiArgs.model_validate(
        {
            "dataset": "D1",
            "nodes": [
                {
                    "id": "root",
                    "component": "WhatIfSimulator",
                    "dataset": "D1",
                    "whatif_controls": [{"key": "x", "label": "X", "min": 0, "max": 10, "default": 0}],
                    "whatif_metrics": [{"label": "Bad", "expr": "100 / x"}],
                }
            ],
        }
    )
    with pytest.raises(ValueError, match="无法求值"):
        validate_show_ui_v2(bad_whatif, datasets, metas)
