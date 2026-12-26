"""MCP Apps 跨宿主交互 UI 资源、严格 CSP、OAuth Scope、行级/受限权限隔离与降级契约测试。"""

from __future__ import annotations

import json
import re
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from mcp_types import CLIENT_CAPABILITIES_META_KEY, CLIENT_INFO_META_KEY, PROTOCOL_VERSION_META_KEY
from sqlalchemy import JSON, MetaData, create_engine, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from avelis.analysis.ui import CATALOG_V2, FORBIDDEN_INLINE_DATA_KEYS, V2_DATA_COMPONENTS
from avelis.ask import service as ask_service
from avelis.config import ConfigError, Settings, build_settings
from avelis.connectors.base import QueryResult
from avelis.db import Base
from avelis.mcp import apps
from avelis.mcp.server import create_mcp_app, protected_resource_routes
from avelis.models import (
    AnalysisDataset,
    AnalysisRun,
    AnalysisStep,
    AppSetting,
    Asset,
    AssetColumn,
    AssetVersion,
    AuditEvent,
    CollectionRun,
    ColumnVersion,
    Datasource,
    Domain,
    DomainMember,
    LineageEdge,
    Metric,
    MetricVersion,
    OAuthClient,
    OAuthGrant,
    OAuthToken,
    User,
    UserRole,
)
from avelis.oauth.repository import SCOPES, credential_hash

BASE = "https://mcp-apps.example"
RESOURCE = BASE + "/mcp"
RAW_TOKEN = "mcp-apps-test-only-opaque-token"
START = date(2026, 1, 1)
END = date(2026, 1, 31)


def _rpc_message(method: str, params: dict | None = None) -> dict:
    merged = {
        "_meta": {
            PROTOCOL_VERSION_META_KEY: "2026-07-28",
            CLIENT_CAPABILITIES_META_KEY: {},
            CLIENT_INFO_META_KEY: {"name": "mcp-apps-tests", "version": "1.0"},
        }
    }
    if params:
        merged.update(params)
    return {"jsonrpc": "2.0", "id": 1, "method": method, "params": merged}


def _headers(method: str, *, token: str | None = RAW_TOKEN, name: str | None = None) -> dict[str, str]:
    hdrs = {
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": "2026-07-28",
        "Mcp-Method": method,
    }
    if name:
        hdrs["Mcp-Name"] = name
    if token:
        hdrs["Authorization"] = "Bearer " + token
    return hdrs


