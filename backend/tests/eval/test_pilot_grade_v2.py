"""用冻结的 p01 真值和 API 数据集结构离线回归试点评分。"""

from __future__ import annotations

import json

import eval_pilot
import pytest

from avelis.api.schemas import AnalysisDatasetOut

V2 = "pilot-e2/2"
CHANNEL_NAMES = {"store": "店铺", "catalog": "目录", "web": "网站"}


@pytest.fixture
def question():
    return next(question for question in eval_pilot.load_questions() if question["id"] == "p01")


@pytest.fixture
def truth_rows():
    return json.loads(eval_pilot.TRUTH.read_text(encoding="utf-8"))["questions"]["p01"]


@pytest.fixture
def swapped_rows(truth_rows):
    (store, store_amount), (catalog, catalog_amount), web = truth_rows
    return [[store, catalog_amount], [catalog, store_amount], web]


def _dataset(sql, rows, *, seq=1):
    return AnalysisDatasetOut(
        ref=f"D{seq}",
        seq=seq,
        kind="explore",
        title="各渠道销售额",
        sql=sql,
        columns=["channel", "value"],
        rows=rows,
        row_count=len(rows),
    ).model_dump(mode="json")


def _summary(rows, *, winner="store"):
    amounts = "".join(f"{CHANNEL_NAMES[channel]}销售额为 {amount:,.2f} 元。" for channel, amount in rows)
    return f"{CHANNEL_NAMES[winner]}渠道的销售额最高。{amounts}"


@pytest.fixture
def run(question, truth_rows):
    return {
        "id": "p01-run",
        "status": "succeeded",
        "report": {
            "title": "2001 年各渠道销售额",
            "summary": _summary(truth_rows),
            "claims": [{"type": "fact", "text": "渠道销售额明细见数据。", "refs": ["D1"]}],
        },
        "datasets": [_dataset(question["truth_sql"], truth_rows)],
    }


@pytest.fixture
def partial_datasets(question, truth_rows):
    sql = question["truth_sql"]
    without_year = sql.replace("WHERE d.d_year = 2001 ", "")
    without_group = sql.replace("SUM(s.ext_sales_price)", "s.ext_sales_price").replace(" GROUP BY s.channel", "")
    return {"year": _dataset(without_year, truth_rows), "group": _dataset(without_group, truth_rows, seq=2)}


def test_p01_passes_when_report_and_grouped_evidence_agree(question, truth_rows, run):
    result = eval_pilot.grade(question, truth_rows, run, grader=V2)

    assert result["passed"] is True
    assert result["verdict"] == "passed"
    for check in ("winner", "pairs", "year", "group"):
        assert result["checks"][check] is True


def test_p01_v2_rejects_swapped_report_amounts_but_v1_accepts(question, truth_rows, run, swapped_rows):
    run["report"]["summary"] = _summary(swapped_rows)

    assert eval_pilot.grade(question, truth_rows, run)["passed"] is True
    assert eval_pilot.grade(question, truth_rows, run, grader="pilot-e2/1")["passed"] is True

    result = eval_pilot.grade(question, truth_rows, run, grader=V2)

    assert result["passed"] is False
    assert result["verdict"] == "failed"
    assert result["checks"]["pairs"] is False


def test_p01_v2_rejects_wrong_report_winner(question, truth_rows, run):
    run["report"]["summary"] = _summary(truth_rows, winner="catalog")

    result = eval_pilot.grade(question, truth_rows, run, grader=V2)

    assert result["passed"] is False
    assert result["verdict"] == "failed"
    assert result["checks"]["winner"] is False


def test_p01_v2_rejects_swapped_dataset_amounts(question, truth_rows, run, swapped_rows):
    run["datasets"] = [_dataset(question["truth_sql"], swapped_rows)]

    result = eval_pilot.grade(question, truth_rows, run, grader=V2)

    assert result["passed"] is False
    assert result["verdict"] == "failed"


@pytest.mark.parametrize("missing", ["year", "group"])
def test_p01_v2_leaves_missing_evidence_unverified(question, truth_rows, run, partial_datasets, missing):
    dataset = partial_datasets[missing]
    run["datasets"] = [dataset]
    run["report"]["claims"][0]["refs"] = [dataset["ref"]]

    result = eval_pilot.grade(question, truth_rows, run, grader=V2)

    assert result["passed"] is False
    assert result["verdict"] == "unverified"
    assert result["checks"][missing] is False


def test_p01_v2_requires_year_and_grouping_in_one_dataset(question, truth_rows, run, partial_datasets):
    run["datasets"] = list(partial_datasets.values())
    run["report"]["claims"][0]["refs"] = [dataset["ref"] for dataset in run["datasets"]]

    result = eval_pilot.grade(question, truth_rows, run, grader=V2)

    assert result["passed"] is False
    assert result["verdict"] == "unverified"


def test_p01_rescore_v2_preserves_original_artifacts(tmp_path, question, truth_rows, run, swapped_rows):
    run["report"]["summary"] = _summary(swapped_rows)
    run_details = {"repeat": 1, "run_id": run["id"], "seconds": 12.3, "usd": 0.012345, "model_requests": 3}
    saved = {
        "meta": {
            "grader": "pilot-e2/1",
            "questions_version": "pilot-e2/1",
            "started": "2026-12-03T00:20:00",
            "user": "pilot_owner",
            "repeat": 1,
        },
        "results": [{**eval_pilot.grade(question, truth_rows, run), **run_details, "error": None}],
        "runs": [{"id": question["id"], "repeat": 1, "run": run}],
    }
    assert saved["results"][0]["passed"] is True
    original = tmp_path / "pilot-saved.json"
    original_bytes = json.dumps(saved, ensure_ascii=False, indent=2).encode("utf-8")
    original.write_bytes(original_bytes)
    original_report = original.with_suffix(".md")
    original_report.write_bytes(b"# Original V1 report\n")

    assert eval_pilot.rescore(original, grader=V2) == 0

    rescored_path = tmp_path / "pilot-saved-rescored-v2.json"
    rescored = json.loads(rescored_path.read_text(encoding="utf-8"))
    assert rescored["meta"]["grader"] == V2
    assert rescored["meta"]["rescored_from"] == original.name
    assert rescored["results"][0]["passed"] is False
    assert rescored["results"][0]["verdict"] == "failed"
    assert rescored["results"][0]["checks"]["pairs"] is False
    assert {key: rescored["results"][0][key] for key in run_details} == run_details
    assert rescored["runs"] == saved["runs"]
    assert original.read_bytes() == original_bytes
    assert original_report.read_bytes() == b"# Original V1 report\n"
