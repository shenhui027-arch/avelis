"""Unit tests for Avelis v1.12.0 GenUI evolution:
- Single-source catalog (26 components) & `render_catalog_prompt()`
- Compact JSONL SpecStream (`+node` / `~prop` / `=state`) & streaming preview & token savings
- Deterministic + policy `PresentationRouter`
- 3 governed structural diagram primitives (`FormulaTree`, `CausalFlow`, `GovernedDiagram`)
- Declarative reactive directives (`$cond`, `$filter`, `$sort`, `$format`, `$math`, `$aggregate`) & non-additive guard
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from avelis.analysis.genui_catalog_generated import (
    CATALOG_V2,
    V2_ALL_COMPONENTS,
    render_catalog_prompt,
)
from avelis.analysis.genui_ops import (
    project_causal_flow_node,
    project_formula_tree_node,
    project_governed_diagram_node,
    validate_directives,
)
from avelis.analysis.router import (
    PresentationRouter,
    RouteDecision,
    render_routing_prompt,
    route_presentation,
)
from avelis.analysis.spec_stream import (
    decode_spec_stream,
    encode_spec_stream,
    estimate_token_savings,
    preview_spec_stream,
)
from avelis.analysis.ui import (
    ShowUiArgs,
    is_v2_args,
    preview_surface_v2,
    referenced_datasets,
    surface_messages_v2,
    validate_show_ui_v2,
)


def _ds(seq: int, columns: list[str], rows: list[list], *, truncated: bool = False):
    return SimpleNamespace(seq=seq, kind="governed", title=f"D{seq}", columns=columns, rows=rows, truncated=truncated)


def test_single_source_catalog_26_components_and_prompt():
    assert len(V2_ALL_COMPONENTS) == 26
    for name in ("FormulaTree", "CausalFlow", "GovernedDiagram", "WhatIfSimulator", "OperationView"):
        assert name in V2_ALL_COMPONENTS
    prompt = render_catalog_prompt()
    assert CATALOG_V2 in prompt
    assert "FormulaTree" in prompt
    assert "CausalFlow" in prompt
    assert "GovernedDiagram" in prompt
    assert "$filter" in prompt


def test_spec_stream_roundtrip_patch_preview_and_token_savings():
    nodes = [
        {"id": "root", "component": "Grid", "children": ["kpi", "chart", "ops"]},
        {"id": "kpi", "component": "KpiStrip", "dataset": "D1", "title": "总览"},
        {"id": "chart", "component": "Chart", "dataset": "D1", "kind": "bar", "title": "分组对比"},
        {"id": "ops", "component": "OperationView", "dataset": "D1", "measure": "val", "dimension": "grp"},
    ]
    data_model = {"filter": {"grp": ["G1"]}}
    encoded = encode_spec_stream(nodes, data_model)

    # Patch prop via ~prop and decode
    patched = encoded + '\n["~prop","kpi","title","更新后的总览"]\n["=state","/mode","compact"]'
    decoded = decode_spec_stream(patched)
    assert decoded.format == "spec_stream"
    assert decoded.nodes[1]["title"] == "更新后的总览"
    assert decoded.data_model == {"filter": {"grp": ["G1"]}, "mode": "compact"}

    # Token savings >= 40% vs verbose A2UI JSON envelope
    stats = estimate_token_savings(nodes, data_model)
    assert stats["savings_ratio"] >= 0.4

    # Streaming partial preview ignores incomplete trailing line & attaches provenance
    d1 = _ds(1, ["grp", "val"], [["G1", 100.0], ["G2", 80.0]])
    prefix = (
        '["+node","root","Grid",{"children":["kpi"]}]\n["+node","kpi","KpiStrip",{"dataset":"D1"}]\n["+node","bad",'
    )
    frame = preview_spec_stream(prefix, {"D1": d1}, {"D1": {"metric_version_ids": ["mv-1"]}})
    assert frame is not None and frame["preview"] is True
    assert frame["provenance"]["kpi"]["dataset_ref"] == "D1"
    # preview_surface_v2 also auto-dispatches JSONL SpecStream prefix
    via_v2 = preview_surface_v2(prefix, {"D1": d1}, {"D1": {"metric_version_ids": ["mv-1"]}})
    assert via_v2 is not None and via_v2["format"] == "spec_stream"

    # ShowUiArgs accepts spec_stream directly and rejects inline numbers inside spec_stream
    args = ShowUiArgs.model_validate({"datasets": ["D1"], "spec_stream": encoded})
    assert is_v2_args({"spec_stream": encoded}) is True
    assert referenced_datasets({"spec_stream": encoded}) == ["D1"]
    assert args.nodes is not None and len(args.nodes) == 4

    with pytest.raises(ValidationError):
        ShowUiArgs.model_validate(
            {
                "dataset": "D1",
                "spec_stream": '["+node","root","StatGrid",{"dataset":"D1","values":[999]}]',
            }
        )


def test_presentation_router_deterministic_and_policy_hook():
    d1 = _ds(1, ["grp", "val", "chg"], [["G1", 100.0, 20.0], ["G2", 80.0, -5.0]])
    d2 = _ds(2, ["val"], [[180.0]])
    metas = {
        "D1": {"intent": {"group_by": ["grp"]}, "units": {"val": {"kind": "count"}, "chg": {"kind": "delta"}}},
        "D2": {"intent": {}, "units": {"val": {"kind": "count"}}},
    }

    assert route_presentation("没有任何数据", {}).mode == "text_only"
    assert route_presentation("如果调整参数，做敏感性推演", {"D1": d1}, metas).mode == "whatif_workbench"
    d_comp = route_presentation("请分析指标波动归因并拆解公式", {"D1": d1}, metas)
    assert d_comp.mode == "composed_surface"
    assert "CausalFlow" in d_comp.recommended_components
    assert "FormulaTree" in d_comp.recommended_components
    assert d_comp.use_spec_stream is True
    assert "呈现路由：composed_surface" in render_routing_prompt(d_comp)

    d_single = route_presentation("查看总计", {"D2": d2}, metas)
    assert d_single.mode == "single_widget"

    # Optional policy override
    custom = PresentationRouter(
        policy_fn=lambda q, p: RouteDecision(mode="text_only", reason="policy_override") if "纯文本" in q else None
    )
    assert route_presentation("请输出纯文本", {"D1": d1}, metas, router=custom).reason == "policy_override"


def test_three_governed_diagram_primitives_and_directives():
    d1 = _ds(
        1,
        ["grp", "total", "part_a", "part_b", "delta"],
        [["G1", 300.0, 180.0, 120.0, 45.0], ["G2", 200.0, 110.0, 90.0, -15.0]],
    )
    meta = {
        "metric_version_ids": ["mv-1"],
        "intent": {"group_by": ["grp"]},
        "units": {"total": {"kind": "count"}, "delta": {"kind": "delta"}},
    }

    args = ShowUiArgs.model_validate(
        {
            "dataset": "D1",
            "nodes": [
                {"id": "root", "component": "Grid", "children": ["ft", "cf", "gd"]},
                {
                    "id": "ft",
                    "component": "FormulaTree",
                    "dataset": "D1",
                    "formula_nodes": [
                        {"id": "root", "label": "总指标", "column": "total", "operator": "=", "children": ["a", "b"]},
                        {"id": "a", "label": "子项甲", "column": "part_a", "operator": "+"},
                        {"id": "b", "label": "子项乙", "column": "part_b", "operator": "+"},
                    ],
                },
                {
                    "id": "cf",
                    "component": "CausalFlow",
                    "dataset": "D1",
                    "dimension": "grp",
                    "measure": "delta",
                    "directives": {
                        "$filter": {"column": "grp", "bind_path": "/filter/grp", "op": "in"},
                        "$aggregate": {"op": "sum", "column": "total"},
                    },
                },
                {
                    "id": "gd",
                    "component": "GovernedDiagram",
                    "dataset": "D1",
                    "diagram_spec": {
                        "kind": "stage",
                        "direction": "LR",
                        "nodes": [
                            {"id": "s1", "label": "阶段一", "metric_column": "total", "row_index": 0, "tone": "accent"},
                            {"id": "s2", "label": "阶段二", "metric_column": "total", "row_index": 1, "tone": "ok"},
                        ],
                        "edges": [{"source": "s1", "target": "s2", "label": "转化", "weight_column": "part_a"}],
                    },
                },
            ],
        }
    )

    prov = validate_show_ui_v2(args, {"D1": d1}, {"D1": meta})
    assert set(prov) == {"ft", "cf", "gd"}
    msgs = surface_messages_v2(
        1, args.model_dump(exclude_none=True), datasets_by_ref={"D1": d1}, meta_by_ref={"D1": meta}, provenance=prov
    )
    dm = next(m["updateDataModel"]["value"] for m in msgs if "updateDataModel" in m)
    assert dm["formula_trees"]["ft"]["nodes"][0]["value"] == 300.0
    assert dm["causal_flows"]["cf"]["net_delta"] == 30.0
    assert dm["diagrams"]["gd"]["nodes"][0]["value"] == 300.0
    assert dm["diagrams"]["gd"]["edges"][0]["weight"] == 180.0

    # Cycle detection in FormulaTree
    with pytest.raises(ValueError, match="环引用"):
        project_formula_tree_node(
            {
                "dataset": "D1",
                "formula_nodes": [
                    {"id": "root", "label": "A", "children": ["b"]},
                    {"id": "b", "label": "B", "children": ["root"]},
                ],
            },
            d1,
            meta,
        )

    # Self-loop rejection in GovernedDiagram
    with pytest.raises(ValueError, match="自环"):
        project_governed_diagram_node(
            {
                "dataset": "D1",
                "diagram_spec": {
                    "kind": "flow",
                    "direction": "LR",
                    "nodes": [{"id": "n1", "label": "Node 1"}],
                    "edges": [{"source": "n1", "target": "n1"}],
                },
            },
            d1,
            meta,
        )

    # CausalFlow share disabled when truncated
    d_trunc = _ds(2, ["grp", "delta"], [["G1", 10.0]], truncated=True)
    cf_trunc = project_causal_flow_node({"dataset": "D2", "dimension": "grp", "measure": "delta"}, d_trunc, {})
    assert cf_trunc["allow_share"] is False and cf_trunc["drivers"][0]["share"] is None

    # Directives reject sum on non-additive rate column or truncated dataset
    with pytest.raises(ValueError, match="不可加或已截断"):
        validate_directives(
            {"$aggregate": {"op": "sum", "column": "delta"}},
            d_trunc,
            {"units": {"delta": {"kind": "rate"}}},
        )


def test_show_ui_pydantic_node_serialization_roundtrip():
    """LangChain StructuredTool passes UiNodeSpec into show_ui; _json must dump dicts, never repr()."""
    import json

    from avelis.analysis.tools import _json
    from avelis.analysis.ui import UiNodeSpec, surface_messages_v2

    nodes = [
        UiNodeSpec(id="root", component="Grid", children=["s1"]),
        UiNodeSpec(id="s1", component="Summary", title="Headline", text="Grounded text"),
    ]
    dumped = json.loads(_json({"nodes": nodes}))
    assert isinstance(dumped["nodes"][0], dict)
    assert dumped["nodes"][0]["id"] == "root"
    assert dumped["nodes"][1]["component"] == "Summary"

    # surface_messages_v2 accepts dict nodes, UiNodeSpec instances, and safely skips corrupt legacy strings
    msgs = surface_messages_v2(1, {"nodes": [nodes[0], nodes[1], "UiNodeSpec(corrupt='legacy')"]})
    created = msgs[0]["createSurface"]["components"]
    assert [c["id"] for c in created] == ["root", "s1"]


def test_show_ui_llm_tolerance_and_chart_kind_fallback():
    """LLM common aliases (measures/sort/plain-JSONL SpecStream) and unsupported Chart.kind auto-adapt safely."""
    from avelis.analysis.spec_stream import decode_spec_stream
    from avelis.analysis.ui import ShowUiArgs, validate_show_ui_v2

    # 1. SpecStream: fenced JSONL plain node objects + JSON array of op tuples
    fenced = (
        '```jsonl\n{"id":"root","component":"Section","children":["t1"]}\n'
        '{"id":"t1","component":"DataTable","dataset":"D1"}\n```'
    )
    dec_plain = decode_spec_stream(fenced)
    assert [n["id"] for n in dec_plain.nodes] == ["root", "t1"]

    arr_ops = '[["+node","root","Section",{"children":["c1"]}],["+node","c1","Chart",{"dataset":"D1","kind":"bar"}]]'
    dec_arr = decode_spec_stream(arr_ops)
    assert [n["id"] for n in dec_arr.nodes] == ["root", "c1"]

    # 2. UiNodeSpec normalizes measures / sort / columns / chart_kind while still rejecting inline rows
    args = ShowUiArgs.model_validate(
        {
            "datasets": ["D1"],
            "nodes": [
                {"id": "root", "component": "Grid", "children": ["c1", "t1"]},
                {"id": "c1", "component": "Chart", "dataset_ref": "D1", "chart_kind": "combo", "measures": ["val"]},
                {
                    "id": "t1",
                    "component": "DataTable",
                    "dataset": "D1",
                    "measures": ["region", "val"],
                    "sort": {"by": "val", "order": "desc"},
                },
            ],
        }
    )
    assert args.nodes is not None
    assert args.nodes[1].dataset == "D1"
    assert args.nodes[1].kind == "combo"
    assert args.nodes[1].measure == "val"
    assert args.nodes[2].columns_filter == ["region", "val"]
    assert args.nodes[2].order == "desc"

    # Security guardrail remains strict
    with pytest.raises(ValidationError):
        ShowUiArgs.model_validate(
            {
                "nodes": [
                    {"id": "root", "component": "Section", "children": ["t1"]},
                    {"id": "t1", "component": "DataTable", "dataset": "D1", "rows": [[1, 2]]},
                ]
            }
        )

    # 3. Chart kind "combo" on 3-row category dataset auto-adapts cleanly instead of raising
    d1 = _ds(1, ["region", "val"], [["华东", 4800.0], ["华南", 3600.0], ["华北", 2800.0]])
    meta = {"intent": {"group_by": ["region"]}, "units": {"val": {"kind": "level"}}}
    prov = validate_show_ui_v2(args, {"D1": d1}, {"D1": meta})
    assert "c1" in prov
    assert args.nodes[1].kind != "combo"
    assert args.nodes[1].kind in {"bar", "pie", "radar", "multiples", "scatter"}


@pytest.mark.parametrize("compact", [False, True])
@pytest.mark.parametrize("allowed", [False, True])
def test_show_ui_model_fragments_reach_live_view_before_final_step(monkeypatch, compact, allowed):
    import json

    from langchain_core.messages import AIMessageChunk

    from avelis.analysis import live, stream_preview
    from avelis.llm_protocol import stream_reply

    ds = _ds(1, ["grp", "val"], [["G1", 100.0]])
    toolbox = SimpleNamespace(_seq=7, session=None, user=None, datasets=lambda: {"D1": ds})
    monkeypatch.setattr(stream_preview, "can_read_dataset", lambda *args: allowed)
    monkeypatch.setattr(stream_preview, "dataset_meta", lambda *_: {"metric_version_ids": ["v1"]})
    sink = live.LiveSink("stream-test")
    frames = []
    monkeypatch.setattr(sink, "_write", lambda state: frames.append(dict(state)))
    sink.model_started(7)
    nodes = [
        {"id": "root", "component": "Grid", "children": ["k", "t"]},
        {"id": "k", "component": "KpiStrip", "dataset": "D1"},
        {"id": "t", "component": "DataTable", "dataset": "D1"},
    ]
    spec = {"spec_stream": encode_spec_stream(nodes)} if compact else {"nodes": nodes}
    raw = json.dumps(spec, separators=(",", ":"))
    cut = raw.rfind('["+node"'.replace('"', '\\"') if compact else '{"id":"t"')
    assert cut > 0

    class Model:
        def stream(self, *args, **kwargs):
            yield AIMessageChunk(
                content="", tool_call_chunks=[{"name": "show_ui", "id": "call", "index": 0, "args": raw[:10]}]
            )
            yield AIMessageChunk(content="", tool_call_chunks=[{"index": 0, "args": raw[10:cut]}])
            yield AIMessageChunk(
                content="",
                tool_call_chunks=[{"index": 0, "args": raw[cut:]}],
                response_metadata={"finish_reason": "tool_calls"},
            )

    result = stream_reply(Model(), [], sink.model_delta, on_tool_chunk=stream_preview.SurfacePreview(toolbox, sink))
    assert result.tool_calls[0]["args"] == spec
    previews = [state for state in frames if state.get("ui_preview")]
    if not allowed:
        assert previews == []
        return
    assert previews and previews[0]["after_seq"] == 7
    assert [n["id"] for n in previews[0]["ui_preview"]["components"]] == ["root", "k"]
    assert live.view(previews[0], restricted=True, project_args=lambda _: {})["ui_preview"] is None
    sink.tool_started(7, "show_ui", spec)
    assert "ui_preview" not in frames[-1]


def test_math_uses_derived_aggregate_without_allowing_an_override():
    directives = {"$aggregate": {"column": "val", "op": "sum"}, "$math": {"expr": "aggregate / 2"}}
    assert validate_directives(directives)["valid"]
    directives["$math"]["vars"] = {"aggregate": 999}
    with pytest.raises(ValueError, match="不能覆盖"):
        validate_directives(directives)
