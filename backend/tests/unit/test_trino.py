"""Trino 适配器契约：引擎登记、采集查询的拼装、问数会话属性、错误归类、执行前核对与视图血缘；不连接外部数据库。

行为依据 2026-11-28 在 Trino 482 上的实测（见 connectors/trino.py 模块说明）。
"""

from __future__ import annotations

import pytest
from trino.exceptions import TrinoQueryError, TrinoUserError

from avelis.analysis.explore import profile_for
from avelis.connectors.base import QueryError
from avelis.connectors.trino import (
    CLIENT_SLACK_SECONDS,
    TrinoConnector,
    needs_view_context,
    view_definition_in_context,
)
from avelis.engines import get_engine
from avelis.engines.base import DDL_AUDIT, LIVE_CHECK, METADATA, QUERY, VIEW_LINEAGE
from avelis.lineage.sql import parse_query

VIEW_TEXT = (
    "SELECT\n  u.city\n, SUM(o.amt) total\nFROM\n  (pg.public.orders o\n"
    "INNER JOIN users u ON (u.user_id = o.user_id))\n"
    "WHERE (o.amt > 0)\nGROUP BY u.city\n"
)


class Cursor:
    def __init__(self, conn):
        self.conn = conn
        self.description = None
        self._rows: list[list] = []
        self.cancelled = False

    def execute(self, sql, params=None):
        self.conn.executed.append(sql)
        for key, result in self.conn.responses:
            if key in sql:
                if isinstance(result, Exception):
                    raise result
                columns, rows = result
                self.description = [(c,) for c in columns]
                self._rows = [list(r) for r in rows]
                return
        raise AssertionError(f"未预期的语句：{sql}")

    def fetchall(self):
        return list(self._rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchmany(self, count):
        self.conn.fetch_counts.append(count)
        return self._rows[:count]

    def cancel(self):
        self.cancelled = True
        self.conn.cancels += 1


class Connection:
    def __init__(self, responses):
        self.responses = responses
        self.executed: list[str] = []
        self.fetch_counts: list[int] = []
        self.cancels = 0
        self.closed = False

    def cursor(self):
        return Cursor(self)

    def close(self):
        self.closed = True


def connector(monkeypatch, responses, options=None):
    conn = Connection(responses)
    calls = []
    c = TrinoConnector("trino", 8080, "query", "", options or {"catalog": "memory", "schemas": ["shop"]})

    def connect(**kwargs):
        calls.append(kwargs)
        return conn

    monkeypatch.setattr(c, "_connect", connect)
    return c, conn, calls


def test_engine_registration():
    engine = get_engine("trino")
    assert engine.label == "Trino" and engine.default_port == 8080
    assert engine.capabilities == frozenset({METADATA, VIEW_LINEAGE, QUERY, LIVE_CHECK}) and not engine.supports(
        DDL_AUDIT
    )
    assert engine.name_levels == ("catalog", "schema", "table") and engine.sql.catalog_in_sql
    assert engine.dialect_for({"catalog": "memory"}).default_catalog == "memory"
    assert engine.collector is TrinoConnector and engine.querier is TrinoConnector
    assert not engine.credentials_required({}) and engine.credentials_required({"auth": "PASSWORD"})
    profile = profile_for("trino")
    assert profile is not None and profile.dialect == "trino" and profile.catalog_in_sql


def test_password_auth_requires_https_and_credentials():
    with pytest.raises(ValueError, match="HTTPS"):
        TrinoConnector("t", 1, "u", "p", {"catalog": "c", "auth": "PASSWORD"})
    with pytest.raises(ValueError, match="账号与口令"):
        TrinoConnector("t", 1, "u", "", {"catalog": "c", "auth": "PASSWORD", "tls_mode": "require"})
    with pytest.raises(ValueError, match="不支持"):
        TrinoConnector("t", 1, "", "", {"catalog": "c", "auth": "KERBEROS"})
    assert TrinoConnector("t", 1, "", "", {"catalog": "c"}).user == "avelis"


def test_connect_maps_tls_and_auth(monkeypatch):
    import trino

    seen = []
    monkeypatch.setattr(trino.dbapi, "connect", lambda **kw: seen.append(kw) or "conn")
    TrinoConnector("t", 8080, "", "", {"catalog": "memory"})._connect(timeout_seconds=9)
    plain = seen[-1]
    assert plain["http_scheme"] == "http" and plain["auth"] is None and plain["user"] == "avelis"
    assert plain["catalog"] == "memory" and plain["request_timeout"] == 9 and "verify" not in plain
    TrinoConnector("t", 8443, "u", "p", {"catalog": "c", "auth": "PASSWORD", "tls_mode": "require"})._connect()
    secure = seen[-1]
    assert secure["http_scheme"] == "https" and secure["verify"] is False
    assert isinstance(secure["auth"], trino.auth.BasicAuthentication)
    TrinoConnector("t", 8443, "u", "p", {"catalog": "c", "auth": "PASSWORD", "tls_mode": "verify-full"})._connect()
    assert seen[-1]["verify"] is True


def io_plan(*tables):
    """EXPLAIN (TYPE IO, FORMAT JSON) 的输出：按 Trino 482 实测的结构，只保留用到的字段。"""
    import json

    return json.dumps(
        {
            "inputTableColumnInfos": [
                {"table": {"catalog": c, "schemaTable": {"schema": s, "table": t}}, "estimate": {}}
                for c, s, t in tables
            ]
        }
    )


def snapshot_responses(views=VIEW_TEXT):
    return [
        ("information_schema.schemata", (["schema_name"], [["shop"], ["default"]])),
        (
            "information_schema.tables",
            (
                ["table_schema", "table_name", "table_type"],
                [["shop", "users", "BASE TABLE"], ["shop", "v_city", "VIEW"]],
            ),
        ),
        (
            "system.jdbc.columns",
            (
                ["table_schem", "table_name", "column_name", "type_name", "is_nullable", "remarks", "ordinal_position"],
                [
                    ["shop", "users", "city", "varchar", "YES", "城市", 2],
                    ["shop", "users", "user_id", "integer", "NO", None, 1],
                    ["shop", "v_city", "city", "varchar", "YES", None, 1],
                    ["shop", "v_city", "total", "decimal(38,2)", "YES", None, 2],
                ],
            ),
        ),
        ("system.metadata.table_comments", (["schema_name", "table_name", "comment"], [["shop", "users", "用户"]])),
        (
            "information_schema.views",
            (["table_schema", "table_name", "view_definition"], [["shop", "v_city", views]] if views else []),
        ),
        ("system.runtime.nodes", (["node_version"], [["482"]])),
        (
            "EXPLAIN (TYPE IO, FORMAT JSON)",
            (["Query Plan"], [[io_plan(("pg", "public", "orders"), ("memory", "shop", "users"))]]),
        ),
    ]


def test_snapshot_collects_tables_views_columns_and_comments(monkeypatch):
    c, conn, _ = connector(monkeypatch, snapshot_responses())
    snap = c.snapshot()
    assets = {a.qualified: a for a in snap.assets}
    assert set(assets) == {"memory.shop.users", "memory.shop.v_city"} and snap.warnings == []
    users = assets["memory.shop.users"]
    assert users.kind == "table" and users.comment == "用户" and users.physical_id is None and users.key_columns == []
    assert [(col.name, col.data_type, col.nullable, col.comment) for col in users.columns] == [
        ("user_id", "integer", False, None),
        ("city", "varchar", True, "城市"),
    ]
    view = assets["memory.shop.v_city"]
    assert view.kind == "view" and view.definition == VIEW_TEXT
    assert snap.server_identity["version"] == "482" and snap.server_identity.get("instance_id") is None
    # 只查配置的 Catalog 与模式；名称以字面量写进 SQL
    assert all("'shop'" in sql for sql in conn.executed if "jdbc.columns" in sql or "information_schema.views" in sql)
    assert any(
        sql.lstrip().upper().startswith("SELECT") and '"memory".information_schema.tables' in sql
        for sql in conn.executed
    )
    assert conn.closed


def test_snapshot_fails_when_schema_is_not_visible(monkeypatch):
    responses = snapshot_responses()
    responses[0] = ("information_schema.schemata", (["schema_name"], [["default"]]))
    c, conn, _ = connector(monkeypatch, responses)
    with pytest.raises(RuntimeError, match="shop"):
        c.snapshot()
    assert not any("system.jdbc.columns" in sql for sql in conn.executed)


def test_snapshot_warns_when_view_definition_missing(monkeypatch):
    c, _, _ = connector(monkeypatch, snapshot_responses(views=None))
    snap = c.snapshot()
    assert any("v_city" in w for w in snap.warnings)


@pytest.mark.parametrize(
    "options",
    [{"schemas": ["shop"]}, {"catalog": "mem ory", "schemas": ["shop"]}, {"catalog": "memory", "schemas": []}],
)
def test_snapshot_rejects_bad_configuration(monkeypatch, options):
    c, conn, _ = connector(monkeypatch, [], options=options)
    with pytest.raises(ValueError):
        c.snapshot()
    assert conn.executed == []


def test_select_sets_session_limits_timezone_and_cancels_remaining_rows(monkeypatch):
    c, conn, calls = connector(monkeypatch, [("SELECT 1", (["total"], [[1], [2], [3]]))])
    result = c.execute_select(
        "SELECT 1", timeout_seconds=20, mem_limit_bytes=2 * 1024**3, max_rows=2, timezone="Asia/Shanghai"
    )
    assert calls == [
        {
            "timeout_seconds": 20 + CLIENT_SLACK_SECONDS,
            "session_properties": {"query_max_run_time": "20s", "query_max_memory": f"{2 * 1024**3}B"},
            "timezone": "Asia/Shanghai",
        }
    ]
    assert result.columns == ["total"] and result.rows == [[1], [2]] and result.truncated
    assert conn.fetch_counts == [3] and conn.cancels == 1 and conn.closed


def test_select_without_memory_limit_or_truncation(monkeypatch):
    c, conn, calls = connector(monkeypatch, [("SELECT 1", (["v"], [[1]]))])
    result = c.execute_select("SELECT 1", timeout_seconds=5, mem_limit_bytes=0, max_rows=10)
    assert calls[0]["session_properties"] == {"query_max_run_time": "5s"} and calls[0]["timezone"] is None
    assert not result.truncated and conn.cancels == 0


def test_invalid_arguments_are_rejected_before_connecting(monkeypatch):
    c, _, calls = connector(monkeypatch, [])
    with pytest.raises(QueryError) as caught:
        c.execute_select("SELECT 1", timeout_seconds=0, mem_limit_bytes=0, max_rows=10)
    assert caught.value.code == "timeout"
    with pytest.raises(QueryError) as caught:
        c.execute_select("SELECT 1", timeout_seconds=5, mem_limit_bytes=0, max_rows=-1)
    assert caught.value.code == "other"
    with pytest.raises(QueryError, match="Mars/Olympus"):
        c.execute_select("SELECT 1", timeout_seconds=5, mem_limit_bytes=0, max_rows=10, timezone="Mars/Olympus")
    assert calls == []


def _trino_error(name, kind="USER_ERROR", message="boom"):
    cls = TrinoUserError if kind == "USER_ERROR" else TrinoQueryError
    return cls({"errorName": name, "errorType": kind, "errorCode": 1, "message": message}, "q1")


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (
            _trino_error("TABLE_NOT_FOUND", message="line 1:15: Table 'memory.shop.nope' does not exist"),
            "invalid_object",
        ),
        (_trino_error("COLUMN_NOT_FOUND", message="line 1:8: Column 'nope' cannot be resolved"), "invalid_object"),
        (_trino_error("PERMISSION_DENIED", message="Access Denied: Cannot insert into table"), "permission"),
        (
            _trino_error("EXCEEDED_TIME_LIMIT", "INSUFFICIENT_RESOURCES", "Query exceeded maximum time limit of 3.00s"),
            "timeout",
        ),
        (
            _trino_error(
                "EXCEEDED_GLOBAL_MEMORY_LIMIT", "INSUFFICIENT_RESOURCES", "Query exceeded distributed user memory limit"
            ),
            "other",
        ),
    ],
)
def test_errors_are_classified_by_error_name(monkeypatch, error, code):
    c, conn, _ = connector(monkeypatch, [("SELECT 1", error)])
    with pytest.raises(QueryError) as caught:
        c.execute_select("SELECT 1", timeout_seconds=5, mem_limit_bytes=0, max_rows=10)
    assert caught.value.code == code and caught.value.db_errno == error.error_name
    assert caught.value.message == error.message and conn.closed


