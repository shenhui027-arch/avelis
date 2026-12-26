"""Wave 1 数据治理增强 API 单元测试：总览、版本 Diff、血缘增强、批量操作、安全模拟预览与变更知悉。"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from sqlalchemy import JSON, MetaData, create_engine, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from avelis.api import catalog, governance
from avelis.api.deps import current_user, get_session
from avelis.db import Base
from avelis.governance.errors import GovernanceError
from avelis.models import (
    Asset,
    AssetColumn,
    AssetColumnPolicy,
    AssetRlsPolicy,
    AssetVersion,
    AuditEvent,
    ChangeEvent,
    ChangeSet,
    CollectionRun,
    ColumnVersion,
    Datasource,
    Definition,
    Domain,
    DomainMember,
    Impact,
    LineageEdge,
    LineageNote,
    Metric,
    MetricVersion,
    ParseResult,
    ReviewTask,
    User,
    UserRole,
    VerifiedQuery,
)


def _sqlite_metadata() -> MetaData:
    md = MetaData()
    for table in Base.metadata.tables.values():
        copied = table.to_metadata(md)
        for col in copied.columns:
            if isinstance(col.type, JSONB):
                col.type = JSON()
    return md


def _make_session() -> Session:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    _sqlite_metadata().create_all(engine)
    return Session(engine, expire_on_commit=False)


def _make_client(session: Session, user: User) -> TestClient:
    app = FastAPI()

    @app.exception_handler(GovernanceError)
    def _handle_gov(_req: Request, exc: GovernanceError):
        return JSONResponse(status_code=exc.status_code, content={"detail": str(exc.message)})

    app.include_router(catalog.router)
    app.include_router(governance.router)

    def _override_session():
        yield session

    app.dependency_overrides[get_session] = _override_session
    app.dependency_overrides[current_user] = lambda: user
    return TestClient(app)


def _seed(session: Session):
    admin = User(id="u-admin", username="admin", display_name="管理员", password_hash="x")
    steward = User(id="u-steward", username="steward", display_name="维护者", password_hash="x")
    analyst = User(id="u-analyst", username="analyst", display_name="分析师", password_hash="x")
    other = User(id="u-other", username="other", display_name="他域用户", password_hash="x")

    session.add_all(
        [
            admin,
            steward,
            analyst,
            other,
            UserRole(user_id=admin.id, role="admin"),
            UserRole(user_id=steward.id, role="steward"),
            UserRole(user_id=analyst.id, role="analyst"),
            Domain(id="d-vis", code="vis", name="可见域", owner_id=steward.id),
            Domain(id="d-vis2", code="vis2", name="可见域二", owner_id=steward.id),
            Domain(id="d-hid", code="hid", name="隐藏域", owner_id=other.id),
            DomainMember(domain_id="d-vis", user_id=steward.id, role="owner"),
            DomainMember(domain_id="d-vis2", user_id=steward.id, role="owner"),
            DomainMember(domain_id="d-vis", user_id=analyst.id, role="viewer"),
            DomainMember(domain_id="d-hid", user_id=other.id, role="owner"),
            Datasource(id="ds-1", name="数仓", kind="fake", host="localhost", port=1),
            CollectionRun(id="run-1", datasource_id="ds-1", trigger="manual", status="done"),
            CollectionRun(id="run-2", datasource_id="ds-1", trigger="manual", status="done"),
        ]
    )

    # 资产：orders（有两版）与 daily（视图），隐藏域 payroll
    a_orders = Asset(
        id="a-orders",
        datasource_id="ds-1",
        kind="table",
        catalog_name="c",
        db_name="dw",
        name="orders",
        domain_id="d-vis",
        current_version_id="av-orders-2",
    )
    a_daily = Asset(
        id="a-daily",
        datasource_id="ds-1",
        kind="view",
        catalog_name="c",
        db_name="dw",
        name="daily_summary",
        domain_id="d-vis",
        current_version_id="av-daily-1",
    )
    a_hidden = Asset(
        id="a-hidden",
        datasource_id="ds-1",
        kind="table",
        catalog_name="c",
        db_name="hr",
        name="payroll",
        domain_id="d-hid",
        current_version_id="av-hid-1",
    )
    session.add_all([a_orders, a_daily, a_hidden])

    # 版本快照
    av1 = AssetVersion(
        id="av-orders-1",
        asset_id="a-orders",
        version_no=1,
        observed_run_id="run-1",
        last_seen_run_id="run-1",
        kind="table",
        catalog_name="c",
        db_name="dw",
        name="orders",
        comment="旧表注释",
        content_hash="h1",
    )
    av2 = AssetVersion(
        id="av-orders-2",
        asset_id="a-orders",
        version_no=2,
        observed_run_id="run-2",
        last_seen_run_id="run-2",
        kind="table",
        catalog_name="c",
        db_name="dw",
        name="orders",
        comment="新表注释",
        content_hash="h2",
    )
    av_daily = AssetVersion(
        id="av-daily-1",
        asset_id="a-daily",
        version_no=1,
        observed_run_id="run-1",
        last_seen_run_id="run-1",
        kind="view",
        catalog_name="c",
        db_name="dw",
        name="daily_summary",
        content_hash="hd1",
    )
    session.add_all([av1, av2, av_daily])

    c_id = AssetColumn(id="col-id", asset_id="a-orders", name="id")
    c_amt = AssetColumn(id="col-amt", asset_id="a-orders", name="amount")
    c_email = AssetColumn(id="col-email", asset_id="a-orders", name="email")
    c_region = AssetColumn(id="col-region", asset_id="a-orders", name="region")
    c_legacy = AssetColumn(id="col-legacy", asset_id="a-orders", name="legacy_col", status="deleted")
    c_d_amt = AssetColumn(id="col-d-amt", asset_id="a-daily", name="total_amount")
    c_h_sal = AssetColumn(id="col-h-sal", asset_id="a-hidden", name="salary")
    session.add_all([c_id, c_amt, c_email, c_region, c_legacy, c_d_amt, c_h_sal])

    session.add_all(
        [
            ColumnVersion(
                id="cv-1-id",
                asset_version_id="av-orders-1",
                column_id="col-id",
                ordinal=1,
                name="id",
                data_type="INT",
                nullable=False,
                is_key=True,
                comment="主键",
            ),
            ColumnVersion(
                id="cv-1-amt",
                asset_version_id="av-orders-1",
                column_id="col-amt",
                ordinal=2,
                name="amount",
                data_type="INT",
                nullable=True,
                is_key=False,
                comment="金额",
            ),
            ColumnVersion(
                id="cv-1-leg",
                asset_version_id="av-orders-1",
                column_id="col-legacy",
                ordinal=3,
                name="legacy_col",
                data_type="VARCHAR(32)",
                nullable=True,
                is_key=False,
                comment="旧列",
            ),
            ColumnVersion(
                id="cv-2-id",
                asset_version_id="av-orders-2",
                column_id="col-id",
                ordinal=1,
                name="id",
                data_type="INT",
                nullable=False,
                is_key=True,
                comment="主键",
            ),
            ColumnVersion(
                id="cv-2-amt",
                asset_version_id="av-orders-2",
                column_id="col-amt",
                ordinal=2,
                name="amount",
                data_type="DECIMAL(18,2)",
                nullable=True,
                is_key=False,
                comment="实付金额",
            ),
            ColumnVersion(
                id="cv-2-email",
                asset_version_id="av-orders-2",
                column_id="col-email",
                ordinal=3,
                name="email",
                data_type="VARCHAR(128)",
                nullable=True,
                is_key=False,
                comment="邮箱",
            ),
            ColumnVersion(
                id="cv-2-reg",
                asset_version_id="av-orders-2",
                column_id="col-region",
                ordinal=4,
                name="region",
                data_type="VARCHAR(32)",
                nullable=True,
                is_key=False,
                comment=None,
            ),
            ColumnVersion(
                id="cv-d-amt",
                asset_version_id="av-daily-1",
                column_id="col-d-amt",
                ordinal=1,
                name="total_amount",
                data_type="DECIMAL(18,2)",
                nullable=True,
                is_key=False,
                comment="总金额",
            ),
        ]
    )

    session.add_all(
        [
            Definition(
                id="def-daily-1",
                asset_version_id="av-daily-1",
                dialect="postgres",
                raw_sql="SELECT SUM(amount) AS total_amount FROM c.dw.orders",
                canonical_sql="SELECT SUM(amount) AS total_amount FROM c.dw.orders",
                canonical_hash="dh1",
            ),
            ParseResult(
                id="pr-daily-1",
                definition_id="def-daily-1",
                parser_version="1",
                status="parsed",
                details={},
            ),
        ]
    )

    # 血缘边
    session.add_all(
        [
            LineageEdge(
                id="le-1",
                source_asset_id="a-orders",
                source_ref="c.dw.orders",
                source_column="amount",
                target_asset_id="a-daily",
                target_ref="c.dw.daily_summary",
                target_column="total_amount",
                relation="value_aggregated",
                origin="parsed",
                expression="SUM(amount)",
            ),
            LineageEdge(
                id="le-2",
                source_asset_id="a-orders",
                source_ref="c.dw.orders",
                source_column="region",
                target_asset_id="a-daily",
                target_ref="c.dw.daily_summary",
                target_column=None,
                relation="group_by",
                origin="parsed",
            ),
            LineageEdge(
                id="le-hid",
                source_asset_id="a-hidden",
                source_ref="c.hr.payroll",
                source_column="salary",
                target_asset_id="a-daily",
                target_ref="c.dw.daily_summary",
                target_column="total_amount",
                relation="value_direct",
                origin="parsed",
            ),
        ]
    )

    # 安全策略
    session.add_all(
        [
            AssetColumnPolicy(
                id="cp-email",
                asset_id="a-orders",
                column_name="email",
                classification="pii",
                masking_strategy="mask",
                exempt_roles=["admin"],
            ),
            AssetColumnPolicy(
                id="cp-hid",
                asset_id="a-hidden",
                column_name="salary",
                classification="confidential",
                masking_strategy="redact",
                exempt_roles=[],
            ),
            AssetRlsPolicy(
                id="rls-role",
                asset_id="a-orders",
                name="分析师区域限制",
                scope_type="role",
                scope_value="analyst",
                predicate_sql="region = 'east'",
                enabled=True,
            ),
            AssetRlsPolicy(
                id="rls-user",
                asset_id="a-orders",
                name="本人数据",
                scope_type="all",
                scope_value=None,
                predicate_sql="email <> :current_username",
                enabled=True,
            ),
        ]
    )

    # 指标与版本
    m1 = Metric(
        id="m-1", code="m_total", name="总额指标", domain_id="d-vis", owner_id=steward.id, created_by=steward.id
    )
    m2 = Metric(id="m-2", code="m_hid", name="隐藏指标", domain_id="d-hid", owner_id=other.id, created_by=other.id)
    session.add_all([m1, m2])

    mv1 = MetricVersion(
        id="mv-1",
        metric_id="m-1",
        version_no=1,
        status="published",
        description="初版",
        kind="base",
        base_asset_id="a-orders",
        expression="SUM(amount)",
        time_column="id",
        timezone="UTC",
        unit="元",
        dimensions=[{"name": "region", "column": "region", "label": "区域"}],
        joins=[],
        grain=["id"],
        created_by=steward.id,
        published_at=datetime.now(UTC).replace(tzinfo=None),
        dependency=[{"asset_id": "a-orders", "column": "amount", "role": "measure"}],
    )
    mv2 = MetricVersion(
        id="mv-2",
        metric_id="m-1",
        version_no=2,
        status="affected",
        description="新版口径",
        kind="base",
        base_asset_id="a-orders",
        expression="SUM(amount) * 1.0",
        time_column="id",
        timezone="UTC",
        unit=None,
        filters="region IS NOT NULL",
        dimensions=[
            {"name": "region", "column": "region", "label": "大区"},
            {"name": "email", "column": "email", "label": "邮箱"},
        ],
        joins=[],
        grain=["id"],
        created_by=steward.id,
        status_reason="字段类型变更",
        dependency=[{"asset_id": "a-orders", "column": "amount", "role": "measure"}],
    )
    mv_hid = MetricVersion(
        id="mv-hid",
        metric_id="m-2",
        version_no=1,
        status="published",
        description="隐藏",
        kind="base",
        base_asset_id="a-hidden",
        expression="SUM(salary)",
        time_column="salary",
        timezone="UTC",
        unit="元",
        dimensions=[],
        joins=[],
        grain=[],
        created_by=other.id,
    )
    session.add_all([mv1, mv2, mv_hid])

    # 变更集与复核任务
    now = datetime.now(UTC).replace(tzinfo=None)
    cs_clean = ChangeSet(
        id="cs-clean",
        run_id="run-1",
        datasource_id="ds-1",
        status="open",
        summary={"event:comment_changed": 1},
        window_end=now,
    )
    cs_blocked = ChangeSet(
        id="cs-blocked",
        run_id="run-2",
        datasource_id="ds-1",
        status="open",
        summary={"event:column_type_changed": 1, "impacts": 1},
        window_end=now,
    )
    session.add_all([cs_clean, cs_blocked])
    session.add_all(
        [
            ChangeEvent(
                id="ce-1",
                change_set_id="cs-clean",
                asset_id="a-orders",
                kind="comment_changed",
                before={},
                after={},
            ),
            ChangeEvent(
                id="ce-2",
                change_set_id="cs-blocked",
                asset_id="a-orders",
                kind="column_type_changed",
                column_name="amount",
                before={"data_type": "INT"},
                after={"data_type": "DECIMAL(18,2)"},
            ),
            Impact(
                id="imp-1",
                change_set_id="cs-blocked",
                object_type="metric_version",
                object_id="mv-2",
                level="affected",
                reason="字段 amount 类型变更",
                path=[],
            ),
            ReviewTask(
                id="rt-1",
                change_set_id="cs-blocked",
                object_type="metric_version",
                object_id="mv-2",
                assignee_id=steward.id,
                status="open",
                note="请复核",
            ),
        ]
    )

    # VQR：一条关联指标编码，一条SQL引用表名，一条隐藏域
    session.add_all(
        [
            VerifiedQuery(
                id="vq-1",
                domain_id="d-vis",
                title="标准总额查询",
                question="查询总额",
                sql_text="SELECT SUM(amount) FROM c.dw.orders",
                metric_codes=["m_total"],
                status="approved",
                created_by=steward.id,
            ),
            VerifiedQuery(
                id="vq-2",
                domain_id="d-vis",
                title="表引用查询",
                question="查列表",
                sql_text="SELECT id FROM orders LIMIT 10",
                metric_codes=[],
                status="approved",
                created_by=steward.id,
            ),
            VerifiedQuery(
                id="vq-hid",
                domain_id="d-hid",
                title="隐藏域查询",
                question="薪资",
                sql_text="SELECT * FROM orders",
                metric_codes=["m_total"],
                status="approved",
                created_by=other.id,
            ),
        ]
    )

    # 草稿字段说明（写入与当前字段血缘匹配的 basis_hash）
    session.flush()
    from avelis.governance import dossier as gov_dossier

    daily_fields = {f["column"]: f["basis_hash"] for f in gov_dossier.field_lineage(session, a_daily)}
    session.add(
        LineageNote(
            id="ln-1",
            asset_id="a-daily",
            column_name="total_amount",
            text="由 orders.amount 汇总得到",
            status="draft",
            origin="model",
            basis_hash=daily_fields.get("total_amount"),
            created_by=steward.id,
            updated_at=now,
            created_at=now,
        )
    )
    session.commit()
    return {"admin": admin, "steward": steward, "analyst": analyst, "other": other}


def test_live_metric_is_counted_independently_of_latest_revision():
    with _make_session() as session:
        users = _seed(session)
        client = _make_client(session, users["steward"])
        original, revised = (session.get(MetricVersion, vid) for vid in ("mv-1", "mv-2"))
        for status in ("draft", "pending_review", "affected", "published", "archived"):
            revised.status = status
            if status == "published":
                original.status = "archived"
            session.commit()
            response = client.get("/api/governance/overview")
            assert response.status_code == 200
            semantic = response.json()["semantic"]
            assert semantic["total_metrics"] == 1
            assert semantic["published_metrics"] == (0 if status == "archived" else 1)
            assert semantic["draft_metrics"] == int(status == "draft")
            assert semantic["pending_review_metrics"] == int(status == "pending_review")
            assert semantic["affected_metrics"] == int(status == "affected")


def test_governance_overview_scoping_and_honesty():
    session = _make_session()
    users = _seed(session)
    client = _make_client(session, users["steward"])

    resp = client.get("/api/governance/overview")
    assert resp.status_code == 200
    data = resp.json()
    # 只统计可见域（a-orders, a-daily），不包含隐藏域 a-hidden
    assert data["metadata"]["total_assets"] == 2
    assert data["semantic"]["total_metrics"] == 1
    assert data["semantic"]["affected_metrics"] == 1
    assert data["semantic"]["unit_missing_metrics"] == 1
    assert data["security"]["pii_columns"] == 1
    assert data["security"]["confidential_columns"] == 0
    assert data["security"]["active_rls_policies"] == 2
    assert data["changes"]["open_review_tasks"] == 1
    assert data["health_score"]["overall"] is not None
    assert any(i["kind"] == "affected_metric" for i in data["top_issues"])

    # 指定无资产的新域 d-vis2 时，分母为 0 诚实返回 None
    empty_resp = client.get("/api/governance/overview?domain_id=d-vis2")
    assert empty_resp.status_code == 200
    empty_data = empty_resp.json()
    assert empty_data["metadata"]["total_assets"] == 0
    assert empty_data["health_score"]["overall"] is None
    assert empty_data["health_score"]["metadata"] is None


def test_asset_and_metric_version_diffs():
    session = _make_session()
    users = _seed(session)
    client = _make_client(session, users["steward"])

    # 资产 Diff：v1 -> v2
    r = client.get("/api/assets/a-orders/versions/diff")
    assert r.status_code == 200
    d = r.json()
    assert d["has_previous"] is True
    assert d["summary"]["added_count"] == 2
    assert d["summary"]["removed_count"] == 1
    assert d["summary"]["modified_count"] == 1
    assert d["summary"]["table_comment_changed"] is True
    assert {c["name"] for c in d["columns"]["added"]} == {"email", "region"}
    assert [c["name"] for c in d["columns"]["removed"]] == ["legacy_col"]
    assert d["columns"]["modified"][0]["name"] == "amount"

    # 单版本资产：has_previous = False
    r_single = client.get("/api/assets/a-daily/versions/diff")
    assert r_single.status_code == 200
    assert r_single.json()["has_previous"] is False

    # 隐藏域资产 404
    assert client.get("/api/assets/a-hidden/versions/diff").status_code == 404

    # 指标 Diff：v1 -> v2
    rm = client.get("/api/metrics/m-1/versions/diff")
    assert rm.status_code == 200
    md = rm.json()
    assert md["has_previous"] is True
    for key in ("expression", "filters", "unit", "description", "dimensions"):
        assert key in md["changed_fields"]
    assert len(md["dimensions"]["added"]) == 1
    assert len(md["dimensions"]["modified"]) == 1

    # 隐藏指标 404
    assert client.get("/api/metrics/m-2/versions/diff").status_code == 404


def test_lineage_graph_enhanced_and_change_set_vqrs():
    session = _make_session()
    users = _seed(session)
    client = _make_client(session, users["steward"])

    rg = client.get("/api/lineage/graph?metric_id=m-1")
    assert rg.status_code == 200
    g = rg.json()
    assert g["stats"]["metric_id"] == "m-1"
    assert g["stats"]["node_count"] == 2
    assert g["stats"]["column_edge_count"] == 2
    orders_node = next(n for n in g["nodes"] if n["id"] == "a-orders")
    assert orders_node["metric_count"] == 1
    assert orders_node["affected_metric_count"] == 1
    edge = g["edges"][0]
    assert edge["column_edge_count"] == 2
    assert edge["relation_counts"]["value_aggregated"] == 1
    assert edge["relation_counts"]["group_by"] == 1

    # 变更详情补充受影响标准查询（不含隐藏域 VQR）
    rcs = client.get("/api/change-sets/cs-blocked")
    assert rcs.status_code == 200
    vqs = rcs.json()["verified_queries"]
    vq_ids = {v["id"] for v in vqs}
    assert vq_ids == {"vq-1", "vq-2"}
    by_id = {v["id"]: v for v in vqs}
    assert by_id["vq-1"]["match_reason"] == "metric_code"
    assert by_id["vq-2"]["match_reason"] == "asset_reference"


def test_batch_metrics_and_field_notes_and_acknowledge(monkeypatch):
    from avelis.governance import metrics as gov_metrics

    monkeypatch.setattr(gov_metrics.cache, "invalidate_tag", lambda *_a, **_kw: None)
    session = _make_session()
    users = _seed(session)
    steward_client = _make_client(session, users["steward"])
    analyst_client = _make_client(session, users["analyst"])

    # 批量调整指标业务域（steward 可将 m-1 移至 d-vis2，隐藏 m-2 失败）
    rb = steward_client.post(
        "/api/metrics/batch",
        json={"action": "assign_domain", "metric_ids": ["m-1", "m-2"], "domain_id": "d-vis2"},
    )
    assert rb.status_code == 200
    bd = rb.json()
    assert bd["succeeded"] == 1
    assert bd["failed"] == 1
    assert session.get(Metric, "m-1").domain_id == "d-vis2"

    # 批量归档：mv-1 归档成功，隐藏域 mv-hid 失败
    ra = steward_client.post(
        "/api/metrics/batch",
        json={"action": "archive", "version_ids": ["mv-1", "mv-hid"], "reason": "下线旧版"},
    )
    assert ra.status_code == 200
    assert ra.json()["succeeded"] == 1
    assert ra.json()["failed"] == 1
    assert session.get(MetricVersion, "mv-1").status == "archived"

    # 批量确认资产字段说明草稿
    rc = steward_client.post(
        "/api/assets/a-daily/fields/confirm-batch",
        json={"confirm_all_drafts": True},
    )
    assert rc.status_code == 200
    assert rc.json()["total"] == 1
    assert rc.json()["succeeded"] == 1
    note = session.get(LineageNote, "ln-1")
    assert note.status == "confirmed"

    # 变更集批量知悉：cs-clean 成功，cs-blocked 因存在未处理复核任务被拒绝
    rack = steward_client.post(
        "/api/changesets/acknowledge-batch",
        json={"change_set_ids": ["cs-clean", "cs-blocked"], "note": "已核对"},
    )
    assert rack.status_code == 200
    ack_data = rack.json()
    assert ack_data["succeeded"] == 1
    assert ack_data["failed"] == 1
    assert session.get(ChangeSet, "cs-clean").status == "resolved"
    assert session.get(ChangeSet, "cs-blocked").status == "open"
    assert session.scalar(select(AuditEvent).where(AuditEvent.action == "change_set.acknowledge")) is not None

    # 普通分析师无权批量知悉
    assert (
        analyst_client.post("/api/changesets/acknowledge-batch", json={"change_set_ids": ["cs-blocked"]}).status_code
        == 403
    )


def test_security_preview_simulation():
    session = _make_session()
    users = _seed(session)
    client = _make_client(session, users["steward"])

    # 分析师：email 脱敏，命中 2 条 RLS
    r_analyst = client.post(
        "/api/assets/a-orders/security/preview",
        json={"target_roles": ["analyst"], "target_username": "alice", "for_llm": False},
    )
    assert r_analyst.status_code == 200
    da = r_analyst.json()
    email_col = next(c for c in da["columns"] if c["column"] == "email")
    assert email_col["effective_masked"] is True
    assert email_col["preview_output"] != email_col["preview_input"]
    assert len(da["rls_policies"]) == 2
    assert "'alice'" in da["combined_where_sql"]
    assert "'east'" in da["combined_where_sql"]

    # 管理员正常模式豁免脱敏；但 for_llm=True 强制脱敏
    r_admin = client.post(
        "/api/assets/a-orders/security/preview",
        json={"target_roles": ["admin"], "for_llm": False},
    )
    email_admin = next(c for c in r_admin.json()["columns"] if c["column"] == "email")
    assert email_admin["exempt_matched"] is True
    assert email_admin["effective_masked"] is False

    r_llm = client.post(
        "/api/assets/a-orders/security/preview",
        json={"target_roles": ["admin"], "for_llm": True},
    )
    email_llm = next(c for c in r_llm.json()["columns"] if c["column"] == "email")
    assert email_llm["exempt_matched"] is False
    assert email_llm["effective_masked"] is True


def test_overview_matches_object_visibility_and_has_constant_query_count_for_history():
    from sqlalchemy import event

    from avelis.governance import access
    from avelis.governance.overview import build_overview

    with _make_session() as session:
        users = _seed(session)
        steward, other = users["steward"], users["other"]
        for kind, target in [
            ("metric", "m-1"),
            ("metric", "m-2"),
            ("metric_version", "mv-hid"),
            ("asset", "a-hidden"),
            ("asset", "a-daily"),
            ("verified_query", "vq-hid"),
            ("verified_query", "vq-1"),
            ("user", steward.id),
            ("experience", "missing"),
        ]:
            session.add(
                ReviewTask(
                    change_set_id="cs-blocked", object_type=kind, object_id=target, assignee_id=other.id, status="open"
                )
            )
        session.commit()
        tasks = list(session.scalars(select(ReviewTask)))
        for user in users.values():
            expected = sum(
                t.assignee_id == user.id or access.can_see_object(session, user, t.object_type, t.object_id)
                for t in tasks
            )
            result = build_overview(session, user)
            assert result["changes"]["open_review_tasks"] == expected
        calls = []
        event.listen(session.bind, "before_cursor_execute", lambda *args: calls.append(args[2]))
        first = build_overview(session, steward, "d-vis")["changes"]
        assert first["open_review_tasks"] == 3
        before = len(calls)
        base = session.get(MetricVersion, "mv-2")
        values = {
            c.name: getattr(base, c.name)
            for c in MetricVersion.__table__.columns
            if c.name not in {"id", "version_no", "status"}
        }
        for n in range(3, 103):
            session.add(MetricVersion(id=f"extra-{n}", version_no=n, status="archived", **values))
            session.add(
                ReviewTask(
                    change_set_id="cs-blocked",
                    object_type="metric_version",
                    object_id=f"extra-{n}",
                    assignee_id=other.id,
                    status="open",
                )
            )
        session.commit()
        calls.clear()
        after = build_overview(session, steward, "d-vis")["changes"]
        assert len(calls) <= before
        assert after["open_review_tasks"] == first["open_review_tasks"] + 100
        assert after["my_open_review_tasks"] == first["my_open_review_tasks"]


def test_bulk_docs_preserve_comment_inheritance_and_visibility():
    from avelis.governance.column_docs import asset_docs, bulk_asset_docs

    with _make_session() as session:
        _seed(session)
        assets = list(session.scalars(select(Asset)))
        for can_see in (lambda a: True, lambda a: a.id != "a-orders", lambda _: False):
            bulk = bulk_asset_docs(session, assets, can_see=can_see)
            assert {a.id: bulk.get(a.id, []) for a in assets} == {
                a.id: asset_docs(session, a, can_see=can_see) for a in assets
            }
