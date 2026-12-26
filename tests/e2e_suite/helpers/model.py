"""Loopback HTTP fixture for model selection, tool calls and analysis streams."""

from __future__ import annotations

import http.server
import json
import re
import socketserver
import threading
from contextlib import contextmanager
from typing import Any

SONNET = "claude-sonnet-4-6"


@contextmanager
def mock_llm_server(
    *,
    chat_text: str = "GMV is 12500.5.",
    status_code: int = 200,
    embedding_dim: int = 8,
    tool_calls: list[dict[str, Any]] | None = None,
    ask_intent: dict[str, Any] | None = None,
    semantic_terms: tuple[str, ...] | None = None,
):
    """Local OpenAI & Anthropic compatible HTTP mock recording all requests."""
    state: dict[str, Any] = {
        "requests": [],
        "status_code": status_code,
        "chat_text": chat_text,
        "tool_calls": tool_calls,
        "ask_intent": ask_intent,
        "semantic_terms": tuple(t.lower() for t in semantic_terms) if semantic_terms else (),
        "fail_count": 0,
    }

    class _Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return None

        def _send_json(self, code: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            if self.path.rstrip("/") in ("/v1/models", "/models"):
                self._send_json(
                    200,
                    {
                        "object": "list",
                        "data": [
                            {"id": "gpt-5-mini", "object": "model"},
                            {"id": "gpt-5", "object": "model"},
                            {"id": SONNET, "object": "model"},
                        ],
                    },
                )
                return
            self._send_json(404, {"error": "not_found"})

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length).decode("utf-8")
            body = json.loads(raw_body) if raw_body else {}
            state["requests"].append({"path": self.path, "headers": dict(self.headers), "body": body})

            if state["fail_count"] > 0:
                state["fail_count"] -= 1
                self._send_json(503, {"error": {"message": "upstream unavailable"}})
                return
            if state["status_code"] >= 400:
                self._send_json(state["status_code"], {"error": {"message": "mock error"}})
                return

            if self.path.endswith("/embeddings"):
                inputs = body.get("input", [""])
                if isinstance(inputs, str):
                    inputs = [inputs]
                data = []
                sem_terms = state["semantic_terms"]
                for idx, txt in enumerate(inputs):
                    vec = [0.0] * embedding_dim
                    s_txt = str(txt)
                    if sem_terms and any(term in s_txt.lower() for term in sem_terms):
                        vec[0] = 1.0
                    else:
                        vec[sum(ord(c) for c in s_txt) % embedding_dim] = 1.0
                    data.append({"object": "embedding", "index": idx, "embedding": vec})
                self._send_json(200, {"object": "list", "data": data, "usage": {"prompt_tokens": 8, "total_tokens": 8}})
                return

            if self.path.endswith("/messages"):
                tools = body.get("tools") or []
                messages = body.get("messages") or []
                has_echo = any(
                    (t.get("function") or {}).get("name") == "echo" or t.get("name") == "echo" for t in tools
                )
                last_role = messages[-1].get("role") if messages else None
                last_content = messages[-1].get("content") if messages else None
                already_tool_res = last_role == "tool" or (
                    isinstance(last_content, list)
                    and any(isinstance(c, dict) and c.get("type") == "tool_result" for c in last_content)
                )
                if has_echo and not already_tool_res and not body.get("stream"):
                    self._send_json(
                        200,
                        {
                            "id": "msg_echo_1",
                            "type": "message",
                            "role": "assistant",
                            "content": [
                                {"type": "tool_use", "id": "toolu_echo_1", "name": "echo", "input": {"value": "ok"}}
                            ],
                            "stop_reason": "tool_use",
                            "usage": {"input_tokens": 12, "output_tokens": 9},
                        },
                    )
                    return
                if body.get("stream"):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    chunks = [
                        (
                            "message_start",
                            {
                                "type": "message_start",
                                "message": {"id": "msg_1", "role": "assistant", "usage": {"input_tokens": 12}},
                            },
                        ),
                        (
                            "content_block_delta",
                            {
                                "type": "content_block_delta",
                                "index": 0,
                                "delta": {"type": "text_delta", "text": state["chat_text"]},
                            },
                        ),
                        ("message_delta", {"type": "message_delta", "usage": {"output_tokens": 9}}),
                        ("message_stop", {"type": "message_stop"}),
                    ]
                    for ev, pl in chunks:
                        self.wfile.write(f"event: {ev}\ndata: {json.dumps(pl)}\n\n".encode("utf-8"))
                    return
                self._send_json(
                    200,
                    {
                        "id": "msg_1",
                        "type": "message",
                        "role": "assistant",
                        "content": [{"type": "text", "text": state["chat_text"]}],
                        "usage": {"input_tokens": 12, "output_tokens": 9},
                    },
                )
                return

            # OpenAI chat/completions
            tools = body.get("tools") or []
            messages = body.get("messages") or []
            has_echo = any((t.get("function") or {}).get("name") == "echo" or t.get("name") == "echo" for t in tools)
            has_submit_intent = any(
                (t.get("function") or {}).get("name") == "submit_intent" or t.get("name") == "submit_intent"
                for t in tools
            )
            last_role = messages[-1].get("role") if messages else None
            if has_echo and last_role != "tool" and not body.get("stream"):
                self._send_json(
                    200,
                    {
                        "id": "chatcmpl_echo_1",
                        "object": "chat.completion",
                        "choices": [
                            {
                                "index": 0,
                                "message": {
                                    "role": "assistant",
                                    "content": "",
                                    "tool_calls": [
                                        {
                                            "id": "call_echo_1",
                                            "type": "function",
                                            "function": {"name": "echo", "arguments": '{"value": "ok"}'},
                                        }
                                    ],
                                },
                                "finish_reason": "tool_calls",
                            }
                        ],
                        "usage": {"prompt_tokens": 10, "completion_tokens": 8, "total_tokens": 18},
                    },
                )
                return

            # Both streaming and ordinary requests must receive the same tool decisions.
            reply = None
            if has_submit_intent and last_role != "tool":
                reply = "search_metrics", {"keyword": ""}
            elif has_submit_intent:
                intent_args = state["ask_intent"]
                if intent_args is None:
                    try:
                        metrics = json.loads(str(messages[-1].get("content") or "[]"))
                    except json.JSONDecodeError:
                        metrics = []
                    if isinstance(metrics, list) and metrics:
                        user_text = " ".join(str(m.get("content", "")) for m in messages if m.get("role") == "user")
                        chosen = next(
                            (
                                m
                                for m in metrics
                                if str(m.get("name", "")).lower() in user_text.lower()
                                or str(m.get("code", "")).lower() in user_text.lower()
                            ),
                            metrics[-1],
                        )
                        dates = re.findall(r"\b\d{4}-\d{2}-\d{2}\b", user_text)
                        d1 = dates[0] if dates else "2026-10-01"
                        d2 = dates[1] if len(dates) >= 2 else d1
                        dim_names = {d.get("name") for d in chosen.get("dimensions") or [] if isinstance(d, dict)}
                        group_by = ["phone"] if "phone" in user_text.lower() and "phone" in dim_names else []
                        intent_args = {
                            "metric_codes": [chosen["code"]],
                            "start_date": d1,
                            "end_date": d2,
                            "group_by": group_by,
                        }
                if intent_args is not None:
                    reply = "submit_intent", intent_args
            elif state.get("analysis") and tools:
                names = {(item.get("function") or {}).get("name") for item in tools}
                reply = state["analysis"](names)

            message: dict[str, Any] = {"role": "assistant", "content": state["chat_text"]}
            if reply:
                name, arguments = reply
                seq = len(state["requests"])
                message = {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": f"call_{seq}",
                            "type": "function",
                            "function": {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)},
                        }
                    ],
                }
            elif state["tool_calls"]:
                message["tool_calls"] = state["tool_calls"]
            finish = "tool_calls" if "tool_calls" in message else "stop"
            if body.get("stream"):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                if "tool_calls" in message:
                    message["tool_calls"] = [dict(call, index=i) for i, call in enumerate(message["tool_calls"])]
                delta_chunks = [
                    {
                        "id": "chatcmpl_1",
                        "object": "chat.completion.chunk",
                        "choices": [{"index": 0, "delta": message}],
                    },
                    {
                        "id": "chatcmpl_1",
                        "object": "chat.completion.chunk",
                        "choices": [{"index": 0, "delta": {}, "finish_reason": finish}],
                        "usage": {"prompt_tokens": 15, "completion_tokens": 10, "total_tokens": 25},
                    },
                ]
                for item in delta_chunks:
                    self.wfile.write(f"data: {json.dumps(item)}\n\n".encode("utf-8"))
                self.wfile.write(b"data: [DONE]\n\n")
                return

            self._send_json(
                200,
                {
                    "id": "chatcmpl_1",
                    "object": "chat.completion",
                    "choices": [{"index": 0, "message": message, "finish_reason": finish}],
                    "usage": {"prompt_tokens": 15, "completion_tokens": 10, "total_tokens": 25},
                },
            )

    class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True

    srv = _Server(("127.0.0.1", 0), _Handler)
    host, port = srv.server_address
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield {"base_url": f"http://{host}:{port}/v1", "root_url": f"http://{host}:{port}", "state": state}
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)


