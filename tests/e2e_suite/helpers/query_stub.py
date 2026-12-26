"""Local PostgreSQL wire-protocol queryable datasource stub backed by SQLite + sqlglot."""

from __future__ import annotations

import re
import socket
import sqlite3
import struct
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import sqlglot
from sqlglot import exp

from .client import AvelisClient

_ARRAY_ITEM_RE = re.compile(r'"((?:\\.|[^"])*)"|([^,]+)')


def _pg_msg(msg_type: bytes, payload: bytes) -> bytes:
    return msg_type + struct.pack("!I", len(payload) + 4) + payload


def _cstr(text: str) -> bytes:
    return text.encode("utf-8") + b"\x00"


def _row_desc(cols: list[tuple[str, int]]) -> bytes:
    buf = bytearray(struct.pack("!H", len(cols)))
    for name, oid in cols:
        buf.extend(_cstr(name))
        buf.extend(struct.pack("!IhIhih", 0, 0, oid, -1, -1, 0))
    return _pg_msg(b"T", bytes(buf))


def _data_row(values: list[Any]) -> bytes:
    buf = bytearray(struct.pack("!H", len(values)))
    for val in values:
        if val is None:
            buf.extend(struct.pack("!i", -1))
        else:
            if isinstance(val, bool):
                raw = b"t" if val else b"f"
            else:
                raw = str(val).encode("utf-8")
            buf.extend(struct.pack("!i", len(raw)))
            buf.extend(raw)
    return _pg_msg(b"D", bytes(buf))


def _error_response(message: str, sqlstate: str = "42000") -> bytes:
    payload = b"S" + _cstr("ERROR") + b"C" + _cstr(sqlstate) + b"M" + _cstr(message) + b"\x00"
    return _pg_msg(b"E", payload)


def _parse_pg_array(text: str) -> list[str]:
    inner = text[1:-1].strip()
    if not inner:
        return []
    out: list[str] = []
    for quoted, plain in _ARRAY_ITEM_RE.findall(inner):
        if quoted:
            out.append(quoted.replace('\\"', '"').replace("\\\\", "\\"))
        else:
            out.append(plain.strip())
    return out


def _normalize_order_rows(rows: list[list[Any]] | None) -> list[tuple[str, str, float, str]]:
    if rows is None:
        return [
            ("2026-10-01", "华东", 12500.5, "13800000000"),
            ("2026-10-01", "East", 8200.0, "13800000001"),
            ("2026-10-02", "华东", 9100.0, "13800000002"),
        ]
    normalized: list[tuple[str, str, float, str]] = []
    for row in rows:
        if len(row) >= 4:
            normalized.append((str(row[0]), str(row[1]), float(row[2]), str(row[3])))
        elif len(row) == 3:
            dt, col2, amount = row[0], str(row[1]), float(row[2])
            if (col2.isdigit() and len(col2) >= 7) or "@" in col2:
                normalized.append((str(dt), "华东", amount, col2))
            else:
                normalized.append((str(dt), col2, amount, "13800000000"))
        elif len(row) == 2:
            normalized.append((str(row[0]), "华东", float(row[1]), "13800000000"))
    return normalized


def _sqlite_date_trunc(part: Any, val: Any) -> str | None:
    if val is None:
        return None
    s = str(val)[:10]
    p = str(part or "").lower()
    if p == "year":
        return f"{s[:4]}-01-01"
    if p == "month":
        return f"{s[:7]}-01"
    return s


def _sqlite_to_char(val: Any, fmt: Any) -> str | None:
    if val is None:
        return None
    s = str(val)
    f = str(fmt or "")
    if "YYYY-MM" in f and "DD" not in f:
        return s[:7]
    if f == "YYYY":
        return s[:4]
    return s[:10]


def _infer_pg_oid(rows: list[tuple[Any, ...]], col_idx: int) -> int:
    for r in rows:
        val = r[col_idx]
        if val is None:
            continue
        if isinstance(val, bool):
            return 16
        if isinstance(val, int):
            return 20
        if isinstance(val, float):
            return 701
        return 25
    return 25


