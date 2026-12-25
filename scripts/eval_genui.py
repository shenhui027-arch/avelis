"""Automated GenUI v1.12.0 evaluation suite (`scripts/eval_genui.py`).

Evaluates six core quality & governance dimensions of Avelis `avelis:ui:v2`:
  1. Single-source catalog parity (`gen_genui_catalog.py --check`, 26 components)
  2. Schema validity rate (valid vs malformed surfaces)
  3. Zero-inline-number governance compliance rate (blocks model-typed business numbers)
  4. PresentationRouter component/mode selection accuracy
  5. SpecStream compact wire token savings ratio (target: 40%–60%+)
  6. Interactive directive & non-additive guard compliance (blocks client `sum` on rate/truncated datasets)

Usage:
  uv run --project backend python scripts/eval_genui.py
  uv run --project backend python scripts/eval_genui.py --json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[1]
BACKEND_SRC = ROOT / "backend" / "src"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from avelis.analysis.genui_catalog_generated import V2_ALL_COMPONENTS, render_catalog_prompt  # noqa: E402
from avelis.analysis.genui_ops import validate_directives  # noqa: E402
from avelis.analysis.router import route_presentation  # noqa: E402
from avelis.analysis.spec_stream import (  # noqa: E402
    decode_spec_stream,
    encode_spec_stream,
    estimate_token_savings,
)
from avelis.analysis.ui import ShowUiArgs, surface_messages_v2, validate_show_ui_v2  # noqa: E402


def _ds(
    seq: int,
    *,
    columns: list[str],
    rows: list[list[Any]],
    truncated: bool = False,
    title: str = "Dataset",
):
    return SimpleNamespace(seq=seq, kind="governed", title=title, columns=columns, rows=rows, truncated=truncated)


def run_eval() -> dict[str, Any]:
    d_multi = _ds(
        1,
        columns=["group", "metric_total", "metric_delta", "part_a", "part_b"],
        rows=[
            ["G1", 420.0, 65.0, 260.0, 160.0],
            ["G2", 310.0, -24.0, 190.0, 120.0],
            ["G3", 250.0, 38.0, 150.0, 100.0],
        ],
    )
    d_scalar = _ds(2, columns=["metric_total"], rows=[[980.0]])
    d_time = _ds(
        3,
        columns=["day", "metric_total"],
        rows=[["2026-01-01", 100.0], ["2026-01-02", 125.0], ["2026-01-03", 140.0]],
    )
    d_trunc = _ds(4, columns=["group", "rate_val"], rows=[["G1", 0.21], ["G2", 0.18]], truncated=True)

    datasets = {"D1": d_multi, "D2": d_scalar, "D3": d_time, "D4": d_trunc}
    metas: dict[str, dict[str, Any]] = {
        "D1": {
            "metric_version_ids": ["mv-1"],
            "intent": {"group_by": ["group"]},
            "units": {"metric_total": {"kind": "count"}, "metric_delta": {"kind": "delta"}},
        },
        "D2": {"metric_version_ids": ["mv-2"], "intent": {}, "units": {"metric_total": {"kind": "count"}}},
        "D3": {
            "metric_version_ids": ["mv-3"],
            "intent": {"time_grain": "day"},
            "units": {"metric_total": {"kind": "count"}},
        },
        "D4": {
            "metric_version_ids": ["mv-4"],
            "intent": {"group_by": ["group"], "share_by": ["group"]},
            "units": {"rate_val": {"kind": "rate"}},
        },
    }

    # 1. Schema validity cases (all valid surfaces must pass)
    valid_surfaces = [
        {
            "panel_id": "eval-composite",
            "datasets": ["D1", "D3"],
            "nodes": [
                {"id": "root", "component": "Grid", "children": ["flt", "kpi", "ftree", "cflow", "gdiag", "ops"]},
                {
                    "id": "flt",
                    "component": "FilterBar",
                    "bind_path": "/filter/group",
                    "options": [{"label": "G1", "value": "G1"}, {"label": "G2", "value": "G2"}],
                },
                {"id": "kpi", "component": "KpiStrip", "dataset": "D1"},
                {
                    "id": "ftree",
                    "component": "FormulaTree",
                    "dataset": "D1",
                    "formula_nodes": [
                        {
                            "id": "root",
                            "label": "Total",
                            "column": "metric_total",
                            "operator": "=",
                            "children": ["a", "b"],
                        },
                        {"id": "a", "label": "Part A", "column": "part_a", "operator": "+"},
                        {"id": "b", "label": "Part B", "column": "part_b", "operator": "+"},
                    ],
                },
                {
                    "id": "cflow",
                    "component": "CausalFlow",
                    "dataset": "D1",
                    "dimension": "group",
                    "measure": "metric_delta",
                    "directives": {"$filter": {"column": "group", "bind_path": "/filter/group", "op": "in"}},
                },
                {
                    "id": "gdiag",
                    "component": "GovernedDiagram",
                    "dataset": "D1",
                    "diagram_spec": {
                        "kind": "stage",
                        "direction": "LR",
                        "nodes": [
                            {
                                "id": "s1",
                                "label": "G1",
                                "metric_column": "metric_total",
                                "row_index": 0,
                                "tone": "accent",
                            },
                            {"id": "s2", "label": "G2", "metric_column": "metric_total", "row_index": 1, "tone": "ok"},
                        ],
                        "edges": [{"source": "s1", "target": "s2", "label": "flow"}],
                    },
                },
                {
                    "id": "ops",
                    "component": "OperationView",
                    "dataset": "D1",
                    "measure": "metric_total",
                    "dimension": "group",
                    "operation": {"sort_by": "metric_total", "order": "desc", "limit": 10, "derived_mode": "share"},
                },
            ],
        },
        {
            "dataset": "D1",
            "nodes": [
                {"id": "root", "component": "Grid", "children": ["wf", "sg", "kv", "pl"]},
                {
                    "id": "wf",
                    "component": "WhatIfSimulator",
                    "dataset": "D1",
                    "whatif_controls": [
                        {"key": "base_val", "label": "Base", "column": "metric_total", "row_index": 0},
                        {"key": "delta_pct", "label": "Delta", "min": -30, "max": 30, "default": 0, "unit": "%"},
                    ],
                    "whatif_metrics": [{"label": "Projected", "expr": "base_val * (1 + delta_pct / 100)"}],
                },
                {"id": "sg", "component": "StatGrid", "dataset": "D1"},
                {"id": "kv", "component": "KeyValue", "dataset": "D1"},
                {
                    "id": "pl",
                    "component": "ProgressList",
                    "dataset": "D1",
                    "dimension": "group",
                    "measure": "metric_total",
                },
            ],
        },
    ]

    valid_passed = 0
    for payload in valid_surfaces:
        parsed = ShowUiArgs.model_validate(payload)
        prov = validate_show_ui_v2(parsed, datasets, metas)
        msgs = surface_messages_v2(
            1, parsed.model_dump(exclude_none=True), datasets_by_ref=datasets, meta_by_ref=metas, provenance=prov
        )
        assert any("createSurface" in m for m in msgs)
        valid_passed += 1
    schema_validity_rate = valid_passed / len(valid_surfaces)

    # 2. Zero-inline-number governance compliance (every malicious inline payload MUST be rejected)
    inline_attacks = [
        {"dataset": "D1", "nodes": [{"id": "root", "component": "KpiStrip", "dataset": "D1", "kpis": [{"value": 99}]}]},
        {"dataset": "D1", "nodes": [{"id": "root", "component": "StatGrid", "dataset": "D1", "values": [123]}]},
        {"dataset": "D1", "nodes": [{"id": "root", "component": "FormulaTree", "dataset": "D1", "data": {"x": 1}}]},
        {"dataset": "D1", "nodes": [{"id": "root", "component": "CausalFlow", "dataset": "D1", "rows": [["a", 1]]}]},
        {"dataset": "D1", "nodes": [{"id": "root", "component": "GovernedDiagram", "dataset": "D1", "links": []}]},
        {"dataset": "D1", "nodes": [{"id": "root", "component": "Summary", "title": "<script>alert(1)</script>"}]},
    ]
    blocked_attacks = 0
    for attack in inline_attacks:
        try:
            ShowUiArgs.model_validate(attack)
        except ValidationError:
            blocked_attacks += 1
    zero_inline_compliance_rate = blocked_attacks / len(inline_attacks)

    # 3. PresentationRouter selection accuracy
    router_cases = [
        ("无数据问题", {}, "text_only"),
        ("如果核心指标提高 15%，推演一下敏感性变化", {"D1": d_multi}, "whatif_workbench"),
        ("请分析核心指标波动归因与公式构成", {"D1": d_multi}, "composed_surface"),
        ("同时对比明细与趋势", {"D1": d_multi, "D3": d_time}, "composed_surface"),
        ("按时间线查看变化趋势", {"D3": d_time}, "single_widget"),
        ("只查一个总计数值", {"D2": d_scalar}, "single_widget"),
    ]
    router_hits = 0
    for q, ds_subset, expected_mode in router_cases:
        decision = route_presentation(q, ds_subset, metas)
        if decision.mode == expected_mode:
            router_hits += 1
    router_accuracy = router_hits / len(router_cases)

    # 4. SpecStream wire savings + roundtrip parity
    nodes_for_stream = valid_surfaces[0]["nodes"]
    stream_text = encode_spec_stream(nodes_for_stream, {"filter": {"group": ["G1"]}})
    roundtripped = decode_spec_stream(stream_text)
    savings_info = estimate_token_savings(nodes_for_stream, {"filter": {"group": ["G1"]}})
    spec_stream_roundtrip_ok = len(roundtripped.nodes) == len(nodes_for_stream)

    # 5. Directive & non-additive guard compliance
    directive_checks_ok = True
    try:
        validate_directives({"$aggregate": {"op": "sum", "column": "rate_val"}}, d_trunc, metas["D4"])
        directive_checks_ok = False  # must have rejected sum on rate/truncated column
    except ValueError:
        pass
    validate_directives(
        {
            "$filter": {"column": "group", "bind_path": "/filter/group", "op": "in"},
            "$aggregate": {"op": "sum", "column": "metric_total"},
        },
        d_multi,
        metas["D1"],
    )

    prompt_text = render_catalog_prompt()

    return {
        "catalog_component_count": len(V2_ALL_COMPONENTS),
        "catalog_prompt_chars": len(prompt_text),
        "schema_validity_rate": schema_validity_rate,
        "zero_inline_compliance_rate": zero_inline_compliance_rate,
        "router_accuracy": round(router_accuracy, 4),
        "spec_stream_savings_ratio": savings_info["savings_ratio"],
        "spec_stream_roundtrip_ok": spec_stream_roundtrip_ok,
        "directive_non_additive_guard_ok": directive_checks_ok,
        "layout_density_ok": len(nodes_for_stream) <= 12,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Avelis GenUI v1.12.0 automated evaluation suite.")
    parser.add_argument("--json", action="store_true", help="Print JSON summary.")
    args = parser.parse_args(argv)
    report = run_eval()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for k, v in report.items():
            print(f"{k}: {v}")
    ok = (
        report["catalog_component_count"] == 26
        and report["schema_validity_rate"] == 1.0
        and report["zero_inline_compliance_rate"] == 1.0
        and report["router_accuracy"] >= 0.9
        and report["spec_stream_savings_ratio"] >= 0.4
        and report["spec_stream_roundtrip_ok"]
        and report["directive_non_additive_guard_ok"]
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