def _build_env(monkeypatch, *, apps_enabled: bool = True):
    settings = Settings(
        database_url="sqlite://",
        redis_url="redis://unused",
        secret="mcp-apps-test-secret",
        public_url=BASE,
        mcp_enabled=True,
        mcp_apps_enabled=apps_enabled,
        ask_live_check=False,
    )
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    metadata = MetaData()
    for table in Base.metadata.tables.values():
        copied = table.to_metadata(metadata)
        for column in copied.columns:
            if isinstance(column.type, JSONB):
                column.type = JSON()
    metadata.create_all(engine)
    maker = sessionmaker(engine, expire_on_commit=False)

    with maker.begin() as session:
        session.add_all(
            [
                User(id="reader", username="reader", display_name="读者甲", password_hash="unused"),
                User(id="other", username="other", display_name="读者乙", password_hash="unused"),
                UserRole(user_id="reader", role="analyst"),
                UserRole(user_id="other", role="analyst"),
                Domain(id="visible", code="domain_a", name="域甲", owner_id="reader"),
                Domain(id="hidden", code="domain_b", name="域乙", owner_id="other"),
                DomainMember(user_id="reader", domain_id="visible", role="viewer"),
                DomainMember(user_id="other", domain_id="hidden", role="viewer"),
                Datasource(id="ds", name="离线数据源", kind="postgres", host="offline", port=1),
                CollectionRun(id="col-run", datasource_id="ds", trigger="manual", status="succeeded"),
                AppSetting(key="model_policy", value={"send_results": True, "send_code": True}),
                OAuthClient(
                    id="client-rec",
                    client_id="apps-client",
                    client_name="Apps test client",
                    source="dynamic",
                    redirect_uris=["https://client.example/cb"],
                    scope=" ".join(SCOPES),
                    grant_types=["authorization_code"],
                    response_types=["code"],
                ),
                OAuthGrant(
                    id="grant-reader",
                    client_record_id="client-rec",
                    user_id="reader",
                    scope=" ".join(SCOPES),
                ),
                OAuthGrant(
                    id="grant-other",
                    client_record_id="client-rec",
                    user_id="other",
                    scope=" ".join(SCOPES),
                ),
            ]
        )
        for asset_id, domain_id in (("asset", "visible"), ("upstream", "visible"), ("hidden_asset", "hidden")):
            session.add(
                Asset(
                    id=asset_id,
                    datasource_id="ds",
                    kind="table",
                    catalog_name="catalog",
                    db_name="schema_a",
                    name=asset_id,
                    domain_id=domain_id,
                    current_version_id=asset_id + "-v1",
                )
            )
            session.add(
                AssetVersion(
                    id=asset_id + "-v1",
                    asset_id=asset_id,
                    version_no=1,
                    observed_run_id="col-run",
                    last_seen_run_id="col-run",
                    kind="table",
                    catalog_name="catalog",
                    db_name="schema_a",
                    name=asset_id,
                    content_hash="hash",
                )
            )
            for ordinal, (col_name, data_type) in enumerate(
                (("value_a", "numeric"), ("day_a", "date"), ("dim_a", "text"))
            ):
                session.add(AssetColumn(id=asset_id + col_name, asset_id=asset_id, name=col_name))
                session.add(
                    ColumnVersion(
                        id=asset_id + col_name + "v",
                        asset_version_id=asset_id + "-v1",
                        column_id=asset_id + col_name,
                        ordinal=ordinal,
                        name=col_name,
                        data_type=data_type,
                    )
                )
        session.add_all(
            [
                LineageEdge(
                    id="edge-visible",
                    origin="manual",
                    source_asset_id="upstream",
                    source_ref="catalog.schema_a.upstream",
                    source_column="value_a",
                    target_asset_id="asset",
                    target_column="value_a",
                    relation="value_direct",
                ),
                LineageEdge(
                    id="edge-hidden",
                    origin="manual",
                    source_asset_id="asset",
                    source_ref="catalog.schema_a.asset",
                    source_column="value_a",
                    target_asset_id="hidden_asset",
                    target_column="value_a",
                    relation="value_direct",
                ),
                Metric(
                    id="metric",
                    code="metric_a",
                    name="指标甲",
                    domain_id="visible",
                    owner_id="reader",
                    created_by="reader",
                ),
                MetricVersion(
                    id="metric-v1",
                    metric_id="metric",
                    version_no=1,
                    status="published",
                    description="口径甲说明",
                    base_asset_id="asset",
                    expression="SUM(b.value_a)",
                    time_column="b.day_a",
                    timezone="UTC",
                    created_by="reader",
                    unit="单位甲",
                    dimensions=[{"name": "dim_a", "column": "b.dim_a", "label": "维度甲"}],
                ),
            ]
        )

    class Connector:
        def freshness(self, tables):
            return {"as_of": "2026-01-31T00:00:00Z"}

        def execute_select(self, sql, **kwargs):
            # 返回已脱敏/行级过滤后的受控数据
            return QueryResult(
                columns=["dim_a", "value"],
                rows=[["分组甲", 120], ["分组乙", 85]],
                truncated=False,
            )

    monkeypatch.setattr(ask_service, "get_settings", lambda: settings)
    monkeypatch.setattr(ask_service, "query_connector", lambda *args: Connector())
    monkeypatch.setattr(ask_service, "freshness_boundary", lambda *args: {})
    monkeypatch.setattr(ask_service, "_cache_get", lambda *args: None)
    monkeypatch.setattr(ask_service, "_cache_put", lambda *args: None)

    child = create_mcp_app(settings, session_maker=maker)

    @asynccontextmanager
    async def lifespan(_app):
        async with child.router.lifespan_context(child):
            yield

    app = FastAPI(lifespan=lifespan)
    app.router.routes.extend(protected_resource_routes(settings))
    app.mount("/", child)
    return engine, maker, settings, app


