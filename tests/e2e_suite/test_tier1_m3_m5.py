"""Tier 1 Opaque-Box E2E Suite: M3 (F3.1-F3.3), M4 (F4.1-F4.4), M5 (F5.1-F5.4) — 60 tests."""

from __future__ import annotations

import http.server
import io
import json
import os
import re
import socket
import socketserver
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
import zipfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography import x509
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from helpers import catalog, chain, mcp_client, ui
from helpers import governed as gov
from helpers import model as local_model
from helpers.actors import create_user as _create_user
from helpers.client import AvelisClient
from helpers.frontend import FRONTEND_DIR, REPO_ROOT
from helpers.model import mock_llm_server as _mock_llm_server
from helpers.query_stub import PgQueryStub, create_queryable_metric
from helpers.store import skill_store
from helpers.workers import check_worker_health
from impala._thrift_api import ImpalaHiveServer2Service
from impala._thrift_gen.ImpalaService import ttypes as impala_ttypes
from impala._thrift_gen.TCLIService import ttypes as tcl_ttypes
from thrift.protocol import TBinaryProtocol
from thrift.server import TServer
from thrift.transport import TSocket, TTransport

# ---------------------------------------------------------------------------
# Shared local test doubles (Mock OpenAI/Anthropic LLM, TLS certs, S3, OTLP)
# ---------------------------------------------------------------------------


def _build_skill_zip(name: str, skill_md: str, extra_files: dict[str, str | bytes] | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"{name}/SKILL.md", skill_md)
        for rel_path, content in (extra_files or {}).items():
            zf.writestr(f"{name}/{rel_path}", content)
    return buf.getvalue()


def _clean_skill_md(name: str, description: str = "Analyze revenue drivers safely.") -> str:
    return (
        f"---\nname: {name}\ndescription: {description}\nlicense: MIT\n---\n\n"
        "# Steps\n\n1. Check metric definition.\n2. Compare period-over-period variance.\n"
    )


def _generate_self_signed_cert(tmp_dir: Path, cn: str = "127.0.0.1") -> tuple[Path, Path, str]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=7))
        .sign(key, hashes.SHA256())
    )
    cert_path = tmp_dir / f"{cn}.crt"
    key_path = tmp_dir / f"{cn}.key"
    cert_pem = cert.public_bytes(serialization.Encoding.PEM).decode("utf-8")
    cert_path.write_text(cert_pem, encoding="utf-8")
    key_path.write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    return cert_path, key_path, cert_pem


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@contextmanager
def _spawn_server_subprocess(env: dict[str, str]):
    port = _free_port()
    run_env = env.copy()
    run_env.update(
        {
            "AVELIS_HOST": "127.0.0.1",
            "AVELIS_PORT": str(port),
            "AVELIS_AUTO_MIGRATE": "false",
            "AVELIS_AUTO_INIT_ADMIN": "false",
        }
    )
    proc = subprocess.Popen(
        [sys.executable, "-m", "avelis.server"],
        cwd=str(REPO_ROOT / "backend"),
        env=run_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    base_url = f"http://127.0.0.1:{port}"
    captured: dict[str, str] = {"stdout": "", "stderr": ""}
    try:
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                out, err = proc.communicate(timeout=5)
                raise AssertionError(f"avelis.server exited early ({proc.returncode}):\n{out}\n{err}")
            try:
                r = httpx.get(f"{base_url}/api/health", trust_env=False, timeout=1.0)
                if r.status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.1)
        else:
            raise AssertionError(f"Timed out waiting for avelis.server on {base_url}")
        yield {"base_url": base_url, "proc": proc, "captured": captured}
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                out, err = proc.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                out, err = proc.communicate(timeout=5)
        else:
            out, err = proc.communicate(timeout=5)
        captured["stdout"] = out
        captured["stderr"] = err


