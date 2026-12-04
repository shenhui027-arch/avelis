"""核验说明分成两份（W31）：problems 是给模型的修订提示（简体，带工具名与改法），原样回给模型；
页面与导出只显示按原因代码、用界面语言渲染的 notices，不出现工具名、内部字段与给模型的指令。"""

from __future__ import annotations

import re

import pytest

from avelis.analysis import export
from avelis.analysis.grounding import scope_key
from avelis.analysis.verify import VERIFY_NOTICE, ground_report, notices, with_notices
from avelis.i18n import locale_context

LOCALES = ("zh-CN", "zh-TW", "en")
WINDOW = {"start": "2026-09-01", "end": "2026-09-30", "compare_start": "2026-08-01", "compare_end": "2026-08-31"}
DATA = {
    "D1": {
        "kind": "governed",
        "columns": ["地区", "指标甲"],
        "rows": [{"地区": "甲", "指标甲": "100"}],
        "units": {"指标甲": {"kind": "level"}},
        "metric_codes": ["m_a"],
    },
    "D2": {
        "kind": "calc",
        "metric_codes": ["m_a"],
        "columns": ["dimension", "member", "contribution"],
        "rows": [
            {"dimension": "地区", "member": "甲", "contribution": "-80"},
            {"dimension": "地区", "member": "乙", "contribution": "30"},
        ],
        "units": {"contribution": {"kind": "delta"}},
    },
    "D3": {"kind": "context", "columns": ["type", "at"], "rows": [{"type": "元数据变更", "at": "2026-09-02"}]},
    "D5": {
        "kind": "calc",
        "columns": ["value"],
        "rows": [{"value": "5"}],
        "summary": {"value": "5"},
        "summary_units": {"value": {"kind": "delta"}},
        "assumption": True,
    },
}
MEMBER = {
    "type": "member",
    "entity": {"metric_code": "m_a", "dimension": "地区", "member": "甲"},
    "direction": "down",
    "contribution": {"dataset": "D2", "column": "contribution", "match": {"member": "甲"}},
    "evidence": ["D2"],
}
# 给模型的提示里会出现、给用户的说明里不该出现的东西：工具名、引用对象与字段名、结论类型编码、数据集编号、祈使指令。
# 英文说明里 direction、filters 这类普通单词照常可用，只拦标识符写法；中文说明里不该有任何拉丁字母。
INTERNAL = re.compile(
    r"explain_change|submit_report|\bderive\b|metric_code|evidence_id|WindowRef|CountRef|NumberRef|LabelRef"
    r"|entity\.|direction=|\bcontribution\b|\bproposal\b|ranked_reasons|\boffsetting\b|no_material_change"
    r"|insufficient_evidence|\bD\d+\b|片段|请|請|[Pp]lease"
)
CJK = re.compile(r"[一-鿿]")
LATIN = re.compile(r"[A-Za-z]")


def _clean(text: str, locale: str) -> bool:
    return not INTERNAL.search(text) and not (CJK if locale == "en" else LATIN).search(text)


def _report(**overrides) -> dict:
    report = {
        "title": "标题",
        "summary": ["本期销量增长 12%"],  # 文字里直接写数字
        "claims": [
            {"type": "fact", "parts": [{"dataset": "D1", "column": "不存在"}], "refs": ["D1"]},  # 引用对不上
            {  # 方向与正负不一致
                "type": "fact",
                "parts": [{"dataset": "D2", "column": "contribution", "match": {"member": "甲"}, "direction": "up"}],
            },
            {"type": "fact", "parts": ["没有引用的结论"], "refs": []},  # 缺少来源
            {  # 两个数字拼在一起
                "type": "calc",
                "parts": [
                    {"dataset": "D2", "column": "contribution", "match": {"member": "甲"}},
                    {"dataset": "D2", "column": "contribution", "match": {"member": "乙"}},
                ],
            },
            {"type": "fact", "parts": ["差额为 ", {"dataset": "D5", "summary": "value"}]},  # 假设计算
            {"type": "fact", "parts": ["涉及两家门店 ", {"dataset": "D1", "column": "指标甲"}]},  # 中文数量
        ],
        "conclusion": "ranked_reasons",
        "causes": [
            MEMBER,
            {**MEMBER, "entity": {"metric_code": "m_a", "dimension": "地区"}},  # 实体没写全
            {**MEMBER, "evidence": ["D2", "D3"]},  # 成员类原因用了上下文证据
        ],
        "metric_code": "m_a",
        "scope_key": scope_key("m_a", [], WINDOW),
    }
    return {**report, **overrides}