def _seed_token(
    maker, *, raw: str = RAW_TOKEN, token_id: str = "tok-1", user_id: str = "reader", scope: str | None = None
):
    now = datetime.now(timezone.utc)
    with maker.begin() as session:
        session.add(
            OAuthToken(
                id=token_id,
                access_token_hash=credential_hash(raw),
                refresh_token_hash=None,
                client_record_id="client-rec",
                client_id="apps-client",
                user_id=user_id,
                grant_id="grant-reader" if user_id == "reader" else "grant-other",
                scope=scope if scope is not None else " ".join(SCOPES),
                resource=RESOURCE,
                family_id="fam-" + token_id,
                issued_at=now,
                expires_at=now + timedelta(seconds=900),
            )
        )


@pytest.fixture
def mcp_apps_env(monkeypatch):
    engine, maker, settings, app = _build_env(monkeypatch, apps_enabled=True)
    try:
        with TestClient(app, base_url=BASE) as client:
            yield SimpleNamespace(client=client, maker=maker, settings=settings)
    finally:
        engine.dispose()


@pytest.fixture
def mcp_apps_disabled_env(monkeypatch):
    engine, maker, settings, app = _build_env(monkeypatch, apps_enabled=False)
    try:
        with TestClient(app, base_url=BASE) as client:
            yield SimpleNamespace(client=client, maker=maker, settings=settings)
    finally:
        engine.dispose()


def test_config_mcp_apps_enabled_default_and_env_override():
    default_cfg = build_settings({"AVELIS_SECRET": "test-secret-mcp-apps"})
    assert default_cfg.mcp_apps_enabled is True
    assert default_cfg.mcp.apps_enabled is True

    disabled_cfg = build_settings({"AVELIS_SECRET": "test-secret-mcp-apps", "AVELIS_MCP_APPS_ENABLED": "false"})
    assert disabled_cfg.mcp_apps_enabled is False
    assert disabled_cfg.mcp.apps_enabled is False

    with pytest.raises(ConfigError, match="AVELIS_MCP_APPS_ENABLED"):
        build_settings({"AVELIS_SECRET": "test-secret-mcp-apps", "AVELIS_MCP_APPS_ENABLED": "maybe"})


def test_resources_list_and_read_expose_strict_csp_and_html(mcp_apps_env):
    _seed_token(mcp_apps_env.maker)
    listed = mcp_apps_env.client.post("/mcp", json=_rpc_message("resources/list"), headers=_headers("resources/list"))
    assert listed.status_code == 200, listed.text
    resources = listed.json()["result"]["resources"]
    by_uri = {item["uri"]: item for item in resources}
    assert set(by_uri) == {
        apps.URI_METRIC_ANSWER,
        apps.URI_ANALYSIS_SURFACE,
        apps.URI_LINEAGE_EXPLORER,
    }
    for uri, item in by_uri.items():
        assert item["mimeType"] == apps.MCP_APP_MIME_TYPE
        ui_meta = item["_meta"]["ui"]
        assert ui_meta["csp"] == {
            "connectDomains": [],
            "resourceDomains": [],
            "frameDomains": [],
            "baseUriDomains": [],
        }
        assert ui_meta["prefersBorder"] is True

        read = mcp_apps_env.client.post(
            "/mcp",
            json=_rpc_message("resources/read", {"uri": uri}),
            headers=_headers("resources/read", name=uri),
        )
        assert read.status_code == 200, read.text
        contents = read.json()["result"]["contents"]
        assert len(contents) == 1
        doc = contents[0]
        assert doc["mimeType"] == apps.MCP_APP_MIME_TYPE
        assert doc["_meta"]["ui"]["csp"] == ui_meta["csp"]
        html_text = doc["text"]
        assert f'content="{apps.RESOURCES_BY_URI[uri].view}"' in html_text
        # 禁止外部脚本/样式表链接
        assert not re.search(r"<script[^>]+src=", html_text, re.I)
        assert not re.search(r'<link[^>]+rel=["\']stylesheet["\'][^>]+href=', html_text, re.I)

    with mcp_apps_env.maker() as session:
        events = list(session.scalars(select(AuditEvent).where(AuditEvent.action == "mcp.resource.read")))
        assert len(events) == 3
        assert {e.object_id for e in events} == set(by_uri)
        assert RAW_TOKEN not in repr([e.detail for e in events])