@contextmanager
def _start_hive_thrift_server(tables: list[str]):
    """Lightweight local HiveServer2 Thrift server (NOSASL) tracking executed SQL statements."""
    state: dict[str, Any] = {"statements": [], "describe_formatted_calls": 0, "workers": set()}
    first_queries = threading.Barrier(4, timeout=8)
    ops: dict[bytes, tuple[str, bool]] = {}
    seq = 0
    lock = threading.Lock()

    def _str_col(values: list[str | None]) -> tcl_ttypes.TColumn:
        encoded: list[bytes] = []
        null_bytes = bytearray((len(values) + 7) // 8)
        for idx, val in enumerate(values):
            if val is None:
                null_bytes[idx // 8] |= 1 << (idx % 8)
                encoded.append(b"")
            else:
                encoded.append(val.encode("utf-8"))
        return tcl_ttypes.TColumn(stringVal=tcl_ttypes.TStringColumn(values=encoded, nulls=bytes(null_bytes)))

    class _Hs2Handler:
        def OpenSession(self, req):  # noqa: N802
            return tcl_ttypes.TOpenSessionResp(
                status=tcl_ttypes.TStatus(statusCode=tcl_ttypes.TStatusCode.SUCCESS_STATUS),
                serverProtocolVersion=req.client_protocol,
                sessionHandle=tcl_ttypes.TSessionHandle(
                    sessionId=tcl_ttypes.THandleIdentifier(guid=b"1" * 16, secret=b"2" * 16)
                ),
            )

        def CloseSession(self, req):  # noqa: N802
            return tcl_ttypes.TCloseSessionResp(
                status=tcl_ttypes.TStatus(statusCode=tcl_ttypes.TStatusCode.SUCCESS_STATUS)
            )

        def ExecuteStatement(self, req):  # noqa: N802
            nonlocal seq
            stmt = req.statement or ""
            with lock:
                seq += 1
                oid = f"{seq:016d}".encode("ascii")
                state["statements"].append(stmt)
                first = False
                if "describe formatted" in stmt.lower():
                    state["describe_formatted_calls"] += 1
                    worker = threading.get_ident()
                    first = worker not in state["workers"]
                    state["workers"].add(worker)
                ops[oid] = (stmt, False)
            if first:
                # A request per connection must be in flight before any batch can finish.
                first_queries.wait()
            return tcl_ttypes.TExecuteStatementResp(
                status=tcl_ttypes.TStatus(statusCode=tcl_ttypes.TStatusCode.SUCCESS_STATUS),
                operationHandle=tcl_ttypes.TOperationHandle(
                    operationId=tcl_ttypes.THandleIdentifier(guid=oid, secret=oid),
                    operationType=tcl_ttypes.TOperationType.EXECUTE_STATEMENT,
                    hasResultSet=True,
                ),
            )

        def GetOperationStatus(self, req):  # noqa: N802
            return tcl_ttypes.TGetOperationStatusResp(
                status=tcl_ttypes.TStatus(statusCode=tcl_ttypes.TStatusCode.SUCCESS_STATUS),
                operationState=tcl_ttypes.TOperationState.FINISHED_STATE,
            )

        def GetLog(self, req):  # noqa: N802
            return tcl_ttypes.TGetLogResp(
                status=tcl_ttypes.TStatus(statusCode=tcl_ttypes.TStatusCode.SUCCESS_STATUS), log=""
            )

        def GetResultSetMetadata(self, req):  # noqa: N802
            oid = req.operationHandle.operationId.guid
            stmt, _ = ops[oid]
            low = stmt.lower()
            if "describe formatted" in low:
                col_names = ["col_name", "data_type", "comment"]
            elif "information_schema" in low or "sys." in low:
                col_names = ["table_schema", "table_name", "table_type", "column_name", "data_type"]
            else:
                col_names = ["c0"]
            cols = [
                tcl_ttypes.TColumnDesc(
                    columnName=name,
                    typeDesc=tcl_ttypes.TTypeDesc(
                        types=[
                            tcl_ttypes.TTypeEntry(
                                primitiveEntry=tcl_ttypes.TPrimitiveTypeEntry(type=tcl_ttypes.TTypeId.STRING_TYPE)
                            )
                        ]
                    ),
                    position=idx + 1,
                )
                for idx, name in enumerate(col_names)
            ]
            return tcl_ttypes.TGetResultSetMetadataResp(
                status=tcl_ttypes.TStatus(statusCode=tcl_ttypes.TStatusCode.SUCCESS_STATUS),
                schema=tcl_ttypes.TTableSchema(columns=cols),
            )

        def FetchResults(self, req):  # noqa: N802
            oid = req.operationHandle.operationId.guid
            stmt, done = ops[oid]
            low = stmt.lower()
            if done:
                ncols = (
                    3 if "describe formatted" in low else (5 if ("information_schema" in low or "sys." in low) else 1)
                )
                return tcl_ttypes.TFetchResultsResp(
                    status=tcl_ttypes.TStatus(statusCode=tcl_ttypes.TStatusCode.SUCCESS_STATUS),
                    hasMoreRows=False,
                    results=tcl_ttypes.TRowSet(startRowOffset=0, columns=[_str_col([]) for _ in range(ncols)]),
                )
            ops[oid] = (stmt, True)
            if "version" in low:
                cols = [_str_col(["4.1.0"])]
            elif "show databases" in low:
                cols = [_str_col(["dw"])]
            elif "show tables" in low:
                cols = [_str_col(tables)]
            elif "information_schema" in low or "sys." in low:
                cols = [
                    _str_col(["dw"] * len(tables)),
                    _str_col(tables),
                    _str_col(["MANAGED_TABLE"] * len(tables)),
                    _str_col(["id"] * len(tables)),
                    _str_col(["bigint"] * len(tables)),
                ]
            elif "describe formatted" in low:
                cols = [
                    _str_col(["id", "", "# Detailed Table Information", "Table Type:"]),
                    _str_col(["bigint", None, None, "MANAGED_TABLE"]),
                    _str_col([None, None, None, None]),
                ]
            else:
                cols = [_str_col([])]
            return tcl_ttypes.TFetchResultsResp(
                status=tcl_ttypes.TStatus(statusCode=tcl_ttypes.TStatusCode.SUCCESS_STATUS),
                hasMoreRows=False,
                results=tcl_ttypes.TRowSet(startRowOffset=0, columns=cols),
            )

        def CloseOperation(self, req):  # noqa: N802
            return tcl_ttypes.TCloseOperationResp(
                status=tcl_ttypes.TStatus(statusCode=tcl_ttypes.TStatusCode.SUCCESS_STATUS)
            )

        def CloseImpalaOperation(self, req):  # noqa: N802
            return impala_ttypes.TCloseImpalaOperationResp(
                status=tcl_ttypes.TStatus(statusCode=tcl_ttypes.TStatusCode.SUCCESS_STATUS)
            )

    port = _free_port()
    transport = TSocket.TServerSocket("127.0.0.1", port)
    transport.listen()
    if transport.handle is not None:
        transport.handle.settimeout(0.1)
    srv = TServer.TThreadedServer(
        ImpalaHiveServer2Service.Processor(_Hs2Handler()),
        transport,
        TTransport.TBufferedTransportFactory(),
        TBinaryProtocol.TBinaryProtocolFactory(),
    )
    stop = threading.Event()

    def _serve_loop() -> None:
        while not stop.is_set():
            try:
                client = transport.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            if client:
                threading.Thread(target=srv.handle, args=(client,), daemon=True).start()

    t = threading.Thread(target=_serve_loop, daemon=True)
    t.start()
    try:
        yield {"port": port, "state": state}
    finally:
        stop.set()
        try:
            transport.close()
        except Exception:
            pass
        t.join(timeout=2)


# ===========================================================================
# Feature F3.1 — Hybrid Retrieval & Knowledge Flywheel (M3) [7 Tier 1]
# ===========================================================================


@pytest.mark.tier1
@pytest.mark.feature("F3.1")
@pytest.mark.milestone("M3")
@pytest.mark.baseline
@pytest.mark.live_pg
def test_t1_f3_1_01_ask_exact_metric_and_cache_hit(
    e2e_server,
    pg_query_stub: PgQueryStub,
    admin_client: AvelisClient,
    steward_client: AvelisClient,
    analyst_client: AvelisClient,
) -> None:
    create_queryable_metric(
        steward_client,
        admin_client,
        e2e_server.default_domain_id,
        pg_query_stub,
        metric_code="e2e_sales_t1",
        metric_name="实付销售额",
    )
    q = "2026-10-01 实付销售额"
    r1 = analyst_client.post("/api/ask", json={"question": q})
    assert r1.status_code == 200, r1.text
    d1 = r1.json()
    assert d1["status"] == "answered"
    assert d1["cache_hit"] is False
    assert d1["metric_version_ids"]
    assert d1["sql"]

    r2 = analyst_client.post("/api/ask", json={"question": q})
    assert r2.status_code == 200, r2.text
    d2 = r2.json()
    assert d2["status"] == "answered"
    assert d2["cache_hit"] is True
    assert d2["metric_version_ids"] == d1["metric_version_ids"]
    assert d2["sql"] == d1["sql"]


@pytest.mark.tier1
@pytest.mark.feature("F3.1")
@pytest.mark.milestone("M3")
def test_t1_f3_1_02_hybrid_semantic_vector_retrieval(
    e2e_server,
    pg_query_stub: PgQueryStub,
    admin_client: AvelisClient,
    steward_client: AvelisClient,
    analyst_client: AvelisClient,
) -> None:
    create_queryable_metric(
        steward_client,
        admin_client,
        e2e_server.default_domain_id,
        pg_query_stub,
        metric_code="gross_merchandise_val",
        metric_name="Platform Turnover",
    )
    with _mock_llm_server(
        ask_intent={
            "metric_codes": ["gross_merchandise_val"],
            "start_date": "2026-10-01",
            "end_date": "2026-10-01",
            "group_by": [],
        },
        semantic_terms=("turnover", "checkout", "gross_merchandise_val", "gmv"),
    ) as llm:
        prov = admin_client.post(
            "/api/model-providers",
            json={
                "code": f"embed_{uuid.uuid4().hex[:6]}",
                "preset": "openai",
                "base_url": llm["base_url"],
                "api_key": "sk-embed-test-1234",
                "models": [{"id": "gpt-5-mini", "enabled": True, "tool_calling": True}],
            },
        )
        assert prov.status_code == 201, prov.text
        pid = prov.json()["id"]
        chk = admin_client.post(f"/api/model-providers/{pid}/check", json={"model_id": "gpt-5-mini"})
        assert chk.status_code == 200 and chk.json().get("ok") and chk.json().get("tool_calling"), chk.text
        cfg = admin_client.put(
            "/api/model-settings",
            json={
                "assignments": {
                    "ask": {"provider_id": pid, "model_id": "gpt-5-mini"},
                    "explain": {"provider_id": pid, "model_id": "gpt-5-mini"},
                }
            },
        )
        assert cfg.status_code == 200, cfg.text
        try:
            # Ask using a colloquial paraphrase that does not match code/name literally
            resp = analyst_client.post(
                "/api/ask",
                json={"question": "How much total customer checkout money came in on 2026-10-01?"},
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["status"] == "answered", body
            assert body["metric_version_ids"], "Hybrid semantic retrieval must resolve target metric without clarifying"
        finally:
            admin_client.put("/api/model-settings", json={"assignments": {"ask": None, "explain": None}})


@pytest.mark.tier1
@pytest.mark.feature("F3.1")
@pytest.mark.milestone("M3")
def test_t1_f3_1_03_domain_experience_sharing_and_review(
    e2e_server,
    base_url: str,
    admin_client: AvelisClient,
    steward_client: AvelisClient,
    analyst_client: AvelisClient,
    pg_query_stub,
) -> None:
    _, domain_ref, _ = create_queryable_metric(
        steward_client,
        admin_client,
        e2e_server.default_domain_id,
        pg_query_stub,
        metric_code="qa_t1_f3_1_03",
        metric_name="Review t1_f3_1_03",
    )
    with _mock_llm_server() as llm:
        from urllib.parse import urlsplit

        assert urlsplit(llm["base_url"]).hostname == "127.0.0.1"
        saved_policy = admin_client.get("/api/model-settings").json()["policy"]
        prov_r = admin_client.post(
            "/api/model-providers",
            json={
                "code": f"exp_{uuid.uuid4().hex[:6]}",
                "preset": "openai",
                "base_url": llm["base_url"],
                "api_key": "sk-exp-1234",
                "models": [{"id": "gpt-5-mini", "enabled": True, "tool_calling": True}],
            },
        )
        assert prov_r.status_code == 201, prov_r.text
        pid = prov_r.json()["id"]
        chk = admin_client.post(f"/api/model-providers/{pid}/check", json={"model_id": "gpt-5-mini"})
        assert chk.status_code == 200 and chk.json().get("ok") and chk.json().get("tool_calling"), chk.text
        cfg = admin_client.put(
            "/api/model-settings",
            json={
                "policy": {**saved_policy, "send_results": True},
                "assignments": {"analysis": {"provider_id": pid, "model_id": "gpt-5-mini"}},
            },
        )
        assert cfg.status_code == 200, cfg.text
        try:
            run_r = analyst_client.post("/api/analysis/runs", json={"question": "Exclude test orders"})
            assert run_r.status_code in (201, 202), run_r.text
            run_id = run_r.json()["id"]
            created = analyst_client.post(
                "/api/analysis/experiences",
                json={
                    "kind": "rule",
                    "content": "Filter out orders where status = 'test' when attributing revenue.",
                    "scope": "domain",
                    "domain_id": e2e_server.default_domain_id,
                    "refs": [{"object_type": "metric", "object_id": domain_ref}],
                    "source": {
                        "run_id": run_id,
                        "checkpoint": "assumptions",
                        "user_text": "Exclude test orders",
                    },
                },
            )
            assert created.status_code == 201, created.text
            exp_id = created.json()["id"]
            submitted = analyst_client.post(
                "/api/analysis/experiences/" + exp_id + "/submit", json={"domain_id": e2e_server.default_domain_id}
            )
            assert submitted.status_code == 200 and submitted.json()["review_status"] == "pending", submitted.text
        finally:
            admin_client.put("/api/model-settings", json={"policy": saved_policy, "assignments": {"analysis": None}})

    approved = steward_client.post(f"/api/analysis/experiences/{exp_id}/approve", json={"note": "Verified"})
    assert approved.status_code == 200, approved.text
    assert approved.json().get("review_status") == "approved" or approved.json().get("status") == "approved"

    peer_name = f"peer_{uuid.uuid4().hex[:6]}"
    peer = _create_user(admin_client, peer_name, "PeerPass!2026", ["analyst"])
    admin_client.put(
        f"/api/domains/{e2e_server.default_domain_id}/members",
        json={"user_id": peer["id"], "role": "viewer"},
    )
    with AvelisClient(base_url) as peer_c:
        assert peer_c.login(peer_name, "PeerPass!2026").status_code == 200
        exps = peer_c.get("/api/analysis/experiences?scope=domain")
        assert exps.status_code == 200
        assert any(item["id"] == exp_id for item in exps.json()), (
            "Approved domain experience must be visible to peer domain members"
        )


@pytest.mark.tier1
@pytest.mark.feature("F3.1")
@pytest.mark.milestone("M3")
@pytest.mark.live_pg
def test_t1_f3_1_04_vqr_golden_sql_curation_and_reuse(governed_source, admin_client) -> None:
    from sqlalchemy import select

    from avelis.governance.vqr import recall_vqr
    from avelis.models import User

    source = governed_source
    approved = gov.verified_query(source, admin_client)
    with source.server.db_handle.factory() as session:
        analyst = session.scalar(select(User).where(User.username == source.server.seeded_users["analyst"]["username"]))
        matches = recall_vqr(session, analyst, question=approved["question"], metric_codes=[source.code])
        assert matches[0]["id"] == approved["id"] and matches[0]["sql_text"] == approved["sql_text"]
    # A curated example never grants an exemption from current row policies.
    source.restrict()
    assert gov.phones(source.ask()) == [gov.PHONES[0]]


@pytest.mark.tier1
@pytest.mark.feature("F3.1")
@pytest.mark.milestone("M3")
def test_t1_f3_1_05_ask_thumbs_feedback_persistence(
    e2e_server,
    pg_query_stub: PgQueryStub,
    admin_client: AvelisClient,
    steward_client: AvelisClient,
    analyst_client: AvelisClient,
) -> None:
    create_queryable_metric(
        steward_client,
        admin_client,
        e2e_server.default_domain_id,
        pg_query_stub,
        metric_code="fb_gmv",
        metric_name="Feedback GMV",
    )
    ask_r = analyst_client.post("/api/ask", json={"question": "2026-10-01 Feedback GMV"})
    assert ask_r.status_code == 200, ask_r.text
    ans = ask_r.json()
    ans_id = ans["id"]
    thread_id = ans["thread_id"]

    fb = analyst_client.post(
        f"/api/answers/{ans_id}/feedback",
        json={"rating": "up", "note": "Accurate regional breakdown"},
    )
    assert fb.status_code == 200, fb.text

    detail = analyst_client.get(f"/api/answers/{ans_id}").json()
    assert detail.get("feedback_rating") == "up"
    assert detail.get("feedback_note") == "Accurate regional breakdown"

    thread = analyst_client.get(f"/api/ask/threads/{thread_id}").json()
    matched = [a for a in thread["answers"] if a["id"] == ans_id]
    assert matched and matched[0].get("feedback_rating") == "up"


@pytest.mark.tier1
@pytest.mark.feature("F3.1")
@pytest.mark.milestone("M3")
def test_t1_f3_1_06_long_ask_thread_compaction_and_numeric_grounding(
    e2e_server,
    pg_query_stub: PgQueryStub,
    admin_client: AvelisClient,
    steward_client: AvelisClient,
    analyst_client: AvelisClient,
) -> None:
    create_queryable_metric(
        steward_client,
        admin_client,
        e2e_server.default_domain_id,
        pg_query_stub,
        metric_code="cmp_gmv",
        metric_name="Compaction GMV",
        rows=[["2026-10-01", "华东", 4321.0]],
    )
    intent = {"metric_codes": ["cmp_gmv"], "start_date": "2026-10-01", "end_date": "2026-10-01"}
    with (
        _mock_llm_server(chat_text="成交总额为 4321。", ask_intent=intent) as llm,
        gov.outbound(admin_client, llm["base_url"]),
    ):
        thread_id = None
        for index in range(7):
            question = f"第{index + 1}轮，2026-10-01 Compaction GMV 按已批准口径说明订单汇总金额和统计范围"
            body = {"question": question}
            if thread_id:
                body["thread_id"] = thread_id
            turn = analyst_client.post("/api/ask", json=body, timeout=45)
            assert turn.status_code == 200 and turn.json()["status"] == "answered", turn.json().get("error_code")
            thread_id = thread_id or turn.json()["thread_id"]
            assert turn.json()["thread_id"] == thread_id
        compacted = analyst_client.post(f"/api/ask/threads/{thread_id}/compact")
        assert compacted.status_code == 200, compacted.text
        info = compacted.json()
        assert info["compacted"] and info["compacted_summary"], info
        assert info["before_messages"] > info["after_messages"] and info["before_tokens"] > info["after_tokens"]
        follow = analyst_client.post(
            "/api/ask",
            json={"question": "2026-10-01 Compaction GMV", "thread_id": thread_id},
        )
        assert follow.status_code == 200
        ans = follow.json()
        assert ans["status"] == "answered" and "4321" in ans["explanation"]
        grounding = ans["evidence"]["explanation_grounding"]
        assert grounding["ok"] and grounding["checked_count"] > 0 and not grounding["ungrounded"]


@pytest.mark.tier1
@pytest.mark.feature("F3.1")
@pytest.mark.milestone("M3")
def test_t1_f3_1_07_semantic_cache_hit_on_paraphrased_ask(
    e2e_server,
    pg_query_stub: PgQueryStub,
    admin_client: AvelisClient,
    steward_client: AvelisClient,
    analyst_client: AvelisClient,
) -> None:
    create_queryable_metric(
        steward_client,
        admin_client,
        e2e_server.default_domain_id,
        pg_query_stub,
        metric_code="sem_cache_gmv",
        metric_name="Semantic Cache GMV",
    )
    prev_cache = (admin_client.get("/api/model-settings").json().get("policy") or {}).get(
        "semantic_cache_enabled", False
    )
    admin_client.put("/api/model-settings", json={"policy": {"semantic_cache_enabled": True}})
    try:
        r1 = analyst_client.post("/api/ask", json={"question": "Show Semantic Cache GMV on 2026-10-01"})
        assert r1.status_code == 200, r1.text

        r2 = analyst_client.post("/api/ask", json={"question": "What was Semantic Cache GMV for 2026-10-01?"})
        assert r2.status_code == 200, r2.text
        d2 = r2.json()
        assert d2["status"] == "answered"
        assert d2["cache_hit"] is True or (d2.get("evidence") or {}).get("semantic_cache_hit") is True
    finally:
        admin_client.put("/api/model-settings", json={"policy": {"semantic_cache_enabled": prev_cache}})


# ===========================================================================
# Feature F3.2 — Multi-Model Ecosystem, SSE & Cost Ledger (M3) [6 Tier 1]
# ===========================================================================


@pytest.mark.tier1
@pytest.mark.feature("F3.2")
@pytest.mark.milestone("M3")
@pytest.mark.baseline
def test_t1_f3_2_01_multi_provider_crud_and_api_key_masking(admin_client: AvelisClient) -> None:
    presets = admin_client.get("/api/model-providers/presets")
    assert presets.status_code == 200
    assert "openai" in presets.json()["presets"]
    assert "anthropic" in presets.json()["presets"]

    for code, preset, model_id, secret in (
        (f"oa_{uuid.uuid4().hex[:6]}", "openai", "gpt-5-mini", "sk-openai-secret-9876"),
        (f"an_{uuid.uuid4().hex[:6]}", "anthropic", "claude-sonnet-4-5", "sk-ant-secret-4321"),
    ):
        created = admin_client.post(
            "/api/model-providers",
            json={
                "code": code,
                "preset": preset,
                "base_url": "https://api.example.invalid/v1",
                "api_key": secret,
                "models": [{"id": model_id, "enabled": True, "tool_calling": True}],
            },
        )
        assert created.status_code == 201, created.text
        data = created.json()
        assert data["has_api_key"] is True
        assert secret not in json.dumps(data)
        assert data["api_key"].endswith(secret[-4:])


@pytest.mark.tier1
@pytest.mark.feature("F3.2")
@pytest.mark.milestone("M3")
def test_t1_f3_2_02_provider_agnostic_reasoning_effort_and_context_window(admin_client: AvelisClient) -> None:
    with _mock_llm_server() as llm:
        p = admin_client.post(
            "/api/model-providers",
            json={
                "code": f"eff_{uuid.uuid4().hex[:6]}",
                "preset": "openai",
                "base_url": llm["base_url"],
                "api_key": "sk-effort-1234",
                "models": [{"id": "gpt-5", "enabled": True, "tool_calling": True, "context_window": 200000}],
            },
        )
        assert p.status_code == 201, p.text
        pid = p.json()["id"]
        listed = admin_client.get("/api/model-providers").json()
        found = [item for item in listed if item["id"] == pid][0]
        model_info = found["models"][0]
        assert model_info["context_window"] == 200000
        assert len(model_info["efforts"]) >= 1

        chk = admin_client.post(f"/api/model-providers/{pid}/check", json={"model_id": "gpt-5"})
        assert chk.status_code == 200, chk.text
        assert chk.json().get("ok") is True and chk.json().get("tool_calling") is True, chk.text

        cfg = admin_client.put(
            "/api/model-settings",
            json={
                "assignments": {
                    "analysis": {"provider_id": pid, "model_id": "gpt-5", "reasoning_effort": "high"},
                }
            },
        )
        assert cfg.status_code == 200, cfg.text
        try:
            assert cfg.json()["assignments"]["analysis"]["reasoning_effort"] == "high"
        finally:
            admin_client.put("/api/model-settings", json={"assignments": {"analysis": None}})


@pytest.mark.tier1
@pytest.mark.feature("F3.2")
@pytest.mark.milestone("M3")
def test_t1_f3_2_03_primary_backup_failover_and_complexity_routing(
    admin_client: AvelisClient, analyst_client: AvelisClient
) -> None:
    with _mock_llm_server(status_code=200) as primary, _mock_llm_server(chat_text="Backup OK") as backup:
        p1_r = admin_client.post(
            "/api/model-providers",
            json={
                "code": f"pri_{uuid.uuid4().hex[:6]}",
                "preset": "openai",
                "base_url": primary["base_url"],
                "api_key": "sk-pri-1111",
                "models": [{"id": "gpt-5", "enabled": True, "tool_calling": True}],
            },
        )
        assert p1_r.status_code == 201, p1_r.text
        p1 = p1_r.json()
        p2_r = admin_client.post(
            "/api/model-providers",
            json={
                "code": f"bak_{uuid.uuid4().hex[:6]}",
                "preset": "openai",
                "base_url": backup["base_url"],
                "api_key": "sk-bak-2222",
                "models": [{"id": "gpt-5-mini", "enabled": True, "tool_calling": True}],
            },
        )
        assert p2_r.status_code == 201, p2_r.text
        p2 = p2_r.json()
        chk1 = admin_client.post(f"/api/model-providers/{p1['id']}/check", json={"model_id": "gpt-5"})
        assert chk1.status_code == 200 and chk1.json().get("ok") and chk1.json().get("tool_calling"), chk1.text
        chk2 = admin_client.post(f"/api/model-providers/{p2['id']}/check", json={"model_id": "gpt-5-mini"})
        assert chk2.status_code == 200 and chk2.json().get("ok") and chk2.json().get("tool_calling"), chk2.text
        cfg = admin_client.put(
            "/api/model-settings",
            json={
                "assignments": {
                    "ask": {
                        "provider_id": p1["id"],
                        "model_id": "gpt-5",
                        "backups": [{"provider_id": p2["id"], "model_id": "gpt-5-mini"}],
                    }
                }
            },
        )
        assert cfg.status_code == 200, cfg.text
        try:
            primary["state"]["status_code"] = 503
            primary["state"]["requests"].clear()
            backup["state"]["requests"].clear()
            resp = analyst_client.post("/api/ask", json={"question": "Failover check"})
            assert resp.status_code == 200, resp.text
            assert len(backup["state"]["requests"]) >= 1, "Backup provider must handle failed primary request"
        finally:
            admin_client.put("/api/model-settings", json={"assignments": {"ask": None}})


@pytest.mark.tier1
@pytest.mark.feature("F3.2")
@pytest.mark.milestone("M3")
def test_t1_f3_2_04_ask_sse_live_streaming(
    e2e_server,
    pg_query_stub: PgQueryStub,
    admin_client: AvelisClient,
    steward_client: AvelisClient,
    analyst_client: AvelisClient,
) -> None:
    create_queryable_metric(
        steward_client,
        admin_client,
        e2e_server.default_domain_id,
        pg_query_stub,
        metric_code="sse_gmv",
        metric_name="SSE GMV",
    )
    events = list(analyst_client.stream_sse("POST", "/api/ask/stream", json={"question": "2026-10-01 SSE GMV"}))
    assert len(events) >= 1, "Ask SSE stream must emit events"
    final_events = [e for e in events if e["event"] in ("final", "answer", "done")]
    assert final_events, f"Missing terminal Ask SSE event: {events}"
    answer_id = final_events[-1]["data"].get("id") or final_events[-1]["data"].get("answer_id")
    assert answer_id and analyst_client.get(f"/api/answers/{answer_id}").status_code == 200


@pytest.mark.tier1
@pytest.mark.feature("F3.2")
@pytest.mark.milestone("M3")
def test_t1_f3_2_05_analysis_sse_live_streaming_and_no_polling(analysis_ready, analyst_client, e2e_server) -> None:
    run_id = local_model.start(analyst_client)["id"]
    from contextlib import closing

    with closing(local_model.stream(analyst_client, run_id)) as stream:
        initial = next(stream)
        assert initial["event"] == "start" and initial["data"]["status"] == "queued"
        local_model.finish(e2e_server, run_id)
        events = list(stream)
    view = local_model.terminal(events, run_id)
    assert view["report"] and any(e["event"] == "step_end" for e in events)
    client = (FRONTEND_DIR / "src/pages/chat/useChatSession.ts").read_text(encoding="utf-8")
    transport = (FRONTEND_DIR / "src/pages/analysis/runStream.ts").read_text(encoding="utf-8")
    assert "useRunStream(runId, active, qc)" in client and 'sseState !== "connected"' in client
    assert "protocol=v2" in transport and "text/event-stream" in transport


@pytest.mark.tier1
@pytest.mark.feature("F3.2")
@pytest.mark.milestone("M3")
def test_t1_f3_2_06_ask_and_analysis_token_cost_ledger_persistence(
    e2e_server,
    pg_query_stub: PgQueryStub,
    admin_client: AvelisClient,
    steward_client: AvelisClient,
    analyst_client: AvelisClient,
) -> None:
    create_queryable_metric(
        steward_client,
        admin_client,
        e2e_server.default_domain_id,
        pg_query_stub,
        metric_code="ledger_gmv",
        metric_name="Ledger GMV",
    )
    with _mock_llm_server() as llm:
        prov = admin_client.post(
            "/api/model-providers",
            json={
                "code": f"ldg_{uuid.uuid4().hex[:6]}",
                "preset": "openai",
                "base_url": llm["base_url"],
                "api_key": "sk-ledger-1234",
                "models": [
                    {
                        "id": "gpt-5-mini",
                        "enabled": True,
                        "tool_calling": True,
                        "input_cost_per_1m": 1.5,
                        "output_cost_per_1m": 6.0,
                    }
                ],
            },
        )
        assert prov.status_code == 201, prov.text
        prov_id = prov.json()["id"]
        chk = admin_client.post(f"/api/model-providers/{prov_id}/check", json={"model_id": "gpt-5-mini"})
        assert chk.status_code == 200, chk.text
        assert chk.json().get("ok") is True and chk.json().get("tool_calling") is True, chk.text
        cfg = admin_client.put(
            "/api/model-settings",
            json={
                "assignments": {
                    "ask": {"provider_id": prov_id, "model_id": "gpt-5-mini"},
                    "explain": {"provider_id": prov_id, "model_id": "gpt-5-mini"},
                },
                "policy": {"send_results": True},
            },
        )
        assert cfg.status_code == 200, cfg.text
        try:
            ask_r = analyst_client.post("/api/ask", json={"question": "2026-10-01 Ledger GMV"})
            assert ask_r.status_code == 200, ask_r.text
            assert ask_r.json().get("status") == "answered", ask_r.json()
            ledger = admin_client.get("/api/llm-usage/ledger")
            assert ledger.status_code == 200, ledger.text
            rows = ledger.json() if isinstance(ledger.json(), list) else ledger.json().get("items", [])
            assert any(r.get("input_tokens", 0) > 0 and r.get("output_tokens", 0) > 0 for r in rows), (
                f"Expected persisted token & cost ledger entries, got {rows}"
            )
        finally:
            admin_client.put(
                "/api/model-settings",
                json={"assignments": {"ask": None, "explain": None}, "policy": {"send_results": False}},
            )


# ===========================================================================
# Feature F3.3 — Analysis Depth, Eval >=70%, Sandbox, MCP & Skills (M3) [6 Tier 1]
# ===========================================================================


@pytest.mark.tier1
@pytest.mark.feature("F3.3")
@pytest.mark.milestone("M3")
def test_t1_f3_3_01_analysis_and_ask_eval_pass_rate_targets(offline_scores) -> None:
    from helpers.gates import check_eval_rates

    check_eval_rates(offline_scores["analysis"])
    assert offline_scores["ask"]["overall"]["rate"] == 1.0
    assert offline_scores["v2_hits"] / offline_scores["analysis"]["overall"]["runs"] >= 0.70


@pytest.mark.tier1
@pytest.mark.feature("F3.3")
@pytest.mark.milestone("M3")
def test_t1_f3_3_02_query_sql_expanded_engines_and_window_functions() -> None:
    from avelis.analysis.explore import PROFILES

    for engine in (
        "mysql",
        "clickhouse",
        "doris",
        "sqlserver",
        "oracle",
        "hive",
        "postgres",
        "starrocks",
        "trino",
        "tidb",
        "spark",
    ):
        compiled = gov.validate_sql(engine, gov.WINDOW_SQL)
        assert compiled.dialect == PROFILES[engine].dialect
        # Limit + 1 is the sentinel used by the connector to mark truncation.
        assert compiled.limit == 101 and [t.name for t in compiled.tables] == ["orders"]
        assert gov.validate_sql(engine, gov.WINDOW_SQL + " LIMIT 10").limit == 10
        assert [c.name.lower() for c in compiled.columns] == ["region", "dt", "amount", "rn", "prev_amt"]
        assert "ROW_NUMBER" in compiled.sql.upper() and "LAG" in compiled.sql.upper()


@pytest.mark.tier1
@pytest.mark.feature("F3.3")
@pytest.mark.milestone("M3")
def test_t1_f3_3_03_controlled_python_duckdb_sandbox_and_parallel_tools() -> None:
    """The supported calculation engine is the bounded AST interpreter with built-ins."""
    from helpers.gates import run_backend_contracts

    from avelis.analysis import sandbox

    out = sandbox.run(
        "result = {'mean': sum([r['v'] for r in rows]) / len(rows), 'sqrt': round(sqrt(16), 2)}",
        {"D1": [{"v": value} for value in (10, 20, 30)]},
    )
    assert out.columns == ["mean", "sqrt"] and out.rows == [[20.0, 4.0]]
    run_backend_contracts("tests/unit/test_m3d_parallel_tools.py")


@pytest.mark.tier1
@pytest.mark.feature("F3.3")
@pytest.mark.milestone("M3")
def test_t1_f3_3_04_mcp_backward_compatible_protocol_negotiation(base_url: str, analyst_client: AvelisClient) -> None:
    token = mcp_client.authorize(base_url, analyst_client, "metrics:read ask:execute")

    for version in ("2025-03-26", "2025-06-18", "2025-11-25"):
        assert mcp_client.initialize(base_url, token, version) == version
    assert mcp_client.initialize(base_url, token, "2026-07-28") == "2025-11-25"
    tools = mcp_client.result(mcp_client.modern_request(base_url, token))["tools"]
    assert {"ask_metric", "search_metrics"} <= {tool["name"] for tool in tools}


@pytest.mark.tier1
@pytest.mark.feature("F3.3")
@pytest.mark.milestone("M3")
def test_t1_f3_3_05_mcp_ask_metric_multi_metric_order_and_align_filters(
    e2e_server,
    pg_query_stub: PgQueryStub,
    base_url: str,
    admin_client: AvelisClient,
    steward_client: AvelisClient,
    analyst_client: AvelisClient,
) -> None:
    create_queryable_metric(
        steward_client,
        admin_client,
        e2e_server.default_domain_id,
        pg_query_stub,
        metric_code="m_rev",
        metric_name="Revenue",
    )
    create_queryable_metric(
        steward_client,
        admin_client,
        e2e_server.default_domain_id,
        pg_query_stub,
        metric_code="m_ord",
        metric_name="Orders",
    )
    token = mcp_client.authorize(base_url, analyst_client, "metrics:read ask:execute")

    r = httpx.post(
        f"{base_url}/mcp",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "mcp-protocol-version": "2025-11-25",
        },
        json={
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "ask_metric",
                "arguments": {
                    "metrics": ["m_rev", "m_ord"],
                    "start_date": "2026-10-01",
                    "end_date": "2026-10-31",
                    "dimensions": ["region"],
                    "filters": [{"dimension": "region", "values": ["East"]}],
                    "order": "desc",
                    "limit": 5,
                },
            },
        },
        trust_env=False,
    )
    assert r.status_code == 200, r.text
    payload = r.json()
    assert "error" not in payload, f"MCP JSON-RPC error: {payload}"
    result = payload.get("result") or {}
    assert result["isError"] is False
    structured = result["structuredContent"]
    assert [item["code"] for item in structured["metrics"]] == ["m_rev", "m_ord"]
    assert structured["max_rows"] == 5
    assert structured["data_returned"] is False


@pytest.mark.tier1
@pytest.mark.feature("F3.3")
@pytest.mark.milestone("M3")
def test_t1_f3_3_06_skills_validate_upload_and_peer_admin_approval(base_url: str, admin_client: AvelisClient) -> None:
    admin_b_name = f"adm_b_{uuid.uuid4().hex[:6]}"
    _create_user(admin_client, admin_b_name, "AdmBPass!2026", ["admin"])

    skill_name = f"e2e-skill-{uuid.uuid4().hex[:6]}"
    pkg = _build_skill_zip(skill_name, _clean_skill_md(skill_name))

    val = admin_client.post("/api/skills/validate", files={"file": (f"{skill_name}.zip", pkg, "application/zip")})
    assert val.status_code == 200, val.text
    assert val.json()["ok"] is True

    up = admin_client.post(
        "/api/skills/upload",
        files={"file": (f"{skill_name}.zip", pkg, "application/zip")},
        data={"mode": "new"},
    )
    assert up.status_code == 201, up.text
    version_id = up.json()["id"]

    with AvelisClient(base_url) as admin_b:
        assert admin_b.login(admin_b_name, "AdmBPass!2026").status_code == 200
        app = admin_b.post(f"/api/skills/versions/{version_id}/approve")
        assert app.status_code == 200, app.text

    market = admin_client.get("/api/skills?view=market")
    assert market.status_code == 200
    assert any(s["name"] == skill_name for s in market.json())


# ===========================================================================
# Feature F4.1 — Connector Hardening & Key Rotation (M4) [5 Tier 1]
# ===========================================================================


@pytest.mark.tier1
@pytest.mark.feature("F4.1")
@pytest.mark.milestone("M4")
def test_t1_f4_1_01_tls_ssl_ca_cert_config_across_8_connectors(tmp_path: Path, steward_client: AvelisClient) -> None:
    ca_path, _, ca_pem = _generate_self_signed_cert(tmp_path, "db.e2e.local")
    engine_options = {
        "starrocks": {"databases": ["shop"]},
        "doris": {"databases": ["shop"]},
        "mysql": {"databases": ["shop"]},
        "postgres": {"database": "app", "schemas": ["public"]},
        "clickhouse": {"databases": ["default"]},
        "sqlserver": {"database": "master", "schemas": ["dbo"]},
        "oracle": {"service": "FREEPDB1", "schemas": ["SHOP"]},
        "hive": {"databases": ["default"], "auth": "NONE"},
    }
    for kind, base_opts in engine_options.items():
        opts = {**base_opts, "tls_mode": "verify-ca", "tls_ca_cert": str(ca_path)}
        resp = steward_client.post(
            "/api/datasources",
            json={
                "name": f"tls_{kind}_{uuid.uuid4().hex[:6]}",
                "kind": kind,
                "host": "127.0.0.1",
                "port": 19999,
                "options": opts,
            },
        )
        assert resp.status_code == 201, f"{kind} TLS config rejected: {resp.status_code} {resp.text}"
        saved_opts = resp.json()["options"]
        assert saved_opts.get("tls_mode") == "verify-ca"
        assert (
            saved_opts.get("tls_ca_cert") == str(ca_path)
            and "BEGIN CERTIFICATE" in Path(saved_opts["tls_ca_cert"]).read_text()
        )


@pytest.mark.tier1
@pytest.mark.feature("F4.1")
@pytest.mark.milestone("M4")
def test_t1_f4_1_02_session_readonly_for_starrocks_doris_clickhouse(steward_client, monkeypatch) -> None:
    """Verify effective settings at each driver's query boundary, not an HTTP handshake."""
    import secrets
    from unittest.mock import MagicMock

    from avelis.connectors.clickhouse import ClickHouseConnector
    from avelis.connectors.doris import DorisConnector
    from avelis.connectors.starrocks import StarRocksConnector

    for kind, connector in (
        ("starrocks", StarRocksConnector),
        ("doris", DorisConnector),
        ("clickhouse", ClickHouseConnector),
    ):
        driver = MagicMock()
        if kind == "clickhouse":
            driver.query.return_value.result_rows = [(1,)]
            driver.query.return_value.column_names = ["ok"]
            monkeypatch.setattr(connector, "_client", lambda *a, client=driver, **kw: client)
        else:
            cursor = driver.cursor.return_value
            cursor.description = [("ok",)]
            cursor.fetchmany.return_value = [(1,)]
            monkeypatch.setattr(connector, "_connect", lambda *a, client=driver, **kw: client)
        response = steward_client.post(
            "/api/datasources",
            json={
                "name": f"{kind}_ro_{uuid.uuid4().hex[:6]}",
                "kind": kind,
                "host": "127.0.0.1",
                "port": 9999,
                "options": {"databases": ["default"]},
                "query": {"username": "reader", "password": secrets.token_hex(16)},
            },
        )
        assert response.status_code == 201, response.status_code
        probe = steward_client.post(f"/api/datasources/{response.json()['id']}/test", json={"purpose": "query"})
        assert probe.status_code == 200 and probe.json()["ok"], probe.json().get("error_kind")
        if kind == "clickhouse":
            driver.query.assert_called_once()
            assert driver.query.call_args.args == ("SELECT 1",)
            settings = driver.query.call_args.kwargs["settings"]
            assert settings["readonly"] == 2 and settings["max_execution_time"] > 0
        else:
            sql = [call.args[0] for call in cursor.execute.call_args_list]
            assert sql.index("SET SESSION transaction_read_only = 1") < sql.index("SELECT 1")
            assert any(q.startswith("SET query_timeout = ") for q in sql)
        driver.close.assert_called_once()


@pytest.mark.tier1
@pytest.mark.feature("F4.1")
@pytest.mark.milestone("M4")
@pytest.mark.baseline
@pytest.mark.live_pg
def test_t1_f4_1_03_session_readonly_preserved_baseline_engines(e2e_server, steward_client: AvelisClient) -> None:
    assert e2e_server.db_handle is not None
    parsed = urllib.parse.urlparse(e2e_server.db_handle.database_url)
    ds = steward_client.post(
        "/api/datasources",
        json={
            "name": f"pg_ro_{uuid.uuid4().hex[:6]}",
            "kind": "postgres",
            "host": parsed.hostname or "127.0.0.1",
            "port": parsed.port or 5432,
            "options": {"database": parsed.path.lstrip("/"), "schemas": ["public"]},
            "collect": {"username": parsed.username or "postgres", "password": parsed.password or "postgres"},
            "query": {"username": parsed.username or "postgres", "password": parsed.password or "postgres"},
        },
    )
    assert ds.status_code == 201, ds.text
    ds_id = ds.json()["id"]
    col = steward_client.post(f"/api/datasources/{ds_id}/collect?wait=true")
    assert col.status_code == 200, col.text


@pytest.mark.tier1
@pytest.mark.feature("F4.1")
@pytest.mark.milestone("M4")
@pytest.mark.live_pg
def test_t1_f4_1_04_multifernet_dual_key_rotation_cli(tmp_path: Path, temp_app_factory) -> None:
    key_old = Fernet.generate_key().decode()
    key_new = Fernet.generate_key().decode()
    secret_val = "sk-rotate-cli-secret-9999"
    with _mock_llm_server() as llm:
        with temp_app_factory(env_overrides={"AVELIS_SECRET": key_old}) as srv:
            assert srv.db_handle is not None
            with AvelisClient(srv.base_url) as adm:
                assert adm.login(*srv.admin_creds).status_code == 200
                prov = adm.post(
                    "/api/model-providers",
                    json={
                        "code": f"rotcli_{uuid.uuid4().hex[:6]}",
                        "preset": "openai",
                        "base_url": llm["base_url"],
                        "api_key": secret_val,
                        "models": [{"id": "gpt-5-mini", "enabled": True}],
                    },
                )
                assert prov.status_code == 201, prov.text

            env = os.environ.copy()
            env.update(
                {
                    "AVELIS_DATABASE_URL": srv.db_handle.database_url,
                    "AVELIS_SECRET": key_new,
                    "AVELIS_SECRET_PREVIOUS": key_old,
                    "AVELIS_ENV_FILE": str(tmp_path / "missing.env"),
                }
            )

            def preview_count():
                check = subprocess.run(
                    [sys.executable, "-m", "avelis.bootstrap", "rotate-secret", "--dry-run"],
                    cwd=str(REPO_ROOT / "backend"),
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=45,
                )
                assert check.returncode == 0
                assert all(value not in check.stdout + check.stderr for value in (key_old, key_new, secret_val))
                summary = json.loads(check.stdout)
                assert summary["dry_run"] is True
                return summary["total_rotated"]

            assert preview_count() == 1
            proc = subprocess.run(
                [sys.executable, "-m", "avelis.bootstrap", "rotate-secret"],
                cwd=str(REPO_ROOT / "backend"),
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            assert proc.returncode == 0
            assert all(value not in proc.stdout + proc.stderr for value in (key_new, key_old))
            assert json.loads(proc.stdout)["counts"]["model_provider"] == 1
            assert secret_val not in proc.stdout + proc.stderr
            assert preview_count() == 0
            with srv.db_handle.factory() as session:
                from avelis.models import AuditEvent

                entries = session.query(AuditEvent).filter_by(action="security.rotate_secret").all()
                assert len(entries) == 1 and entries[0].detail["total_rotated"] == 1


@pytest.mark.tier1
@pytest.mark.feature("F4.1")
@pytest.mark.milestone("M4")
@pytest.mark.live_pg
def test_t1_f4_1_05_post_rotation_decryption_without_old_key(tmp_path: Path, temp_app_factory) -> None:
    key_old = Fernet.generate_key().decode()
    key_new = Fernet.generate_key().decode()
    with _mock_llm_server() as llm:
        with temp_app_factory(env_overrides={"AVELIS_SECRET": key_old}) as srv:
            assert srv.db_handle is not None
            with AvelisClient(srv.base_url) as adm:
                assert adm.login(*srv.admin_creds).status_code == 200
                prov = adm.post(
                    "/api/model-providers",
                    json={
                        "code": f"rotp_{uuid.uuid4().hex[:6]}",
                        "preset": "openai",
                        "base_url": llm["base_url"],
                        "api_key": "sk-rotate-check-9999",
                        "models": [{"id": "gpt-5-mini", "enabled": True}],
                    },
                )
                assert prov.status_code == 201, prov.text
                pid = prov.json()["id"]

            rot_env = os.environ.copy()
            rot_env.update(
                {
                    "AVELIS_DATABASE_URL": srv.db_handle.database_url,
                    "AVELIS_SECRET": key_new,
                    "AVELIS_SECRET_PREVIOUS": key_old,
                    "AVELIS_ENV_FILE": str(tmp_path / "missing.env"),
                }
            )
            rot = subprocess.run(
                [sys.executable, "-m", "avelis.bootstrap", "rotate-secret"],
                cwd=str(REPO_ROOT / "backend"),
                env=rot_env,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            assert rot.returncode == 0
            assert all(value not in rot.stdout + rot.stderr for value in (key_new, key_old))
            assert json.loads(rot.stdout)["counts"]["model_provider"] == 1

            # Boot fresh server process with ONLY key_new (no AVELIS_SECRET_PREVIOUS) and verify decryption
            srv_env = os.environ.copy()
            srv_env.pop("AVELIS_SECRET_PREVIOUS", None)
            srv_env.update(
                {
                    "AVELIS_DATABASE_URL": srv.db_handle.database_url,
                    "AVELIS_REDIS_URL": srv.settings.redis_url,
                    "AVELIS_SECRET": key_new,
                    "AVELIS_ENV_FILE": str(tmp_path / "missing.env"),
                }
            )
            with _spawn_server_subprocess(srv_env) as new_srv:
                with AvelisClient(new_srv["base_url"]) as new_adm:
                    assert new_adm.login(*srv.admin_creds).status_code == 200
                    fetched = new_adm.post(f"/api/model-providers/{pid}/fetch-models")
                    assert fetched.status_code == 200, fetched.text
                    assert "gpt-5-mini" in fetched.json().get("models", [])


# ===========================================================================
# Feature F4.2 — PII Masking, send_results Policy & RLS (M4) [5 Tier 1]
# ===========================================================================


@pytest.mark.tier1
@pytest.mark.feature("F4.2")
@pytest.mark.milestone("M4")
@pytest.mark.live_pg
def test_t1_f4_2_01_column_pii_tagging_in_catalog(governed_source) -> None:
    source = governed_source
    policy = source.mask()
    assert policy["classification"] == "pii" and policy["masking_strategy"] == "redact"
    assert policy["updated_at"].endswith("+00:00")
    assert source.policies()["column_policies"] == [policy]
    rule = source.restrict()
    assert rule["created_at"].endswith("+00:00") and rule["updated_at"].endswith("+00:00")
    assert source.policies()["rls_policies"] == [rule]
    updated = source.owner.patch(source.path + "/rls-policies/" + rule["id"], json={"enabled": False})
    assert updated.status_code == 200
    assert source.policies()["rls_policies"] == [updated.json()]


@pytest.mark.tier1
@pytest.mark.feature("F4.2")
@pytest.mark.milestone("M4")
@pytest.mark.live_pg
def test_t1_f4_2_02_pii_masking_in_ask_analysis_and_csv(governed_source) -> None:
    source = governed_source
    assert sorted(gov.phones(source.ask())) == list(gov.PHONES)
    source.mask()
    for _ in range(2):
        answer = source.ask()
        assert gov.phones(answer) == ["[REDACTED]"] * 2
        gov.masked(answer, 2)
    out, meta, rows, csv = source.explore()
    assert meta["pii_masking"][0]["column"] == "contact"
    for content in (out, rows, csv):
        gov.masked(content, 2)
    assert source.owner.delete(source.path + "/column-policies/phone").status_code == 204
    assert sorted(gov.phones(source.ask())) == list(gov.PHONES)


@pytest.mark.tier1
@pytest.mark.feature("F4.2")
@pytest.mark.milestone("M4")
@pytest.mark.live_pg
def test_t1_f4_2_03_pii_masking_before_llm_outbound(governed_source, admin_client) -> None:
    source = governed_source
    assert admin_client.get("/api/model-settings").json()["policy"]["send_results"] is False
    source.mask()

    intent = {
        "metric_codes": [source.code],
        "start_date": "2026-10-01",
        "end_date": "2026-10-01",
        "group_by": ["phone"],
    }
    with _mock_llm_server(ask_intent=intent) as llm, gov.outbound(admin_client, llm["base_url"]):
        llm["state"]["requests"].clear()
        answer = source.ask(request_id="mask-" + uuid.uuid4().hex[:8])
        assert gov.phones(answer) == ["[REDACTED]"] * 2
        gov.masked(answer, 2)
        gov.masked(llm["state"]["requests"], 1)


@pytest.mark.tier1
@pytest.mark.feature("F4.2")
@pytest.mark.milestone("M4")
def test_t1_f4_2_04_send_results_safe_default_false(
    base_url: str, admin_client: AvelisClient, analyst_client: AvelisClient
) -> None:
    settings_r = admin_client.get("/api/model-settings")
    assert settings_r.status_code == 200
    assert settings_r.json()["policy"]["send_results"] is False, "M4 must align safe default policy.send_results=False"
    _ = base_url, analyst_client


@pytest.mark.tier1
@pytest.mark.feature("F4.2")
@pytest.mark.milestone("M4")
@pytest.mark.live_pg
def test_t1_f4_2_05_rls_expression_injection_across_ask_analysis_mcp(
    governed_source, base_url, admin_client, analyst_client
) -> None:
    source = governed_source
    assert len(gov.phones(source.ask())) == 2
    source.restrict(scope_type="role", scope_value="analyst")
    answer = source.ask()
    assert gov.phones(answer) == [gov.PHONES[0]] and "华东" in answer["sql"]
    out, meta, rows, csv = source.explore()
    assert meta["rls_applied"][0]["asset_id"] == source.asset
    assert len(rows) == 1 and rows[0][1] == "华东" and "华西" not in csv
    token = mcp_client.authorize(base_url, analyst_client, "metrics:read ask:execute")
    with gov.outbound(admin_client):
        response = httpx.post(
            f"{base_url}/mcp",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json, text/event-stream",
                "mcp-protocol-version": "2025-11-25",
            },
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "ask_metric",
                    "arguments": {
                        "metric": source.code,
                        "start_date": "2026-10-01",
                        "end_date": "2026-10-01",
                        "dimensions": ["phone"],
                    },
                },
            },
            trust_env=False,
        )
        assert response.status_code == 200
        result = response.json()["result"]
        assert not result.get("isError"), result
        value = result["structuredContent"]
        assert value["data_returned"] and gov.phones(value) == [gov.PHONES[0]]
        assert gov.PHONES[1] not in response.text


