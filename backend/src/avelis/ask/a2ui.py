"""Compose A2UI surfaces from the authorized answer view."""


def answer_surface(answer: dict) -> list[dict] | None:
    if answer["status"] != "answered":
        return None
    result = answer["result"]
    if not isinstance(result, dict):
        return None
    rows, columns = result.get("rows"), result.get("columns")
    if not isinstance(rows, list) or not rows or not isinstance(columns, list) or not columns:
        return None

    charts = result.get("charts")
    chart_kinds = {
        chart["kind"]
        for chart in (charts if isinstance(charts, list) else [])
        if isinstance(chart, dict) and isinstance(chart.get("kind"), str)
    }
    single_value = len(rows) == len(columns) == 1
    metrics = ("metrics", "MetricCards")
    blocks = [metrics] if single_value else []
    blocks.extend([("summary", "AnswerSummary"), ("evidence", "AnswerEvidence"), ("actions", "AnswerActions")])
    if not single_value and (len(rows) == 1 or "kpi" in chart_kinds or result.get("insights")):
        blocks.append(metrics)
    grounding = answer["evidence"].get("explanation_grounding")
    model_narrative = bool(answer["explanation"]) and answer["explanation_source"] == "model"
    if model_narrative or (isinstance(grounding, dict) and grounding.get("ok") is False):
        blocks.append(("narrative", "AnswerNarrative"))
    if chart_kinds - {"kpi"}:
        blocks.append(("chart", "ResultChart"))
    elif len(rows) > 1 or len(columns) > 1:
        blocks.append(("table", "ResultTable"))
    roles = result.get("column_roles") or {}
    visible_roles = (
        {
            role["role"]
            for c, role in roles.items()
            if c in columns and isinstance(role, dict) and isinstance(role.get("role"), str)
        }
        if isinstance(roles, dict)
        else set()
    )
    if len(rows) > 1 and "measure" in visible_roles and visible_roles.intersection({"dimension", "time"}):
        if "dimension" in visible_roles:
            blocks.append(("ranking", "ResultRanking"))
        blocks.append(("compare", "RowComparison"))
    if len(rows) >= 8 and visible_roles.intersection({"dimension", "time"}):
        blocks.append(("filter", "RowFilter"))
    # The catalog renders the existing answer payload. The surface contains layout only.
    return [
        {
            "version": "1.0",
            "createSurface": {
                "surfaceId": "ask-result",
                "catalogId": "avelis:ask:v1",
                "components": [
                    {"id": "root", "component": "AskColumn", "children": [key for key, _ in blocks]},
                    *({"id": key, "component": name} for key, name in blocks),
                ],
            },
        }
    ]
