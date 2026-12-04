"""三语走查的后端修复：系统生成的提示按查看人的语言渲染，落库与审计导出保留简体原文。
全部是纯函数与内存替身，不访问数据库、缓存服务或模型。"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from avelis import charts, config
from avelis.analysis import export, grounding
from avelis.analysis.grounding import _unit
from avelis.analysis.locale_numbers import localized_display
from avelis.api import ask as ask_api
from avelis.ask import insights, service
from avelis.ask.intent import Intent
from avelis.collect.attribution import Window, _attribution_error, attribute
from avelis.connectors.ddl import AuditUnavailable
from avelis.engines import get_engine
from avelis.governance import metrics
from avelis.history.records import _csv_fields, _view, attribution_view
from avelis.i18n import Msg, dump_msg, load_msg, locale_context, reply_language_instruction

FIRST_SEEN = "首次采集：对象在开始观察之前已存在，不对应本窗口内的 DDL"


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    settings = config.build_settings({"AVELIS_SECRET": "unit-test-secret-unit-test-secret"})
    for module in (grounding, service):
        monkeypatch.setattr(module, "get_settings", lambda: settings)
    with locale_context("zh-CN"):
        yield settings


def _stored(value):
    """模拟 JSON 列落库再读出。"""
    return json.loads(json.dumps(value, ensure_ascii=False))


# --- B1 数字单位 -------------------------------------------------------------------


@pytest.mark.parametrize(
    "locale,expected",
    [("en", "21.90M元"), ("zh-TW", "2189.58萬元"), ("zh-CN", "2189.58万元")],
)
def test_localized_display_follows_locale(locale, expected):
    with locale_context(locale):
        assert localized_display(Decimal("21895824.84"), _unit({"kind": "level", "unit": "元"})) == expected


def test_ratio_delta_uses_percentage_points_in_english():
    meta = _unit({"kind": "delta", "of_ratio": True})
    assert localized_display(Decimal("0.012"), meta) == "+1.2个百分点"
    with locale_context("en"):
        text = localized_display(Decimal("0.012"), meta)
    assert text.endswith("pp") and "百分点" not in text


def test_insight_total_has_no_chinese_number_suffix_in_english():
    result = {
        "columns": ["member", "value"],
        "rows": [["甲", Decimal("10000000")], ["乙", Decimal("11895824.84")]],
        "column_roles": {"member": {"role": "dimension"}, "value": {"role": "measure", "label": "成交额"}},
        "units": {"value": {"kind": "level", "unit": "元", "additive": True}},
        "polarity": {},
    }
    with locale_context("en"):
        total = next(item for item in insights.build(**result) if item["kind"] == "total")
    assert "21.90M元" in total["text"] and "万" not in total["text"]
    simplified = next(item for item in insights.build(**result) if item["kind"] == "total")
    assert simplified["text"] == "成交额合计为2189.58万元。"


def test_answer_sentence_measure_follows_reply_locale():
    result = {"units": {"value": {"kind": "level", "unit": "元"}}, "column_roles": {"value": {"role": "measure"}}}
    assert service._display_measure(Decimal("21895824.84"), "value", result) == "2189.58万元"
    with locale_context("en"):
        assert service._display_measure(Decimal("21895824.84"), "value", result) == "21.90M元"


# --- B2 发布前检查 ------------------------------------------------------------------


def test_dump_and_load_msg_round_trip_with_nested_parameters():
    message = Msg(
        "关联 {code}（{left} → {right}）基数为 {cardinality}，会放大可加度量 {expression}，"
        "导致重复计数。请先把右侧按关联键聚合（pre_aggregate），或改用不放大的关联路径",
        code="jp_a",
        left="base",
        right="r",
        cardinality=Msg("未知"),
        expression="SUM(amount)",
    )
    stored = _stored(dump_msg(message))
    assert stored["params"]["cardinality"] == {"template": "未知", "params": {}}
    assert load_msg(stored) == str(message)
    with locale_context("en"):
        rendered = load_msg(stored)
    assert rendered.startswith("Join jp_a (base → r) has cardinality Unknown")
    assert "SUM(amount)" in rendered


def test_load_msg_translates_plain_strings_from_old_records():
    with locale_context("en"):
        assert load_msg("未填写统计粒度") == "Grain is not specified"
        assert load_msg(dump_msg("未填写统计粒度")) == "Grain is not specified"
        assert load_msg("用户写的原文") == "用户写的原文"
    with locale_context("zh-TW"):
        assert load_msg(_stored(dump_msg(Msg("列 {column} 已删除", column="金额")))) == "欄位 金额 已刪除"


def _derived_check():
    component = {
        "metric": SimpleNamespace(id="m_a", name="组成甲", code="metric_a"),
        "version": SimpleNamespace(version_no=2, status="draft", kind="base"),
    }
    session = SimpleNamespace(get=lambda *args: None)
    check = metrics._derived_check(
        session, SimpleNamespace(metric_id="m_root"), {"components": [component], "dimensions": []}
    )
    return metrics._with_ossie(SimpleNamespace(publish_check={"ossie": {"warnings": ["交换文档的提示"]}}), check)


def test_public_publish_check_renders_saved_messages_in_request_language():
    check = _derived_check()
    assert check["blockers"] == ["组成指标 组成甲（metric_a）当前没有已发布版本（V2 为 draft）"]
    stored = _stored(check)
    simplified = metrics.public_publish_check(stored)
    assert simplified["blockers"] == check["blockers"] and simplified["warnings"] == check["warnings"]
    for source in (stored, check):  # 落库后的检查与在线检查（含 Msg）都按当前语言渲染
        with locale_context("en"):
            public = metrics.public_publish_check(source)
        assert public["blockers"] == ["Component metric 组成甲 (metric_a) has no published version (V2 is draft)"]
        assert public["warnings"][0].startswith("The component metrics share no dimensions")
        assert public["warnings"][1] == "交换文档的提示"
        assert "messages" not in public and "ossie" not in public


def test_public_publish_check_translates_old_checks_without_messages():
    old = {
        "ok": False,
        "blockers": ["导入表达式没有匹配的数据源方言，请维护者填写表达式后再提交"],
        "warnings": ["未填写统计粒度", "依赖说明原文"],
        "fan_out": [],
        "ossie": {"warnings": []},
    }
    with locale_context("en"):
        public = metrics.public_publish_check(old)
    assert public["blockers"][0].startswith("The imported expression has no matching data source dialect")
    assert public["warnings"] == ["Grain is not specified", "依赖说明原文"]
    assert "messages" not in public and "ossie" not in public


# --- B3 归因原因 --------------------------------------------------------------------

T0 = datetime(2026, 10, 30, 8, 0, 0)
WINDOW = Window(
    T0 - timedelta(minutes=10),
    T0 - timedelta(minutes=10) + timedelta(seconds=2),
    T0 + timedelta(minutes=1),
    T0 + timedelta(minutes=1, seconds=2),
)


class _Connector:
    ddl_audit_source = "test:audit"
    ddl_identifier_fold = "lower"

    def __init__(self, error):
        self.error = error

    def ddl_events(self, since, until, cursors=None):
        raise self.error


def _event(kind="added"):
    return {"kind": kind, "asset_id": "a1", "column_name": "c", "before": {}, "after": {}}


def _row(attribution):
    event = SimpleNamespace(
        id="e1",
        asset_id="a1",
        column_name="c",
        kind="column_added",
        before={},
        after={},
        created_at=T0,
        actor_db_user=None,
        attribution_status="not_applicable",
        attribution=attribution,
        chain_shard=0,
        chain_seq=1,
        row_hash="h",
    )
    change_set = SimpleNamespace(id="cs1", datasource_id="ds1", window_start=None, window_end=T0)
    asset = SimpleNamespace(catalog_name="default_catalog", db_name="store", name="sales")
    return event, change_set, asset, "数据源甲"


def test_attribution_reason_renders_in_list_language_and_export_keeps_stored_text():
    events = [_event()]
    summary = attribute(None, None, object(), events, None)
    stored = _stored(events[0]["attribution"])
    assert stored["reason"] == FIRST_SEEN and stored["reason_msg"]["template"] == FIRST_SEEN
    assert _stored(summary)["reason"] == "首次采集"
    with locale_context("en"):
        listed = _view(*_row(stored), localize=True)["attribution"]
        exported = _view(*_row(stored))
        csv = _csv_fields(exported)
    assert listed["reason"].startswith("First collection: the object existed before observation began")
    assert "reason_msg" not in listed
    assert exported["attribution"] == stored  # 审计导出原样保留落库内容
    assert FIRST_SEEN in csv


def test_attribution_reason_with_nested_cause_and_database_error():
    events = [_event("column_added")]
    attribute(
        None, get_engine("postgres"), _Connector(AuditUnavailable("permission denied", "no_permission")), events, WINDOW
    )
    stored = _stored(events[0]["attribution"])
    assert stored["reason"] == "采集账号无权读取 DDL 审计，无法归因（数据库报错：permission denied）"
    with locale_context("en"):
        assert attribution_view(stored)["reason"] == (
            "The collection account is not allowed to read the DDL audit; "
            "attribution is unavailable (database error: permission denied)"
        )
    with locale_context("zh-TW"):
        assert attribution_view(stored)["reason"].startswith("採集帳號無權讀取 DDL 稽核")
    assert attribution_view(stored, localize=False) is stored


def test_attribution_old_records_translate_fixed_reasons():
    with locale_context("en"):
        assert attribution_view({"reason": FIRST_SEEN})["reason"].startswith("First collection")
        assert attribution_view({"reason": "数据库给出的原文"})["reason"] == "数据库给出的原文"
    assert attribution_view(None) is None


def test_attribution_error_keeps_exception_text_out_of_template():
    reason = _attribution_error(RuntimeError("x" * 2000))
    assert reason.template == "归因时出错，无法归因（{error}）"
    assert str(reason).startswith("归因时出错，无法归因（RuntimeError: xxx") and len(str(reason)) <= 500


# --- B6 / B7 依据 ------------------------------------------------------------------


def test_fixed_evidence_notes_have_translations():
    with locale_context("en"):
        for note in (service.TRACEABLE_NOTE, service.DISCOVERY_NOTE, *service.PERIOD_LABEL.values()):
            assert service.gettext(note) != note


def test_asset_evidence_includes_engine_for_dialect_prefill():
    datasource = SimpleNamespace(id="ds1", name="数据源甲", kind="starrocks", is_test_adapter=False)
    session = SimpleNamespace(get=lambda model, key: datasource if key == "ds1" else None)
    asset = SimpleNamespace(
        id="a1",
        catalog_name="default_catalog",
        db_name="store",
        name="sales",
        kind="table",
        datasource_id="ds1",
        current_version_id=None,
    )
    evidence = service._asset_evidence(session, asset)
    assert evidence["engine"] == "starrocks" and evidence["datasource_id"] == "ds1"


# --- B6 回复语言指令覆盖工具参数里的展示文字 ---------------------------------------------


@pytest.mark.parametrize(
    "locale,visible,kept",
    [
        ("zh-CN", "写进工具参数、会展示给用户的文字", "保持原文"),
        ("zh-TW", "寫進工具參數、會顯示給使用者的文字", "保持原文"),
        ("en", "text you put into tool arguments that users will see", "in their original language"),
    ],
)
def test_reply_language_instruction_covers_user_visible_tool_arguments(locale, visible, kept):
    instruction = reply_language_instruction(locale)
    assert visible in instruction and kept in instruction


# --- B7 问数对比列的显示名在读取时本地化 -----------------------------------------------

COMPARE_COLUMNS = ["member", "指标甲", "指标甲·上一期", "指标甲·变化", "指标甲·变化率"]


def _comparison_answer():
    metric = SimpleNamespace(id="m1", code="metric_a", name="指标甲")
    version = SimpleNamespace(
        id="v1",
        metric_id="m1",
        kind="base",
        value_kind="level",
        unit="元",
        unit_scale=1,
        expression="SUM(amount)",
        polarity="up_good",
        dimensions=[{"name": "member", "label": "成员"}],
        time_aggregation="sum",
    )
    intent = Intent.model_validate(
        {
            "metric_code": "metric_a",
            "metric_codes": ["metric_a"],
            "compare": "previous_period",
            "group_by": ["member"],
            "start_date": "2026-09-01",
            "end_date": "2026-09-30",
        }
    )
    rows = [["甲", 100, 80, 20, 0.25], ["乙", 50, 60, -10, -0.1667], ["丙", 30, 20, 10, 0.5]]
    with locale_context("zh-CN"):
        result = service._result_contract({"columns": COMPARE_COLUMNS, "rows": rows}, intent, [(metric, version)])
    return SimpleNamespace(
        status="answered", result=_stored(result), intent=intent.model_dump(mode="json"), evidence={}
    )


def _chart_texts(specs):
    return [text for spec in specs for s in spec["series"] for text in (s["name"], s["label"])]


def test_ask_comparison_labels_localize_on_read_and_simplified_insights_and_charts_stay_the_same():
    answer = _comparison_answer()
    stored = json.loads(json.dumps(answer.result, ensure_ascii=False))
    roles = stored["column_roles"]
    assert {roles[c]["label"] for c in COMPARE_COLUMNS[1:]} == {"指标甲"}  # 生成时的显示名：都是指标名
    expected_insights = insights.build(
        stored["columns"],
        stored["rows"],
        roles,
        stored["units"],
        stored["polarity"],
        time_aggregations=stored["time_aggregations"],
    )
    expected_charts = charts.recommend(
        stored["columns"], stored["rows"], roles, stored["units"], stored["polarity"], answer.intent
    )

    simplified = ask_api._answer_result(answer, None)
    labels = {column: role["label"] for column, role in simplified["column_roles"].items()}
    assert labels == {
        "member": "成员",
        "指标甲": "指标甲",  # 本期列不变
        "指标甲·上一期": "指标甲·上一期",  # 三类对比列在简体下等于列键
        "指标甲·变化": "指标甲·变化",
        "指标甲·变化率": "指标甲·变化率",
    }
    assert simplified["insights"] == expected_insights and simplified["charts"] == expected_charts
    assert answer.result == stored  # 落库结果不改

    with locale_context("en"):
        english = ask_api._answer_result(answer, None)
    labels = {column: role["label"] for column, role in english["column_roles"].items()}
    assert labels["指标甲"] == "指标甲" and labels["member"] == "成员"
    assert labels["指标甲·上一期"] == "指标甲 · Previous period"
    assert labels["指标甲·变化"] == "指标甲 · Change"
    assert labels["指标甲·变化率"] == "指标甲 · Change rate"
    grouped = next(spec for spec in english["charts"] if spec["kind"] == "grouped_bar")
    assert [s["name"] for s in grouped["series"]] == ["Current period", "Previous period"]

    with locale_context("zh-TW"):
        traditional = ask_api._answer_result(answer, None)
    labels = {column: role["label"] for column, role in traditional["column_roles"].items()}
    assert labels["指标甲·变化"] == "指标甲·變化" and labels["指标甲·变化率"] == "指标甲·變化率"
    assert labels["指标甲"] == "指标甲"

    suffix = re.compile(r"·(?:本期|上一期|对比期|去年同期|上一自然期|变化|变化率)$")
    for view in (english, traditional):
        texts = _chart_texts(view["charts"])
        assert texts and not any(suffix.search(text) for text in texts)
    assert answer.result == stored


def test_ask_comparison_labels_keep_unregistered_columns_and_answers_without_comparison():
    answer = _comparison_answer()
    answer.result["column_roles"]["指标甲·变化"]["label"] = "自定义显示名"  # 与登记的四列契约对不上：不猜
    with locale_context("en"):
        roles = ask_api.display_column_roles(answer, answer.result)
    assert roles["指标甲·变化"]["label"] == "自定义显示名"
    assert roles["指标甲·上一期"]["label"] == "指标甲"
    plain = SimpleNamespace(**{**vars(_comparison_answer()), "intent": {"metric_codes": ["metric_a"]}})
    with locale_context("en"):
        assert ask_api.display_column_roles(plain, plain.result) is plain.result["column_roles"]


# --- B8 分析数据集标题的系统前缀 ---------------------------------------------------------


@pytest.mark.parametrize(
    "locale,explore,derived,sandbox",
    [
        ("zh-CN", "探索：客流", "派生：估算", "沙箱计算：合并"),
        ("en", "Exploration: 客流", "Derived: 估算", "Sandbox calculation: 合并"),
        ("zh-TW", "探索：客流", "衍生：估算", "沙箱計算：合并"),
    ],
)
def test_analysis_dataset_title_prefixes_follow_the_asker_language(monkeypatch, locale, explore, derived, sandbox):
    from tests.unit.test_analysis_toolbox import make_box

    box = make_box(monkeypatch=monkeypatch)
    source = box._dataset(
        "governed",
        "销售",
        ["region", "sales"],
        [["华东", Decimal("200")], ["华南", Decimal("100")]],
        meta={"units": {"sales": {"kind": "level", "unit": "元"}}},
    )
    titles = []
    monkeypatch.setattr(box, "_explore", lambda sql, purpose, *, title, **_: (titles.append(title) or {}, None, "ok"))
    pick = {"name": "a", "dataset": f"D{source.seq}", "column": "sales", "match": {"region": "华东"}}
    with locale_context(locale):
        box.query_sql(sql="SELECT 1", purpose="客流")
        box.dispatch("derive", {"label": "估算", "formula": "a * 100", "values": [pick]})
        box.dispatch(
            "sandbox_calc",
            {"datasets": [f"D{source.seq}"], "label": "合并", "code": "result = {'n': len(D1)}", "purpose": "合并"},
        )
    assert titles == [explore]
    assert [d.title for d in box.datasets().values()][1:] == [derived, sandbox]


# --- B9 导出里系统拼接的标点 -------------------------------------------------------------

CHINESE_PUNCTUATION = re.compile(r"[、；，：。]")


def test_english_export_joins_use_english_punctuation(monkeypatch):
    from tests.unit.test_analysis_export import _pdf_story, _story_text, sample_view

    view = sample_view()
    view["report"]["method"] = "按成员拆解"
    view["report"]["claims"][0]["details"] = {"premise": {"errors": ["前提出错"]}}
    view["datasets"][0]["metric_version_ids"] = ["version-1", "version-1b"]
    verification = {"status": "failed", "unverified": 1, "unverified_fields": 2}
    fields = {
        "fields": [
            {"field": "title", "status": "unverified", "problems": ["P1", "P2"], "reasons": ["no_source", "unresolved"]}
        ]
    }
    chart = {"series": [], "highlight": ["甲", "乙"]}
    with locale_context("en"):
        check = export._data_check_note(view)
        refs = export._refs({"refs": ["D2", "D3"]})
        verdict = export._verdict(verification)
        bad_fields = export._bad_fields(fields)
        claim_errors = export._claim_errors(view["report"]["claims"][0], {})
        highlight = export._chart_annotation_notes(chart)
        markdown = export.to_markdown(view, audience="full")
        html = export.to_html(view, audience="full")
        pdf = "\n".join(_story_text(_pdf_story(monkeypatch, view, audience="full")))
    assert check.endswith(".") and not CHINESE_PUNCTUATION.search(check)
    assert refs == "D2, D3"
    assert verdict == (
        "Some facts or fields failed verification, 1 factual or calculated findings failed verification, "
        "2 report fields failed verification"
    )
    # 核验说明按原因代码用英文渲染并用英文分号连接；旧记录没有原因代码时给通用说明，不显示给模型的原文
    assert bad_fields == [
        "Title: No data is cited, so the source is missing; "
        "The cited data cannot be found in the evidence or does not match it"
    ]
    assert claim_errors == ["Premise: Did not pass source verification"]
    assert highlight == ["Highlighted: 甲, 乙; the remaining categories are dimmed."]
    assert "**Analysis method**: 按成员拆解" in markdown
    assert "D1, D3" in markdown and "D2、" not in markdown
    assert re.search(r"Generated on \d{4}-\d{2}-\d{2}(?!\d)", markdown)
    for rendered in (markdown, html, pdf):
        assert "Definition versions: version-1, version-1b" in rendered
        assert check in rendered


def test_simplified_export_joins_keep_chinese_punctuation(monkeypatch):
    from tests.unit.test_analysis_export import sample_view

    view = sample_view()
    view["report"]["method"] = "按成员拆解"
    view["datasets"][0]["metric_version_ids"] = ["version-1", "version-1b"]
    check = export._data_check_note(view)
    assert check == (
        "来源全部通过，含未核实的推断；已保存范围内未发现变更；已保存的采集记录均成功，无口径漂移；"
        "已保存 2 条检查记录，未保存汇总结论。"
    )
    assert export._refs({"refs": ["D2", "D3"]}) == "D2、D3"
    assert export._verdict({"status": "failed", "unverified": 1}) == "有未通过的事实或字段，1 条事实 / 计算类结论未通过"
    markdown = export.to_markdown(view, audience="full")
    assert "**分析方法**：按成员拆解" in markdown
    assert "D1、 D3" in markdown
    assert "口径版本：version-1、version-1b" in markdown
    assert re.search(r"生成日期 \d{4}年[1-9]\d?月[1-9]\d?日", markdown)


# --- B10 未完成的分析运行不用占位标题 ----------------------------------------------------


def _run(report):
    now = datetime(2026, 12, 4, 8, 0, 0)
    return SimpleNamespace(
        id="r1",
        conversation_id="r1",
        task_id=None,
        parent_run_id=None,
        confirmation_mode="auto",
        question="比较指标甲的变化",
        trigger="manual",
        status="waiting",
        window={},
        budget={},
        model_adapter=None,
        reasoning_effort=None,
        model_choice=None,
        error=None,
        created_at=now,
        started_at=now,
        finished_at=None,
        archived_at=None,
        display_title=None,
        checkpoint={},
        report=report,
        verification={},
        plan={},
    )


class _EmptySession:
    def scalars(self, statement):
        return []

    def get(self, *args, **kwargs):
        return None


@pytest.mark.parametrize(
    "report",
    [
        {"title": "等待确认", "incomplete": True, "notes": []},
        {"title": "分析未完成", "summary": "预算内没有得到模型提交的报告", "claims": [], "incomplete": True},
    ],
)
def test_incomplete_run_has_no_placeholder_title_and_conversation_uses_question(report):
    from avelis.analysis import service as analysis_service

    run = _run(report)
    session = _EmptySession()
    for full in (False, True):
        assert analysis_service.run_view(session, run, full=full)["title"] is None
    conversation = analysis_service.conversation_view(session, run, run, 1, user=None)
    assert conversation["title"] == run.question
    finished = _run({"title": "指标甲下降", "summary": "s", "claims": []})
    assert analysis_service.run_view(session, finished, full=False)["title"] == "指标甲下降"