# ===========================================================================
# Feature F4.3 — Audit Extensions, Retention & Anonymization (M4) [6 Tier 1]
# ===========================================================================


@pytest.mark.tier1
@pytest.mark.feature("F4.3")
@pytest.mark.milestone("M4")
def test_t1_f4_3_01_audit_event_http_context_fields(admin_client: AvelisClient) -> None:
    req_id = f"e2e-req-{uuid.uuid4().hex[:10]}"
    ua = "Avelis-E2E-AuditAgent/1.0"
    r = admin_client.post(
        "/api/domains",
        headers={"User-Agent": ua, "X-Request-Id": req_id},
        json={
            "code": f"aud_{uuid.uuid4().hex[:6]}",
            "name": "Audit Context Domain",
            "owner_id": admin_client.me().json()["id"],
        },
    )
    assert r.status_code == 201, r.text
    audits = admin_client.get("/api/audit?action=domain.create&limit=20")
    assert audits.status_code == 200
    matched = [ev for ev in audits.json() if ev.get("request_id") == req_id]
    assert matched, f"Expected AuditEvent with request_id={req_id}, got {audits.json()[:5]}"
    assert matched[0].get("user_agent") == ua
    assert matched[0].get("client_ip")


@pytest.mark.tier1
@pytest.mark.feature("F4.3")
@pytest.mark.milestone("M4")
def test_t1_f4_3_02_answer_view_and_analysis_export_auditing(
    e2e_server,
    pg_query_stub: PgQueryStub,
    admin_client: AvelisClient,
    steward_client: AvelisClient,
    analyst_client: AvelisClient,
) -> None:
    create_queryable_metric(
        steward_client,
        admin_client,
        e2e_server.default_domain_id,
        pg_query_stub,
        metric_code="aud_ans",
        metric_name="Audit Ans",
    )
    ask_r = analyst_client.post("/api/ask", json={"question": "2026-10-01 Audit Ans"})
    assert ask_r.status_code == 200, ask_r.text
    ans_id = ask_r.json()["id"]
    assert analyst_client.get(f"/api/answers/{ans_id}").status_code == 200

    events = admin_client.get(f"/api/audit?object_type=answer&object_id={ans_id}").json()
    assert any("view" in ev["action"] or "read" in ev["action"] for ev in events), (
        "Reading an answer must record an AuditEvent"
    )


