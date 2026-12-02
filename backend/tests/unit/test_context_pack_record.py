"""v1.3 T4-A：上下文装配留痕。

预检把口径、经验、已核验查询、数据集、来源表和参考表拼成上下文包，放不下的只在文本末尾告诉模型。
现在把“放入了什么、放不下什么、召回了多少”记进运行记录（只记编号、名称与长度，不记正文），
运行记录就能区分“没找到”“找到但没放进上下文”“已呈现”。上下文文本本身逐字节不变。
"""

from __future__ import annotations

import json

from avelis.analysis.tools import Budget
from tests.unit.test_analysis_toolbox import governed, make_box


def _box(monkeypatch):
    box = make_box(budget=Budget(), monkeypatch=monkeypatch)
    for i in range(100):
        governed(box, ["成员", "值"], [[f"成员{j}", str(j)] for j in range(30)])
    box.experiences = [{"id": "e1", "version": 2, "content": "退货率按签收件数计算" * 3}]
    box.vqr_refs = [{"id": "v1", "title": "月度退货率", "sql_text": "SELECT 1"}]
    box.precheck_refs = [
        {"table": "c.dw.returns", "via": ["共享键 item_sk"], "columns": [{"name": "item_sk"}]},
        {"table": "c.dw.items", "via": ["上游"], "columns": [{"name": "item_sk"}]},
    ]
    box.precheck_ref_stats = {"found": 20, "kept": 2}
    return box


def test_pack_text_is_unchanged_and_manifest_matches_it(monkeypatch):
    box = _box(monkeypatch)
    text = box.context_pack()
    assert box.context_pack() == text  # 只读：多次装配结果相同
    manifest = box.pack_manifest
    assert set(manifest) == {"included", "omitted", "candidates", "limits"}
    kinds = [item["kind"] for item in manifest["included"]]
    assert "experience" in kinds and "vqr" in kinds and "dataset" in kinds
    for item in manifest["included"]:
        assert set(item) == {"kind", "ref", "label", "chars"} and item["chars"] > 0
    assert manifest["omitted"], "100 个数据集必然有放不下的"
    head, tail = text.split("项放不下")
    count = int(head.rsplit("其余 ", 1)[1].strip())
    assert len(manifest["omitted"]) == count  # 清单是完整的；文本里的省略标记可能被截断成“…”
    listed = tail.rstrip("…")
    shown = [item for item in manifest["omitted"] if item["ref"] in listed]
    assert shown and [i["ref"] for i in manifest["omitted"][: len(shown)]] == [i["ref"] for i in shown]
    included_datasets = [item["ref"] for item in manifest["included"] if item["kind"] == "dataset"]
    assert all(ref in text.split("项放不下")[0] for ref in included_datasets)
    assert manifest["limits"] == {"pack_chars": box.PACK_CHARS, "used": len(text)}
    assert manifest["candidates"]["reference_tables"] == {"found": 20, "kept": 2}
    assert manifest["candidates"]["experiences"] == 1 and manifest["candidates"]["vqr"] == 1


def test_record_writes_one_step_without_bodies(monkeypatch):
    box = _box(monkeypatch)
    before = len(box.session.added)
    text = box.record_context_pack()
    assert text == box.context_pack()
    steps = [s for s in box.session.added[before:] if getattr(s, "tool", None) == "context_pack"]
    assert len(steps) == 1
    (step,) = steps
    assert step.kind == "note" and step.status == "ok"
    assert set(step.output) == {"included", "omitted", "candidates", "limits"}
    dumped = json.dumps(step.output, ensure_ascii=False)
    assert "成员29" not in dumped and "退货率按签收件数计算" not in dumped and "SELECT 1" not in dumped  # 不记正文


def test_reference_tables_not_found_vs_not_kept(monkeypatch):
    box = make_box(budget=Budget(), monkeypatch=monkeypatch)
    box.precheck_refs = []
    box.precheck_ref_stats = {"found": 0, "kept": 0}
    box.context_pack()
    assert box.pack_manifest["candidates"]["reference_tables"] == {"found": 0, "kept": 0}
    assert not [i for i in box.pack_manifest["included"] if i["kind"] == "reference_table"]


def test_reference_tables_cut_by_the_block_limit_are_recorded_as_omitted(monkeypatch):
    """参考块自己有 2500 字上限：块内没放下的参考表也要记为放不下（#194 评审）。"""
    box = make_box(budget=Budget(), monkeypatch=monkeypatch)
    box.precheck_refs = [
        {
            "table": f"c.dw.t{i}",
            "via": [{"type": "lineage", "columns": [], "clue": False}],
            "columns": [{"name": "x" * 60, "comment": "y" * 200}] * 4,
        }
        for i in range(8)
    ]
    box.precheck_ref_stats = {"found": 8, "kept": 8}
    box.context_pack()
    m = box.pack_manifest
    shown = [i["ref"] for i in m["included"] if i["kind"] == "reference_table"]
    left = [i["ref"] for i in m["omitted"] if i["kind"] == "reference_table"]
    assert shown and left, (shown, left)
    assert sorted(shown + left) == sorted(f"c.dw.t{i}" for i in range(8))  # 每张参考表要么放入、要么记为放不下