@contextmanager
def analysis_model(admin, *, source=None, failover=False, lookup=False):
    from contextlib import ExitStack

    from .governed import checked_target, outbound

    with ExitStack() as stack:
        primary = stack.enter_context(mock_llm_server())
        assigned = stack.enter_context(outbound(admin, primary["base_url"], tasks=("analysis",)))
        model = primary
        if failover:
            model = stack.enter_context(mock_llm_server())
            backup = checked_target(admin, model["base_url"])
            response = admin.put(
                "/api/model-settings",
                json={
                    "assignments": {"analysis": {**assigned["analysis"], "backups": [backup]}},
                },
            )
            assert response.status_code == 200
            primary["state"]["requests"].clear()
            primary["state"]["status_code"] = 503
        model["state"]["requests"].clear()
        model["state"]["analysis"] = AnalysisReplies(source, lookup=lookup)
        yield assigned["analysis"]
        if failover:
            assert primary["state"]["requests"] and model["state"]["requests"]


def book_usage(server, uid, domain=None):
    """Seed measured usage in the disposable ledger via the same writer as production."""
    from avelis.usage import record_usage

    with server.db_handle.factory.begin() as session:
        row = record_usage(
            session,
            user_id=uid,
            domain_id=domain,
            purpose="ask",
            model_id="gpt-5-mini",
            usage={"input_tokens": 800, "output_tokens": 200},
        )
        assert row is not None and row.total_tokens == 1_000 and float(row.estimated_cost) > 0