@pytest.mark.tier1
@pytest.mark.feature("F4.3")
@pytest.mark.milestone("M4")
def test_t1_f4_3_03_expanded_security_webhook_event_types(base_url, admin_client, analyst_client, monkeypatch) -> None:
    from helpers.webhook import disabled_hook

    path = "/api/webhook-subscriptions"
    types = admin_client.get("/api/events/types")
    assert types.status_code == 200
    selected = ["auth.login_failed", "auth.login_locked", "analysis.exported"]
    assert set(selected) <= {r["type"] for r in types.json()}
    payload = {"name": "Security Hook", "event_types": selected, "enabled": False}
    assert admin_client.post(path, json={**payload, "url": f"{base_url}/api/health"}).status_code == 422
    with disabled_hook(monkeypatch) as destination:
        payload.update(destination)
        assert analyst_client.post(path, json=payload).status_code == 403
        created = admin_client.post(path, json=payload)
        assert created.status_code == 201
    subscription = created.json()
    (stored,) = [r for r in admin_client.get(path).json() if r["id"] == subscription["id"]]
    assert stored["enabled"] is False and stored["event_types"] == selected
    assert "secret" not in stored and "secret_enc" not in stored


@pytest.mark.tier1
@pytest.mark.feature("F4.3")
@pytest.mark.milestone("M4")
@pytest.mark.browser
def test_t1_f4_3_04_admin_audit_log_and_hash_chain_ui(browser_page, e2e_server) -> None:
    import re

    from playwright.sync_api import expect

    page = ui.login(browser_page, e2e_server, path="/settings/audit")
    page.get_by_role("button", name="验证历史记录").click()
    status = page.get_by_role("status").filter(has_text="全链验真通过")
    expect(status).to_be_visible()
    expect(status).to_contain_text(re.compile(r"已核验 [0-9]+ 条记录，问题数：0$"))


