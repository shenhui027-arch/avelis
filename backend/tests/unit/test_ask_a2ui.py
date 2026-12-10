"""A2UI surfaces use the existing answer contract."""

import pytest

from avelis.api.ask import answer_view
from avelis.api.schemas import AnswerOut
from avelis.db import utcnow
from avelis.models import Answer


def answer(result, *, status="answered"):
    return Answer(
        id="answer",
        question="Sales",
        asked_by="user",
        asked_at=utcnow(),
        status=status,
        model_adapter="fake",
        intent={},
        plan={},
        metric_version_ids=[],
        result=result,
        evidence={"sources": [{"qualified": "protected source name"}]},
        freshness={},
        cache_hit=False,
        steps=[],
    )


def components(view):
    surface = view["a2ui"][0]["createSurface"]
    assert surface["surfaceId"] == "ask-result"
    assert surface["catalogId"] == "avelis:ask:v1"
    root, *children = surface["components"]
    assert root == {"id": "root", "component": "AskColumn", "children": [child["id"] for child in children]}
    assert all(set(child) == {"id", "component"} for child in children)
    return [child["component"] for child in children]


def test_single_value_uses_metric_and_keeps_evidence_in_the_answer():
    view = AnswerOut.model_validate(answer_view(answer({"columns": ["value"], "rows": [[37]]}))).model_dump()
    assert view["a2ui"][0]["version"] == "1.0"
    assert components(view) == ["MetricCards", "AnswerSummary", "AnswerEvidence", "AnswerActions"]
    assert view["result"]["rows"] == [[37]]
    assert view["evidence"]["sources"][0]["qualified"] == "protected source name"


def test_grouped_result_uses_recommended_chart_and_legacy_rows_use_table():
    result = {"columns": ["area", "value"], "rows": [["east", 37], ["west", 12]]}
    legacy = answer_view(answer({**result, "charts": [{}, None]}))
    assert components(legacy) == ["AnswerSummary", "AnswerEvidence", "AnswerActions", "ResultTable"]

    roles = {"area": {"role": "dimension"}, "value": {"role": "measure"}}
    typed = answer_view(answer({**result, "column_roles": roles}))
    assert any(chart["kind"] != "kpi" for chart in typed["result"]["charts"])
    assert components(typed) == [
        "AnswerSummary",
        "AnswerEvidence",
        "AnswerActions",
        "MetricCards",
        "ResultChart",
        "ResultRanking",
        "RowComparison",
    ]


@pytest.mark.parametrize(
    ("label_role", "count", "expected"),
    [
        ("dimension", 7, {"ResultRanking", "RowComparison"}),
        ("dimension", 8, {"ResultRanking", "RowComparison", "RowFilter"}),
        ("time", 8, {"RowComparison", "RowFilter"}),
    ],
)
def test_explorers_follow_grouping_and_visible_row_count(label_role, count, expected):
    result = {
        "columns": ["value", "group"],
        "rows": [[i, str(i)] for i in range(count)],
        "column_roles": {"value": {"role": "measure"}, "group": {"role": label_role}},
    }
    assert set(components(answer_view(answer(result)))) & {"ResultRanking", "RowComparison", "RowFilter"} == expected


@pytest.mark.parametrize(
    ("explanation_source", "evidence"),
    [("model", {}), ("template", {"explanation_grounding": {"ok": False}})],
)
def test_narrative_follows_governance_and_actions(explanation_source, evidence):
    saved = answer({"columns": ["value"], "rows": [[37]]})
    saved.evidence = evidence
    saved.explanation = "Sales reached 37."
    saved.explanation_source = explanation_source
    assert components(answer_view(saved)) == [
        "MetricCards",
        "AnswerSummary",
        "AnswerEvidence",
        "AnswerActions",
        "AnswerNarrative",
    ]


@pytest.mark.parametrize(
    ("status", "rows"),
    [("answered", []), ("clarify", [[12]]), ("blocked", [[12]]), ("denied", [[12]]), ("error", [[12]])],
)
def test_empty_or_unsuccessful_answers_keep_original_response_shape(status, rows):
    view = answer_view(answer({"columns": ["value"], "rows": rows}, status=status))
    assert "a2ui" not in view
    assert "a2ui" not in AnswerOut.model_validate(view).model_dump()