def limit(admin, scope, identifier, **values):
    response = admin.put("/api/llm-quotas", json={"scope_type": scope, "scope_id": identifier, **values})
    assert response.status_code == 200
    return response.json()


def assert_quota(response, scope, metric="tokens"):
    assert response.status_code == 429, response.status_code
    assert int(response.headers["Retry-After"]) > 0
    payload = response.json()
    detail = payload["detail"] if isinstance(payload.get("detail"), dict) else payload
    assert detail["code"] == "quota_exceeded" and detail["scope_type"] == scope
    assert detail["metric"] == metric and detail["used"] >= detail["limit"]


class AnalysisReplies:
    """The model supplies decisions only. The production worker executes and verifies them."""

    def __init__(self, source=None, *, lookup=False):
        self.source = source
        self.lookup = lookup
        self.step = 0

    def __call__(self, tools):
        if "submit_scope" in tools:
            if self.lookup:
                return "submit_scope", {
                    "question_type": "lookup",
                    "metric_codes": [self.source.code],
                    "dimensions": ["region"],
                    "start_date": "2026-10-01",
                    "end_date": "2026-10-01",
                }
            return "submit_scope", {"question_type": "other", "metric_codes": [self.source.code] if self.source else []}
        if "submit_proposal" in tools:
            return "submit_proposal", {"items": []}
        if "submit_report" not in tools:
            return None
        self.step += 1
        if self.source and self.step == 1:
            return "query_sql", {
                "sql": f"SELECT region, amount FROM {self.source.table} ORDER BY region",
                "purpose": "检查各区域订单金额",
            }
        if self.source and self.step == 2:
            return "sandbox_calc", {
                "datasets": ["D1"],
                "label": "订单合计",
                "purpose": "验证汇总金额",
                "code": "result = sum([float(r['amount']) for r in rows])",
            }
        return "submit_report", {
            "title": "区域订单分析",
            "summary": "缺少可比时间段，暂不能判断区域变化的原因。",
            "claims": [],
            "conclusion": "insufficient_evidence",
        }


def start(client, *, question="分析区域订单金额的分布和变化原因", wait=False):
    response = client.post("/api/analysis/runs", params={"wait": wait}, json={"question": question}, timeout=90)
    assert response.status_code == 201, response.text
    run = response.json()
    assert run["status"] == ("succeeded" if wait else "queued"), (run["status"], run.get("error"))
    return run


def job_id(server, run_id):
    from sqlalchemy import select

    from avelis.models import Job

    with server.db_handle.factory() as session:
        job = session.scalars(
            select(Job).where(Job.kind == "analysis_run", Job.payload["run_id"].as_string() == run_id)
        ).one()
        assert job.status == "queued"
        return job.id


def finish(server, run_id, *, expected="succeeded"):
    from avelis import jobs

    assert jobs.run_and_wait(job_id(server, run_id), 90) == expected


def stream(client, run_id, protocol="v2", **kwargs):
    return client.stream_sse("GET", f"/api/analysis/runs/{run_id}/stream?protocol={protocol}", timeout=45, **kwargs)


def terminal(events, run_id, expected="succeeded"):
    assert events and events[-1]["event"] == "done", [e["event"] for e in events]
    assert sum(e["event"] == "done" for e in events) == 1
    data = events[-1]["data"]
    assert data["id"] == run_id and data["status"] == expected, (data["status"], data.get("error"))
    assert not any(event["event"] == "error" for event in events)
    return data