def test_request_timeout_is_classified_as_timeout(monkeypatch):
    import requests

    c, _, _ = connector(monkeypatch, [("SELECT 1", requests.exceptions.ReadTimeout("read timed out"))])
    with pytest.raises(QueryError) as caught:
        c.execute_select("SELECT 1", timeout_seconds=5, mem_limit_bytes=0, max_rows=10)
    assert caught.value.code == "timeout"


def test_describe_objects_reads_columns_and_view_definitions(monkeypatch):
    responses = snapshot_responses()[2:]
    c, conn, _ = connector(monkeypatch, responses)
    out = c.describe_objects([("shop", "users"), ("shop", "v_city"), ("shop", "gone")])
    assert out[("shop", "users")] == {
        "columns": [["user_id", "integer"], ["city", "varchar"]],
        "definition": None,
        "physical_id": None,
    }
    assert out[("shop", "v_city")]["definition"] == VIEW_TEXT
    assert out[("shop", "gone")] == {"columns": [], "definition": None, "physical_id": None}
    assert conn.closed


def test_describe_objects_uses_the_same_name_rule_as_collection(monkeypatch):
    """#180：采集接受 Trino 的任何合法名称（如带连字符的 "orders-archive"），执行前核对也要按同样的名称去核对。

    名称只作为字面值写进元数据查询（单引号转义），不作为 SQL 标识符或片段拼接。
    """
    responses = [
        (
            "system.jdbc.columns",
            (
                ["table_schem", "table_name", "column_name", "type_name", "is_nullable", "remarks", "ordinal_position"],
                [["shop", "orders-archive", "id", "integer", "YES", None, 1]],
            ),
        ),
        ("information_schema.views", (["table_schema", "table_name", "view_definition"], [])),
    ]
    c, conn, calls = connector(monkeypatch, responses)
    out = c.describe_objects([("shop", "orders-archive"), ("shop", "o'brien"), ("shop", "users")])
    assert out[("shop", "orders-archive")] == {"columns": [["id", "integer"]], "definition": None, "physical_id": None}
    assert out[("shop", "o'brien")] == {"columns": [], "definition": None, "physical_id": None}
    assert out[("shop", "users")] == {"columns": [], "definition": None, "physical_id": None}
    assert calls, "带连字符的名称也要向 Trino 核对"
    columns_sql = next(sql for sql in conn.executed if "system.jdbc.columns" in sql)
    assert "'orders-archive'" in columns_sql and "'o''brien'" in columns_sql
    assert '"orders-archive"' not in columns_sql