def test_fallback_html_shell_when_bundle_missing(tmp_path):
    missing = tmp_path / "does-not-exist.html"
    for uri in apps.RESOURCES_BY_URI:
        doc = apps.render_app_html(uri, bundle_path=missing)
        assert 'data-avelis-fallback="true"' in doc
        assert "default-src 'none'" in doc
        assert "ui/initialize" in doc
        assert "eval(" not in doc and "new Function(" not in doc
        assert not re.search(r"<script[^>]+src=", doc, re.I)


def test_built_bundle_is_self_contained_and_under_size_limit():
    if not apps.STATIC_BUNDLE_PATH.is_file():
        pytest.skip("mcp-app.html bundle not built")
    raw = apps.STATIC_BUNDLE_PATH.read_text(encoding="utf-8")
    assert len(raw.encode("utf-8")) < 10 * 1024 * 1024
    assert "default-src 'none'" in raw
    assert not re.search(r"<script[^>]+src=", raw, re.I)
    assert not re.search(r'<link[^>]+rel=["\']stylesheet["\'][^>]+href=', raw, re.I)
    rendered = apps.render_app_html(apps.URI_METRIC_ANSWER)
    assert 'name="avelis-mcp-view" content="metric-answer"' in rendered
    assert 'data-avelis-fallback="true"' not in rendered


def test_tools_list_attaches_meta_ui_only_to_app_enabled_tools(mcp_apps_env):
    _seed_token(mcp_apps_env.maker)
    res = mcp_apps_env.client.post("/mcp", json=_rpc_message("tools/list"), headers=_headers("tools/list"))
    assert res.status_code == 200, res.text
    tools = {t["name"]: t for t in res.json()["result"]["tools"]}

    for tool_name, expected_uri in apps.TOOL_UI_RESOURCES.items():
        assert tools[tool_name]["_meta"]["ui"] == {
            "resourceUri": expected_uri,
            "visibility": ["model", "app"],
        }
    assert "_meta" not in tools["search_metrics"] or "ui" not in (tools["search_metrics"].get("_meta") or {})


def test_apps_disabled_degrades_cleanly(mcp_apps_disabled_env):
    _seed_token(mcp_apps_disabled_env.maker)
    listed = mcp_apps_disabled_env.client.post(
        "/mcp", json=_rpc_message("resources/list"), headers=_headers("resources/list")
    )
    assert listed.status_code == 200, listed.text
    assert listed.json()["result"]["resources"] == []

    read = mcp_apps_disabled_env.client.post(
        "/mcp",
        json=_rpc_message("resources/read", {"uri": apps.URI_METRIC_ANSWER}),
        headers=_headers("resources/read", name=apps.URI_METRIC_ANSWER),
    )
    assert read.status_code in (200, 400)
    assert "error" in read.json()

    tools_res = mcp_apps_disabled_env.client.post(
        "/mcp", json=_rpc_message("tools/list"), headers=_headers("tools/list")
    )
    for tool in tools_res.json()["result"]["tools"]:
        assert not (tool.get("_meta") or {}).get("ui")

    call_res = mcp_apps_disabled_env.client.post(
        "/mcp",
        json=_rpc_message(
            "tools/call",
            {
                "name": "lineage_neighbors",
                "arguments": {"asset_id": "asset", "direction": "both", "depth": 1},
            },
        ),
        headers=_headers("tools/call", name="lineage_neighbors"),
    )
    assert call_res.status_code == 200, call_res.text
    result = call_res.json()["result"]
    assert result["isError"] is False
    assert "ui" not in (result.get("_meta") or {})
    assert "avelis" not in (result.get("_meta") or {})


