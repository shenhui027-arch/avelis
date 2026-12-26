"""选择下钻的 HTTP、来源授权和 PostgreSQL 取数回归。"""

from __future__ import annotations

import time
import uuid
from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from avelis import modelcfg, usage
from avelis.api import ask
from avelis.api.deps import current_user, get_session
from avelis.ask import agent, service
from avelis.ask.intent import Intent
from avelis.config import get_settings
from avelis.connectors.postgres import PostgresConnector
from avelis.db import get_engine, session_scope
from avelis.governance.errors import GovernanceError
from avelis.i18n import translate
from avelis.models import (
    AnalysisDataset,
    AnalysisRun,
    AnalysisStep,
    Answer,
    AskThread,
    Asset,
    AssetColumn,
    AssetColumnPolicy,
    AssetRlsPolicy,
    AssetVersion,
    CollectionRun,
    ColumnVersion,
    Datasource,
    Domain,
    DomainMember,
    Metric,
    MetricVersion,
    User,
)

pytestmark = pytest.mark.db
SELECTION = "/api/ask/selection"
DRILL = "/api/ask/drill"
START = "2026-04-01"
END = "2026-04-03"


@pytest.fixture
def drill(factory, monkeypatch, request):
    owner, member, other = factory.user(("admin",)), factory.user(), factory.user()
    metric_code = factory.metric(owner, member)
    schema = f"drill_{uuid.uuid4().hex[:10]}"
    settings = replace(get_settings(), ask_live_check=False)
    database = make_url(settings.database_url)
    statements = []

    def no_model(*args, **kwargs):
        pytest.fail("选择下钻不能进入模型调用、构建或额度预检")

    monkeypatch.setattr(usage, "enforce_llm_preflight", no_model)
    monkeypatch.setattr(modelcfg, "build_chat_model", no_model)
    monkeypatch.setattr(agent, "run_turn", no_model)
    monkeypatch.setattr(agent, "_invoke_ask_model", no_model)
    monkeypatch.setattr(service, "get_settings", lambda: settings)
    monkeypatch.setattr(service, "_cache_get", lambda key: None)
    monkeypatch.setattr(service, "_cache_put", lambda *args: None)

    class RecordingConnector(PostgresConnector):
        def execute_select(self, sql_text, **kwargs):
            statements.append(sql_text)
            return super().execute_select(sql_text, **kwargs)

    connector = RecordingConnector(
        host=database.host,
        port=database.port,
        user=database.username,
        password=database.password,
        options={"database": database.database, "schemas": [schema]},
    )
    monkeypatch.setattr(service, "query_connector", lambda *args: connector)

    manufacturing = getattr(request, "param", None) == "manufacturing"
    table = "wafer_runs" if manufacturing else "sales"
    dimension, scope, measure = ("equipment", "stage", "wafers") if manufacturing else ("region", "channel", "amount")
    columns = [("day", "date"), (dimension, "text"), (scope, "text"), (measure, "numeric")]
    with get_engine().begin() as connection:
        connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
        connection.exec_driver_sql(
            f'CREATE TABLE "{schema}".{table} (day date NOT NULL, {dimension} text NOT NULL, '
            f"{scope} text NOT NULL, {measure} numeric NOT NULL)"
        )
        connection.exec_driver_sql(
            f'INSERT INTO "{schema}".{table} VALUES (%s, %s, %s, %s)',
            [
                (START, "ETCH-01", "ETCH", 23),
                (START, "ETCH-02", "ETCH", 10),
                ("2026-04-02", "ETCH-01", "ETCH", 25),
                (END, "ETCH-01", "CLEAN", 11),
            ]
            if manufacturing
            else [
                ("2026-03-31", "north", "online", "101.00"),
                (START, "north", "online", "10.11"),
                (START, "north", "online", "1.01"),
                ("2026-04-02", "north", "online", "20.02"),
                (END, "north", "online", "30.03"),
                ("2026-04-04", "north", "online", "104.00"),
                (START, "south", "online", "4.00"),
                (START, "north", "store", "200.00"),
            ],
        )

    with session_scope() as session:
        metric = session.scalar(select(Metric).where(Metric.code == metric_code))
        data_domain = Domain(code=schema, name="生产数据域" if manufacturing else "销售数据域", owner_id=owner)
        source = Datasource(
            name=schema,
            kind="postgres",
            host=database.host,
            port=database.port,
            options={"database": database.database, "schemas": [schema]},
        )
        thread = AskThread(
            user_id=member, title="按设备查看刻蚀片数" if manufacturing else "按地区查看线上金额", status="active"
        )
        session.add_all([data_domain, source, thread])
        session.flush()
        session.add_all(
            [
                DomainMember(domain_id=data_domain.id, user_id=member, role="viewer"),
                DomainMember(domain_id=data_domain.id, user_id=other, role="viewer"),
                DomainMember(domain_id=metric.domain_id, user_id=other, role="viewer"),
            ]
        )
        collection = CollectionRun(datasource_id=source.id, trigger="manual", status="succeeded")
        asset = Asset(
            datasource_id=source.id,
            kind="table",
            catalog_name=database.database,
            db_name=schema,
            name=table,
            domain_id=data_domain.id,
        )
        session.add_all([collection, asset])
        session.flush()
        observed = AssetVersion(
            asset_id=asset.id,
            version_no=1,
            observed_run_id=collection.id,
            last_seen_run_id=collection.id,
            kind=asset.kind,
            catalog_name=asset.catalog_name,
            db_name=asset.db_name,
            name=asset.name,
            content_hash="a" * 64,
        )
        session.add(observed)
        session.flush()
        for ordinal, (name, data_type) in enumerate(columns, 1):
            column = AssetColumn(asset_id=asset.id, name=name)
            session.add(column)
            session.flush()
            session.add(
                ColumnVersion(
                    asset_version_id=observed.id,
                    column_id=column.id,
                    ordinal=ordinal,
                    name=name,
                    data_type=data_type,
                )
            )
        asset.current_version_id = observed.id
        version = MetricVersion(
            metric_id=metric.id,
            version_no=1,
            status="published",
            description="刻蚀片数" if manufacturing else "线上销售金额",
            base_asset_id=asset.id,
            expression=f"SUM(b.{measure})",
            time_column="b.day",
            timezone="UTC",
            dimensions=[{"name": name, "column": f"b.{name}"} for name in (dimension, scope)],
            unit="片" if manufacturing else "元",
            created_by=owner,
        )
        session.add(version)
        session.flush()
        intent = Intent.model_validate(
            {
                "metric_code": metric.code,
                "start_date": START,
                "end_date": END,
                "filters": [{"dimension": scope, "values": ["ETCH" if manufacturing else "online"]}],
                "group_by": [dimension],
                "share_by": [] if manufacturing else [dimension],
                "order": "desc",
                "limit": 1,
            }
        )
        user = session.get(User, member)
        started = time.monotonic()
        source_answer = service.start_answer(session, user, thread.title, "test", thread.id)
        catalog = service.Catalog([], {metric.code: (metric, version)})
        service.fulfil(session, user, intent, source_answer, catalog)
        service.finish_answer(session, user, source_answer, started)
        assert source_answer.status == "answered", source_answer.message
        assert [row[0] for row in source_answer.result["rows"]] == ["ETCH-01" if manufacturing else "north"]

        run = AnalysisRun(user_id=member, question=thread.title, trigger="manual", status="succeeded")
        session.add(run)
        session.flush()
        # query_metric 生成的分析答案无问数会话，其来源由持久化的 run、step 和 dataset 绑定。
        analysis_answer = Answer(
            question=f"[分析 {run.id}] {thread.title}",
            asked_by=member,
            status="answered",
            model_adapter="test",
            metric_version_ids=source_answer.metric_version_ids,
            intent=source_answer.intent,
            sql=source_answer.sql,
            result=source_answer.result,
            evidence=source_answer.evidence,
        )
        session.add(analysis_answer)
        session.flush()
        dataset = AnalysisDataset(
            run_id=run.id,
            seq=1,
            kind="governed",
            title=thread.title,
            answer_id=analysis_answer.id,
            columns=analysis_answer.result["columns"],
            rows=analysis_answer.result["rows"],
            meta={"metric_version_ids": [version.id], "intent": analysis_answer.intent},
        )
        session.add(dataset)
        session.flush()
        session.add_all(
            [
                AnalysisStep(
                    run_id=run.id, seq=1, kind="tool", tool="query_metric", status="ok", dataset_id=dataset.id
                ),
                AnalysisStep(
                    run_id=run.id,
                    seq=2,
                    kind="tool",
                    tool="show_ui",
                    status="ok",
                    dataset_id=dataset.id,
                    args={"dataset": "D1", "components": ["chart"], "chart_kind": "bar"},
                    output={"ok": True, "dataset": "D1"},
                ),
            ]
        )
        ids = SimpleNamespace(
            answer=source_answer.id,
            analysis_answer=analysis_answer.id,
            run=run.id,
            asset=asset.id,
            version=version.id,
            source_domain=data_domain.id,
        )
    statements.clear()

    app = FastAPI()
    app.include_router(ask.router)

    @app.exception_handler(GovernanceError)
    async def governance_error(_, exc):
        return JSONResponse(status_code=exc.status_code, content={"detail": translate(exc.message), **exc.detail})

    actor = SimpleNamespace(id=member)

    def current_actor(session: Session = Depends(get_session)):
        return session.get(User, actor.id)

    app.dependency_overrides[current_user] = current_actor
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, ids=ids, member=member, other=other, actor=actor, statements=statements)