def test_stored_view_definition_parses_to_column_lineage():
    dialect = get_engine("trino").dialect_for({"catalog": "memory"})
    schema = {
        "memory": {"shop": {"users": {"user_id": "integer", "city": "varchar"}}},
        "pg": {"public": {"orders": {"id": "bigint", "user_id": "integer", "amt": "decimal(10,2)"}}},
    }
    parsed = parse_query(VIEW_TEXT, dialect=dialect, schema=schema, default_db="shop")
    assert parsed.status == "ok", parsed.reason
    assert parsed.tables == ["memory.shop.users", "pg.public.orders"]
    total = next(col for col in parsed.columns if col.name == "total")
    assert {(s.ref.table, s.ref.column, s.relation) for s in total.sources} == {
        ("pg.public.orders", "amt", "value_aggregated")
    }
    assert ("pg.public.orders", "amt", "filter") in {(i.ref.table, i.ref.column, i.relation) for i in parsed.influences}


# --- #182：建视图时的默认模式 -------------------------------------------------------------------------------------
#
# Trino 把建视图会话的默认 Catalog 与模式存在视图里，展开视图时按它解析不写模式的表；information_schema.views 与
# SHOW CREATE VIEW 都只给原文。2026-11-28 在 Trino 482 上实测：默认模式为 staging 的会话里建
# memory.reporting.order_view AS SELECT id FROM orders，视图实际读 staging.orders，而 EXPLAIN (TYPE IO) 列出的
# 输入表正是 memory.staging.orders（只做规划，不读数据）。

