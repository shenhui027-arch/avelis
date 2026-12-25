"""Automated GenUI evaluation gate (`backend/tests/eval/test_genui_eval.py`)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def _load_module(rel_path: str, name: str):
    path = ROOT / rel_path
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_genui_catalog_single_source_zero_drift():
    gen = _load_module("scripts/gen_genui_catalog.py", "gen_genui_catalog")
    assert gen.main(["--check"]) == 0


def test_genui_eval_benchmarks_pass_all_thresholds():
    evaluator = _load_module("scripts/eval_genui.py", "eval_genui")
    report = evaluator.run_eval()
    assert report["catalog_component_count"] == 26
    assert report["schema_validity_rate"] == 1.0
    assert report["zero_inline_compliance_rate"] == 1.0
    assert report["router_accuracy"] >= 0.9
    assert report["spec_stream_savings_ratio"] >= 0.4
    assert report["spec_stream_roundtrip_ok"] is True
    assert report["directive_non_additive_guard_ok"] is True
    assert report["layout_density_ok"] is True
