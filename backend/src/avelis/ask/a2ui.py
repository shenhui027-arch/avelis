"""Compose A2UI surfaces from the authorized answer view (supports v1 `avelis:ask:v1` and v2 `avelis:ui:v2`)."""

from __future__ import annotations

from typing import Any

from avelis.analysis.ui import CATALOG_V2, ProvenanceBinding


def answer_surface(answer: dict, *, version: str = "v1") -> list[dict] | None:
    if version == "v2":
        return answer_surface_v2(answer)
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


def answer_surface_v2(answer: dict) -> list[dict[str, Any]] | None:
    """Compose an `avelis:ui:v2` surface with server-projected ProvenanceBinding for an answered result."""
    if answer.get("status") != "answered":
        return None
    result = answer.get("result")
    if not isinstance(result, dict):
        return None
    rows, columns = result.get("rows"), result.get("columns")
    if not isinstance(rows, list) or not rows or not isinstance(columns, list) or not columns:
        return None

    charts = result.get("charts") if isinstance(result.get("charts"), list) else []
    chart_kinds = {chart["kind"] for chart in charts if isinstance(chart, dict) and isinstance(chart.get("kind"), str)}
    non_kpi_charts = [
        c["kind"] for c in charts if isinstance(c, dict) and isinstance(c.get("kind"), str) and c["kind"] != "kpi"
    ]
    roles = result.get("column_roles") if isinstance(result.get("column_roles"), dict) else {}
    visible_roles = {
        role["role"]
        for c, role in roles.items()
        if c in columns and isinstance(role, dict) and isinstance(role.get("role"), str)
    }

    answer_ref = f"answer:{answer['id']}"
    truncated = bool(result.get("truncated"))
    intent = answer.get("intent") if isinstance(answer.get("intent"), dict) else {}
    has_share = bool(intent.get("share_by")) or bool(chart_kinds & {"pie", "donut"})
    provenance_entry = ProvenanceBinding(
        dataset_ref=answer_ref,
        metric_version_ids=list(answer.get("metric_version_ids") or []),
        kind="governed",
        truncated=truncated,
        denominator_ok=not (truncated and has_share),
        row_count=len(rows),
        title=answer.get("question"),
        window={k: intent[k] for k in ("start_date", "end_date", "compare_start", "compare_end") if intent.get(k)},
    ).model_dump()

    nodes: list[dict[str, Any]] = []
    root_children: list[str] = []
    provenance_map: dict[str, dict[str, Any]] = {}

    single_value = len(rows) == len(columns) == 1
    if single_value or len(rows) == 1 or "kpi" in chart_kinds or result.get("insights"):
        root_children.append("kpi")
        nodes.append({"id": "kpi", "component": "KpiStrip", "dataset": answer_ref})
        provenance_map["kpi"] = provenance_entry

    root_children.append("summary")
    nodes.append(
        {
            "id": "summary",
            "component": "Summary",
            "title": answer.get("question") or "",
            "tone": "warn" if truncated else "info",
        }
    )

    if non_kpi_charts:
        root_children.append("chart")
        nodes.append({"id": "chart", "component": "Chart", "dataset": answer_ref, "kind": non_kpi_charts[0]})
        provenance_map["chart"] = provenance_entry

    if len(rows) > 1 or len(columns) > 1:
        if "dimension" in visible_roles and "measure" in visible_roles:
            root_children.append("ranking")
            nodes.append({"id": "ranking", "component": "BarList", "dataset": answer_ref})
            provenance_map["ranking"] = provenance_entry
        if visible_roles.intersection({"dimension", "time"}) and "measure" in visible_roles:
            root_children.append("compare")
            nodes.append({"id": "compare", "component": "CompareMatrix", "dataset": answer_ref})
            provenance_map["compare"] = provenance_entry
        root_children.append("table")
        nodes.append({"id": "table", "component": "DataTable", "dataset": answer_ref})
        provenance_map["table"] = provenance_entry

    if answer.get("recheck_status") == "needs_recheck":
        root_children.append("governance")
        nodes.append({"id": "governance", "component": "GovernanceImpactCard", "dataset": answer_ref})
        provenance_map["governance"] = provenance_entry

    root_children.append("actions")
    nodes.append(
        {
            "id": "actions",
            "component": "ActionBar",
            "actions": [
                {"name": "pin_to_dashboard", "label": "固定到看板", "variant": "secondary"},
            ],
        }
    )

    return [
        {
            "version": "1.0",
            "createSurface": {
                "surfaceId": f"ask-result-{answer['id']}",
                "catalogId": CATALOG_V2,
                "components": [
                    {"id": "root", "component": "Grid", "columns": 2, "children": root_children},
                    *nodes,
                ],
            },
        },
        {
            "version": "1.0",
            "updateDataModel": {
                "surfaceId": f"ask-result-{answer['id']}",
                "value": {"provenance": provenance_map},
            },
        },
    ]