ORDER_VIEW = "SELECT id\nFROM\n  orders\n"
REPORTING = ("memory", "reporting")


def _tables(definition, default_db="reporting"):
    dialect = get_engine("trino").dialect_for({"catalog": "memory"})
    schema = {"memory": {"staging": {"orders": {"id": "integer"}}, "reporting": {"orders": {"id": "integer"}}}}
    parsed = parse_query(definition, dialect=dialect, schema=schema, default_db=default_db)
    assert parsed.status == "ok", parsed.reason
    return parsed.tables


def test_view_needs_context_only_for_incomplete_table_references():
    assert needs_view_context("SELECT id FROM orders")
    assert needs_view_context("SELECT id FROM staging.orders")
    assert not needs_view_context("SELECT id FROM memory.staging.orders")
    assert not needs_view_context("WITH orders AS (SELECT 1 AS id) SELECT id FROM orders")
    assert not needs_view_context("SELECT 1 AS id")
    assert not needs_view_context(None) and not needs_view_context("")


def test_view_context_binds_unqualified_table_to_creation_schema():
    out = view_definition_in_context(ORDER_VIEW, REPORTING, [("memory", "staging", "orders")])
    assert out is not None and _tables(out) == ["memory.staging.orders"]


def test_view_context_keeps_text_when_creation_schema_is_the_view_schema():
    """反向对照：同名同结构，只改建视图时的默认模式，来源跟着变；与视图所在模式相同时原文不变（已采集的定义不受影响）。"""
    assert view_definition_in_context(ORDER_VIEW, REPORTING, [("memory", "reporting", "orders")]) == ORDER_VIEW
    assert _tables(ORDER_VIEW) == ["memory.reporting.orders"]