def selection(answer_id, **overrides):
    return {"answer_id": answer_id, "dimension": "region", "value": "north", **overrides}


@pytest.mark.parametrize("drill", ["manufacturing"], indirect=True)
def test_equipment_drill_keeps_stage_and_excludes_another_machine(drill):
    response = drill.client.post(DRILL, json=selection(drill.ids.answer, dimension="equipment", value="ETCH-01"))
    assert response.status_code == 200, response.text
    answer = response.json()
    assert answer["result"]["units"]["value"]["unit"] == "片"
    assert [(day, int(count)) for day, count in answer["result"]["rows"]] == [(START, 23), ("2026-04-02", 25)]
    assert answer["intent"]["filters"] == [
        {"dimension": "stage", "values": ["ETCH"]},
        {"dimension": "equipment", "values": ["ETCH-01"]},
    ]


def test_reader_with_narrower_rls_only_sees_current_denominator(drill):
    with session_scope() as session:
        session.add(
            AssetRlsPolicy(
                asset_id=drill.ids.asset,
                name="当前用户只能查看北区",
                scope_type="user",
                scope_value=drill.member,
                predicate_sql="region = 'north'",
            )
        )
    response = drill.client.post(SELECTION, json=selection(drill.ids.answer))
    assert response.status_code == 200, response.text
    answer = response.json()
    assert Decimal(str(answer["evidence"]["share_denominator"])) == Decimal("61.17")
    assert Decimal(str(answer["result"]["rows"][0][-1])) == 1
    assert "65.17" not in response.text


