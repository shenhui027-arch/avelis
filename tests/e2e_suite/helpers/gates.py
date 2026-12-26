"""Release checks shared by the feature suite and the end-to-end workflow."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tomllib

from helpers.frontend import REPO_ROOT


def check_sqlglot_source() -> None:
    from scripts import audit_dependencies

    backend = REPO_ROOT / "backend"
    project = tomllib.loads((backend / "pyproject.toml").read_text(encoding="utf-8"))
    source = project["tool"]["uv"]["sources"]["sqlglot"]
    assert source == {"git": audit_dependencies.FORK, "rev": audit_dependencies.REV}
    assert re.fullmatch("[0-9a-f]{40}", source["rev"])
    # The same pin validator as CI rejects a drifted SHA or an unreviewed source.
    pins = audit_dependencies.pins(backend / "uv.lock")
    assert pins.count(f"sqlglot=={audit_dependencies.VERSION}") == 1
    workflow = (REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert "scripts/audit_dependencies.py" in workflow and "scripts.test_audit_dependencies" in workflow


def check_dialects() -> None:
    run_backend_contracts("tests/unit/test_sqlglot_usage.py")


def run_backend_contracts(path: str) -> None:
    run = subprocess.run(
        [sys.executable, "-B", "-m", "pytest", "-p", "no:cacheprovider", "-q", path],
        cwd=REPO_ROOT / "backend",
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
        env={**os.environ, "PYTHONUTF8": "1"},
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert re.search(r"[1-9]\d* passed", run.stdout)


def check_eval_rates(summary: dict) -> None:
    assert summary["overall"]["runs"] >= 20
    assert summary["overall"]["rate"] >= 0.70
    assert summary["categories"]["explore"]["rate"] > 0.125
    assert summary["categories"]["negative"]["rate"] > 0.25


def replay_and_rescore(directory):
    """Exercise both governed paths with the repo's deterministic model fixture."""
    import json

    import pytest

    from tests.eval import scoring
    from tests.eval.ask_scoring import summarize_ask
    from tests.eval.test_analysis_eval_harness import run_analysis_replay
    from tests.eval.test_ask_eval import run_ask_replay

    with pytest.MonkeyPatch.context() as scoped:
        runs, results, results_v2 = run_analysis_replay(scoped)
    with pytest.MonkeyPatch.context() as scoped:
        ask = summarize_ask(run_ask_replay(scoped))

    assert len({row["id"] for row in runs}) >= 20
    summary = scoring.summarize(results)
    assert len(summary["categories"]) == 7
    check_eval_rates(summary)
    assert len(results_v2) == len(runs)
    assert sum(row["passed"] for row in results_v2) / len(runs) >= 0.70
    assert ask["overall"]["runs"] >= 10 and ask["overall"]["rate"] == 1.0
    assert set(ask["by_category"]) == {"retrieval", "alignment", "multi_order", "negative", "grounding"}
    saved = {
        "meta": {"version": "ec-1", "started": "offline", "repeat": 1, "questions": [r["id"] for r in runs]},
        "runs": runs,
        "results": [
            {
                "id": r["id"],
                "repeat": 1,
                "retried": False,
                "seconds": r["run"]["seconds"],
                "run_id": r["run"]["id"],
                "error": None,
                "tool_calls": len(r["run"]["steps"]),
            }
            for r in runs
        ],
    }
    path = directory / "replay.json"
    path.write_text(json.dumps(saved, default=str, ensure_ascii=False), encoding="utf-8")
    script = REPO_ROOT / "scripts" / "eval_analysis.py"
    for args in (["--help"], ["--rescore", str(path)]):
        result = subprocess.run(
            [sys.executable, str(script), *args],
            cwd=REPO_ROOT,
            capture_output=True,
            check=False,
            env={**os.environ, "AVELIS_EVAL_OFFLINE": "1", "PYTHONUTF8": "1"},
            timeout=90,
        )
        assert result.returncode == 0, result.stderr.decode(errors="replace")[-600:]
    rescored = json.loads((directory / "replay-rescored.json").read_text(encoding="utf-8"))
    assert (directory / "replay-rescored.md").stat().st_size > 0
    check_eval_rates(rescored["summary"])
    assert rescored["summary"]["overall"] == summary["overall"]
    if live_report := os.environ.get("AVELIS_E2E_EVAL_REPORT"):
        from pathlib import Path

        report = json.loads(Path(live_report).read_text(encoding="utf-8"))
        assert len(set(report["meta"]["questions"])) >= 20
        assert report["runs"] and all(r["run"].get("model") not in (None, "", "eval_replay") for r in report["runs"])
        check_eval_rates(report["summary"])
    v2_hits = sum(r["passed"] for r in results_v2)
    # 留下同一次重放的分项计数，不把模型输入、数据集或连接信息写入汇总。
    (directory / "score-counts.json").write_text(
        json.dumps(
            {
                "analysis": summary["overall"],
                "analysis_v2": {"runs": len(results_v2), "hits": v2_hits},
                "ask": ask["overall"],
                "ask_by_category": ask["by_category"],
            },
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    return {"analysis": summary, "ask": ask, "v2_hits": v2_hits}


def helm(*args, expected_error=None):
    result = subprocess.run(
        ["helm", *args],
        cwd=REPO_ROOT,
        capture_output=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    if expected_error:
        assert result.returncode != 0 and expected_error in result.stderr, result.stderr[:500]
        assert not result.stdout.strip()
        return
    assert result.returncode == 0, result.stderr[:500]
    return result.stdout


def check_chart():
    """Render both supported storage modes locally, without a Kubernetes connection."""
    import yaml

    chart = REPO_ROOT / "deploy/helm/avelis"
    base = ["--set", "existingSecret=acceptance-only"]
    local = ["--set", "skills.persistence.existingClaim=qa-claim"]
    s3 = ["--set", "skills.storage=s3", "--set", "skills.s3.bucket=qa-bucket"]

    for mode, config in (("local", local), ("s3", s3)):
        helm("lint", str(chart), *base, *config)
        resources = list(yaml.safe_load_all(helm("template", "regression", str(chart), *base, *config)))
        assert not any(item["kind"] == "Secret" for item in resources)
        (job,) = [x for x in resources if x["kind"] == "Job"]
        hooks = job["metadata"]["annotations"]["helm.sh/hook"].split(",")
        assert {"pre-install", "pre-upgrade"} <= set(hooks)
        assert "migrate" in str(job["spec"]["template"]["spec"]["containers"][0])
        deployments = [x["spec"] for x in resources if x["kind"] == "Deployment"]
        assert len(deployments) == 2
        probes = []
        for deployment in deployments:
            pod = deployment["template"]["spec"]
            assert deployment["replicas"] >= 2 and pod["terminationGracePeriodSeconds"] > 0
            container = pod["containers"][0]
            env = {e["name"]: e.get("value") for e in container["env"]}
            assert env["AVELIS_SKILLS_STORAGE"] == mode
            if mode == "s3":
                assert env["AVELIS_SKILLS_S3_BUCKET"] == "qa-bucket"
            else:
                assert any(
                    item.get("persistentVolumeClaim", {}).get("claimName") == "qa-claim" for item in pod["volumes"]
                )
            if "readinessProbe" in container:
                probes.append(container["readinessProbe"])
        assert any(probe.get("httpGet", {}).get("path") == "/api/health/ready" for probe in probes)
