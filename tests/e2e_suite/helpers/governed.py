"""Real read-only PostgreSQL source for policy, query and connector acceptance."""

from __future__ import annotations

import json
import secrets
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field

import psycopg
from psycopg import sql
from sqlalchemy import select
from sqlalchemy.engine import make_url

from .pg_db import _admin_connection, _create_database, _drop_created
from .query_stub import publish_collected_metric

PHONES = ("13800000001", "13900000002")
MASK = {"classification": "pii", "masking_strategy": "redact"}
EAST = {"name": "east", "predicate_sql": "region = '华东'"}


@contextmanager
def source_database(server):
    """No grants on the app DB. Drop only this fixture's DB and newly created login."""
    assert server.mode == "live_pg", "Requires a disposable AVELIS_E2E_MODE=live_pg environment"
    base = server.db_handle.base_database_url
    url = make_url(base)
    assert url.host in {"127.0.0.1", "localhost", "::1"}
    reader = "e2e_reader_" + uuid.uuid4().hex
    role = sql.Identifier(reader)
    pwd = secrets.token_hex(22)
    name = _create_database(base)
    granted = False
    try:
        with psycopg.connect(
            host=url.host,
            port=url.port,
            user=url.username,
            password=url.password,
            dbname=name,
            autocommit=True,
            connect_timeout=5,
        ) as conn:
            conn.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(role, sql.Literal(pwd)))
            granted = True
            conn.execute("CREATE SCHEMA shop")
            conn.execute("CREATE TABLE shop.orders(dt date, region text, phone text, amount numeric(12,2))")
            conn.execute(
                "INSERT INTO shop.orders VALUES ('2026-10-01','华东',%s,500), ('2026-10-01','华西',%s,700)",
                PHONES,
            )
            conn.execute(sql.SQL("GRANT USAGE ON SCHEMA shop TO {}").format(role))
            conn.execute(sql.SQL("GRANT SELECT ON shop.orders TO {}").format(role))
        creds = {"username": reader, "password": pwd}
        yield {
            "name": name,
            "kind": "postgres",
            "host": url.host,
            "port": url.port,
            "options": {"database": name, "schemas": ["shop"]},
            "collect": dict(creds),
            "query": dict(creds),
        }
    finally:
        _drop_created(base, name)
        if granted:
            with _admin_connection(base) as conn:
                conn.execute(sql.SQL("DROP ROLE {}").format(role))


@contextmanager
def analysis_box(server, *, user="analyst", budget=None):
    """Dispatch the actual analysis tools with the actor's visible catalog."""
    from avelis.analysis.tools import AnalysisToolbox, Budget
    from avelis.ask import service
    from avelis.models import AnalysisRun, User

    with server.db_handle.factory.begin() as session:
        actor = session.scalar(select(User).where(User.username == server.seeded_users[user]["username"]))
        run = AnalysisRun(user_id=actor.id, question="只读分析验收", trigger="manual", status="running")
        session.add(run)
        session.flush()
        box = AnalysisToolbox(
            session, actor, run, service.visible_catalog(session, actor, with_values=False), budget or Budget()
        )
        yield box, run
        run.status = "succeeded"


def query_sql(box, statement):
    return json.loads(box.dispatch("query_sql", {"sql": statement, "purpose": "验收：订单明细"}))