@pytest.mark.parametrize(
    "uri,required_scope",
    [
        (apps.URI_METRIC_ANSWER, "ask:execute"),
        (apps.URI_ANALYSIS_SURFACE, "analysis:run"),
        (apps.URI_LINEAGE_EXPLORER, "lineage:read"),
    ],
)
def test_resources_read_enforces_oauth_scope_and_auth(mcp_apps_env, uri, required_scope):
    unauth = mcp_apps_env.client.post(
        "/mcp",
        json=_rpc_message("resources/read", {"uri": uri}),
        headers=_headers("resources/read", token=None, name=uri),
    )
    assert unauth.status_code == 401

    other_scopes = " ".join(s for s in SCOPES if s != required_scope)
    _seed_token(mcp_apps_env.maker, raw="limited-token", token_id="tok-lim", scope=other_scopes)
    listed = mcp_apps_env.client.post(
        "/mcp", json=_rpc_message("resources/list"), headers=_headers("resources/list", token="limited-token")
    )
    assert listed.status_code == 200
    assert {item["uri"] for item in listed.json()["result"]["resources"]} == {
        spec.uri for spec in apps.APP_RESOURCES if spec.required_scope != required_scope
    }
    denied = mcp_apps_env.client.post(
        "/mcp",
        json=_rpc_message("resources/read", {"uri": uri}),
        headers=_headers("resources/read", token="limited-token", name=uri),
    )
    assert denied.status_code == 200
    assert "error" in denied.json()
    assert "insufficient_scope" in denied.json()["error"]["message"]


@pytest.mark.parametrize("condition", ["empty_scope", "single_scope", "password_change", "inactive"])
def test_listed_resources_match_account_and_scope(mcp_apps_env, condition):
    spec = apps.APP_RESOURCES[0]
    _seed_token(mcp_apps_env.maker, scope="" if condition == "empty_scope" else spec.required_scope)
    with mcp_apps_env.maker.begin() as session:
        user = session.get(User, "reader")
        user.is_active = condition != "inactive"
        user.must_change_password = condition == "password_change"
    listed = mcp_apps_env.client.post("/mcp", json=_rpc_message("resources/list"), headers=_headers("resources/list"))
    read = mcp_apps_env.client.post(
        "/mcp",
        json=_rpc_message("resources/read", {"uri": spec.uri}),
        headers=_headers("resources/read", name=spec.uri),
    )
    if condition == "inactive":
        assert listed.status_code == read.status_code == 401
        return
    assert listed.status_code == read.status_code == 200
    expected = {s.uri for s in apps.APP_RESOURCES if s.required_scope == spec.required_scope}
    allowed = condition == "single_scope"
    assert {item["uri"] for item in listed.json()["result"]["resources"]} == (expected if allowed else set())
    assert ("result" in read.json()) is allowed


def test_resources_list_and_read_respect_mode_switches(mcp_apps_env):
    _seed_token(mcp_apps_env.maker)
    with mcp_apps_env.maker.begin() as session:
        session.add(AppSetting(key="mcp_modes", value={"context": True, "delegation": False}))

    listed = mcp_apps_env.client.post("/mcp", json=_rpc_message("resources/list"), headers=_headers("resources/list"))
    uris = {item["uri"] for item in listed.json()["result"]["resources"]}
    assert apps.URI_ANALYSIS_SURFACE not in uris
    assert {apps.URI_METRIC_ANSWER, apps.URI_LINEAGE_EXPLORER} == uris

    blocked = mcp_apps_env.client.post(
        "/mcp",
        json=_rpc_message("resources/read", {"uri": apps.URI_ANALYSIS_SURFACE}),
        headers=_headers("resources/read", name=apps.URI_ANALYSIS_SURFACE),
    )
    assert "error" in blocked.json()