def test_selection_rechecks_current_total_beyond_top_one(drill):
    response = drill.client.post(SELECTION, json=selection(drill.ids.answer))
    assert response.status_code == 200, response.text
    answer = response.json()
    assert answer["id"] == drill.ids.answer and answer["status"] == "answered"
    assert [row[0] for row in answer["result"]["rows"]] == ["north"]
    assert Decimal(str(answer["evidence"]["share_denominator"])) == Decimal("65.17")
    assert drill.statements


def test_zero_base_remains_zero_and_does_not_produce_a_share(drill):
    with session_scope() as session:
        schema = session.get(Asset, drill.ids.asset).db_name
        with get_engine().begin() as connection:
            connection.exec_driver_sql(f"""UPDATE "{schema}".sales SET amount = CASE
                WHEN region = 'north' THEN 1 ELSE -4 END WHERE channel = 'online'""")
    response = drill.client.post(SELECTION, json=selection(drill.ids.answer))
    assert response.status_code == 200, response.text
    answer = response.json()
    assert Decimal(str(answer["evidence"]["share_denominator"])) == 0
    assert answer["result"]["rows"][0][-1] is None


@pytest.mark.parametrize("source", ["ask", "analysis"])
def test_selected_region_keeps_window_and_filters_and_checks_daily_totals(drill, source):
    ids = drill.ids
    payload = (
        selection(ids.answer)
        if source == "ask"
        else selection(ids.analysis_answer, run_id=ids.run, step_seq=2, time_grain="day")
    )
    response = drill.client.post(DRILL, json=payload)
    assert response.status_code == 200, response.text
    answer = response.json()
    assert answer["id"] != payload["answer_id"]
    assert answer["status"] == "answered" and answer["model_adapter"] == "selection"
    assert answer["asked_by"] == drill.member
    assert answer["metric_version_ids"] == [ids.version]
    intent = answer["intent"]
    assert (intent["start_date"], intent["end_date"], intent["time_grain"]) == (START, END, "day")
    assert intent["group_by"] == intent["share_by"] == []
    assert intent["order"] is None and intent["limit"] is None
    assert {f["dimension"]: f["values"] for f in intent["filters"]} == {
        "channel": ["online"],
        "region": ["north"],
    }
    result = answer["result"]
    assert len(result["rows"]) == 3
    amounts = {day: Decimal(str(amount)) for day, amount in result["rows"]}
    assert amounts == {START: Decimal("11.12"), "2026-04-02": Decimal("20.02"), END: Decimal("30.03")}
    assert sum(amounts.values()) == Decimal("61.17")
    assert answer["sql"] in drill.statements
    assert drill.client.get(f"/api/answers/{answer['id']}").status_code == 404
    with session_scope() as session:
        assert session.get(Answer, answer["id"]).origin == "selection"
        assert session.get(Answer, payload["answer_id"]).intent["share_by"] == ["region"]