@dataclass
class _DbCatalog:
    conn: sqlite3.Connection
    lock: threading.Lock
    tables: dict[tuple[str, str], tuple[int, str, list[tuple[str, str, int, bool, str | None]]]]


class PgQueryStub:
    """Thread-safe local PostgreSQL v3 wire stub dispatching per-database SQLite engines."""

    def __init__(self) -> None:
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(64)
        self.host, self.port = self._sock.getsockname()
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._dbs: dict[str, _DbCatalog] = {}
        self._default_db = "default_db"
        self._conns: set[socket.socket] = set()
        self.stats: dict[str, Any] = {"accepts": 0, "queries_seen": 0}
        self.register_database(self._default_db)
        self._thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._thread.start()

    def register_database(self, db_name: str, *, rows: list[list[Any]] | None = None) -> None:
        conn = sqlite3.connect(":memory:", check_same_thread=False)
        conn.create_function("date_trunc", 2, _sqlite_date_trunc)
        conn.create_function("to_char", 2, _sqlite_to_char)
        conn.execute("CREATE TABLE orders (dt TEXT, region TEXT, amount REAL, phone TEXT)")
        conn.execute("CREATE TABLE users (id INTEGER, name TEXT, email TEXT, phone TEXT, region TEXT)")
        order_rows = _normalize_order_rows(rows)
        conn.executemany("INSERT INTO orders (dt, region, amount, phone) VALUES (?, ?, ?, ?)", order_rows)
        conn.execute(
            "INSERT INTO users (id, name, email, phone, region) VALUES (?, ?, ?, ?, ?)",
            (1, "Alice", "alice@example.com", order_rows[0][3] if order_rows else "13800000000", "华东"),
        )
        conn.commit()
        tables = {
            ("shop", "orders"): (
                16401,
                "r",
                [
                    ("dt", "date", 1, True, None),
                    ("region", "character varying", 2, True, None),
                    ("amount", "numeric(18,2)", 3, True, None),
                    ("phone", "character varying", 4, True, None),
                ],
            ),
            ("shop", "users"): (
                16402,
                "r",
                [
                    ("id", "integer", 1, True, None),
                    ("name", "character varying", 2, True, None),
                    ("email", "character varying", 3, True, None),
                    ("phone", "character varying", 4, True, None),
                    ("region", "character varying", 5, True, None),
                ],
            ),
        }
        with self._lock:
            old = self._dbs.get(db_name)
            if old is not None:
                with old.lock:
                    old.conn.close()
            self._dbs[db_name] = _DbCatalog(conn=conn, lock=threading.Lock(), tables=tables)

    def close(self) -> None:
        self._stop.set()
        try:
            self._sock.close()
        except OSError:
            pass
        with self._lock:
            for c in list(self._conns):
                try:
                    c.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    c.close()
                except OSError:
                    pass
            self._conns.clear()
            for cat in self._dbs.values():
                with cat.lock:
                    cat.conn.close()
            self._dbs.clear()
        self._thread.join(timeout=3)

    def _accept_loop(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except OSError:
                break
            with self._lock:
                self._conns.add(conn)
                self.stats["accepts"] += 1
            t = threading.Thread(target=self._handle_conn, args=(conn,), daemon=True)
            t.start()

    @staticmethod
    def _recv_exact(sock: socket.socket, n: int) -> bytes:
        chunks = bytearray()
        while len(chunks) < n:
            part = sock.recv(n - len(chunks))
            if not part:
                raise EOFError
            chunks.extend(part)
        return bytes(chunks)

    def _read_startup(self, sock: socket.socket) -> str:
        while True:
            hdr = self._recv_exact(sock, 8)
            length, code = struct.unpack("!II", hdr)
            if code == 80877103:
                sock.sendall(b"N")
                continue
            body = self._recv_exact(sock, length - 8)
            parts = body.split(b"\x00")
            params: dict[str, str] = {}
            for i in range(0, len(parts) - 1, 2):
                k = parts[i].decode("utf-8", errors="replace")
                v = parts[i + 1].decode("utf-8", errors="replace")
                if k:
                    params[k] = v
            return params.get("database") or params.get("user") or self._default_db

    def _get_catalog(self, db_name: str) -> _DbCatalog:
        with self._lock:
            return self._dbs.get(db_name) or self._dbs[self._default_db]

    def _eval_sql(
        self, db_name: str, sql_text: str, bind_params: list[Any]
    ) -> tuple[list[tuple[str, int]] | None, list[list[Any]], str]:
        self.stats["queries_seen"] += 1
        stripped = sql_text.strip().rstrip(";")
        upper = stripped.upper()

        if upper in ("BEGIN", "START TRANSACTION"):
            return None, [], "BEGIN"
        if upper == "COMMIT":
            return None, [], "COMMIT"
        if upper == "ROLLBACK":
            return None, [], "ROLLBACK"
        if upper.startswith("SET "):
            return None, [], "SET"

        if upper == "SELECT 1":
            return [("?column?", 23)], [[1]], "SELECT 1"

        if "CURRENT_SETTING('SERVER_VERSION')" in upper:
            return [("current_setting", 25)], [["18.0"]], "SELECT 1"
        if "PG_CONTROL_SYSTEM()" in upper:
            return [("system_identifier", 25)], [["7300000000000000001"]], "SELECT 1"
        if "PG_POSTMASTER_START_TIME()" in upper:
            return [("start", 25), ("oid", 25)], [["1700000000", "16384"]], "SELECT 1"
        if "PG_CONTROL_CHECKPOINT()" in upper:
            return [("timeline_id", 23)], [[1]], "SELECT 1"
        if "PG_CURRENT_SNAPSHOT()" in upper:
            return [("pg_current_snapshot", 25)], [["100:100:"]], "SELECT 1"

        cat = self._get_catalog(db_name)

        if "PG_CATALOG.PG_CLASS" in upper:
            with_comment = "OBJ_DESCRIPTION" in upper
            cols = [("oid", 23), ("nspname", 25), ("relname", 25), ("relkind", 25)]
            if with_comment:
                cols.append(("obj_description", 25))
            rows: list[list[Any]] = []
            if "UNNEST" in upper and len(bind_params) >= 2:
                schemas = bind_params[0] if isinstance(bind_params[0], list) else [str(bind_params[0])]
                names = bind_params[1] if isinstance(bind_params[1], list) else [str(bind_params[1])]
                wanted = set(zip(schemas, names, strict=False))
                for (schema, name), (oid, relkind, _) in sorted(cat.tables.items()):
                    if (schema, name) in wanted:
                        row = [oid, schema, name, relkind]
                        if with_comment:
                            row.append(None)
                        rows.append(row)
            else:
                schemas_set = set(bind_params[0]) if bind_params and isinstance(bind_params[0], list) else {"shop"}
                kinds_set = (
                    set(bind_params[1])
                    if len(bind_params) >= 2 and isinstance(bind_params[1], list)
                    else {"r", "p", "v", "m", "f"}
                )
                for (schema, name), (oid, relkind, _) in sorted(cat.tables.items()):
                    if schema in schemas_set and relkind in kinds_set:
                        row = [oid, schema, name, relkind]
                        if with_comment:
                            row.append(None)
                        rows.append(row)
            return cols, rows, f"SELECT {len(rows)}"

        if "PG_CATALOG.PG_CONSTRAINT" in upper:
            return [("conrelid", 23), ("contype", 25), ("array_agg", 1009)], [], "SELECT 0"

        if "PG_CATALOG.PG_ATTRIBUTE" in upper:
            cols = [
                ("attrelid", 23),
                ("attname", 25),
                ("format_type", 25),
                ("attnum", 23),
                ("nullable", 16),
                ("col_description", 25),
            ]
            target_oids: set[int] | None = None
            if bind_params and isinstance(bind_params[0], list):
                target_oids = {int(x) for x in bind_params[0]}
            rows = []
            for _key, (oid, _relkind, tbl_cols) in sorted(cat.tables.items(), key=lambda item: item[1][0]):
                if target_oids is not None and oid not in target_oids:
                    continue
                for cname, ctype, ordinal, nullable, comment in tbl_cols:
                    rows.append([oid, cname, ctype, ordinal, nullable, comment])
            return cols, rows, f"SELECT {len(rows)}"

        if "PG_CATALOG.PG_EVENT_TRIGGER" in upper:
            return [("evtname", 25), ("evtenabled", 25), ("evtfoid", 25)], [], "SELECT 0"

        if "PG_GET_VIEWDEF" in upper:
            return [("oid", 23), ("pg_get_viewdef", 25)], [], "SELECT 0"

        tree = sqlglot.parse_one(stripped, read="postgres")
        for trunc in list(tree.find_all(exp.TimestampTrunc)):
            unit = trunc.args.get("unit")
            unit_str = (unit.name if unit is not None else "day").lower()
            trunc.replace(exp.Anonymous(this="date_trunc", expressions=[exp.Literal.string(unit_str), trunc.this]))
        for tbl in tree.find_all(exp.Table):
            tbl.set("catalog", None)
            tbl.set("db", None)
        sqlite_sql = tree.sql(dialect="sqlite").replace("FROM ONLY ", "FROM ")
        with cat.lock:
            cur = cat.conn.execute(sqlite_sql)
            fetched = cur.fetchall()
            desc = cur.description or []
        if not desc:
            return None, [], "SELECT 0"
        col_names = [d[0] for d in desc]
        cols = [(cname, _infer_pg_oid(fetched, idx)) for idx, cname in enumerate(col_names)]
        out_rows = [list(r) for r in fetched]
        return cols, out_rows, f"SELECT {len(out_rows)}"

    def _send_result(
        self, sock: socket.socket, cols: list[tuple[str, int]] | None, rows: list[list[Any]], tag: str
    ) -> None:
        if cols is not None:
            sock.sendall(_row_desc(cols))
            for row in rows:
                sock.sendall(_data_row(row))
        sock.sendall(_pg_msg(b"C", _cstr(tag)))

    def _handle_conn(self, sock: socket.socket) -> None:
        stmts: dict[str, str] = {}
        portals: dict[str, tuple[str, list[Any]]] = {}
        portal_results: dict[str, tuple[list[tuple[str, int]] | None, list[list[Any]], str]] = {}
        try:
            db_name = self._read_startup(sock)
            sock.sendall(_pg_msg(b"R", struct.pack("!I", 0)))
            for k, v in (
                ("server_version", "18.0"),
                ("client_encoding", "UTF8"),
                ("standard_conforming_strings", "on"),
                ("DateStyle", "ISO, MDY"),
            ):
                sock.sendall(_pg_msg(b"S", _cstr(k) + _cstr(v)))
            sock.sendall(_pg_msg(b"K", struct.pack("!II", 1, 1)))
            sock.sendall(_pg_msg(b"Z", b"I"))

            while True:
                hdr = self._recv_exact(sock, 5)
                msg_type = chr(hdr[0])
                length = struct.unpack("!I", hdr[1:5])[0]
                payload = self._recv_exact(sock, length - 4)

                if msg_type == "X":
                    break
                if msg_type == "H":
                    continue
                if msg_type == "S":
                    sock.sendall(_pg_msg(b"Z", b"I"))
                    continue
                if msg_type == "Q":
                    sql_text = payload.rstrip(b"\x00").decode("utf-8", errors="replace")
                    if not sql_text.strip():
                        sock.sendall(_pg_msg(b"I", b""))
                        sock.sendall(_pg_msg(b"Z", b"I"))
                        continue
                    try:
                        cols, rows, tag = self._eval_sql(db_name, sql_text, [])
                        self._send_result(sock, cols, rows, tag)
                    except Exception as exc:  # noqa: BLE001
                        sock.sendall(_error_response(str(exc)))
                    sock.sendall(_pg_msg(b"Z", b"I"))
                    continue
                if msg_type == "P":
                    idx = payload.index(b"\x00")
                    stmt_name = payload[:idx].decode("utf-8", errors="replace")
                    rest = payload[idx + 1 :]
                    q_idx = rest.index(b"\x00")
                    query = rest[:q_idx].decode("utf-8", errors="replace")
                    stmts[stmt_name] = query
                    sock.sendall(_pg_msg(b"1", b""))
                    continue
                if msg_type == "B":
                    p_idx = payload.index(b"\x00")
                    portal_name = payload[:p_idx].decode("utf-8", errors="replace")
                    rest = payload[p_idx + 1 :]
                    s_idx = rest.index(b"\x00")
                    stmt_name = rest[:s_idx].decode("utf-8", errors="replace")
                    pos = s_idx + 1
                    num_pfmt = struct.unpack("!H", rest[pos : pos + 2])[0]
                    pos += 2
                    pfmts = list(struct.unpack(f"!{num_pfmt}H", rest[pos : pos + 2 * num_pfmt])) if num_pfmt else []
                    pos += 2 * num_pfmt
                    num_params = struct.unpack("!H", rest[pos : pos + 2])[0]
                    pos += 2
                    params: list[Any] = []
                    for i in range(num_params):
                        plen = struct.unpack("!i", rest[pos : pos + 4])[0]
                        pos += 4
                        if plen < 0:
                            params.append(None)
                            continue
                        raw = rest[pos : pos + plen]
                        pos += plen
                        fmt = pfmts[i] if i < len(pfmts) else (pfmts[0] if len(pfmts) == 1 else 0)
                        if fmt == 1:
                            if plen == 4:
                                params.append(struct.unpack("!i", raw)[0])
                            elif plen == 8:
                                params.append(struct.unpack("!q", raw)[0])
                            else:
                                params.append(raw.decode("utf-8", errors="replace"))
                        else:
                            sval = raw.decode("utf-8", errors="replace")
                            if sval.startswith("{") and sval.endswith("}"):
                                params.append(_parse_pg_array(sval))
                            else:
                                params.append(sval)
                    portals[portal_name] = (stmts.get(stmt_name, ""), params)
                    portal_results.pop(portal_name, None)
                    sock.sendall(_pg_msg(b"2", b""))
                    continue
                if msg_type == "D":
                    dkind = chr(payload[0])
                    dname = payload[1:].rstrip(b"\x00").decode("utf-8", errors="replace")
                    if dkind == "S":
                        sock.sendall(_pg_msg(b"t", struct.pack("!H", 0)))
                        sql_text = stmts.get(dname, "")
                        try:
                            cols, rows, tag = self._eval_sql(db_name, sql_text, [])
                            if cols is None:
                                sock.sendall(_pg_msg(b"n", b""))
                            else:
                                sock.sendall(_row_desc(cols))
                        except Exception:
                            sock.sendall(_pg_msg(b"n", b""))
                    else:
                        sql_text, params = portals.get(dname, ("", []))
                        try:
                            cols, rows, tag = self._eval_sql(db_name, sql_text, params)
                            portal_results[dname] = (cols, rows, tag)
                            if cols is None:
                                sock.sendall(_pg_msg(b"n", b""))
                            else:
                                sock.sendall(_row_desc(cols))
                        except Exception as exc:  # noqa: BLE001
                            portal_results.pop(dname, None)
                            sock.sendall(_error_response(str(exc)))
                    continue
                if msg_type == "E":
                    idx = payload.index(b"\x00")
                    portal_name = payload[:idx].decode("utf-8", errors="replace")
                    try:
                        if portal_name in portal_results:
                            cols, rows, tag = portal_results.pop(portal_name)
                        else:
                            sql_text, params = portals.get(portal_name, ("", []))
                            cols, rows, tag = self._eval_sql(db_name, sql_text, params)
                            if cols is not None:
                                sock.sendall(_row_desc(cols))
                        if cols is not None:
                            for row in rows:
                                sock.sendall(_data_row(row))
                        sock.sendall(_pg_msg(b"C", _cstr(tag)))
                    except Exception as exc:  # noqa: BLE001
                        sock.sendall(_error_response(str(exc)))
                    continue
        except (EOFError, OSError):
            pass
        finally:
            with self._lock:
                self._conns.discard(sock)
            try:
                sock.close()
            except OSError:
                pass


@contextmanager
def start_pg_query_stub() -> Iterator[PgQueryStub]:
    stub = PgQueryStub()
    try:
        yield stub
    finally:
        stub.close()


def create_queryable_metric(
    steward_client: AvelisClient,
    admin_client: AvelisClient,
    domain_id: str,
    pg_query_stub: PgQueryStub,
    *,
    metric_code: str,
    metric_name: str,
    rows: list[list[Any]] | None = None,
) -> tuple[str, str, str]:
    """Create a queryable postgres-backed datasource + asset + approved metric using PgQueryStub."""
    db_name = f"shop_{uuid.uuid4().hex[:8]}"
    pg_query_stub.register_database(db_name, rows=rows)

    ds_resp = steward_client.post(
        "/api/datasources",
        json={
            "name": f"pg_stub_{uuid.uuid4().hex[:8]}",
            "kind": "postgres",
            "host": "127.0.0.1",
            "port": pg_query_stub.port,
            "options": {"database": db_name, "schemas": ["shop"]},
            "collect": {"username": "e2e_collect", "password": "E2eCollect!2026"},
            "query": {"username": "e2e_query", "password": "E2eQuery!2026"},
        },
    )
    return publish_collected_metric(
        steward_client, admin_client, domain_id, ds_resp, metric_code=metric_code, metric_name=metric_name
    )


def publish_collected_metric(
    steward_client: AvelisClient,
    admin_client: AvelisClient,
    domain_id: str,
    ds_resp,
    *,
    metric_code: str,
    metric_name: str,
) -> tuple[str, str, str]:
    """Exercise the same metadata collection, review and approval for both fixtures."""
    assert ds_resp.status_code == 201, ds_resp.text
    ds_id = ds_resp.json()["id"]

    col_resp = steward_client.post(f"/api/datasources/{ds_id}/collect?wait=true")
    assert col_resp.status_code == 200, col_resp.text

    assets = steward_client.get(f"/api/assets?datasource_id={ds_id}").json()
    order_assets = [a for a in assets if a.get("qualified", "").endswith(".orders") or a.get("name") == "orders"]
    assert order_assets, f"Expected collected orders asset, got {assets}"
    asset_id = order_assets[0]["id"]

    bind_resp = steward_client.patch(f"/api/assets/{asset_id}", json={"domain_id": domain_id})
    assert bind_resp.status_code == 200, bind_resp.text

    m_resp = steward_client.post(
        "/api/metrics",
        json={
            "code": metric_code,
            "name": metric_name,
            "domain_id": domain_id,
            "aliases": ["成交总额"],
        },
    )
    assert m_resp.status_code == 201, m_resp.text
    metric_id = m_resp.json()["id"]

    v_resp = steward_client.post(
        f"/api/metrics/{metric_id}/versions",
        json={
            "kind": "base",
            "description": "Order GMV sum",
            "base_asset_id": asset_id,
            "expression": "SUM(b.amount)",
            "time_column": "b.dt",
            "dimensions": [
                {"name": "region", "column": "b.region", "label": "区域"},
                {"name": "phone", "column": "b.phone", "label": "phone"},
            ],
        },
    )
    assert v_resp.status_code == 201, v_resp.text
    version_id = v_resp.json()["id"]

    sub = steward_client.post(f"/api/metric-versions/{version_id}/submit")
    assert sub.status_code == 200, sub.text
    app = admin_client.post(f"/api/metric-versions/{version_id}/approve", json={"note": "E2E approved"})
    assert app.status_code == 200, app.text
    return ds_id, metric_id, version_id