def test_view_context_unknown_is_unresolved_not_guessed():
    assert view_definition_in_context(ORDER_VIEW, REPORTING, None) is None
    # 两个不写模式的表分别只出现在两个不同的模式里：没有一个上下文能同时解释，不猜
    text = "SELECT o.id FROM orders o JOIN users u ON o.id = u.id"
    inputs = [("memory", "staging", "orders"), ("memory", "archive", "users")]
    assert view_definition_in_context(text, REPORTING, inputs) is None


def test_view_context_ignores_names_without_io_input_such_as_nested_views():
    """嵌套视图在 EXPLAIN (TYPE IO) 里展开成底层表，视图名本身不出现；这类引用不约束上下文。"""
    text = "SELECT id FROM v_orders"
    assert view_definition_in_context(text, REPORTING, [("memory", "staging", "base")]) == text


def test_view_context_with_fully_qualified_same_name_is_unresolved_when_ambiguous():
    """IO 输入不说明是哪个写法读到了哪张表：同名表既有写全三段引用的、又有别的，不写模式的引用就分不清读的是哪张。

    #186 评审给的反例：默认模式 reporting 建的视图同时写了 orders、memory.reporting.orders，还读了嵌套视图
    memory.staging.v_orders（它读 staging.orders）。IO 输入两张 orders 都有；
    若减去写全的那张，就会把 orders 错绑到 staging。
    """
    inputs = [("memory", "staging", "orders"), ("memory", "reporting", "orders")]
    text = "SELECT o.id FROM orders o JOIN memory.reporting.orders r ON o.id = r.id"
    assert view_definition_in_context(text, REPORTING, inputs) is None
    union = (
        "SELECT id FROM orders UNION ALL SELECT id FROM memory.reporting.orders "
        "UNION ALL SELECT id FROM memory.staging.v_orders"
    )
    assert view_definition_in_context(union, REPORTING, inputs) is None


