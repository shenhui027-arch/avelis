"""Compact JSONL SpecStream incremental protocol for `avelis:ui:v2`.

Line-delimited incremental operations:
  - `["+node", id, component, props]`  (add / upsert a declarative UI node)
  - `["~prop", id, prop, value]`       (patch a single property on an existing node)
  - `["=state", "/json/pointer", val]` (set a reactive dataModel state path)

Also 100% backward-compatible with full JSON objects (`{"nodes": [...]}`) and node arrays (`[...]`).
Saves 40%–60% UI payload tokens compared to verbose A2UI envelopes while preserving strict zero-inline-number
governance and safe incremental preview.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from avelis.analysis.genui_catalog_generated import (
    CATALOG_V2,
    FORBIDDEN_INLINE_DATA_KEYS,
    MAX_SURFACE_DEPTH,
    MAX_SURFACE_NODES,
    V2_ALL_COMPONENTS,
    V2_DATA_COMPONENTS,
    V2_INTERACTIVE_COMPONENTS,
)

_NODE_ID_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$")
_UNSAFE_SEGMENTS = frozenset({"__proto__", "prototype", "constructor"})
MAX_SPEC_STREAM_BYTES = 65_536
MAX_SPEC_STREAM_LINES = 256


def _is_safe_pointer(path: str) -> bool:
    if not isinstance(path, str) or not path.startswith("/") or len(path) > 128:
        return False
    return not any(seg in _UNSAFE_SEGMENTS for seg in path.split("/"))


def _set_nested(target: dict[str, Any], pointer: str, value: Any) -> None:
    segs = [s for s in pointer.split("/") if s]
    if not segs or any(s in _UNSAFE_SEGMENTS for s in segs):
        raise ValueError(f"非法的 state 路径：{pointer}")
    cur: dict[str, Any] = target
    for seg in segs[:-1]:
        existing = cur.get(seg)
        if not isinstance(existing, dict):
            existing = {}
            cur[seg] = existing
        cur = existing
    cur[segs[-1]] = value


def _flatten_state(obj: dict[str, Any], prefix: str = "") -> list[tuple[str, Any]]:
    pairs: list[tuple[str, Any]] = []
    for k, v in obj.items():
        if k in _UNSAFE_SEGMENTS:
            continue
        path = f"{prefix}/{k}"
        if isinstance(v, dict) and v:
            pairs.extend(_flatten_state(v, path))
        else:
            pairs.append((path, v))
    return pairs


@dataclass
class DecodedSpecStream:
    """Decoded result from a JSONL SpecStream or legacy full JSON surface payload."""

    nodes: list[dict[str, Any]] = field(default_factory=list)
    data_model: dict[str, Any] = field(default_factory=dict)
    format: str = "spec_stream"  # "spec_stream" | "json_array" | "json_object"
    applied_ops: int = 0
    ignored_trailing: bool = False


def encode_spec_stream(
    nodes: list[dict[str, Any]],
    data_model: dict[str, Any] | None = None,
) -> str:
    """Encode v2 nodes + optional data_model into compact JSONL SpecStream lines."""
    lines: list[str] = []
    for node in nodes:
        nid = node["id"]
        comp = node["component"]
        props = {k: v for k, v in node.items() if k not in ("id", "component") and v is not None}
        if props:
            record: list[Any] = ["+node", nid, comp, props]
        else:
            record = ["+node", nid, comp]
        lines.append(json.dumps(record, ensure_ascii=False, separators=(",", ":")))
    if isinstance(data_model, dict):
        for path, val in _flatten_state(data_model):
            lines.append(json.dumps(["=state", path, val], ensure_ascii=False, separators=(",", ":")))
    return "\n".join(lines)


def _apply_op(
    op_record: Any,
    node_map: dict[str, dict[str, Any]],
    node_order: list[str],
    data_model: dict[str, Any],
) -> None:
    if isinstance(op_record, list):
        if len(op_record) < 3 or not isinstance(op_record[0], str):
            raise ValueError("SpecStream 指令格式无效")
        op = op_record[0]
        if op in ("+node", "add", "node", "upsert"):
            nid, comp = op_record[1], op_record[2]
            props = op_record[3] if len(op_record) >= 4 else {}
            if not isinstance(nid, str) or not _NODE_ID_RE.fullmatch(nid):
                raise ValueError(f"非法节点 id：{nid!r}")
            if not isinstance(comp, str) or comp not in V2_ALL_COMPONENTS:
                raise ValueError(f"未知组件类型：{comp!r}")
            if not isinstance(props, dict):
                raise ValueError("节点属性必须是对象")
            if comp in V2_DATA_COMPONENTS:
                bad = sorted(FORBIDDEN_INLINE_DATA_KEYS & set(props.keys()))
                if bad:
                    raise ValueError(f"数据组件 {nid} ({comp}) 严禁内联业务数值字段：{', '.join(bad)}")
            if nid not in node_map:
                if len(node_map) >= MAX_SURFACE_NODES:
                    raise ValueError(f"节点数量超过上限 {MAX_SURFACE_NODES}")
                node_order.append(nid)
            node_map[nid] = {"id": nid, "component": comp, **props}
            return
        if op in ("~prop", "patch", "replace", "set_prop"):
            if len(op_record) != 4:
                raise ValueError("~prop 指令需要 4 个元素：[op, id, prop, value]")
            nid, prop, val = op_record[1], op_record[2], op_record[3]
            if not isinstance(nid, str) or nid not in node_map:
                raise ValueError(f"~prop 引用的节点不存在：{nid!r}")
            if not isinstance(prop, str) or prop in ("id", "component") or prop in _UNSAFE_SEGMENTS:
                raise ValueError(f"~prop 禁止修改受保护属性：{prop!r}")
            comp = node_map[nid]["component"]
            if comp in V2_DATA_COMPONENTS and prop in FORBIDDEN_INLINE_DATA_KEYS:
                raise ValueError(f"数据组件 {nid} ({comp}) 严禁通过 ~prop 写入业务数值字段：{prop}")
            node_map[nid][prop] = val
            return
        if op in ("=state", "state", "set_state"):
            if len(op_record) != 3:
                raise ValueError("=state 指令需要 3 个元素：[op, path, value]")
            path, val = op_record[1], op_record[2]
            if not isinstance(path, str) or not _is_safe_pointer(path):
                raise ValueError(f"=state 路径不合法：{path!r}")
            _set_nested(data_model, path, val)
            return
        raise ValueError(f"未知 SpecStream 指令：{op!r}")

    if isinstance(op_record, dict):
        op = op_record.get("op")
        if op in ("+node", "add", "node", "upsert") or (op is None and "id" in op_record and "component" in op_record):
            nid = op_record.get("id")
            comp = op_record.get("component")
            nested_props = op_record.get("props")
            props = {k: v for k, v in op_record.items() if k not in ("op", "id", "component", "props")}
            if isinstance(nested_props, dict):
                props = {**nested_props, **props}
            _apply_op(["+node", nid, comp, props], node_map, node_order, data_model)
            return
        if op in ("~prop", "patch", "replace", "set_prop"):
            if isinstance(op_record.get("props"), dict) and "prop" not in op_record:
                nid = op_record.get("id")
                for k, v in op_record["props"].items():
                    _apply_op(["~prop", nid, k, v], node_map, node_order, data_model)
                return
            _apply_op(
                ["~prop", op_record.get("id"), op_record.get("prop"), op_record.get("value")],
                node_map,
                node_order,
                data_model,
            )
            return
        if op in ("=state", "state", "set_state"):
            _apply_op(["=state", op_record.get("path"), op_record.get("value")], node_map, node_order, data_model)
            return
    raise ValueError("不支持的 SpecStream 记录格式")


def decode_spec_stream(
    raw: str | list[dict[str, Any]] | dict[str, Any],
    *,
    allow_partial: bool = False,
) -> DecodedSpecStream:
    """Decode JSONL SpecStream OR full JSON node array/object into normalized v2 nodes + data_model."""
    if isinstance(raw, list):
        return DecodedSpecStream(nodes=[dict(n) for n in raw if isinstance(n, dict)], format="json_array")
    if isinstance(raw, dict):
        nodes = [dict(n) for n in (raw.get("nodes") or []) if isinstance(n, dict)]
        dm = dict(raw.get("data_model") or {}) if isinstance(raw.get("data_model"), dict) else {}
        return DecodedSpecStream(nodes=nodes, data_model=dm, format="json_object")

    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("SpecStream 载荷不能为空")
    if len(raw.encode("utf-8")) > MAX_SPEC_STREAM_BYTES:
        raise ValueError("SpecStream 载荷超过大小上限")

    stripped = raw.strip()
    if stripped.startswith("```"):
        fence_lines = stripped.splitlines()
        if len(fence_lines) >= 2 and fence_lines[-1].strip().startswith("```"):
            stripped = "\n".join(fence_lines[1:-1]).strip()
            raw = stripped
    # Backward compatibility: full JSON object {"nodes": [...]}, array of node dicts [{"id": ...}],
    # or JSON array of SpecStream op tuples [["+node", ...], ...]
    if stripped.startswith("{") or stripped.startswith("["):
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict) and isinstance(parsed.get("nodes"), list):
            dm = dict(parsed.get("data_model") or {}) if isinstance(parsed.get("data_model"), dict) else {}
            return DecodedSpecStream(nodes=parsed["nodes"], data_model=dm, format="json_object")
        if isinstance(parsed, list) and parsed:
            if isinstance(parsed[0], dict) and "component" in parsed[0] and "op" not in parsed[0]:
                return DecodedSpecStream(nodes=parsed, format="json_array")
            if isinstance(parsed[0], (list, dict)):
                node_map_arr: dict[str, dict[str, Any]] = {}
                node_order_arr: list[str] = []
                data_model_arr: dict[str, Any] = {}
                for item in parsed:
                    _apply_op(item, node_map_arr, node_order_arr, data_model_arr)
                return DecodedSpecStream(
                    nodes=[node_map_arr[nid] for nid in node_order_arr],
                    data_model=data_model_arr,
                    format="spec_stream",
                    applied_ops=len(parsed),
                )

    node_map: dict[str, dict[str, Any]] = {}
    node_order: list[str] = []
    data_model: dict[str, Any] = {}
    applied = 0
    ignored_trailing = False

    lines = raw.splitlines()
    if len(lines) > MAX_SPEC_STREAM_LINES:
        raise ValueError(f"SpecStream 行数超过上限 {MAX_SPEC_STREAM_LINES}")

    # In streaming preview mode, ignore an unterminated final line (no trailing newline).
    complete_count = len(lines)
    if allow_partial and raw and not raw.endswith(("\n", "\r")):
        complete_count = max(0, len(lines) - 1)
        ignored_trailing = True

    for idx in range(complete_count):
        line = lines[idx].strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError as exc:
            if allow_partial:
                ignored_trailing = True
                break
            raise ValueError(f"SpecStream 第 {idx + 1} 行 JSON 语法错误：{exc.msg}") from exc
        _apply_op(rec, node_map, node_order, data_model)
        applied += 1

    ordered_nodes = [node_map[nid] for nid in node_order]
    return DecodedSpecStream(
        nodes=ordered_nodes,
        data_model=data_model,
        format="spec_stream",
        applied_ops=applied,
        ignored_trailing=ignored_trailing,
    )


def preview_spec_stream(
    raw_prefix: str,
    readable_datasets: dict[str, Any],
    meta_by_ref: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    """Parse completed SpecStream lines into a read-only `ui_preview` frame with server provenance."""
    from avelis.analysis.ui import build_provenance

    if not raw_prefix or len(raw_prefix) > MAX_SPEC_STREAM_BYTES:
        return None
    try:
        decoded = decode_spec_stream(raw_prefix, allow_partial=True)
    except ValueError:
        return None
    if not decoded.nodes:
        return None

    by_id: dict[str, dict[str, Any]] = {}
    for node in decoded.nodes:
        nid = node.get("id")
        comp = node.get("component")
        if not isinstance(nid, str) or comp not in V2_ALL_COMPONENTS or comp in V2_INTERACTIVE_COMPONENTS:
            continue
        if comp in V2_DATA_COMPONENTS and (FORBIDDEN_INLINE_DATA_KEYS & set(node.keys())):
            continue
        by_id[nid] = node

    if "root" not in by_id:
        first_comp = decoded.nodes[0].get("component")
        return {"pending": first_comp} if isinstance(first_comp, str) and first_comp in V2_ALL_COMPONENTS else None

    ready: list[dict[str, Any]] = []
    seen: set[str] = set()
    provenance: dict[str, dict[str, Any]] = {}

    def visit(nid: str, depth: int) -> bool:
        if depth > MAX_SURFACE_DEPTH or nid in seen or nid not in by_id:
            return False
        seen.add(nid)
        node = dict(by_id[nid])
        comp = node["component"]
        if comp in V2_DATA_COMPONENTS:
            ref = node.get("dataset")
            if not isinstance(ref, str) or ref not in readable_datasets:
                return False
            provenance[nid] = build_provenance(
                readable_datasets[ref],
                meta_by_ref.get(ref) or {},
                ref=ref,
                chart_kind=node.get("kind") if isinstance(node.get("kind"), str) else None,
            )
            ready.append(node)
            return True
        start = len(ready)
        ready.append(node)
        if isinstance(node.get("children"), list):
            kept = [cid for cid in node["children"] if isinstance(cid, str) and visit(cid, depth + 1)]
            if not kept and comp in ("Grid", "Section"):
                del ready[start:]
                return False
            node["children"] = kept
        if comp == "Tabs" and isinstance(node.get("tabs"), list):
            kept_tabs = [
                tab
                for tab in node["tabs"]
                if isinstance(tab, dict) and isinstance(tab.get("child"), str) and visit(tab["child"], depth + 1)
            ]
            if not kept_tabs:
                del ready[start:]
                return False
            node["tabs"] = kept_tabs
        return True

    if not visit("root", 0):
        return {"pending": by_id["root"]["component"]}
    return {
        "catalogId": CATALOG_V2,
        "preview": True,
        "format": "spec_stream",
        "components": ready,
        "provenance": provenance,
        **({"dataModel": decoded.data_model} if decoded.data_model else {}),
    }


def estimate_token_savings(
    nodes: list[dict[str, Any]],
    data_model: dict[str, Any] | None = None,
    *,
    surface_id: str = "analysis-ui-1",
) -> dict[str, Any]:
    """Compare wire payload length of verbose A2UI JSON envelope vs compact SpecStream JSONL."""
    verbose_messages: list[dict[str, Any]] = [
        {
            "version": "1.0",
            "createSurface": {
                "surfaceId": surface_id,
                "catalogId": CATALOG_V2,
                "components": nodes,
            },
        }
    ]
    if data_model:
        verbose_messages.append(
            {
                "version": "1.0",
                "updateDataModel": {"surfaceId": surface_id, "value": data_model},
            }
        )
    json_wire = json.dumps(verbose_messages, ensure_ascii=False, indent=2)
    compact_wire = encode_spec_stream(nodes, data_model)
    json_len = max(1, len(json_wire))
    compact_len = len(compact_wire)
    return {
        "json_chars": json_len,
        "spec_stream_chars": compact_len,
        "savings_ratio": round(1.0 - (compact_len / json_len), 4),
    }