def test_ask_metric_attaches_governed_surface_and_preserves_legacy_output(mcp_apps_env):
    _seed_token(mcp_apps_env.maker)
    resp = mcp_apps_env.client.post(
        "/mcp",
        json=_rpc_message(
            "tools/call",
            {
                "name": "ask_metric",
                "arguments": {
                    "metric": "metric_a",
                    "start_date": START.isoformat(),
                    "end_date": END.isoformat(),
                    "dimensions": ["dim_a"],
                },
            },
        ),
        headers=_headers("tools/call", name="ask_metric"),
    )
    assert resp.status_code == 200, resp.text
    result = resp.json()["result"]
    assert result["isError"] is False

    # 100% 向下兼容：原有文本 JSON 与 structuredContent 完整保留
    legacy = json.loads(result["content"][0]["text"])
    assert legacy["status"] == "answered"
    assert legacy["data_returned"] is True
    assert legacy["result"]["rows"] == [["分组甲", 120], ["分组乙", 85]]
    assert result["structuredContent"]["answer_id"] == legacy["answer_id"]

    # MCP Apps 结构化载荷：_meta.ui + _meta.avelis（严禁内联编造数字）
    assert result["_meta"]["ui"] == {
        "resourceUri": apps.URI_METRIC_ANSWER,
        "visibility": ["model", "app"],
    }
    avelis_meta = result["_meta"]["avelis"]
    assert avelis_meta["view"] == "metric-answer"
    assert avelis_meta["datasets"]["D1"]["rows"] == [["分组甲", 120], ["分组乙", 85]]
    create_msg = avelis_meta["surface"][0]["createSurface"]
    assert create_msg["catalogId"] == CATALOG_V2
    for node in create_msg["components"]:
        if node["component"] in V2_DATA_COMPONENTS:
            assert not (FORBIDDEN_INLINE_DATA_KEYS & set(node.keys()))
            assert node["dataset"] == "D1"

    # 关闭 send_results 外发时严禁泄露任何数据行
    with mcp_apps_env.maker.begin() as session:
        session.get(AppSetting, "model_policy").value = {"send_results": False, "send_code": True}
    resp_no_data = mcp_apps_env.client.post(
        "/mcp",
        json=_rpc_message(
            "tools/call",
            {
                "name": "ask_metric",
                "arguments": {
                    "metric": "metric_a",
                    "start_date": START.isoformat(),
                    "end_date": END.isoformat(),
                    "dimensions": ["dim_a"],
                },
            },
        ),
        headers=_headers("tools/call", name="ask_metric"),
    )
    no_data_meta = resp_no_data.json()["result"]["_meta"]["avelis"]
    assert no_data_meta["datasets"] == {}
    assert no_data_meta["meta"]["data_returned"] is False
    assert "分组甲" not in json.dumps(no_data_meta, ensure_ascii=False)


def test_lineage_neighbors_isolates_hidden_domain_assets(mcp_apps_env):
    _seed_token(mcp_apps_env.maker)
    resp = mcp_apps_env.client.post(
        "/mcp",
        json=_rpc_message(
            "tools/call",
            {
                "name": "lineage_neighbors",
                "arguments": {"asset_id": "asset", "direction": "both", "depth": 2},
            },
        ),
        headers=_headers("tools/call", name="lineage_neighbors"),
    )
    assert resp.status_code == 200, resp.text
    result = resp.json()["result"]
    assert result["isError"] is False
    assert result["_meta"]["ui"]["resourceUri"] == apps.URI_LINEAGE_EXPLORER
    lineage = result["_meta"]["avelis"]["lineage"]
    node_ids = {n["id"] for n in lineage["nodes"]}
    assert node_ids == {"asset", "upstream"}
    assert "hidden_asset" not in json.dumps(result, ensure_ascii=False)