def test_view_context_with_fully_qualified_same_table_only_keeps_text():
    """同名表只有被写全引用的那一张：不写模式的引用也只能是它，与视图所在模式一致时原文不变。"""
    text = "SELECT o.id FROM orders o JOIN memory.reporting.orders r ON o.id = r.id"
    assert view_definition_in_context(text, REPORTING, [("memory", "reporting", "orders")]) == text


def test_view_context_schema_qualified_reference_keeps_view_catalog():
    text = "SELECT id FROM staging.orders"
    assert view_definition_in_context(text, REPORTING, [("memory", "staging", "orders")]) == text


def _context_responses(plan):
    return [
        ("information_schema.schemata", (["schema_name"], [["reporting"]])),
        (
            "information_schema.tables",
            (["table_schema", "table_name", "table_type"], [["reporting", "order_view", "VIEW"]]),
        ),
        (
            "system.jdbc.columns",
            (
                ["table_schem", "table_name", "column_name", "type_name", "is_nullable", "remarks", "ordinal_position"],
                [["reporting", "order_view", "id", "integer", "YES", None, 1]],
            ),
        ),
        ("system.metadata.table_comments", (["schema_name", "table_name", "comment"], [])),
        (
            "information_schema.views",
            (["table_schema", "table_name", "view_definition"], [["reporting", "order_view", ORDER_VIEW]]),
        ),
        ("system.runtime.nodes", (["node_version"], [["482"]])),
        ("EXPLAIN (TYPE IO, FORMAT JSON)", plan),
    ]


def test_snapshot_and_describe_bind_view_to_creation_schema(monkeypatch):
    options = {"catalog": "memory", "schemas": ["reporting"]}
    plan = (["Query Plan"], [[io_plan(("memory", "staging", "orders"))]])
    c, conn, _ = connector(monkeypatch, _context_responses(plan), options=options)
    snap = c.snapshot()
    (view,) = snap.assets
    assert view.definition is not None and _tables(view.definition) == ["memory.staging.orders"]
    assert snap.warnings == []
    explain = next(sql for sql in conn.executed if sql.startswith("EXPLAIN"))
    assert explain == 'EXPLAIN (TYPE IO, FORMAT JSON) SELECT * FROM "memory"."reporting"."order_view"'
    # 执行前核对给出与采集相同的定义，不会误报“定义已变化”
    c2, _, _ = connector(monkeypatch, _context_responses(plan)[2:], options=options)
    described = c2.describe_objects([("reporting", "order_view")])
    assert described[("reporting", "order_view")]["definition"] == view.definition


def test_snapshot_marks_view_unresolved_when_explain_fails(monkeypatch):
    options = {"catalog": "memory", "schemas": ["reporting"]}
    plan = _trino_error("PERMISSION_DENIED", message="Access Denied: Cannot select from view")
    c, _, _ = connector(monkeypatch, _context_responses(plan), options=options)
    snap = c.snapshot()
    (view,) = snap.assets
    assert view.definition is None
    assert len(snap.warnings) == 1 and "order_view" in snap.warnings[0] and "默认模式" in snap.warnings[0]


def test_snapshot_skips_explain_for_fully_qualified_views(monkeypatch):
    responses = [
        r for r in snapshot_responses(views="SELECT id FROM memory.shop.users") if not r[0].startswith("EXPLAIN")
    ]
    c, conn, _ = connector(monkeypatch, responses)
    c.snapshot()
    assert not any(sql.startswith("EXPLAIN") for sql in conn.executed)