def test_source_ownership_and_step_binding_are_required(drill):
    ids = drill.ids
    wrong_bindings = [
        selection(ids.analysis_answer),
        selection(ids.analysis_answer, run_id=ids.run, step_seq=1),
        selection(ids.answer, run_id=ids.run, step_seq=2),
    ]
    for payload in wrong_bindings:
        response = drill.client.post(DRILL, json=payload)
        assert response.status_code == 404, response.text

    drill.actor.id = drill.other
    for payload in [selection(ids.answer), selection(ids.analysis_answer, run_id=ids.run, step_seq=2)]:
        response = drill.client.post(DRILL, json=payload)
        assert response.status_code == 404, response.text
    assert drill.statements == []


def test_tampered_values_and_revoked_sources_are_hidden(drill):
    ids = drill.ids
    missing = drill.client.post(DRILL, json=selection(uuid.uuid4().hex))
    tampered = drill.client.post(DRILL, json=selection(ids.answer, value="south"))
    assert missing.status_code == tampered.status_code == 404
    assert tampered.json() == missing.json()

    with session_scope() as session:
        session.execute(
            delete(DomainMember).where(
                DomainMember.domain_id == ids.source_domain, DomainMember.user_id == drill.member
            )
        )
    for payload in [selection(ids.answer), selection(ids.analysis_answer, run_id=ids.run, step_seq=2)]:
        revoked = drill.client.post(DRILL, json=payload)
        assert revoked.status_code == 404, revoked.text
        assert revoked.json() == missing.json()
    assert drill.statements == []


@pytest.mark.parametrize("policy", ["rls", "pii"])
def test_current_policy_cannot_be_bypassed_with_a_historical_visible_value(drill, policy):
    with session_scope() as session:
        if policy == "rls":
            session.add(
                AssetRlsPolicy(
                    asset_id=drill.ids.asset,
                    name="当前用户只能查看南区",
                    scope_type="user",
                    scope_value=drill.member,
                    predicate_sql="region = 'south'",
                )
            )
        else:
            session.add(AssetColumnPolicy(asset_id=drill.ids.asset, column_name="region", masking_strategy="redact"))
    for endpoint in [SELECTION, DRILL]:
        response = drill.client.post(endpoint, json=selection(drill.ids.answer))
        assert response.status_code == 404, response.text
    assert drill.statements  # 历史答案仍含北区，当前策略在重新取数时生效。
    with session_scope() as session:
        generated = select(Answer.id).where(Answer.asked_by == drill.member, Answer.origin == "selection")
        assert session.scalar(generated) is None


@pytest.mark.parametrize(("grain", "period"), [("week", "2026-03-30"), ("month", "2026-04")])
def test_selection_groups_at_supported_grains_without_widening_filters(drill, grain, period):
    response = drill.client.post(DRILL, json=selection(drill.ids.answer, time_grain=grain))
    assert response.status_code == 200, response.text
    answer = response.json()
    intent = answer["intent"]
    assert (intent["start_date"], intent["end_date"], intent["time_grain"]) == (START, END, grain)
    assert {f["dimension"]: f["values"] for f in intent["filters"]} == {"channel": ["online"], "region": ["north"]}
    assert [(key, Decimal(str(amount))) for key, amount in answer["result"]["rows"]] == [(period, Decimal("61.17"))]
    assert answer["sql"] in drill.statements


@pytest.mark.parametrize("overrides", [{"time_grain": "hour"}, {"time_grain": "quarter"}, {"limit": 100}])
def test_request_cannot_choose_unsupported_grain_or_override_query(drill, overrides):
    response = drill.client.post(DRILL, json=selection(drill.ids.answer, **overrides))
    assert response.status_code == 422, response.text
    assert drill.statements == []


def test_changed_published_version_returns_conflict_before_query(drill):
    with session_scope() as session:
        first = session.get(MetricVersion, drill.ids.version)
        session.add(
            MetricVersion(
                metric_id=first.metric_id,
                version_no=2,
                status="published",
                description=first.description,
                base_asset_id=first.base_asset_id,
                expression="SUM(b.amount) * 2",
                time_column=first.time_column,
                timezone=first.timezone,
                dimensions=first.dimensions,
                unit=first.unit,
                created_by=first.created_by,
            )
        )
    response = drill.client.post(DRILL, json=selection(drill.ids.answer))
    assert response.status_code == 409, response.text
    assert drill.statements == []