def test_analysis_surface_isolates_restricted_datasets_and_rejects_inline_numbers(mcp_apps_env):
    _seed_token(mcp_apps_env.maker)
    _seed_token(mcp_apps_env.maker, raw="other-token", token_id="tok-other", user_id="other")
    with mcp_apps_env.maker.begin() as session:
        run = AnalysisRun(
            id="run-1",
            user_id="reader",
            question="跨数据集分析",
            trigger="mcp",
            status="succeeded",
            report={"title": "分析结论", "summary": "概要"},
            verification={"ok": True},
        )
        session.add(run)
        session.flush()
        d1 = AnalysisDataset(
            id="ds-visible",
            run_id="run-1",
            seq=1,
            kind="governed",
            title="可见数据集",
            columns=["dim_a", "value"],
            rows=[["分组甲", 120], ["分组乙", 85]],
            meta={"asset_ids": ["asset"], "metric_version_ids": ["metric-v1"]},
            truncated=False,
        )
        d2 = AnalysisDataset(
            id="ds-hidden",
            run_id="run-1",
            seq=2,
            kind="governed",
            title="受限数据集",
            columns=["dim_a", "secret_val"],
            rows=[["绝密行", 999999]],
            meta={"asset_ids": ["hidden_asset"], "metric_version_ids": []},
            truncated=False,
        )
        session.add_all([d1, d2])
        session.flush()
        # 故意写入一个引用受限数据集 D2 且试图内联数字的恶意 show_ui 步骤，验证二次防线会拒绝它
        session.add(
            AnalysisStep(
                id="step-ui-bad",
                run_id="run-1",
                seq=1,
                kind="tool",
                tool="show_ui",
                args={
                    "datasets": ["D1", "D2"],
                    "nodes": [
                        {"id": "root", "component": "Grid", "children": ["t_bad"]},
                        {"id": "t_bad", "component": "DataTable", "dataset": "D2", "rows": [["fake", 1]]},
                    ],
                },
                status="ok",
                dataset_id="ds-hidden",
                output={},
            )
        )

    resp = mcp_apps_env.client.post(
        "/mcp",
        json=_rpc_message("tools/call", {"name": "get_analysis", "arguments": {"run_id": "run-1"}}),
        headers=_headers("tools/call", name="get_analysis"),
    )
    assert resp.status_code == 200, resp.text
    result = resp.json()["result"]
    assert result["isError"] is False
    assert result["_meta"]["ui"]["resourceUri"] == apps.URI_ANALYSIS_SURFACE
    avelis_meta = result["_meta"]["avelis"]
    assert set(avelis_meta["datasets"]) == {"D1"}
    assert "D2" not in avelis_meta["datasets"]
    assert "D2" in avelis_meta["meta"]["restricted_datasets"]
    serialized = json.dumps(result, ensure_ascii=False)
    assert "绝密行" not in serialized
    assert "999999" not in serialized

    # 非发起人（other）无法访问 reader 的分析运行
    other_resp = mcp_apps_env.client.post(
        "/mcp",
        json=_rpc_message("tools/call", {"name": "get_analysis", "arguments": {"run_id": "run-1"}}),
        headers=_headers("tools/call", name="get_analysis", token="other-token"),
    )
    assert other_resp.json()["result"]["isError"] is True
    assert "分组甲" not in other_resp.text

    # 验证 _sanitize_v2_messages 拒绝内联数字与未授权数据集引用
    bad_inline = [
        {
            "version": "1.0",
            "createSurface": {
                "surfaceId": "s1",
                "catalogId": CATALOG_V2,
                "components": [
                    {"id": "root", "component": "Grid", "children": ["c1"]},
                    {"id": "c1", "component": "DataTable", "dataset": "D1", "rows": [[1, 2]]},
                ],
            },
        }
    ]
    assert apps._sanitize_v2_messages(bad_inline, {"D1"}) is None
    bad_ref = [
        {
            "version": "1.0",
            "createSurface": {
                "surfaceId": "s2",
                "catalogId": CATALOG_V2,
                "components": [
                    {"id": "root", "component": "Grid", "children": ["c1"]},
                    {"id": "c1", "component": "DataTable", "dataset": "D2"},
                ],
            },
        }
    ]
    assert apps._sanitize_v2_messages(bad_ref, {"D1"}) is None