def _ground(report: dict, explanations: dict | None = None, question_type: str | None = "change"):
    return ground_report(report, DATA, WINDOW, explanations or {}, question_type)


def _reasons(verification: dict) -> dict:
    return {
        "fields": {f["field"]: f["reasons"] for f in verification["fields"] if f["reasons"]},
        "claims": [c["reasons"] for c in verification["claims"]],
        "causes": [c["reasons"] for c in verification["causes"]],
        "conclusion": verification["conclusion"]["reasons"],
    }


def test_each_problem_carries_a_user_facing_reason():
    _, v = _ground(_report())
    reasons = _reasons(v)
    assert reasons["fields"] == {"summary": ["literal_number"]}
    assert reasons["claims"] == [
        ["unresolved"],
        ["direction"],
        ["no_source"],
        ["joined_numbers"],
        ["not_observed"],
        ["literal_number"],
    ]
    assert reasons["causes"] == [[], ["cause_entity"], ["cause_evidence"]]
    assert reasons["conclusion"] == ["attribution_missing"]


@pytest.mark.parametrize(
    "overrides,explanations,question_type,expected",
    [
        ({"scope_key": None}, {scope_key("m_a", [], WINDOW): "ranked_reasons"}, None, ["scope_missing"]),
        ({"scope_key": None, "causes": [MEMBER]}, {}, "change", ["scope_missing"]),
        ({}, {scope_key("m_a", [], WINDOW): "offsetting"}, None, ["attribution_mismatch"]),
        ({"causes": []}, {scope_key("m_a", [], WINDOW): "ranked_reasons"}, None, ["conclusion_causes"]),
        (
            {"conclusion": "offsetting", "causes": [MEMBER, {**MEMBER, "direction": "up"}]},
            {scope_key("m_a", [], WINDOW): "offsetting"},
            None,
            ["offsetting"],
        ),
    ],
)
def test_conclusion_problems_map_to_reasons(overrides, explanations, question_type, expected):
    _, v = _ground(_report(**overrides), explanations, question_type)
    assert v["conclusion"]["reasons"] == expected
    assert v["conclusion"]["problems"]  # 给模型的修订提示照旧保留


@pytest.mark.parametrize("locale", LOCALES)
def test_governance_and_fact_cause_evidence_notices_point_the_right_way(locale):
    """治理事件类原因要的是变更或数据健康记录，事实类原因要的是查询或计算结果：两类证据问题的说明不能混用。"""
    governance = {"type": "governance", "entity": {"evidence_id": "D2#1"}, "direction": "down", "evidence": ["D2"]}
    fact = {**MEMBER, "evidence": ["D2", "D3"]}
    _, v = _ground(_report(causes=[governance, fact]))
    assert [c["reasons"] for c in v["causes"]] == [["governance_evidence"], ["cause_evidence"]]
    with locale_context(locale):
        shown = [c["notices"] for c in with_notices(v)["causes"]]
        expected = [notices({"reasons": ["governance_evidence"]}), notices({"reasons": ["cause_evidence"]})]
    assert shown == expected and shown[0] != shown[1]
    for (text,) in shown:
        assert _clean(text, locale), text
    if locale == "zh-CN":
        assert shown == [
            ["治理事件类原因引用的证据不是变更记录或数据健康检查结果"],
            ["原因引用的证据不是查询或计算得到的数据"],
        ]


def test_model_feedback_keeps_the_original_instructions():
    """给模型的修订提示不变：仍是带工具名与改法的简体原文，方便它修订。"""
    _, v = _ground(_report())
    conclusion = v["conclusion"]["problems"]
    assert any("explain_change" in p and "请" in p for p in conclusion)
    assert any("WindowRef" in p for p in v["fields"][1]["problems"])
    assert any("direction=up" in p for p in v["claims"][1]["problems"])


