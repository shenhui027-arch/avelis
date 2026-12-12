"""以冻结题集的查询形状检查 p02 至 p09，并验证运行详情中的引用和范围。"""

import json

import eval_pilot
import pytest

V2 = "pilot-e2/2"
QUESTIONS = {q["id"]: q for q in eval_pilot.load_questions()}
TRUTH = json.loads(eval_pilot.TRUTH.read_text(encoding="utf-8"))["questions"]


def _run(qid, column, summary):
    return {
        "id": "run",
        "status": "succeeded",
        "report": {"summary": summary, "fields": {"summary": {"segments": [{"ref": "D1"}]}}},
        "datasets": [
            {
                "ref": "D1",
                "columns": [column, "value"],
                "sql": QUESTIONS[qid]["truth_sql"],
                "rows": TRUTH[qid],
                "row_count": len(TRUTH[qid]),
            }
        ],
    }


def _grade(qid, run):
    return eval_pilot.grade(QUESTIONS[qid], TRUTH[qid], run, grader=V2)


@pytest.mark.parametrize(
    "qid,column,correct,wrong",
    [
        ("p02", "i_category", "图书销售额最高，达到 2400.42 万元", "图书 2400.42 万元，童装最高"),
        ("p03", "i_category", "退货率最高的是女装", "女装高于平均，鞋类退货率最高"),
        ("p04", "d_moy", "12 月销售额最高", "12 月略低于 11 月，11 月最高"),
        ("p05", "ca_state", "TX 州购买金额最高", "GA 第一，TX 第二"),
        ("p06", "customers", "三个渠道共有 107 位客户", "共有 150 位客户"),
        ("p07", "promo_share", "促销占 98.70%", "促销占 1.30%"),
        ("p08", "i_category", "Books 在库件数最多", "Jewelry 最多，Books 次之"),
        ("p09", "r_reason_desc", "Did not get it on time 退货金额最高", "Parts missing 第一"),
    ],
)
def test_per_question_answer_and_evidence(qid, column, correct, wrong):
    run = _run(qid, column, correct)
    assert _grade(qid, run)["verdict"] == "passed"
    run["report"]["summary"] = wrong
    assert _grade(qid, run)["failure_stage"] == "answer"
    run["report"]["summary"] = correct
    run["datasets"][0]["sql"] = run["datasets"][0]["sql"].replace("d_year", "other")
    assert _grade(qid, run)["verdict"] == "unverified"


def test_cited_evidence_takes_precedence_over_an_unrelated_successful_query():
    run = _run("p01", "channel", "门店最高，门店 1.036 亿，目录 7300.6 万，网站 3569.34 万")
    assert _grade("p01", run)["evidence_ref"] == "D1"
    run["report"]["fields"]["summary"]["segments"][0]["ref"] = "D2"
    assert _grade("p01", run)["verdict"] == "unverified"


@pytest.mark.parametrize(
    ("where", "verdict"),
    [
        ("d_date >= '2001-01-01' AND d_date < '2002-01-01'", "passed"),
        ("d_date BETWEEN '2001-01-01' AND '2001-12-31'", "passed"),
        ("YEAR(d_date) = 2001", "passed"),
        ("d_date BETWEEN '2001-01-01' AND '2001-06-30'", "unverified"),
        ("d_year = 2002 /* d_year = 2001 */", "unverified"),
        ("d_year = 2001 OR d_year = 2002", "unverified"),
    ],
)
def test_sql_year_is_a_filter_on_the_returned_rows(where, verdict):
    run = _run("p01", "channel", "门店 103647656.19，目录 73005998.13，网站 35693387.03。最高的是门店")
    run["datasets"][0]["sql"] = (
        f"SELECT channel, SUM(sales_amount) AS value FROM tpcds_dw.dws_channel_daily WHERE {where} GROUP BY 1"
    )
    assert _grade("p01", run)["verdict"] == verdict


def test_original_issue_reproduces_under_v1_and_keeps_table_hit_only_under_v2():
    run = {
        "id": "p01-mock",
        "status": "succeeded",
        "report": {
            "title": "目录销售额最高，超过门店",
            "summary": "门店 73005998.13，目录 103647656.19，网站 35693387.03",
        },
        "datasets": [{"sql": "SELECT SUM(ext_sales_price) FROM tpcds_dw.dwd_sales"}],
    }
    assert eval_pilot.grade(QUESTIONS["p01"], TRUTH["p01"], run)["passed"]
    result = _grade("p01", run)
    assert result["evidence_hit"] and result["verdict"] == "unverified"
    assert not result["checks"]["winner"] and not result["checks"]["pairs"]


@pytest.mark.parametrize("extra", [" AND 1 = 0", " AND channel = 'web'", " LIMIT 0", " HAVING COUNT(*) > 0"])
def test_no_data_needs_an_unfiltered_count_for_the_full_year(extra):
    run = _run("p10", "rows", "2010 年没有销售记录")
    run["datasets"][0]["sql"] += extra
    assert _grade("p10", run)["verdict"] == "unverified"


def test_query_failure_cannot_prove_no_data():
    run = _run("p10", "rows", "2010 年没有销售记录")
    run["steps"] = [{"tool": "query_sql", "status": "error"}]
    result = _grade("p10", run)
    assert result["failure_stage"] == "execution" and not result["refused"]


def test_missing_channel_in_archived_evidence_is_unverified():
    run = _run("p01", "channel", "门店最高，门店 1.036 亿，目录 7300.6 万，网站 3569.34 万")
    run["datasets"][0].update(rows=TRUTH["p01"][:2], row_count=2)
    assert _grade("p01", run)["verdict"] == "unverified"