@dataclass
class Source:
    server: object = field(repr=False)
    owner: object = field(repr=False)
    viewer: object = field(repr=False)
    datasource: str
    metric: str
    version: str
    asset: str
    table: str
    code: str
    name: str

    @property
    def path(self):
        return "/api/assets/" + self.asset

    def policies(self):
        response = self.owner.get(self.path + "/security-policies")
        assert response.status_code == 200
        return response.json()

    def mask(self):
        response = self.owner.put(self.path + "/column-policies/phone", json=MASK)
        assert response.status_code == 200, response.text
        assert response.json()["column_name"] == "phone"
        return response.json()

    def restrict(self, **kwargs):
        response = self.owner.post(self.path + "/rls-policies", json={**EAST, **kwargs})
        assert response.status_code == 201, response.text
        return response.json()

    def ask(self, *, request_id=None):
        response = self.viewer.post(
            "/api/ask",
            json={"question": f"2026-10-01 {self.name} 按phone"},
            headers={"X-Request-Id": request_id} if request_id else {},
        )
        assert response.status_code == 200, response.text
        answer = response.json()
        assert answer["status"] == "answered", answer.get("error_code")
        assert answer["result"]["rows"] and "phone" in answer["result"]["columns"]
        return answer

    def explore(self):
        with analysis_box(self.server) as (box, run):
            output = query_sql(
                box, f"SELECT o.phone AS contact, o.region, o.amount FROM {self.table} AS o ORDER BY o.region"
            )
            assert "error" not in output, output
            saved = box.datasets()[output["dataset"]]
            assert saved.rows and output["rows"]
            meta = saved.meta
            url = f"/api/analysis/runs/{run.id}/datasets/{saved.seq}/csv"
            rows = list(saved.rows)
        response = self.viewer.get(url)
        assert response.status_code == 200, response.text
        return output, meta, rows, response.text

    def verify_audit(self):
        from avelis.models import AuditEvent

        with self.server.db_handle.factory() as session:
            actions = set(session.scalars(select(AuditEvent.action).where(AuditEvent.object_id == self.asset)))
        assert {"asset_rls_policy.create", "asset_column_policy.upsert"} <= actions


def published_source(server, owner, admin, viewer, payload):
    suffix = uuid.uuid4().hex[:8]
    name = "订单金额" + suffix
    code = "orders_" + suffix
    response = owner.post("/api/datasources", json=payload)
    ds_id, metric_id, version_id = publish_collected_metric(
        owner,
        admin,
        server.default_domain_id,
        response,
        metric_code=code,
        metric_name=name,
    )
    assets = owner.get(f"/api/assets?datasource_id={ds_id}").json()
    (asset,) = [a for a in assets if a["qualified"].endswith(".shop.orders")]
    return Source(server, owner, viewer, ds_id, metric_id, version_id, asset["id"], asset["qualified"], code, name)


def phones(answer):
    result = answer["result"]
    return [row[result["columns"].index("phone")] for row in result["rows"]]


def masked(content, count):
    encoded = json.dumps(content, ensure_ascii=False, default=str)
    assert not any(value in encoded for value in PHONES)
    assert encoded.count("[REDACTED]") >= count


def checked_target(admin, url):
    assert url.startswith("http://127.0.0.1:")
    model = "gpt-5-mini"
    created = admin.post(
        "/api/model-providers",
        json={
            "code": "local_" + uuid.uuid4().hex[:8],
            "preset": "openai",
            "base_url": url,
            "api_key": secrets.token_hex(18),
            "models": [{"id": model, "enabled": True, "tool_calling": True}],
        },
    )
    assert created.status_code == 201
    provider = created.json()["id"]
    check = admin.post(f"/api/model-providers/{provider}/check", json={"model_id": model})
    assert check.status_code == 200 and check.json()["ok"] and check.json()["tool_calling"]
    return {"provider_id": provider, "model_id": model}


@contextmanager
def outbound(admin, url=None, *, tasks=("ask", "explain")):
    """Explicit opt-in only for the per-case loopback model and MCP client."""
    previous = admin.get("/api/model-settings").json()["policy"]["send_results"]
    assignments = {}
    if url:
        target = checked_target(admin, url)
        assignments = {k: target for k in tasks}
    settings = admin.put("/api/model-settings", json={"assignments": assignments, "policy": {"send_results": True}})
    assert settings.status_code == 200, settings.text
    try:
        yield assignments
    finally:
        restored = admin.put(
            "/api/model-settings",
            json={
                "assignments": {k: None for k in assignments},
                "policy": {"send_results": previous},
            },
        )
        assert restored.status_code == 200
        assert admin.get("/api/model-settings").json()["policy"]["send_results"] is previous


