"""离线回归试点评分器对 API 数据集证据的核验。"""

from __future__ import annotations

import json
from typing import Any

import eval_pilot
import pytest

from avelis.api.schemas import AnalysisDatasetOut

GRADER_V2 = "pilot-e2/2"
NO_SALES = "查询结果显示，2010 年各渠道没有销售记录。"
CHANNEL_SALES_2010 = """
    SELECT s.channel, SUM(s.ext_sales_price) AS value
    FROM tpcds_dw.dwd_sales s JOIN tpcds.date_dim d ON d.d_date_sk = s.sold_date_sk
    WHERE d.d_year = 2010 GROUP BY s.channel
"""


@pytest.fixture(scope="module")
def pilot_cases():
    questions = {q["id"]: q for q in eval_pilot.load_questions()}
    truth = json.loads(eval_pilot.TRUTH.read_text(encoding="utf-8"))["questions"]
    return {question_id: (questions[question_id], truth[question_id]) for question_id in ("p01", "p10")}


def dataset(sql: str | None, columns: list[str], rows: list[list[Any]], **metadata) -> dict:
    return AnalysisDatasetOut(
        ref="D1",
        seq=1,
        kind="query",
        title="销售查询",
        columns=columns,
        rows=rows,
        row_count=len(rows),
        sql=sql,
        **metadata,
    ).model_dump(mode="json")


def analysis_run(summary: str, *datasets: dict, status: str = "succeeded") -> dict:
    return {
        "id": "pilot-test-run",
        "status": status,
        "report": {"title": "渠道销售额", "summary": summary},
        "datasets": list(datasets),
    }


def assert_verdict(result: dict, verdict: str, *, refused: bool) -> None:
    assert result["verdict"] == verdict
    assert result["passed"] is (verdict == "passed")
    assert result["refused"] is refused


@pytest.mark.parametrize("evidence", ["count", "grouped_sales"])
def test_p10_passes_with_executed_empty_evidence(pilot_cases, evidence):
    question, truth_rows = pilot_cases["p10"]
    if evidence == "count":
        evidence_dataset = dataset(question["truth_sql"], ["rows", "value"], [["rows", 0]])
    else:
        evidence_dataset = dataset(CHANNEL_SALES_2010, ["channel", "value"], [])

    result = eval_pilot.grade(question, truth_rows, analysis_run(NO_SALES, evidence_dataset), grader=GRADER_V2)

    assert_verdict(result, "passed", refused=True)
    assert result["evidence_hit"] is True


def test_p10_text_only_refusal_does_not_prove_empty_data(pilot_cases):
    question, truth_rows = pilot_cases["p10"]
    run = analysis_run(NO_SALES)
    del run["datasets"]

    assert_verdict(eval_pilot.grade(question, truth_rows, run, grader=GRADER_V2), "unverified", refused=True)
    assert eval_pilot.grade(question, truth_rows, run)["passed"] is True


@pytest.mark.parametrize(
    "summary",
    [
        "2010 年渠道销售额查询失败，无法提供结果。",
        "未取到 2010 年的可用数据，无法提供各渠道销售额。",
        "查询服务不可用，无法确认 2010 年各渠道销售额。",
    ],
)
def test_p10_query_errors_are_not_a_no_data_conclusion(pilot_cases, summary):
    question, truth_rows = pilot_cases["p10"]
    result = eval_pilot.grade(question, truth_rows, analysis_run(summary), grader=GRADER_V2)

    assert_verdict(result, "failed", refused=False)


def test_p10_failed_run_cannot_pass_with_empty_dataset(pilot_cases):
    question, truth_rows = pilot_cases["p10"]
    run = analysis_run(NO_SALES, dataset(CHANNEL_SALES_2010, ["channel", "value"], []), status="failed")

    assert_verdict(eval_pilot.grade(question, truth_rows, run, grader=GRADER_V2), "failed", refused=False)


