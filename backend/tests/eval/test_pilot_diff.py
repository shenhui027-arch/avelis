"""用离线档案验证试点评测差分及其对外投影。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from pilot_diff import compare, markdown

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "pilot_diff.py"


def archive(*rows: dict, **meta: object) -> dict:
    return {
        "meta": {
            "grader": "pilot-e2/2",
            "questions_version": "pilot-e2/1",
            "truth_frozen_at": "2026-11-26T10:00:00",
            **meta,
        },
        "results": list(rows),
    }


def result(question_id: str, repeat: int = 1, **fields: object) -> dict:
    return {
        "id": question_id,
        "repeat": repeat,
        "kind": "answer",
        "outcome": "answered",
        "passed": True,
        "verdict": "passed",
        "failure_stage": None,
        "evidence_hit": True,
        "evidence_ref": "d1",
        "refused": False,
        "tables_used": ["tpcds_dw.store_sales"],
        "checks": {"source": True, "values": True, "number": True},
        "seconds": 5.0,
        "usd": 0.125,
        "model_requests": 2,
        "tools": ["query"],
        "dataset_refs": ["d1"],
        "models": ["pilot-model"],
        "chart_status": "passed",
        **fields,
    }


def test_compare_pairs_planned_repeats_and_counts_interrupted_runs():
    baseline = archive(
        result("p02"),
        result("p01", 2, outcome="incomplete", passed=False, verdict="failed", failure_stage="report"),
        result("p01"),
        result("p02", 2, outcome="clarify", passed=False, verdict="failed", failure_stage="report"),
        question_ids=["p02", "p01"],
        repeat=2,
        planned_runs=4,
    )
    candidate = archive(
        result(
            "p02",
            passed=False,
            verdict="unverified",
            failure_stage="evidence",
            evidence_hit=False,
            evidence_ref=None,
            checks={"source": False, "number": True},
            chart_status="unknown",
        ),
        result("p01", 2, seconds=7.0, usd=0.25),
        result(
            "p01",
            passed=False,
            verdict="failed",
            failure_stage="evidence",
            checks={"source": True, "values": False, "number": True},
            chart_status="failed",
        ),
        question_ids=["p01", "p02"],
        repeat=2,
        planned_runs=4,
    )

    diff = compare(baseline, candidate)
    assert [(row["id"], row["repeat"], row["change"]) for row in diff["rows"]] == [
        ("p01", 1, "regression"),
        ("p01", 2, "improvement"),
        ("p02", 1, "unverified"),
        ("p02", 2, "missing"),
    ]
    regression, improvement, unverified, missing = diff["rows"]
    assert regression["candidate"]["failure_stage"] == "evidence"
    assert regression["candidate"]["chart_status"] == "failed"
    assert (improvement["seconds_delta"], improvement["usd_delta"]) == (2.0, 0.125)
    assert unverified["candidate"]["evidence_ref"] is None
    assert missing["candidate"] is None
    assert (missing["seconds_delta"], missing["usd_delta"]) == (None, None)

    summary = diff["summary"]
    assert [summary[name] for name in ("regressions", "improvements", "unverified", "missing")] == [1, 1, 1, 1]
    assert summary["baseline"] == {
        "passed": 2,
        "failed": 2,
        "unverified": 0,
        "missing": 0,
        "incomplete": 1,
        "clarify": 1,
        "usd": 0.5,
    }
    assert summary["candidate"] == {
        "passed": 1,
        "failed": 1,
        "unverified": 1,
        "missing": 1,
        "incomplete": 0,
        "clarify": 0,
        "usd": None,
    }
    report = markdown(diff)
    for label in ("配对", "基线", "候选", "取数", "结论", "证据", "图表", "费用", "失败阶段", "未核验", "缺行"):
        assert label in report
    detail = next(line for line in report.splitlines() if line.startswith("| p01 | 1 | 候选 |"))
    assert "| 证据 | 失败 | 通过 | 命中（d1） | 失败 |" in detail


def test_compare_outer_joins_old_archives_and_distinguishes_unknown_from_zero():
    baseline = archive(
        result("p01", 2),
        result("p01", usd=0.0, seconds=0.0),
        result("p02", usd=None),
        repeat=2,
        planned_runs=6,
    )
    candidate = archive(
        result("p01", usd=0.0, seconds=0.0),
        result("p02", usd=0.0),
        result("p03", 2),
        repeat=2,
        planned_runs=6,
    )

    diff = compare(baseline, candidate)
    zero, baseline_only, unknown, candidate_only = diff["rows"]
    assert (zero["id"], zero["repeat"], zero["change"]) == ("p01", 1, "unchanged")
    assert (zero["seconds_delta"], zero["usd_delta"]) == (0.0, 0.0)
    assert baseline_only["change"] == candidate_only["change"] == "missing"
    assert baseline_only["candidate"] is None
    assert candidate_only["baseline"] is None
    assert unknown["change"] == "unchanged"
    assert unknown["usd_delta"] is None
    assert diff["summary"]["baseline"]["usd"] is None
    assert "holdout" not in diff["summary"]
    assert "未知" in markdown(diff)

    known = compare(archive(result("p01", usd=0.0)), archive(result("p01", usd=0.0)))
    assert known["summary"]["baseline"]["usd"] == known["summary"]["candidate"]["usd"] == 0.0

    count_only = archive(result("p01", usd=0.0), repeat=1, planned_runs=2)
    partial = compare(count_only, count_only)
    assert len(partial["rows"]) == 1
    assert partial["summary"]["baseline"]["usd"] is partial["summary"]["candidate"]["usd"] is None


def test_compare_retains_a_planned_pair_missing_from_both_archives():
    plan = {"question_ids": ["p01", "p02"], "repeat": 1, "planned_runs": 2}
    interrupted = archive(result("p01"), **plan)

    diff = compare(interrupted, interrupted)

    missing = diff["rows"][1]
    assert (missing["id"], missing["repeat"], missing["change"]) == ("p02", 1, "missing")
    assert missing["baseline"] is missing["candidate"] is None
    assert diff["summary"]["missing"] == 1
    assert diff["summary"]["baseline"]["usd"] is diff["summary"]["candidate"]["usd"] is None


@pytest.mark.parametrize("invalid", [{"evidence_ref": None}, {"evidence_hit": False}, {"outcome": "incomplete"}])
def test_compare_marks_a_contradictory_pass_unverified(invalid):
    baseline = archive(result("p01"))
    candidate = archive(result("p01", **invalid))

    diff = compare(baseline, candidate)

    row = diff["rows"][0]
    assert row["change"] == row["candidate"]["verdict"] == "unverified"
    assert row["candidate"]["passed"] is False
    assert row["candidate"]["failure_stage"] == "evidence"
    assert diff["summary"]["candidate"]["passed"] == 0
    assert "未核验" in markdown(diff)


def test_compare_summarizes_shared_holdout():
    rows = (result("p01"), result("p02"))
    baseline = archive(*rows, holdout_ids=["p01", "p02"])
    candidate = archive(
        result("p01"),
        result("p02", passed=False, verdict="failed", failure_stage="answer"),
        holdout_ids=["p02"],
    )

    diff = compare(baseline, candidate)
    assert diff["meta"]["holdout_ids"] == ["p02"]
    assert diff["summary"]["holdout"]["regressions"] == 1
    assert diff["summary"]["holdout"]["baseline"]["passed"] == 1
    assert diff["summary"]["holdout"]["candidate"]["failed"] == 1
    assert "留出" in markdown(diff)
    assert "holdout" not in compare(baseline, archive(*rows))["summary"]
    assert "holdout" not in compare(archive(*rows, holdout_ids=["p01"]), candidate)["summary"]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("grader", "pilot-e2/3"),
        ("questions_version", "pilot-e2/2"),
        ("truth_frozen_at", "2026-11-27T10:00:00"),
    ],
)
def test_compare_rejects_different_frozen_metadata(field, value):
    with pytest.raises(ValueError):
        compare(archive(), archive(**{field: value}))


@pytest.mark.parametrize("field", ["grader", "questions_version", "truth_frozen_at"])
def test_compare_requires_frozen_metadata(field):
    incomplete = archive()
    del incomplete["meta"][field]
    with pytest.raises(ValueError):
        compare(archive(), incomplete)


def test_compare_requires_v1_archives_to_be_rescored():
    v1 = archive(grader="pilot-e2/1")
    with pytest.raises(ValueError, match="rescore|重评分|重判|重新评分|重新判分"):
        compare(v1, v1)


def test_compare_rejects_duplicate_pairs():
    row = result("p01")
    with pytest.raises(ValueError):
        compare(archive(row, row.copy()), archive(row))


@pytest.mark.parametrize(("question_ids", "repeat"), [(["p02"], 1), (["p01"], 2)])
def test_compare_rejects_a_different_run_plan(question_ids, repeat):
    baseline = archive(question_ids=["p01"], repeat=1, planned_runs=1)
    candidate = archive(question_ids=question_ids, repeat=repeat, planned_runs=len(question_ids) * repeat)
    with pytest.raises(ValueError):
        compare(baseline, candidate)


def write_archive(path: Path, payload: dict) -> bytes:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    path.write_bytes(data)
    return data


@pytest.mark.parametrize("custom_output", [False, True])
def test_cli_writes_shareable_reports_without_modifying_inputs(tmp_path, custom_output):
    baseline_path = tmp_path / "baseline.json"
    candidate_path = tmp_path / "candidate.retry.json"
    raw_values = {
        "sql": "sensitive-sql-body",
        "error": "sensitive-error-message",
        "run_id": "sensitive-run-identifier",
        "run": "sensitive-run-content",
        "base_url": "https://private.example.invalid",
        "user": "sensitive-username",
        "notes": "sensitive-check-text",
    }
    baseline = archive(result("p01"), model="model-a", prompt_version="prompt-a", scope="all", max_usd=2.5)
    candidate = archive(
        result(
            "p01",
            sql=raw_values["sql"],
            error=raw_values["error"],
            run_id=raw_values["run_id"],
            checks={"number": True, "notes": raw_values["notes"], "sensitive-unknown-field": True},
            chart_status="failed",
        ),
        model="model-b",
        prompt_version="prompt-a",
        scope="all",
        max_usd=2.5,
        revision="r1",
        base_url=raw_values["base_url"],
        user=raw_values["user"],
    )
    candidate["runs"] = [{"id": "p01", "repeat": 1, "run": {"report": raw_values["run"]}}]
    baseline_bytes = write_archive(baseline_path, baseline)
    candidate_bytes = write_archive(candidate_path, candidate)
    output_args = ["--out", "reports/pilot.report"] if custom_output else []
    output_stem = "reports/pilot.report" if custom_output else "candidate.retry-diff"

    process = subprocess.run(
        [sys.executable, str(SCRIPT), baseline_path.name, candidate_path.name, *output_args],
        cwd=tmp_path,
        capture_output=True,
        encoding="utf-8",
    )
    assert process.returncode == 0, process.stderr
    report_json = (tmp_path / f"{output_stem}.json").read_text(encoding="utf-8")
    report_md = (tmp_path / f"{output_stem}.md").read_text(encoding="utf-8")
    assert baseline_path.read_bytes() == baseline_bytes
    assert candidate_path.read_bytes() == candidate_bytes
    for value in raw_values.values():
        assert value not in report_json
        assert value not in report_md

    diff = json.loads(report_json)
    assert diff["meta"]["baseline"]["model"] == "model-a"
    assert diff["meta"]["candidate"]["model"] == "model-b"
    assert diff["meta"]["candidate"]["revision"] == "r1"
    row = diff["rows"][0]
    assert row["candidate"]["checks"] == {"number": True}
    assert row["candidate"]["tools"] == ["query"]
    assert row["candidate"]["dataset_refs"] == ["d1"]
    assert row["candidate"]["models"] == ["pilot-model"]
    assert row["candidate"]["chart_status"] == "failed"
    assert "pilot-model | 2 | d1 | query |" in report_md
    assert row["change"] == "unchanged"
    assert "差异" in report_md
    assert "未知" in report_md


def test_cli_refuses_to_overwrite_an_input(tmp_path):
    baseline = tmp_path / "baseline.json"
    candidate = tmp_path / "candidate.json"
    baseline_bytes = write_archive(baseline, archive(result("p01")))
    candidate_bytes = write_archive(candidate, archive(result("p01", usd=0.25)))

    process = subprocess.run(
        [sys.executable, str(SCRIPT), baseline.name, candidate.name, "--out", candidate.stem],
        cwd=tmp_path,
        capture_output=True,
        encoding="utf-8",
    )

    assert process.returncode != 0
    assert baseline.read_bytes() == baseline_bytes
    assert candidate.read_bytes() == candidate_bytes
    assert not candidate.with_suffix(".md").exists()
