"""Trino 连接器（真实数据库，HTTP 协议，驱动 trino-python-client）。按 2026-11-28 在 Trino 482 上的实机核验实现。

- 一个数据源对应一个 Trino Catalog（选项 catalog），采集其中配置的模式（选项 schemas）。资产名三段：Catalog.模式.表，
  与 PostgreSQL 的“库.模式.表”同形；生成的 SQL 写全三段。视图里引用的其他 Catalog 的表记为未采集的来源，
  可以为那个 Catalog 另建数据源。
- 采集只读元数据，不读业务数据：
  - 表与视图：<catalog>.information_schema.tables（table_type 为 BASE TABLE / VIEW）；
  - 列：system.jdbc.columns（type_name、is_nullable、remarks 即列注释、ordinal_position）——information_schema.columns
    没有注释列；
  - 表注释：system.metadata.table_comments；
  - 视图定义：<catalog>.information_schema.views.view_definition。Trino 保存的是规范化后的查询文本，表名保持建视图时的
    写法，按 trino 方言解析。不写 Catalog 或模式的表按建视图时的默认上下文解析，用 EXPLAIN (TYPE IO) 确定；
    确定不了时定义置空。
  - 物化视图（system.metadata.materialized_views）需要 Iceberg 等连接器，联调环境没有，未接入：按普通表采集。
- 键：Trino 不暴露主键与唯一约束，不报告键。物理身份：没有表 ID，表与视图按名称对应。
  实例身份：只记录协调节点版本与地址，不给 instance_id。
- 问数执行（Trino 没有只读会话；只读依赖 Avelis 的单条 SELECT 校验与只有 SELECT 权限的查询账号，即 Trino 访问控制）：
  - 超时：会话属性 query_max_run_time（含排队时间，服务端强制，超时报 EXCEEDED_TIME_LIMIT）；客户端请求超时比它多
    CLIENT_SLACK_SECONDS，只作兜底；
  - 内存：mem_limit_bytes > 0 时设会话属性 query_max_memory（超出报 EXCEEDED_GLOBAL_MEMORY_LIMIT）；
  - 行数：fetchmany(max_rows + 1)，取够后取消剩余的查询；
  - 业务时区：连接参数 timezone（X-Trino-Time-Zone）。
- 认证：NONE（只传用户名，服务端未开启认证时）与 PASSWORD（HTTP Basic，Trino 要求走 HTTPS）。
- TLS：tls_mode 为 disable / prefer 时走 http（Trino 不做协商升级，prefer 等同 disable）；require 走 https 不校验证书；
  verify-ca / verify-full 走 https 并校验（tls_ca_cert 给出 CA 文件时用它校验）。
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from contextlib import closing, contextmanager, suppress
from typing import Any

import sqlglot
from requests.exceptions import RequestException, Timeout
from sqlglot import exp
from sqlglot.errors import ParseError, TokenError
from sqlglot.optimizer.qualify_tables import qualify_tables
from sqlglot.optimizer.scope import traverse_scope

from avelis.connectors.base import ObservedAsset, ObservedColumn, QueryError, QueryResult, Snapshot, checked_timezone
from avelis.connectors.tls import parse_tls_options
from avelis.i18n import gettext

IDENT = re.compile(r"^[A-Za-z0-9_]+$")
AUTH_MODES = ("NONE", "PASSWORD")
DEFAULT_USER = "avelis"
CLIENT_SLACK_SECONDS = 15  # 客户端请求超时比服务端 query_max_run_time 多出的秒数
# Trino 的错误名 → Avelis 的错误类别；未列出的归为 other
ERROR_KINDS = {
    "TABLE_NOT_FOUND": "invalid_object",
    "COLUMN_NOT_FOUND": "invalid_object",
    "SCHEMA_NOT_FOUND": "invalid_object",
    "CATALOG_NOT_FOUND": "invalid_object",
    "PERMISSION_DENIED": "permission",
    "EXCEEDED_TIME_LIMIT": "timeout",
}
KINDS = {"BASE TABLE": "table", "VIEW": "view"}
_COLUMN_METADATA_SQL = (
    "SELECT table_schem, table_name, column_name, type_name, is_nullable, remarks, ordinal_position "
    "FROM system.jdbc.columns "
)


def _checked(names: list[str], label: str) -> list[str]:
    for name in names:
        if not IDENT.fullmatch(name):
            raise ValueError(f"{label} 名称不合法：{name!r}")
    return names


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


# --- 建视图时的默认 Catalog 与模式（#182） -------------------------------------------------------------------------
#
# Trino 把建视图会话的默认 Catalog 与模式存进视图，展开视图时按它解析不写 Catalog / 模式的表；
# information_schema.views 与 SHOW CREATE VIEW 只给原文，不给这两个值。EXPLAIN (TYPE IO, FORMAT JSON) 列出的是
# Trino 实际解析出的输入表（只做规划，不读数据），用它确定上下文。2026-11-28 在 Trino 482 上实测。


def _parse_view(text: str | None) -> exp.Expr | None:
    if not text:
        return None
    try:
        return sqlglot.parse_one(text, read="trino")
    except (ParseError, TokenError):
        return None


def _view_tables(tree: exp.Expr) -> list[exp.Table]:
    tables = []
    for scope in traverse_scope(tree):
        cte_names = {name.lower() for name in scope.cte_sources}
        tables.extend(
            table
            for table in scope.tables
            if isinstance(table.this, exp.Identifier)
            and (table.catalog or table.db or table.name.lower() not in cte_names)
        )
    return tables


def needs_view_context(text: str | None) -> bool:
    """视图原文里是否有不完整的表引用（缺 Catalog 或模式；CTE 名不算表）。解析失败按 False 处理（交给后续解析报告）。"""
    tree = _parse_view(text)
    return tree is not None and any(not (table.catalog and table.db) for table in _view_tables(tree))


def io_inputs(plan_json: str) -> list[tuple[str, str, str]]:
    """从 EXPLAIN (TYPE IO, FORMAT JSON) 的输出取输入表。

    取 inputTableColumnInfos[].table.{catalog, schemaTable.{schema, table}}。
    """
    items = json.loads(plan_json)["inputTableColumnInfos"]
    if not isinstance(items, list):
        raise TypeError("Trino IO 计划的 inputTableColumnInfos 应为数组")
    inputs = []
    for item in items:
        try:
            table = item["table"]
            schema_table = table["schemaTable"]
            ref = (table["catalog"], schema_table["schema"], schema_table["table"])
        except (KeyError, TypeError):
            continue
        if all(isinstance(part, str) and part for part in ref):
            inputs.append(ref)
    return list(dict.fromkeys(inputs))


def view_definition_in_context(
    text: str | None, own: tuple[str, str], inputs: list[tuple[str, str, str]] | None
) -> str | None:
    """把视图原文里不完整的表引用按建视图时的上下文补全。

    own 是视图自己的 (Catalog, 模式)，inputs 是 EXPLAIN IO 的输入表。

    - 原文为空，或没有不完整的表引用：原样返回；
    - inputs 为 None（没能取到）：返回 None（不猜）；
    - 确定的上下文就是 own：原样返回（已采集的定义不变，不触发重解析）；
    - 确定的上下文是别的 (Catalog, 模式)：用 qualify_tables 补全后返回 trino 方言文本（做法同 spark_view_definition）；
    - 确定不了：返回 None。
    确定上下文的规则：
    - 不写 Catalog 与模式的表 t：候选 = inputs 中表名为 t 的 (c, s)。候选里既有原文写全三段引用的表、又有别的表时，
      分不清这个引用读的是哪一张（IO 输入不区分来自哪个写法，嵌套视图也会带进同名表），确定不了。
      inputs 里没有表名为 t 的项（如嵌套视图在 IO 里展开成底层表），这条引用不约束上下文。
    - 只写模式的表 s.t：候选 Catalog = inputs 中模式为 s、表名为 t 的 c；没有则不约束。
    - 能同时满足全部约束的上下文里含 own 就用 own；否则恰有一个就用它；否则确定不了。
      只有 Catalog 约束时模式取 own 的模式。
    """
    tree = _parse_view(text)
    if tree is None:
        return text
    tables = _view_tables(tree)
    incomplete = [table for table in tables if not (table.catalog and table.db)]
    if not incomplete:
        return text
    if inputs is None:
        return None

    qualified = {
        (table.catalog.lower(), table.db.lower(), table.name.lower()) for table in tables if table.catalog and table.db
    }
    contexts: set[tuple[str, str]] | None = None
    catalogs: set[str] | None = None
    for table in incomplete:
        table_name = table.name.lower()
        if table.db:
            db = table.db.lower()
            matching_catalogs = {c for c, s, t in inputs if s.lower() == db and t.lower() == table_name}
            if matching_catalogs:
                catalogs = matching_catalogs if catalogs is None else catalogs & matching_catalogs
        else:
            matches = {(c, s) for c, s, t in inputs if t.lower() == table_name}
            if matches:
                # 写全三段的引用也会出现在 IO 输入里，而 IO 输入不说明是哪个写法读到了哪张表：同名表既有被写全引用的、
                # 又有别的（可能来自嵌套视图），就分不清不写模式的那个引用读的是哪一张，不猜（#186 评审）。
                explicit = {(c, s) for c, s in matches if (c.lower(), s.lower(), table_name) in qualified}
                if explicit and matches - explicit:
                    return None
                contexts = matches if contexts is None else contexts & matches

    if contexts is None:
        contexts = {own} if catalogs is None else {(catalog, own[1]) for catalog in catalogs}
    elif catalogs is not None:
        contexts = {(catalog, schema) for catalog, schema in contexts if catalog in catalogs}
    if own in contexts:
        return text
    if len(contexts) != 1:
        return None

    ((catalog, schema),) = contexts
    for table in incomplete:
        # 单独补全表名，避免 qualify_tables 改写 JOIN 和别名。
        table_ref = qualify_tables(
            exp.Table(this=table.this.copy(), db=table.args["db"].copy() if table.db else None),
            catalog=exp.to_identifier(catalog, quoted=True),
            db=exp.to_identifier(schema, quoted=True),
            dialect="trino",
        )
        if not table.db:
            table.set("db", table_ref.args["db"])
        if not table.catalog:
            table.set("catalog", table_ref.args["catalog"])
    return tree.sql(dialect="trino")


class TrinoConnector:
    kind = "trino"
    dialect = "trino"
    is_test_adapter = False

    def __init__(self, host: str, port: int, user: str, password: str, options: dict[str, Any] | None = None):
        self.options = options or {}
        auth = str(self.options.get("auth") or "NONE").upper()
        if auth not in AUTH_MODES:
            raise ValueError(f"Trino 认证方式不支持：{auth}（可选 {'、'.join(AUTH_MODES)}）")
        self.auth = auth
        self.catalog = str(self.options.get("catalog") or "").strip()
        self.host, self.port = host, port
        self.user, self.password = user or DEFAULT_USER, password
        self.tls = parse_tls_options(self.options)
        if auth == "PASSWORD":
            if not (user and password):
                raise ValueError("Trino 认证方式 PASSWORD 需要账号与口令")
            if self.tls.mode in ("disable", "prefer"):
                raise ValueError(
                    "Trino 认证方式 PASSWORD 需要 HTTPS：请把 TLS 模式设为 require、verify-ca 或 verify-full"
                )

    def _connect(self, *, timeout_seconds: int = 60, session_properties: dict[str, str] | None = None, timezone=None):
        """建一个 trino.dbapi 连接：http / https 与证书校验按 tls_mode，PASSWORD 用 BasicAuthentication。"""
        import trino

        http_scheme = "http" if self.tls.mode in ("disable", "prefer") else "https"
        tls_kwargs = {}
        if http_scheme == "https":
            tls_kwargs["verify"] = False if self.tls.mode == "require" else self.tls.ca_cert or True
        auth = trino.auth.BasicAuthentication(self.user, self.password) if self.auth == "PASSWORD" else None
        return trino.dbapi.connect(
            host=self.host,
            port=self.port,
            user=self.user,
            auth=auth,
            http_scheme=http_scheme,
            catalog=self.catalog or None,
            request_timeout=timeout_seconds,
            session_properties=session_properties or {},
            timezone=timezone,
            source="avelis",
            **tls_kwargs,
        )

    def _checked_catalog(self) -> str:
        if not IDENT.fullmatch(self.catalog):
            raise ValueError("数据源未配置 Trino Catalog（options.catalog）")
        return self.catalog

    @contextmanager
    def _metadata_cursor(self, **connect_kwargs: Any) -> Iterator[Any]:
        with closing(self._connect(**connect_kwargs)) as conn:
            cur = conn.cursor()
            try:
                yield cur
            finally:
                close = getattr(cur, "close", None)
                if close is not None:
                    with suppress(Exception):
                        close()

    # --- 采集 ---------------------------------------------------------------------

    def server_identity(self) -> dict[str, Any]:
        """协调节点版本与地址；不给 instance_id（Trino 没有集群 ID）。"""
        from trino.exceptions import Error, HttpError

        try:
            with self._metadata_cursor() as cur:
                return self._server_identity(cur)
        except (Error, HttpError, RequestException) as exc:
            raise RuntimeError(_message(exc)) from exc

    def _server_identity(self, cur: Any) -> dict[str, Any]:
        cur.execute("SELECT node_version FROM system.runtime.nodes WHERE coordinator LIMIT 1")
        rows = cur.fetchall()
        version = str(rows[0][0]) if rows and rows[0][0] is not None else None
        return {"version": version, "endpoint": f"{self.host}:{self.port}", "auth": self.auth}

    def _definition_in_context(self, cur: Any, catalog: str, schema: str, name: str, raw: str | None) -> str | None:
        from trino.exceptions import Error, HttpError

        if not needs_view_context(raw):
            return raw
        try:
            cur.execute(
                f"EXPLAIN (TYPE IO, FORMAT JSON) SELECT * FROM {_quote(catalog)}.{_quote(schema)}.{_quote(name)}"
            )
            row = cur.fetchone()
            inputs = io_inputs(row[0]) if row else None
        except (Error, HttpError, RequestException, ValueError, KeyError, TypeError):
            inputs = None
        return view_definition_in_context(raw, (catalog, schema), inputs)

    def snapshot(self) -> Snapshot:
        """采集 catalog 中配置的模式：表、视图、列、列注释、表注释与视图定义。见模块说明“采集”。"""
        from trino.exceptions import Error, HttpError

        catalog = self._checked_catalog()
        schemas = _checked(list(self.options.get("schemas") or []), "模式")
        if not schemas:
            raise ValueError("数据源未配置要采集的模式（options.schemas）")
        info_schema = f"{_quote(catalog)}.information_schema"
        catalog_literal = _literal(catalog)
        schema_list = ", ".join(_literal(schema) for schema in schemas)

        try:
            with self._metadata_cursor() as cur:
                identity = self._server_identity(cur)
                cur.execute(
                    f"SELECT schema_name FROM {info_schema}.schemata "
                    f"WHERE catalog_name = {catalog_literal} AND schema_name IN ({schema_list})"
                )
                visible = {schema for (schema,) in cur.fetchall()}
                missing = sorted(set(schemas) - visible)
                if missing:
                    raise RuntimeError(f"Trino 模式不可见：{'、'.join(missing)}")

                cur.execute(
                    f"SELECT table_schema, table_name, table_type FROM {info_schema}.tables "
                    f"WHERE table_catalog = {catalog_literal} AND table_schema IN ({schema_list})"
                )
                tables = cur.fetchall()
                cur.execute(
                    f"{_COLUMN_METADATA_SQL}WHERE table_cat = {catalog_literal} AND table_schem IN ({schema_list})"
                )
                column_rows = cur.fetchall()
                cur.execute(
                    "SELECT schema_name, table_name, comment FROM system.metadata.table_comments "
                    f"WHERE catalog_name = {catalog_literal} AND schema_name IN ({schema_list})"
                )
                comments = {(schema, name): comment for schema, name, comment in cur.fetchall()}
                cur.execute(
                    f"SELECT table_schema, table_name, view_definition FROM {info_schema}.views "
                    f"WHERE table_catalog = {catalog_literal} AND table_schema IN ({schema_list})"
                )
                definitions = {(schema, name): definition for schema, name, definition in cur.fetchall()}
                resolved_views = {
                    (schema, name): self._definition_in_context(
                        cur, catalog, schema, name, definitions.get((schema, name)) or None
                    )
                    for schema, name, table_type in tables
                    if table_type == "VIEW"
                }
        except (Error, HttpError, RequestException) as exc:
            raise RuntimeError(_message(exc)) from exc

        columns: dict[tuple[str, str], list[ObservedColumn]] = {}
        for schema, name, column, data_type, nullable, remarks, ordinal in column_rows:
            columns.setdefault((schema, name), []).append(
                ObservedColumn(column, data_type, ordinal, nullable=nullable == "YES", comment=remarks or None)
            )

        assets: list[ObservedAsset] = []
        warnings: list[str] = []
        for schema, name, table_type in tables:
            key = (schema, name)
            qualified = f"{catalog}.{schema}.{name}"
            kind = KINDS.get(table_type, "table")
            raw_definition = definitions.get(key) or None
            definition = resolved_views.get(key, raw_definition)
            if table_type not in KINDS:
                warnings.append(f"{qualified} 的类型 {table_type} 按普通表采集")
            if kind == "view" and definition is None:
                if raw_definition is None:
                    warnings.append(gettext("Trino 视图 {name} 未读取到定义；列级血缘不可用", name=qualified))
                else:
                    warnings.append(
                        gettext(
                            "Trino 视图 {name} 无法确定建视图时的默认模式；未写模式的表引用不解析，列级血缘不可用",
                            name=qualified,
                        )
                    )
            assets.append(
                ObservedAsset(
                    catalog=catalog,
                    db=schema,
                    name=name,
                    kind=kind,
                    columns=sorted(columns.get(key, []), key=lambda column: column.ordinal),
                    comment=comments.get(key) or None,
                    definition=definition,
                )
            )
        return Snapshot(server_identity=identity, assets=assets, warnings=warnings)

    # --- 问数执行与执行前核对 -------------------------------------------------------

    def execute_select(
        self, sql: str, *, timeout_seconds: int, mem_limit_bytes: int, max_rows: int, timezone: str | None = None
    ) -> QueryResult:
        """执行调用层已校验的一条 SELECT。见模块说明“问数执行”。"""
        from trino.exceptions import Error, HttpError

        if timeout_seconds <= 0:
            raise QueryError("timeout", None, gettext("超时值必须为正数，未执行"))
        if max_rows < 0:
            raise QueryError("other", None, gettext("查询行数上限不能为负数，未执行"))
        if timezone:
            timezone = checked_timezone(timezone)
        session_properties = {"query_max_run_time": f"{timeout_seconds}s"}
        if mem_limit_bytes > 0:
            session_properties["query_max_memory"] = f"{int(mem_limit_bytes)}B"

        conn = None
        try:
            conn = self._connect(
                timeout_seconds=timeout_seconds + CLIENT_SLACK_SECONDS,
                session_properties=session_properties,
                timezone=timezone,
            )
            cur = conn.cursor()
            cur.execute(sql)
            rows = cur.fetchmany(max_rows + 1)
            columns = [entry[0] for entry in cur.description or []]
            truncated = len(rows) > max_rows
            if truncated:
                with suppress(Exception):
                    cur.cancel()
            return QueryResult(columns, [list(row) for row in rows[:max_rows]], truncated=truncated)
        except (Error, HttpError, RequestException) as exc:
            raise self._query_error(exc) from exc
        finally:
            if conn is not None:
                with suppress(Exception):
                    conn.close()

    def execute_explore(
        self,
        sql: str,
        *,
        timeout_seconds: int,
        max_rows: int,
        mem_limit_bytes: int = 0,
        timezone: str | None = None,
    ) -> QueryResult:
        """执行校验后重新生成的探索查询：与 execute_select 相同的限制。"""
        return self.execute_select(
            sql, timeout_seconds=timeout_seconds, mem_limit_bytes=mem_limit_bytes, max_rows=max_rows, timezone=timezone
        )

    def describe_objects(
        self, objects: list[tuple[str, str]], *, timeout_seconds: int | None = None
    ) -> dict[tuple[str, str], dict[str, Any]]:
        """执行前核对当前列与视图定义：(模式, 名) → 与采集同样来源的列与定义。"""
        from trino.exceptions import Error, HttpError

        if timeout_seconds is not None and timeout_seconds <= 0:
            raise QueryError("timeout", None, gettext("超时值必须为正数，未执行"))
        out: dict[tuple[str, str], dict[str, Any]] = {
            key: {"columns": [], "definition": None, "physical_id": None} for key in objects
        }
        if not out:
            return out

        catalog = self._checked_catalog()
        catalog_literal = _literal(catalog)
        pairs = ", ".join(f"ROW({_literal(schema)}, {_literal(name)})" for schema, name in sorted(out))
        connect_kwargs = {}
        if timeout_seconds is not None:
            connect_kwargs = {
                "timeout_seconds": timeout_seconds + CLIENT_SLACK_SECONDS,
                "session_properties": {"query_max_run_time": f"{timeout_seconds}s"},
            }

        try:
            with self._metadata_cursor(**connect_kwargs) as cur:
                cur.execute(
                    f"{_COLUMN_METADATA_SQL}WHERE table_cat = {catalog_literal} "
                    f"AND ROW(table_schem, table_name) IN ({pairs})"
                )
                for schema, name, column, data_type, *_ in sorted(cur.fetchall(), key=lambda row: row[6]):
                    key = (schema, name)
                    if key in out:
                        out[key]["columns"].append([column, data_type])
                cur.execute(
                    f"SELECT table_schema, table_name, view_definition FROM {_quote(catalog)}.information_schema.views "
                    f"WHERE table_catalog = {catalog_literal} AND ROW(table_schema, table_name) IN ({pairs})"
                )
                for schema, name, definition in cur.fetchall():
                    key = (schema, name)
                    if key in out:
                        out[key]["definition"] = self._definition_in_context(
                            cur, catalog, schema, name, definition or None
                        )
        except (Error, HttpError, RequestException) as exc:
            raise self._query_error(exc) from exc
        return out

    def freshness(self, tables: list[tuple[str, str]]) -> dict[str, Any]:
        """Trino 不提供跨连接器一致的数据更新时间，不报告数据新鲜度。"""
        return {}

    @staticmethod
    def _query_error(exc: Exception) -> QueryError:
        """驱动异常归类：TrinoQueryError 按 error_name（ERROR_KINDS），db_errno 记 error_name，原文用 message。"""
        from trino.exceptions import TrinoConnectionError, TrinoQueryError

        if isinstance(exc, TrinoQueryError):
            error_name = exc.error_name
            return QueryError(ERROR_KINDS.get(error_name or "", "other"), error_name, (exc.message or str(exc))[:2000])
        # 驱动会把请求异常包装成 TrinoConnectionError，原异常留在异常链里。
        if isinstance(exc, Timeout) or (
            isinstance(exc, TrinoConnectionError) and isinstance(exc.__cause__ or exc.__context__, Timeout)
        ):
            return QueryError("timeout", None, _message(exc))
        return QueryError("other", None, _message(exc))


def _message(exc: Exception) -> str:
    """驱动异常的原文：TrinoQueryError 取 message，其余取 str(exc)，截到 2000 字。"""
    text = getattr(exc, "message", None) or str(exc)
    return str(text).strip()[:2000]


__all__ = ["AUTH_MODES", "ERROR_KINDS", "TrinoConnector"]