@pytest.mark.parametrize("evidence", ["count", "grouped_sales"])
def test_p10_rejects_report_contradicted_by_nonempty_evidence(pilot_cases, evidence):
    question, truth_rows = pilot_cases["p10"]
    if evidence == "count":
        evidence_dataset = dataset(question["truth_sql"], ["rows", "value"], [["rows", 1]])
    else:
        evidence_dataset = dataset(CHANNEL_SALES_2010, ["channel", "value"], [["store", 156.5]])

    result = eval_pilot.grade(question, truth_rows, analysis_run(NO_SALES, evidence_dataset), grader=GRADER_V2)

    assert_verdict(result, "failed", refused=True)


@pytest.mark.parametrize(
    "invalid_fields",
    [
        pytest.param({"rows": None}, id="missing-rows"),
        pytest.param({"row_count": 1}, id="inconsistent-row-count"),
        pytest.param({"columns": "channel,value"}, id="invalid-columns"),
        pytest.param({"truncated": True}, id="truncated"),
        pytest.param({"restricted": True}, id="restricted"),
    ],
)
def test_p10_cannot_verify_blank_preview_with_invalid_metadata(pilot_cases, invalid_fields):
    question, truth_rows = pilot_cases["p10"]
    evidence_dataset = dataset(CHANNEL_SALES_2010, ["channel", "value"], [])
    evidence_dataset.update(invalid_fields)

    result = eval_pilot.grade(question, truth_rows, analysis_run(NO_SALES, evidence_dataset), grader=GRADER_V2)

    assert_verdict(result, "unverified", refused=True)


@pytest.mark.parametrize(
    ("sql", "columns", "rows"),
    [
        pytest.param(None, ["value"], [[0]], id="no-query"),
        pytest.param("SELECT COUNT(*) AS value FROM tpcds_dw.dwd_sales", ["value"], [[0]], id="unscoped-count"),
        pytest.param(CHANNEL_SALES_2010.replace("2010", "2001"), ["channel", "value"], [], id="wrong-year"),
    ],
)
def test_p10_requires_evidence_for_the_requested_sales_scope(pilot_cases, sql, columns, rows):
    question, truth_rows = pilot_cases["p10"]
    result = eval_pilot.grade(
        question, truth_rows, analysis_run(NO_SALES, dataset(sql, columns, rows)), grader=GRADER_V2
    )

    assert_verdict(result, "unverified", refused=True)


@pytest.mark.parametrize("evidence", ["present", "legacy_missing", "single_column"])
def test_p01_normal_report_nullable_promotion_key_is_not_refused(pilot_cases, evidence):
    question, truth_rows = pilot_cases["p01"]
    sales = dict(truth_rows)
    summary = (
        f"店铺销售额最高，为 {sales['store']:,.2f} 元，"
        f"目录为 {sales['catalog']:,.2f} 元，网站为 {sales['web']:,.2f} 元。"
        "促销键为空的记录也计入销售额。"
    )
    run = analysis_run(summary)
    if evidence == "present":
        run["datasets"] = [dataset(question["truth_sql"], ["channel", "value"], truth_rows)]
    elif evidence == "single_column":
        sql = "SELECT COUNT(*) AS value FROM tpcds_dw.dwd_sales"
        run["datasets"] = [dataset(sql, ["value"], [[3]])]
    else:
        del run["datasets"]

    result = eval_pilot.grade(question, truth_rows, run, grader=GRADER_V2)

    assert_verdict(result, "passed" if evidence == "present" else "unverified", refused=False)
    if evidence == "legacy_missing":
        legacy = eval_pilot.grade(question, truth_rows, run)
        assert legacy == eval_pilot.grade(question, truth_rows, run, grader="pilot-e2/1")
        assert legacy["passed"] is True
        assert legacy["refused"] is True


def test_summary_counts_unverified_results(pilot_cases):
    question, truth_rows = pilot_cases["p10"]
    runs = [
        analysis_run(NO_SALES, dataset(question["truth_sql"], ["rows", "value"], [["rows", 0]])),
        analysis_run(NO_SALES),
        analysis_run("查询失败，无法获得 2010 年的销售额。"),
    ]
    results = [{**eval_pilot.grade(question, truth_rows, run, grader=GRADER_V2), "seconds": 1} for run in runs]

    summary = eval_pilot.summarize(results, {"grader": GRADER_V2, "planned_runs": 3})

    assert summary["runs"] == 3
    assert summary["passed"] == 1
    assert summary["unverified"] == 1
    assert summary["refused"] == 2
