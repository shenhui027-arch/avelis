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


def _structured_record(*items):
    parts, segments = [], []
    for part_number, item in enumerate(items, start=1):
        if isinstance(item, str):
            parts.append(item)
            segments.append({"kind": "text", "part": part_number, "text": item})
            continue
        ref, column, channel, raw, display = item
        parts.append({"dataset": ref, "column": column, "match": {"channel": channel}})
        segments.append(
            {
                "kind": "value",
                "part": part_number,
                "ref": ref,
                "path": f"{ref}.{column}[channel={channel}]",
                "raw": raw,
                "text": display,
            }
        )
    return {
        "text": "".join(segment["text"] for segment in segments),
        "parts": parts,
        "segments": segments,
        "refs": list(dict.fromkeys(segment["ref"] for segment in segments if "ref" in segment)),
        "errors": [],
        "status": "verified",
    }


@pytest.fixture
def structured_run(run, truth_rows):
    raw = {channel: f"{amount:.2f}" for channel, amount in truth_rows}
    summary = _structured_record(
        "2001 年店铺渠道的销售额最高。店铺销售额为 ",
        ("D1", "value", "store", raw["store"], "1.04亿"),
        "元，目录销售额为 ",
        ("D1", "value", "catalog", raw["catalog"], "7301万"),
        "元，网站销售额为 ",
        ("D1", "value", "web", raw["web"], "3569万"),
        "元。",
    )
    avg_per_day = round(float(raw["store"]) / 364, 2)
    daily_claim = _structured_record(
        "2001 年店铺渠道有销量的天数为 ",
        ("D2", "days_with_sales", "store", "364", "364"),
        " 天，店铺渠道日均销售额为 ",
        ("D2", "avg_per_day", "store", f"{avg_per_day:.2f}", "28.47万"),
        "元。",
    )
    daily_sql = """
        SELECT s.channel, COUNT(DISTINCT d.d_date_sk) AS days_with_sales,
               SUM(s.ext_sales_price) / COUNT(DISTINCT d.d_date_sk) AS avg_per_day
        FROM tpcds_dw.dwd_sales s JOIN tpcds.date_dim d ON d.d_date_sk = s.sold_date_sk
        WHERE d.d_year = 2001 AND s.channel = 'store'
        GROUP BY s.channel
    """
    run["datasets"].append(
        AnalysisDatasetOut(
            ref="D2",
            seq=2,
            kind="explore",
            title="店铺渠道销售天数与日均销售额",
            sql=daily_sql,
            columns=["channel", "days_with_sales", "avg_per_day"],
            rows=[["store", 364, avg_per_day]],
            row_count=1,
        ).model_dump(mode="json")
    )
    run["report"].update(
        summary=summary["text"],
        fields={"summary": summary},
        claims=[{"type": "fact", **daily_claim}],
    )
    return run


def test_p01_v2_accepts_grounded_annual_amounts_alongside_daily_metrics(question, truth_rows, structured_run):
    result = eval_pilot.grade(question, truth_rows, structured_run, grader=V2)

    assert result["verdict"] == "passed"
    assert result["passed"] is True


def test_p01_v2_rejects_wrong_channel_in_structured_amount_reference(question, truth_rows, structured_run):
    summary = structured_run["report"]["fields"]["summary"]
    summary["parts"][1]["match"]["channel"] = "catalog"
    summary["segments"][1]["path"] = "D1.value[channel=catalog]"

    result = eval_pilot.grade(question, truth_rows, structured_run, grader=V2)

    assert result["passed"] is False


def test_p01_v2_rejects_swapped_displayed_amounts_with_correct_structured_values(question, truth_rows, structured_run):
    report = structured_run["report"]
    summary = report["fields"]["summary"]
    store, catalog = summary["segments"][1], summary["segments"][3]
    store["text"], catalog["text"] = catalog["text"], store["text"]
    summary["text"] = "".join(segment["text"] for segment in summary["segments"])
    report["summary"] = summary["text"]

    result = eval_pilot.grade(question, truth_rows, structured_run, grader=V2)

    assert result["passed"] is False


def test_p01_v2_rejects_incorrect_raw_amount_with_correct_display(question, truth_rows, structured_run):
    summary = structured_run["report"]["fields"]["summary"]
    summary["segments"][1]["raw"] = summary["segments"][3]["raw"]

    result = eval_pilot.grade(question, truth_rows, structured_run, grader=V2)

    assert result["passed"] is False


def test_p01_v2_rejects_an_extra_plain_claim_with_wrong_annual_amount(question, truth_rows, structured_run):
    structured_run["report"]["claims"].append(
        {"type": "fact", "text": "2001 年店铺渠道的全年销售额为 7301 万元。", "refs": ["D1"]}
    )

    result = eval_pilot.grade(question, truth_rows, structured_run, grader=V2)

    assert result["passed"] is False


P01_AMOUNTS = "门店 103647656.19 元；目录 73005998.13 元；网站 35693387.03 元。"
P01_WINNER_CASES = [
    ("门店最高。", True),
    ("销售额最高的是门店。", True),
    ("目录最高。", False),
    ("门店不是最高。", False),
    ("门店并不最高。", False),
    ("门店并不是最高。", False),
    ("门店并非最高。", False),
    ("门店绝非最高。", False),
    ("门店并没有最高。", False),
    ("门店其实不是最高。", False),
    ("门店最高。门店并不最高。", False),
    ("门店最高。门店并不是最高。", False),
    ("门店最高。门店不是最高。", False),
    ("最高的是门店。最高的并非门店。", False),
    ("最高的并不是门店。", False),
    ("最高的其实不是门店。", False),
    ("门店并不一定最高。", False),
    ("门店不再是最高。", False),
    ("门店算不上最高。", False),
    ("门店最高，但门店并不最高。", False),
]


@pytest.mark.parametrize(("winner_sentence", "expected"), P01_WINNER_CASES)
def test_p01_answer_checks_handles_negation_and_contradiction(truth_rows, winner_sentence, expected):
    text = f"{winner_sentence}{P01_AMOUNTS}"
    checks = eval_pilot._answer_checks({"aliases": "channel"}, truth_rows, "pairs", text)

    assert checks["winner"] is expected
    assert checks["pairs"] is True


@pytest.mark.parametrize(("winner_sentence", "expected"), P01_WINNER_CASES)
def test_p01_grade_v2_rejects_negated_and_contradictory_winners(question, truth_rows, run, winner_sentence, expected):
    run["report"]["summary"] = f"{winner_sentence}{P01_AMOUNTS}"
    result = eval_pilot.grade(question, truth_rows, run, grader=V2)

    assert result["checks"]["winner"] is expected
    assert result["passed"] is expected
    assert result["verdict"] == ("passed" if expected else "failed")
