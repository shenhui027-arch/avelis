"""用真实 API 的字段离线回放试点运行，不读取服务配置或访问网络。"""

from __future__ import annotations

import json
import sys

import eval_pilot as pilot
import pytest
from pilot_diff import compare
from pilot_records import ledger_usage, run_fields


def test_run_fields_use_tool_steps_and_readable_refs_only():
    run = {
        "model_choice": {"model_id": "selected", "reasoning_effort": "high"},
        "steps": [
            {"kind": "model", "tool": "model", "output": {"text": "private-answer"}},
            {"kind": "tool", "tool": "query", "args": {"sql": "private-sql"}},
            {"kind": "tool", "tool": "show_ui", "status": "ok", "args": {"components": ["table"]}},
        ],
        "datasets": [{"ref": "D1"}, {"ref": "D2", "restricted": True}],
    }
    fields = run_fields(run)
    assert fields["models"] == ["selected"]
    assert fields["reasoning_effort"] == "high"
    assert fields["tools"] == ["query", "show_ui"]
    assert fields["dataset_refs"] == ["D1"]
    assert fields["chart_status"] == "unknown"
    assert "private" not in json.dumps(fields)
    run["steps"][-1]["args"]["components"] = ["chart"]
    assert run_fields(run)["chart_status"] == "passed"
    run["steps"].append({"kind": "tool", "tool": "chart", "status": "denied"})
    assert run_fields(run)["chart_status"] == "failed"
    malformed = {"steps": [None, {"kind": "tool", "tool": "show_ui", "args": {"components": 1}}]}
    assert run_fields(malformed)["chart_status"] == "unknown"


@pytest.mark.parametrize(
    "entry",
    [
        {"currency": "CNY", "estimated_cost": 1},
        {"currency": "USD", "estimated_cost": None},
        {"currency": "USD", "estimated_cost": float("nan")},
        {"currency": "USD", "estimated_cost": 0, "total_tokens": 45},
    ],
)
def test_partial_or_non_usd_ledger_is_not_a_zero_cost(entry):
    assert ledger_usage([]) == (None, [])
    free = {"currency": "USD", "estimated_cost": 0, "total_tokens": 0, "model_id": "a"}
    assert ledger_usage([free]) == (0, ["a"])
    assert ledger_usage([free, entry]) == (None, ["a"])


@pytest.mark.parametrize("cost", [0.15, None])
def test_run_stops_at_budget_or_unknown_cost_and_keeps_rescorable_archive(monkeypatch, tmp_path, cost):
    accounts = tmp_path / "accounts.json"
    accounts.write_text('{"pilot_owner":"private-password"}', encoding="utf-8")
    out = tmp_path / "eval"
    monkeypatch.setattr(pilot, "OUT", out)
    monkeypatch.setattr(pilot.App, "login", lambda self, username: {})
    monkeypatch.setattr(pilot.time, "sleep", lambda _: None)
    posts = []

    def call(self, headers, method, path, **kw):
        if method == "POST":
            assert path == "/api/analysis/runs"
            posts.append(kw["json"])
            return {"id": "r1"}
        if path == "/api/analysis/runs/r1":
            return {
                "id": "r1",
                "status": "succeeded",
                "report": {"title": "无法核实"},
                "budget": {"used": {"model_requests": 1}},
                "model_choice": {"model_id": "requested", "reasoning_effort": "high"},
                "steps": [{"kind": "tool", "tool": "query", "status": "ok"}],
                "datasets": [],
            }
        assert path == "/api/llm-usage/ledger"
        rows = [
            {"id": "x", "run_id": "other", "model_id": "ignore", "currency": "USD", "estimated_cost": 9},
            {"id": "y", "run_id": "r1", "model_id": "actual", "currency": "USD", "estimated_cost": cost},
        ]
        offset = kw["params"]["offset"]
        return {"items": rows[offset : offset + 1], "total": len(rows)}

    monkeypatch.setattr(pilot.App, "call", call)
    args = (
        "run --only p01,p02 --repeat 2 --max-usd 0.15 --grader pilot-e2/2 --holdout-ids p02 "
        "--scope tpcds-v1 --revision abc1234 --prompt-version demo-v2 "
        "--provider-id my-provider --model-id requested --reasoning-effort high"
    )
    monkeypatch.setattr(sys, "argv", ["eval_pilot.py", *args.split(), "--accounts", str(accounts)])
    assert pilot.main() == 0
    assert len(posts) == 1
    assert posts[0]["model"] == {"provider_id": "my-provider", "model_id": "requested"}
    assert posts[0]["reasoning_effort"] == "high"
    (archive,) = [p for p in out.glob("*.json") if ".partial." not in p.name]
    original = archive.read_bytes()
    saved = json.loads(original)
    assert b"private-password" not in original
    assert saved["meta"]["question_ids"] == ["p01", "p02"]
    assert saved["meta"]["holdout_ids"] == ["p02"]
    assert saved["meta"]["scope"] == "tpcds-v1"
    assert saved["meta"]["revision"] == "abc1234"
    assert saved["meta"]["prompt_version"] == "demo-v2"
    assert saved["meta"]["planned_runs"] == 4
    assert saved["meta"]["model"] == ["actual"]
    assert saved["meta"]["reasoning_effort"] == "high"
    assert saved["summary"]["usd"] == saved["meta"]["usd"] == cost
    assert saved["results"][0]["tools"] == ["query"]
    assert saved["results"][0]["models"] == ["actual"]
    assert saved["results"][0]["passed"] is False
    assert json.loads(next(out.glob("*.partial.json")).read_bytes())["meta"] == saved["meta"]

    monkeypatch.setattr(sys, "argv", ["eval_pilot.py", "rescore", str(archive), "--grader", "pilot-e2/2"])
    assert pilot.main() == 0
    assert archive.read_bytes() == original
    rescored = json.loads(next(out.glob("*-rescored-v2.json")).read_bytes())
    assert rescored["results"] == saved["results"]
    assert rescored["meta"]["scope"] == "tpcds-v1"
    diff = compare(saved, rescored)
    assert diff["meta"]["differences"] == []
    assert diff["meta"]["unknown"] == []
    assert diff["summary"]["missing"] == 3
    assert diff["summary"]["unverified"] == 1
    assert diff["summary"]["holdout"]["missing"] == 2
    assert diff["summary"]["candidate"]["usd"] is None
    assert len(posts) == 1


@pytest.mark.parametrize("option", ["--max-usd nan", "--repeat 0", "--model-id solo", "--holdout-ids p02"])
def test_invalid_run_options_fail_before_accessing_accounts(monkeypatch, option):
    args = ["eval_pilot.py", "run", "--accounts", "unused", "--only", "p01", *option.split()]
    monkeypatch.setattr(sys, "argv", args)
    with pytest.raises(SystemExit) as stopped:
        pilot.main()
    assert stopped.value.code == 2


def test_rescore_rejects_a_different_truth_snapshot_before_rescoring(tmp_path):
    archive = tmp_path / "old.json"
    meta = {"questions_version": "pilot-e2/1", "truth_frozen_at": "2020-01-01T00:00:00"}
    archive.write_text(json.dumps({"meta": meta, "runs": [], "results": []}), encoding="utf-8")
    with pytest.raises(ValueError, match="冻结时间"):
        pilot.rescore(archive, grader="pilot-e2/2")
    assert list(tmp_path.iterdir()) == [archive]