WINDOW_SQL = (
    "SELECT region, dt, amount, "
    "ROW_NUMBER() OVER (PARTITION BY region ORDER BY amount DESC) AS rn, "
    "LAG(amount, 1) OVER (PARTITION BY region ORDER BY dt) AS prev_amt FROM shop.orders"
)


def validate_sql(dialect, statement):
    from avelis.analysis.explore import PROFILES, BoundColumn, BoundTable, ExploreRejected, validate

    columns = (BoundColumn("region", "varchar(20)"), BoundColumn("dt", "date"), BoundColumn("amount", "decimal(12,2)"))
    table = BoundTable("orders", "v1", "101", "catalog1", "shop", "orders", "table", columns)

    def resolve(catalog, db, name):
        if catalog not in (None, table.catalog) or (db, name) != (table.db, table.name):
            raise ExploreRejected("binding", "asset_not_visible", "不可见资产")
        return table

    return validate(statement, PROFILES[dialect], resolve, max_rows=100)


def assert_sql_blocked(dialect, statement):
    import pytest

    from avelis.analysis.explore import ExploreRejected

    with pytest.raises(ExploreRejected) as failed:
        validate_sql(dialect, statement)
    detail = failed.value.view()
    assert detail["sent_to_database"] is False and detail["stage"] in {"parse", "syntax"}


@contextmanager
def checked_pool(factory):
    """Observe the managed application pool while probing an isolated target."""
    from threading import Event

    from sqlalchemy import event

    from .client import AvelisClient

    with factory(env_overrides={"AVELIS_DB_POOL_SIZE": "1"}) as server, source_database(server) as payload:
        with AvelisClient(server.base_url) as client:
            user = server.seeded_users["steward"]
            assert client.login(user["username"], user["password"]).status_code == 200
            response = client.post("/api/datasources", json=payload)
            assert response.status_code == 201
            url = "/api/datasources/" + response.json()["id"]
            engine = server.db_handle.engine
            seen = []
            returned = Event()

            def checkout(connection, record, proxy):
                returned.clear()
                seen.append(connection)

            def checkin(connection, record):
                returned.set()

            def probe():
                result = client.post(url + "/test", json={"purpose": "query"})
                assert result.status_code == 200 and result.json()["ok"], result.json().get("error_kind")
                assert result.json()["server_identity"] is None and result.json()["error"] is None
                # FastAPI may finish the DB dependency after the HTTP body was received.
                assert returned.wait(5), "Probe did not return its DB connection"

            event.listen(engine, "checkin", checkin)
            event.listen(engine, "checkout", checkout)
            try:
                yield client, url, probe, seen
            finally:
                event.remove(engine, "checkout", checkout)
                event.remove(engine, "checkin", checkin)


def verified_query(source, admin):
    """One author and a distinct reviewer. Curation must not authorize execution."""
    path = "/api/verified-queries"
    domain = source.server.default_domain_id
    question = source.name + "按区域汇总金额"
    response = source.owner.post(
        path,
        json={
            "domain_id": domain,
            "title": source.name,
            "question": question,
            "sql_text": "SELECT region, SUM(amount) AS value FROM shop.orders GROUP BY region",
            "dialect": "postgres",
            "datasource_id": source.datasource,
            "metric_codes": [source.code],
        },
    )
    assert response.status_code == 201, response.text
    row = response.json()
    assert row["status"] == "draft"
    url = f"{path}/{row['id']}"
    assert source.viewer.get(url).status_code == 404
    submitted = source.owner.post(url + "/submit")
    assert submitted.status_code == 200 and submitted.json()["status"] == "pending_review"
    assert source.owner.post(url + "/approve", json={"note": "self"}).status_code == 403
    approved = admin.post(url + "/approve", json={"note": "verified"})
    assert approved.status_code == 200 and approved.json()["status"] == "approved"
    assert source.viewer.get(url).json()["sql_text"] == row["sql_text"]
    listed = source.viewer.get(path, params={"domain_id": domain, "status": "approved"})
    assert listed.status_code == 200 and row["id"] in [v["id"] for v in listed.json()]
    return approved.json()
