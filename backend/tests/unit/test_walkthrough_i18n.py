"""三语走查的后端修复：系统生成的提示按查看人的语言渲染，落库与审计导出保留简体原文。
全部是纯函数与内存替身，不访问数据库、缓存服务或模型。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from avelis import config
from avelis.analysis import grounding
from avelis.analysis.grounding import _unit
from avelis.analysis.locale_numbers import localized_display
from avelis.ask import insights, service
from avelis.collect.attribution import Window, _attribution_error, attribute
from avelis.connectors.ddl import AuditUnavailable
from avelis.engines import get_engine
from avelis.governance import metrics
from avelis.history.records import _csv_fields, _view, attribution_view
from avelis.i18n import Msg, dump_msg, load_msg, locale_context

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
        "metric": SimpleNamespace(name="组成甲", code="metric_a"),
        "version": SimpleNamespace(version_no=2, status="draft", kind="base"),
    }
    check = metrics._derived_check({"components": [component], "dimensions": []})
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