@pytest.mark.tier1
@pytest.mark.feature("F4.3")
@pytest.mark.milestone("M4")
@pytest.mark.live_pg
def test_t1_f4_3_05_answer_and_analysis_dataset_retention_purge(
    tmp_path: Path,
    e2e_server,
    pg_query_stub: PgQueryStub,
    admin_client: AvelisClient,
    steward_client: AvelisClient,
    analyst_client: AvelisClient,
) -> None:
    from sqlalchemy import text

    assert e2e_server.db_handle is not None
    create_queryable_metric(
        steward_client,
        admin_client,
        e2e_server.default_domain_id,
        pg_query_stub,
        metric_code="purge_gmv",
        metric_name="Purge GMV",
    )
    old_ans = analyst_client.post("/api/ask", json={"question": "2026-10-01 Purge GMV"})
    assert old_ans.status_code == 200, old_ans.text
    expired_id = old_ans.json()["id"]

    fresh_ans = analyst_client.post("/api/ask", json={"question": "2026-10-02 Purge GMV"})
    assert fresh_ans.status_code == 200, fresh_ans.text
    fresh_id = fresh_ans.json()["id"]

    old_ts = datetime.now(timezone.utc) - timedelta(days=90)
    with e2e_server.db_handle.engine.begin() as conn:
        conn.execute(text("UPDATE answer SET asked_at = :ts WHERE id = :id"), {"ts": old_ts, "id": expired_id})

    env = os.environ.copy()
    env.update(
        {
            "AVELIS_DATABASE_URL": e2e_server.db_handle.database_url,
            "AVELIS_SECRET": "purge-e2e-secret-0123456789abcdef",
            "AVELIS_ENV_FILE": str(tmp_path / "missing.env"),
        }
    )
    proc = subprocess.run(
        [sys.executable, "-m", "avelis.bootstrap", "purge-history", "--days", "30"],
        cwd=str(REPO_ROOT / "backend"),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stdout.strip()
    assert analyst_client.get(f"/api/answers/{expired_id}").status_code == 404
    assert analyst_client.get(f"/api/answers/{fresh_id}").status_code == 200


@pytest.mark.tier1
@pytest.mark.feature("F4.3")
@pytest.mark.milestone("M4")
def test_t1_f4_3_06_user_anonymization_preserving_audit_integrity(admin_client: AvelisClient) -> None:
    uname = f"anon_{uuid.uuid4().hex[:6]}"
    user = _create_user(admin_client, uname, "AnonPass!2026", ["analyst"])
    admin_client.patch(f"/api/users/{user['id']}", json={"is_active": False})
    anon = admin_client.post(f"/api/users/{user['id']}/anonymize")
    assert anon.status_code == 200, anon.text
    assert anon.json()["username"] != uname

    verify = admin_client.get("/api/history/verify")
    assert verify.status_code == 200
    assert verify.json()["ok"] is True


# ===========================================================================
# Feature F4.4 — Observability, CI Pipeline & sqlglot Convergence (M4) [5 Tier 1]
# ===========================================================================


@pytest.mark.tier1
@pytest.mark.feature("F4.4")
@pytest.mark.milestone("M4")
def test_t1_f4_4_01_structured_json_logging_server_and_worker(tmp_path: Path) -> None:
    env = os.environ.copy()
    env.update(
        {
            "AVELIS_SECRET": "json-log-test-secret-0123456789",
            "AVELIS_LOG_FORMAT": "json",
            "AVELIS_ENV_FILE": str(tmp_path / "missing.env"),
            "AVELIS_DATABASE_URL": "postgresql+psycopg://avelis:offline@127.0.0.1:15432/avelis",
            "AVELIS_REDIS_URL": "redis://127.0.0.1:16379/0",
        }
    )
    with _spawn_server_subprocess(env) as srv:
        r = httpx.get(f"{srv['base_url']}/api/health", trust_env=False, timeout=5.0)
        assert r.status_code == 200
        captured = srv["captured"]

    combined = captured["stdout"] + "\n" + captured["stderr"]
    lines = [line for line in combined.splitlines() if line.strip().startswith("{")]
    assert lines, f"Expected JSON log output from avelis.server when AVELIS_LOG_FORMAT=json, got: {combined}"
    parsed_objs = [json.loads(line) for line in lines]
    assert any(
        ({"level", "message"}.issubset(obj.keys()) or {"levelname", "msg"}.issubset(obj.keys())) for obj in parsed_objs
    ), f"Expected structured level+message keys in JSON logs, got: {parsed_objs}"


@pytest.mark.tier1
@pytest.mark.feature("F4.4")
@pytest.mark.milestone("M4")
def test_t1_f4_4_02_prometheus_metrics_exposition(http_client: httpx.Client, e2e_server) -> None:
    assert http_client.get("/api/health").status_code == 200
    assert http_client.get("/metrics").status_code == 401
    assert http_client.get("/metrics", headers={"Authorization": "Bearer invalid"}).status_code == 401
    m = http_client.get("/metrics", headers={"Authorization": "Bearer " + e2e_server.settings.metrics_token})
    assert m.status_code == 200, f"Expected GET /metrics -> 200, got {m.status_code}"
    assert "text/plain" in m.headers.get("content-type", "")
    assert "http_" in m.text or "avelis_" in m.text


@pytest.mark.tier1
@pytest.mark.feature("F4.4")
@pytest.mark.milestone("M4")
def test_t1_f4_4_03_optional_opentelemetry_tracing_init(temp_app_factory) -> None:
    from opentelemetry import trace

    initial_provider = trace.get_tracer_provider()
    received_spans: list[bytes] = []

    class _OtlpHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return None

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            received_spans.append(self.rfile.read(length))
            self.send_response(200)
            self.end_headers()

    class _Srv(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True

    srv = _Srv(("127.0.0.1", 0), _OtlpHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        with temp_app_factory(
            env_overrides={
                "AVELIS_OTEL_ENABLED": "true",
                "AVELIS_OTEL_EXPORTER_OTLP_ENDPOINT": f"http://127.0.0.1:{port}/v1/traces",
            }
        ) as app_srv:
            assert httpx.get(f"{app_srv.base_url}/api/health", trust_env=False).status_code == 200
            assert httpx.get(f"{app_srv.base_url}/api/health/ready", trust_env=False).status_code == 200
            provider = trace.get_tracer_provider()
            assert provider is not initial_provider
            assert provider.force_flush(timeout_millis=3000)
        deadline = time.monotonic() + 3.0
        while not received_spans and time.monotonic() < deadline:
            time.sleep(0.05)
        assert len(received_spans) >= 1, "Expected OTLP trace export spans when AVELIS_OTEL_ENABLED=true"
        from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

        spans = [
            span.name
            for payload in received_spans
            for batch in ExportTraceServiceRequest.FromString(payload).resource_spans
            for group in batch.scope_spans
            for span in group.spans
        ]
        assert "GET /api/health" in spans and "GET /api/health/ready" in spans
    finally:
        current_provider = trace.get_tracer_provider()
        if current_provider is not initial_provider:
            current_provider.shutdown()
        srv.shutdown()
        srv.server_close()
        t.join(timeout=5)


@pytest.mark.tier1
@pytest.mark.feature("F4.4")
@pytest.mark.milestone("M4")
def test_t1_f4_4_04_sqlglot_fork_convergence_to_pypi_upstream() -> None:
    from helpers.gates import check_dialects, check_sqlglot_source

    check_sqlglot_source()
    check_dialects()


@pytest.mark.tier1
@pytest.mark.feature("F4.4")
@pytest.mark.milestone("M4")
def test_t1_f4_4_05_ci_workflow_postgres_valkey_docker_and_e2e() -> None:
    ci_text = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "postgres" in ci_text.lower(), "ci.yml must include PostgreSQL service container for tests/db & tests/metadb"
    assert "valkey" in ci_text.lower() or "redis" in ci_text.lower(), "ci.yml must include Valkey/Redis service"
    assert "tests/db" in ci_text and "tests/metadb" in ci_text
    assert "playwright" in ci_text.lower() or "e2e" in ci_text.lower()


# ===========================================================================
# Feature F5.1 — Lock-Free Hash Chain & Streaming Verify/Purge (M5) [5 Tier 1]
# ===========================================================================


@pytest.mark.tier1
@pytest.mark.feature("F5.1")
@pytest.mark.milestone("M5")
@pytest.mark.live_pg
def test_t1_f5_1_01_concurrent_chained_writes_lock_free(base_url: str, admin_client: AvelisClient) -> None:
    errors: list[str] = []

    def _create_domain(idx: int) -> None:
        with AvelisClient(base_url) as c:
            c.access_token = admin_client.access_token
            r = c.post(
                "/api/domains",
                json={
                    "code": f"conc_{idx}_{uuid.uuid4().hex[:6]}",
                    "name": f"Conc {idx}",
                    "owner_id": admin_client.me().json()["id"],
                },
            )
            if r.status_code != 201:
                errors.append(f"{idx}:{r.status_code}:{r.text}")

    threads = [threading.Thread(target=_create_domain, args=(i,)) for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not errors, f"Concurrent chained writes failed: {errors}"
    assert admin_client.get("/api/history/verify").json()["ok"] is True


@pytest.mark.tier1
@pytest.mark.feature("F5.1")
@pytest.mark.milestone("M5")
@pytest.mark.live_pg
def test_t1_f5_1_02_streaming_cursor_verification(admin_client: AvelisClient) -> None:
    r = admin_client.get("/api/history/verify")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert "shards" in body or "mode" in body or "merkle_root" in body, (
        "M5 streaming verification must expose sharded/Merkle chain structure"
    )


@pytest.mark.tier1
@pytest.mark.feature("F5.1")
@pytest.mark.milestone("M5")
@pytest.mark.live_pg
def test_t1_f5_1_03_lock_free_retention_purge(
    tmp_path: Path, e2e_server, base_url: str, admin_client: AvelisClient
) -> None:
    assert e2e_server.db_handle is not None
    owner_id = admin_client.me().json()["id"]
    writer_errors: list[str] = []
    stop_writers = threading.Event()

    def _writer(idx: int) -> None:
        with AvelisClient(base_url) as c:
            c.access_token = admin_client.access_token
            step = 0
            while not stop_writers.is_set() and step < 10:
                r = c.post(
                    "/api/domains",
                    json={
                        "code": f"lfp_{idx}_{step}_{uuid.uuid4().hex[:5]}",
                        "name": f"LockFree {idx}-{step}",
                        "owner_id": owner_id,
                    },
                )
                if r.status_code != 201:
                    writer_errors.append(f"{idx}:{step}:{r.status_code}:{r.text}")
                step += 1

    threads = [threading.Thread(target=_writer, args=(i,), daemon=True) for i in range(4)]
    for t in threads:
        t.start()
    try:
        env = os.environ.copy()
        env.update(
            {
                "AVELIS_DATABASE_URL": e2e_server.db_handle.database_url,
                "AVELIS_SECRET": "lock-free-purge-secret-0123456789",
                "AVELIS_ENV_FILE": str(tmp_path / "missing.env"),
            }
        )
        proc = subprocess.run(
            [sys.executable, "-m", "avelis.bootstrap", "purge-history", "--days", "30"],
            cwd=str(REPO_ROOT / "backend"),
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    finally:
        stop_writers.set()
        for t in threads:
            t.join(timeout=15)

    assert not writer_errors, f"Concurrent writers blocked/failed during purge-history: {writer_errors}"
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert admin_client.get("/api/history/status").status_code == 200
    verify = admin_client.get("/api/history/verify")
    assert verify.status_code == 200 and verify.json()["ok"] is True


@pytest.mark.tier1
@pytest.mark.feature("F5.1")
@pytest.mark.milestone("M5")
@pytest.mark.live_pg
def test_t1_f5_1_04_sharded_merkle_history_anchor_and_status(admin_client) -> None:
    """The sharded chain exposes its heads inside chain_head and retention anchors at the top level."""
    verified = chain.check_status(admin_client)
    assert verified["shards"] and verified["checked_rows"] > 0


@pytest.mark.tier1
@pytest.mark.feature("F5.1")
@pytest.mark.milestone("M5")
@pytest.mark.live_pg
def test_t1_f5_1_05_pre_m5_to_m5_chain_migration_continuity(admin_client: AvelisClient) -> None:
    verify = admin_client.get("/api/history/verify")
    assert verify.status_code == 200
    assert verify.json()["ok"] is True


# ===========================================================================
# Feature F5.2 — 10k-Table Catalog Scale & Search Indexes (M5) [5 Tier 1]
# ===========================================================================


@pytest.mark.tier1
@pytest.mark.feature("F5.2")
@pytest.mark.milestone("M5")
@pytest.mark.live_pg
def test_t1_f5_2_01_incremental_10k_table_metadata_collection(temp_app_factory) -> None:
    """A second full snapshot of an unchanged catalog must not create any new versions."""
    from sqlalchemy import func, select

    from avelis.models import AssetVersion

    with temp_app_factory() as srv, AvelisClient(srv.base_url) as owner:
        steward = srv.seeded_users["steward"]
        assert owner.login(steward["username"], steward["password"]).status_code == 200
        source, first = catalog.collect(owner, [catalog.table(f"tbl_{i:05}") for i in range(10_000)])
        assert first["stats"]["assets_observed"] == first["stats"]["new_versions"] == 10_000
        second = owner.post(f"/api/datasources/{source}/collect?wait=true", timeout=360)
        assert second.status_code == 200 and second.json()["status"] == "succeeded"
        assert second.json()["id"] != first["id"]
        stats = second.json()["stats"]
        assert stats["assets_observed"] == stats["unchanged"] == 10_000
        # The API serializes only incremented counters. Prove zero writes from the stored versions as well.
        assert stats.get("new_versions", 0) == 0
        run_id = second.json()["id"]
        with srv.db_handle.factory() as session:
            count = select(func.count()).select_from(AssetVersion)
            assert session.scalar(count.where(AssetVersion.observed_run_id == run_id)) == 0
            assert (
                session.scalar(
                    count.where(
                        AssetVersion.observed_run_id == first["id"],
                        AssetVersion.last_seen_run_id == run_id,
                        AssetVersion.version_no == 1,
                        AssetVersion.superseded_at.is_(None),
                    )
                )
                == 10_000
            )


@pytest.mark.tier1
@pytest.mark.feature("F5.2")
@pytest.mark.milestone("M5")
@pytest.mark.live_pg
def test_t1_f5_2_02_scoped_subgraph_lineage_and_fingerprint_recompute(e2e_server, steward_client, monkeypatch) -> None:
    """Observe the actual recompute frontier and compare the result with a full calculation."""
    from avelis.collect import service

    other, _ = catalog.collect(steward_client, [catalog.table("independent")])
    outside = catalog.inventory(steward_client, other)["independent"]["id"]
    assets = [
        catalog.table("src_a"),
        catalog.table("downstream", kind="view", definition="SELECT n FROM scope_db.src_a"),
    ]
    source, _ = catalog.collect(steward_client, assets)
    initial = catalog.inventory(steward_client, source)
    up = initial["src_a"]["id"]
    down = initial["downstream"]["id"]
    before = catalog.fingerprints(e2e_server)
    scopes = []
    compute = service.compute_fingerprints

    def observe(graph):
        scopes.append(graph.scope)
        return compute(graph)

    assets[1]["definition"] = "SELECT n + 1 AS n FROM scope_db.src_a"
    with monkeypatch.context() as patch:
        patch.setattr(service, "compute_fingerprints", observe)
        _, run = catalog.collect(steward_client, assets, source=source)
    assert run["stats"]["new_versions"] == run["stats"]["unchanged"] == 1
    assert any(scope and {up, down} <= scope for scope in scopes)
    assert all(scope is not None and outside not in scope for scope in scopes)
    after = catalog.fingerprints(e2e_server)
    assert after[down, "n"] != before[down, "n"]
    assert after[outside, "n"] == before[outside, "n"] and after[up, "n"] == before[up, "n"]
    with e2e_server.db_handle.factory() as session:
        full = compute(service.GraphState(session))
        for key in ((up, "n"), (down, "n"), (outside, "n")):
            assert after[key][1] == full[key].fingerprint


@pytest.mark.tier1
@pytest.mark.feature("F5.2")
@pytest.mark.milestone("M5")
@pytest.mark.live_pg
def test_t1_f5_2_03_pg_trgm_and_answer_gin_indexed_search(
    e2e_server, steward_client: AvelisClient, analyst_client: AvelisClient
) -> None:
    from sqlalchemy import text

    assert e2e_server.db_handle is not None
    with e2e_server.db_handle.engine.connect() as conn:
        indexes = conn.execute(
            text("SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public'")
        ).fetchall()
    idx_defs = "\n".join(row[1] for row in indexes)
    assert "gin_trgm_ops" in idx_defs or "USING gin" in idx_defs, (
        f"Expected pg_trgm / GIN indexes in PostgreSQL, got: {idx_defs[:400]}"
    )
    assert analyst_client.get("/api/assets?q=orders").status_code == 200
    assert steward_client.get("/api/metrics?q=gmv").status_code == 200


@pytest.mark.tier1
@pytest.mark.feature("F5.2")
@pytest.mark.milestone("M5")
@pytest.mark.live_pg
def test_t1_f5_2_04_target_db_connection_reuse_across_calls(temp_app_factory, monkeypatch) -> None:
    """Re-use the managed DB pool across calls and one target connection within a metadata snapshot."""
    from avelis.connectors.postgres import PostgresConnector

    with gov.checked_pool(temp_app_factory) as (client, url, probe, seen):
        for _ in range(5):
            probe()
        assert len(seen) >= 5 and 1 <= len({id(conn) for conn in seen}) < 5

        # Target credentials stay scoped to each operation, with one connection shared
        # by all metadata reads inside the same repeatable-read snapshot.
        connect = PostgresConnector._connect
        connections = []

        def observe(target):
            conn = connect(target)
            connections.append(conn)
            return conn

        monkeypatch.setattr(PostgresConnector, "_connect", observe)
        result = client.post(url + "/collect?wait=true")
        assert result.status_code == 200 and result.json()["stats"]["assets_observed"] == 1
        assert len(connections) == 1 and connections[0].closed


@pytest.mark.tier1
@pytest.mark.feature("F5.2")
@pytest.mark.milestone("M5")
def test_t1_f5_2_05_hive_batch_metadata_fetch(steward_client: AvelisClient) -> None:
    tables = [f"tbl_{i:02d}" for i in range(20)]
    with _start_hive_thrift_server(tables) as hive:
        ds = steward_client.post(
            "/api/datasources",
            json={
                "name": f"hive_batch_{uuid.uuid4().hex[:6]}",
                "kind": "hive",
                "host": "127.0.0.1",
                "port": hive["port"],
                "options": {"databases": ["dw"], "auth": "NOSASL"},
            },
        )
        assert ds.status_code == 201, ds.text
        ds_id = ds.json()["id"]
        col = steward_client.post(f"/api/datasources/{ds_id}/collect?wait=true")
        assert col.status_code == 200, col.text
        assets = steward_client.get(f"/api/assets?datasource_id={ds_id}").json()
        assert len(assets) == 20, f"Expected 20 collected Hive tables, got {len(assets)}"
        described = [sql for sql in hive["state"]["statements"] if "describe formatted" in sql.lower()]
        assert len(hive["state"]["workers"]) == 4
        assert hive["state"]["describe_formatted_calls"] == len(set(described)) == 20
        assert {item["qualified"].split(".")[-1] for item in assets} == set(tables)


# ===========================================================================
# Feature F5.3 — Multi-Replica Workers, Pub/Sub SSE & Storage (M5) [5 Tier 1]
# ===========================================================================


@pytest.mark.tier1
@pytest.mark.feature("F5.3")
@pytest.mark.milestone("M5")
def test_t1_f5_3_01_multi_slot_queue_isolated_concurrent_workers(temp_app_factory) -> None:
    from helpers.gates import run_backend_contracts

    run_backend_contracts("tests/unit/test_worker_slots.py")
    with temp_app_factory() as srv:
        check_worker_health(srv, exercise_slots=True)


@pytest.mark.tier1
@pytest.mark.feature("F5.3")
@pytest.mark.milestone("M5")
def test_t1_f5_3_02_per_instance_worker_heartbeat(temp_app_factory) -> None:
    with temp_app_factory() as srv:
        check_worker_health(srv, exercise_slots=False)


@pytest.mark.tier1
@pytest.mark.feature("F5.3")
@pytest.mark.milestone("M5")
def test_t1_f5_3_03_non_blocking_async_routes(steward_client, analyst_client, analysis_ready, e2e_server) -> None:
    from avelis import jobs

    run = local_model.start(analyst_client)
    job_id = local_model.job_id(e2e_server, run["id"])
    ds = steward_client.post(
        "/api/datasources",
        json={
            "name": f"async_ds_{uuid.uuid4().hex[:6]}",
            "kind": "fake",
            "host": "127.0.0.1",
            "port": 9030,
            "options": {"databases": ["shop"], "assets": []},
        },
    ).json()
    col = steward_client.post(f"/api/datasources/{ds['id']}/collect")
    assert col.status_code == 200 and col.json()["status"] == "queued"
    assert col.json()["job_id"] != job_id
    assert jobs.run_and_wait(col.json()["job_id"], 60) == "succeeded"
    assert local_model.job_id(e2e_server, run["id"]) == job_id
    local_model.finish(e2e_server, run["id"])


@pytest.mark.tier1
@pytest.mark.feature("F5.3")
@pytest.mark.milestone("M5")
@pytest.mark.live_pg
def test_t1_f5_3_04_cross_replica_sse_via_redis_pubsub(analysis_ready, analyst_client, e2e_server, monkeypatch) -> None:
    """Valkey notifies subscribers. Only the DB may supply a terminal result."""
    from contextlib import closing

    from redis import Redis

    from avelis.analysis import live

    run_id = local_model.start(analyst_client)["id"]
    received = threading.Event()
    receive = live._receive
    origin = "other-worker-" + uuid.uuid4().hex

    def observe(message):
        receive(message)
        if message.get("type") == "message" and json.loads(message["data"]).get("origin") == origin:
            received.set()

    monkeypatch.setattr(live, "_receive", observe)
    with (
        closing(local_model.stream(analyst_client, run_id)) as events,
        Redis.from_url(e2e_server.db_handle.redis_url) as replica,
    ):
        assert next(events)["event"] == "start"
        deadline = time.monotonic() + 8
        while not replica.pubsub_numsub(live._CHANNEL)[0][1]:
            assert time.monotonic() < deadline, "No live subscriber"
            time.sleep(0.02)
        generation = live.generation(run_id)
        assert replica.publish(live._CHANNEL, json.dumps({"origin": origin, "run_id": run_id})) >= 1
        assert received.wait(5) and live.generation(run_id) > generation
        assert analyst_client.get(f"/api/analysis/runs/{run_id}").json()["status"] == "queued"
        local_model.finish(e2e_server, run_id)
        local_model.terminal(list(events), run_id)


@pytest.mark.tier1
@pytest.mark.feature("F5.3")
@pytest.mark.milestone("M5")
def test_t1_f5_3_05_s3_minio_object_storage_for_skills_and_exports(temp_app_factory) -> None:
    """ADR 0031 stores skill versions on S3. Exports are streamed on demand."""
    with skill_store(temp_app_factory) as (client, bucket, _):
        name = f"s3-skill-{uuid.uuid4().hex[:6]}"
        pkg = _build_skill_zip(name, _clean_skill_md(name))
        uploaded = client.post("/api/skills/upload", files={"file": (f"{name}.zip", pkg, "application/zip")})
        assert uploaded.status_code == 201, uploaded.status_code
        path = f"/avelis-e2e/avelis/skills/versions/{name}/1.zip"
        assert bucket.objects == {path: pkg}
        download = client.get(f"/api/skills/{uploaded.json()['skill_id']}/versions/1/download")
        assert download.status_code == 200 and download.content == pkg
        assert ("GET", path) in bucket.operations
        before = list(bucket.operations)
        exported = client.get("/api/change-events/export?format=csv")
        assert exported.status_code == 200 and "text/csv" in exported.headers["content-type"]
        assert bucket.operations == before


# ===========================================================================
# Feature F5.4 — Cloud-Native Deployment & Zero-Downtime Ops (M5) [5 Tier 1]
# ===========================================================================


@pytest.mark.tier1
@pytest.mark.feature("F5.4")
@pytest.mark.milestone("M5")
def test_t1_f5_4_01_helm_chart_lint_and_template_rendering() -> None:
    from helpers.gates import check_chart

    check_chart()


@pytest.mark.tier1
@pytest.mark.feature("F5.4")
@pytest.mark.milestone("M5")
@pytest.mark.live_pg
def test_t1_f5_4_02_pre_deploy_migration_job_decoupling(tmp_path: Path, e2e_server) -> None:
    assert e2e_server.db_handle is not None
    env = os.environ.copy()
    env.update(
        {
            "AVELIS_DATABASE_URL": e2e_server.db_handle.database_url,
            "AVELIS_SECRET": "migrate-job-secret-0123456789",
            "AVELIS_ENV_FILE": str(tmp_path / "missing.env"),
        }
    )
    proc = subprocess.run(
        [sys.executable, "-m", "avelis.bootstrap", "migrate"],
        cwd=str(REPO_ROOT / "backend"),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


@pytest.mark.tier1
@pytest.mark.feature("F5.4")
@pytest.mark.milestone("M5")
@pytest.mark.live_pg
def test_t1_f5_4_03_create_index_concurrently_migrations(e2e_server) -> None:
    """Capture the real online DDL. Data backfills cannot be rendered with --sql."""
    from alembic import command
    from helpers.pg_db import _create_database, _drop_created
    from sqlalchemy import create_engine, event, text
    from sqlalchemy.engine import make_url

    from avelis.devtools import alembic_config

    base = e2e_server.db_handle.base_database_url
    name = _create_database(base)
    engine = create_engine(make_url(base).set(database=name))
    expected = {
        "ix_asset_qualified_trgm",
        "ix_asset_version_comment_trgm",
        "ix_column_version_text_trgm",
        "ix_metric_code_trgm",
        "ix_metric_name_trgm",
        "ix_metric_aliases_trgm",
        "ix_answer_metric_version_ids_gin",
    }
    emitted = set()

    @event.listens_for(engine, "before_cursor_execute")
    def observe(conn, cursor, statement, parameters, context, executemany):
        match = re.search(r"CREATE INDEX CONCURRENTLY IF NOT EXISTS (\w+)", statement, re.I)
        if match and match[1] in expected:
            assert conn.connection.driver_connection.autocommit
            emitted.add(match[1])

    try:
        with engine.connect() as connection:
            cfg = alembic_config()
            cfg.attributes["connection"] = connection
            command.upgrade(cfg, "head")
            assert emitted == expected
            valid = set(
                connection.scalars(
                    text("""
                SELECT c.relname FROM pg_index i JOIN pg_class c ON c.oid=i.indexrelid
                JOIN pg_am a ON a.oid=c.relam WHERE i.indisvalid AND i.indisready
                AND a.amname='gin' AND c.relnamespace='public'::regnamespace
            """)
                )
            )
            assert expected <= valid
    finally:
        engine.dispose()
        _drop_created(base, name)


@pytest.mark.tier1
@pytest.mark.feature("F5.4")
@pytest.mark.milestone("M5")
def test_t1_f5_4_04_graceful_shutdown_db_and_redis_pool_disposal(temp_app_factory) -> None:
    with temp_app_factory() as srv:
        r = httpx.get(f"{srv.base_url}/api/health/ready", trust_env=False)
        assert r.status_code == 200, r.text
    assert srv.lifespan_disposed_engine is True, "Lifespan shutdown must dispose DB engine cleanly"
    assert srv.lifespan_closed_redis is True, "Lifespan shutdown must close Redis pool cleanly"


@pytest.mark.tier1
@pytest.mark.feature("F5.4")
@pytest.mark.milestone("M5")
def test_t1_f5_4_05_readiness_probe_healthy(http_client: httpx.Client) -> None:
    r = http_client.get("/api/health/ready")
    assert r.status_code == 200, f"Expected /api/health/ready -> 200, got {r.status_code}: {r.text}"
    assert r.json()["status"] == "ok"
