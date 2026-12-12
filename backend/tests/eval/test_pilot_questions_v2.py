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


@pytest.mark.parametrize(
    "grain,key_year,verdict", [("MONTH", 2000, "passed"), ("DAY", 2000, "unverified"), ("MONTH", 2001, "unverified")]
)
def test_month_bucket_must_match_the_requested_grain_and_year(grain, key_year, verdict):
    run = _run("p04", "month_start", "销售额最高的月份为十二月。二月有闰日，各月均有记录，最高月份不是缺数造成的。")
    ds = run["datasets"][0]
    ds["sql"] = (
        f"SELECT DATE_TRUNC('{grain}', d_date) AS month_start, SUM(sales_amount) AS value "
        "FROM tpcds_dw.dws_channel_daily WHERE d_date BETWEEN '2000-01-01' AND '2000-12-31' "
        f"GROUP BY DATE_TRUNC('{grain}', d_date)"
    )
    ds["rows"] = [[f"{key_year}-{m:02d}-01", amount] for m, amount in TRUTH["p04"]]
    assert _grade("p04", run)["verdict"] == verdict
    ds["sql"] = ds["sql"].split(" GROUP BY")[0] + " GROUP BY month_start"
    assert _grade("p04", run)["verdict"] == verdict


@pytest.mark.parametrize("extra,verdict", [("d_year", "passed"), ("d_moy", "unverified")])
def test_only_the_fixed_year_can_be_an_extra_group_key(extra, verdict):
    run = _run("p05", "ca_state", "TX 购买金额最高")
    ds = run["datasets"][0]
    ds.update(
        sql=f"SELECT {extra}, ca_state, SUM(sales_amount) AS value FROM tpcds_dw.dws_customer_yearly "
        f"WHERE d_year = 2001 GROUP BY {extra}, ca_state",
        columns=[extra, "ca_state", "value"],
        rows=[[2001, *row] for row in TRUTH["p05"]] + [[2001, None, 1]],
        row_count=4,
    )
    assert _grade("p05", run)["verdict"] == verdict


def test_inventory_metric_identified_by_projection_and_not_by_an_arbitrary_alias():
    run = _run("p08", "i_category", "图书在库件数最多")
    ds = run["datasets"][0]
    ds.update(
        columns=["i_category", "stock_sum"],
        sql=ds["sql"].replace("AS value", "AS stock_sum").replace("ORDER BY value", "ORDER BY stock_sum"),
    )
    assert _grade("p08", run)["passed"]
    ds["sql"] = ds["sql"].replace("inv_quantity_on_hand", "inv_item_sk")
    assert not _grade("p08", run)["passed"]


def test_no_data_may_be_cited_in_a_claim_alongside_alternate_year_in_summary():
    run = _run("p10", "channel", "2010 年没有销售记录。另列出其他年份。")
    run["report"]["claims"] = [{"text": "当年查询结果为空", "refs": ["D2"]}]
    ds = run["datasets"][0]
    ds.update(
        sql="SELECT channel, SUM(sales_amount), COUNT(*) FROM tpcds_dw.dws_channel_daily "
        "WHERE d_date BETWEEN '2010-01-01' AND '2010-12-31' GROUP BY channel",
        columns=["channel", "sales_amount", "day_count"],
        ref="D2",
        rows=[],
        row_count=0,
    )
    assert _grade("p10", run)["passed"]
    ds.update(rows=[["web", 0, 5]], row_count=1)
    assert not _grade("p10", run)["passed"]


@pytest.mark.parametrize("display,passed", [("1.04亿", True), ("1.05亿", False)])
def test_displayed_amount_still_obeys_the_original_one_percent_tolerance(display, passed):
    run = _run("p01", "channel", f"门店最高，门店 {display}，目录 7300.6 万，网站 3569.34 万")
    assert _grade("p01", run)["passed"] is passed


@pytest.mark.parametrize(
    "order,verdict",
    [
        ("ORDER BY value DESC", "passed"),
        ("ORDER BY CASE WHEN SUM(sales_amount) IS NULL THEN 1 ELSE 0 END, SUM(sales_amount) DESC", "passed"),
        ("ORDER BY ca_state DESC, value DESC", "unverified"),
        ("ORDER BY value ASC", "unverified"),
        ("ORDER BY value DESC LIMIT 500 OFFSET 5", "unverified"),
        ("", "unverified"),
    ],
)
def test_api_preview_requires_a_provable_descending_ranking(order, verdict):
    run = _run("p05", "ca_state", "TX 的金额最高")
    ds = run["datasets"][0]
    ds.update(
        sql="SELECT ca_state, SUM(sales_amount) AS value FROM tpcds_dw.dws_customer_yearly "
        f"WHERE d_year = 2001 GROUP BY ca_state {order}",
        rows=TRUTH["p05"] + [[f"state-{i}", 50000 - i] for i in range(47)],
        row_count=52,
    )
    assert _grade("p05", run)["verdict"] == verdict
    ds["rows"][-1][1] = 1e9
    assert not _grade("p05", run)["passed"]


@pytest.mark.parametrize("grouped", [True, False])
def test_promo_share_can_be_recomputed_only_from_matching_promotion_evidence(grouped):
    run = _run("p07", "flag", "店铺渠道促销销售占 98.70%")
    ds = run["datasets"][0]
    source = (
        " FROM tpcds.store_sales s JOIN tpcds.date_dim d ON s.ss_sold_date_sk = d.d_date_sk "
        "LEFT JOIN tpcds.promotion p ON s.ss_promo_sk = p.p_promo_sk WHERE d.d_year = 2001"
    )
    if grouped:
        key = "CASE WHEN p.p_promo_sk IS NOT NULL THEN 'Y' ELSE 'N' END"
        sql = f"SELECT {key} AS flag, SUM(s.ss_ext_sales_price) AS sales{source} GROUP BY {key}"
        ds.update(columns=["flag", "sales"], rows=[["N", 13], ["Y", 987]], row_count=2, sql=sql)
    else:
        sql = (
            "SELECT SUM(s.ss_ext_sales_price) AS gross, "
            "SUM(CASE WHEN p.p_promo_sk IS NOT NULL THEN s.ss_ext_sales_price ELSE 0 END) AS promo" + source
        )
        ds.update(columns=["gross", "promo"], rows=[[1000, 987]], row_count=1, sql=sql)
    assert _grade("p07", run)["passed"]
    ds["sql"] = sql.replace("p.p_promo_sk IS NOT NULL", "p.p_channel_tv IS NOT NULL")
    assert not _grade("p07", run)["passed"]
    ds["sql"] = sql.replace("LEFT JOIN", "INNER JOIN")
    assert not _grade("p07", run)["passed"]
    ds["sql"] = sql
    ds["rows"][-1][-1] = 500
    assert not _grade("p07", run)["passed"]


def test_unknown_return_reason_remains_in_the_ranking():
    run = _run("p09", "r_reason_desc", "Did not get it on time 退货金额最高")
    ds = run["datasets"][0]
    ds.update(rows=TRUTH["p09"] + [[None, 100]], row_count=4)
    assert _grade("p09", run)["passed"]
    ds["rows"][-1][-1] = 1e7
    assert not _grade("p09", run)["passed"]