@pytest.mark.parametrize("locale", LOCALES)
def test_user_notices_have_no_tool_names_or_instructions(locale):
    """三种语言下，用户看到的说明里没有工具名、内部字段与给模型的指令；英文没有中文，繁体与简体不同。"""
    _, v = _ground(_report())
    with locale_context(locale):
        view = with_notices(v)
    texts = [
        *(n for f in view["fields"] for n in f["notices"]),
        *(n for c in view["claims"] for n in c["notices"]),
        *(n for c in view["causes"] for n in c["notices"]),
        *view["conclusion"]["notices"],
    ]
    assert len(set(texts)) >= 9
    for text in texts:
        assert _clean(text, locale), text
    problems = {p for item in (*v["fields"], *v["claims"], *v["causes"], v["conclusion"]) for p in item["problems"]}
    assert not problems & set(texts)


@pytest.mark.parametrize("locale", LOCALES)
def test_every_reason_template_renders_clean_in_each_language(locale):
    with locale_context(locale):
        rendered = {code: notices({"reasons": [code]}) for code in VERIFY_NOTICE}
    for code, (text,) in rendered.items():
        assert text and _clean(text, locale), (code, text)
        if locale != "zh-CN":
            assert text != VERIFY_NOTICE[code], (code, text)


@pytest.mark.parametrize("locale", LOCALES)
def test_old_records_without_reasons_show_a_generic_notice(locale):
    """旧运行没有原因代码：有问题就给一句通用说明，不回退到给模型的原文。"""
    old = {
        "ok": False,
        "claims": [{"index": 0, "status": "unverified", "problems": ["请用这个 scope 调用 explain_change"]}],
        "fields": [{"field": "summary", "status": "unverified", "problems": []}],
        "conclusion": {"value": "ranked_reasons", "problems": ["请在 scope 写明所问的指标"]},
    }
    with locale_context(locale):
        view = with_notices(old)
        generic = notices({"reasons": ["unknown"]})
    assert view["claims"][0]["notices"] == generic == view["conclusion"]["notices"]
    assert view["fields"][0]["notices"] == []
    assert "explain_change" not in str(generic)


def test_restricted_records_drop_reasons_with_problems():
    from avelis.analysis.dataset_projection import restrict_verification

    _, v = _ground(_report())
    projected = {"claims": [{"restricted": True}], "fields": {"summary": {"restricted": True}}}
    restricted = restrict_verification(v, projected)
    assert restricted["claims"][0]["problems"] == [] and restricted["claims"][0]["reasons"] == []
    summary = next(f for f in restricted["fields"] if f["field"] == "summary")
    assert summary["problems"] == [] and summary["reasons"] == []
    assert with_notices(restricted)["claims"][0]["notices"] == []


@pytest.mark.parametrize("locale", LOCALES)
def test_exports_show_user_notices_not_model_feedback(monkeypatch, locale):
    from tests.unit.test_analysis_export import _pdf_story, _story_text, sample_view

    view = sample_view()
    feedback = "没有与报告 scope 相同范围的 explain_change 判定：请用这个 scope 调用 explain_change"
    view["verification"] = {
        **(view.get("verification") or {}),
        "ok": False,
        "status": "failed",
        "fields": [
            {
                "field": "summary",
                "status": "unverified",
                "problems": ["第 1 个片段（文字）出现数字“12”：数字请写成引用对象（日期用 WindowRef）"],
                "reasons": ["literal_number"],
            }
        ],
        "conclusion": {"value": "ranked_reasons", "problems": [feedback], "reasons": ["attribution_missing"]},
    }
    view["report"]["causes"][0] = {
        **view["report"]["causes"][0],
        "status": "unverified",
        "errors": ["证据数据集 D99 不存在"],
        "reasons": ["unresolved"],
    }
    with locale_context(locale):
        expected = [
            *notices({"reasons": ["literal_number"]}),
            *notices({"reasons": ["attribution_missing"]}),
            *notices({"reasons": ["unresolved"]}),
        ]
        markdown = export.to_markdown(view, audience="full")
        html = export.to_html(view, audience="full")
        pdf = "\n".join(_story_text(_pdf_story(monkeypatch, view, audience="full")))
    for rendered in (markdown, html, pdf):
        for text in expected:
            assert text in rendered, (locale, text)
        assert "explain_change" not in rendered and "WindowRef" not in rendered and "D99" not in rendered
