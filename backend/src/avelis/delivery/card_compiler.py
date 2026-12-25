"""SurfaceV2 AST → 多平台企业 IM 交互卡片编译器。

将 `avelis:ui:v2` Surface 消息 + 已授权 `datasets` + 服务端投影 `provenance` 编译为 5 大企业平台原生卡片：
- `feishu`（飞书卡片 JSON 2.0）
- `dingtalk`（钉钉 ActionCard / Interactive Card Markdown）
- `wecom`（企业微信模板卡片 `template_card`）
- `slack`（Slack Block Kit）
- `teams`（Microsoft Teams Adaptive Card v1.5）

治理底线：
1. 零幻觉取值：所有指标数值、排行与表格行严格取自已授权 `datasets`，彻底忽略节点上任何内联数字字段；
2. 权限隔离：`restricted=True` 的数据集不泄露任何明细或聚合值，降级为无权限占位；
3. 治理水印：每张卡片底部附带数据集引用、口径版本、行数/截断提示及“在 Avelis 按本人权限实时重算”说明；
4. 站内安全回跳：仅允许经过白名单路由校验的站内 HTTPS/HTTP 回跳链接，
   拒绝 `javascript:`、`data:`、外部任意域名与路径穿越。
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urlsplit, urlunsplit

Platform = Literal["feishu", "dingtalk", "wecom", "slack", "teams"]
SUPPORTED_PLATFORMS: tuple[Platform, ...] = ("feishu", "dingtalk", "wecom", "slack", "teams")

_ALLOWED_CALLBACK_PREFIXES: tuple[str, ...] = (
    "/chat",
    "/analysis/runs",
    "/dashboards",
    "/catalog",
    "/lineage",
    "/changes",
    "/ask",
)

_FORBIDDEN_INLINE_KEYS = frozenset(
    {
        "rows",
        "values",
        "series",
        "items",
        "kpis",
        "value",
        "points",
        "links",
        "data",
        "numbers",
        "cells",
        "metrics",
    }
)

_DANGEROUS_SCHEME_RE = re.compile(r"^\s*(?:javascript|data|vbscript|file|blob)\s*:", re.IGNORECASE)
_MAX_DEPTH = 16
_MAX_NODES = 64

_LABELS: dict[str, dict[str, str]] = {
    "zh-CN": {
        "default_title": "Avelis 数据洞察卡片",
        "open_in_avelis": "在 Avelis 中查看并实时重算",
        "restricted": "当前数据集受权限限制，请进入 Avelis 按本人权限查看",
        "empty_data": "暂无符合条件的数据",
        "truncated": "已截断",
        "explore_note": "含探索查询（未经口径审核）",
        "governed_note": "受治理口径",
        "rows_unit": "行",
        "recompute_hint": "回跳后在 Avelis 按读者本人权限实时重算",
        "versions": "口径版本",
        "datasets": "来源",
        "chart_summary": "图表概览",
        "compare_delta": "变化",
        "whatif_baseline": "敏感性推演基准",
        "progress": "进度",
    },
    "zh-TW": {
        "default_title": "Avelis 資料洞察卡片",
        "open_in_avelis": "在 Avelis 中檢視並即時重算",
        "restricted": "目前資料集受權限限制，請進入 Avelis 依本人權限檢視",
        "empty_data": "暫無符合條件的資料",
        "truncated": "已截斷",
        "explore_note": "含探索查詢（未經口徑審核）",
        "governed_note": "受治理口徑",
        "rows_unit": "列",
        "recompute_hint": "返回 Avelis 後將依讀者本人權限即時重算",
        "versions": "口徑版本",
        "datasets": "來源",
        "chart_summary": "圖表概覽",
        "compare_delta": "變化",
        "whatif_baseline": "敏感性推演基準",
        "progress": "進度",
    },
    "en": {
        "default_title": "Avelis Governed Insight",
        "open_in_avelis": "Open in Avelis to recompute",
        "restricted": "Dataset access is restricted; open in Avelis with your permissions",
        "empty_data": "No matching records",
        "truncated": "truncated",
        "explore_note": "includes exploratory query",
        "governed_note": "governed metrics",
        "rows_unit": "rows",
        "recompute_hint": "Opening in Avelis recomputes live under the viewer's permissions",
        "versions": "versions",
        "datasets": "sources",
        "chart_summary": "Chart summary",
        "compare_delta": "delta",
        "whatif_baseline": "What-if baseline",
        "progress": "progress",
    },
}


def _lbl(locale: str, key: str) -> str:
    bucket = _LABELS.get(locale) or _LABELS["zh-CN"]
    return bucket.get(key) or _LABELS["zh-CN"][key]


def build_safe_callback_url(public_url: str | None, callback_path: str | None) -> str | None:
    """构建并严格校验站内回跳 URL；拒绝任意外链、危险协议、用户信息与路径穿越。"""
    if not callback_path:
        return None
    raw_path = callback_path.strip()
    if not raw_path or any(ord(c) <= 32 or ord(c) == 127 for c in raw_path) or "\\" in raw_path:
        raise ValueError("回跳路径包含非法控制字符或反斜杠")
    if _DANGEROUS_SCHEME_RE.match(raw_path):
        raise ValueError("回跳路径禁止使用危险协议")
    parsed_path = urlsplit(raw_path)
    if parsed_path.scheme or parsed_path.netloc or raw_path.startswith("//"):
        raise ValueError("回跳路径必须为站内相对路径，禁止外部 URL")
    if not parsed_path.path.startswith("/"):
        raise ValueError("回跳路径必须以 '/' 开头")
    segments = [seg for seg in parsed_path.path.split("/") if seg]
    if any(seg in {".", ".."} for seg in segments):
        raise ValueError("回跳路径禁止包含路径穿越段")
    normalized_path = "/" + "/".join(segments)
    if not any(
        normalized_path == prefix or normalized_path.startswith(prefix + "/") for prefix in _ALLOWED_CALLBACK_PREFIXES
    ):
        raise ValueError(f"回跳路径不在站内白名单内：{normalized_path}")

    if not public_url:
        return None

    base = public_url.strip()
    if not base or any(ord(c) <= 32 or ord(c) == 127 for c in base) or "\\" in base:
        raise ValueError("public_url 包含非法字符")
    if _DANGEROUS_SCHEME_RE.match(base):
        raise ValueError("public_url 禁止使用危险协议")
    parsed_base = urlsplit(base)
    if parsed_base.scheme.lower() not in {"http", "https"} or not parsed_base.hostname:
        raise ValueError("public_url 必须是有效的 http/https 地址")
    if parsed_base.username is not None or parsed_base.password is not None:
        raise ValueError("public_url 禁止包含凭据信息")
    base_prefix = parsed_base.path.rstrip("/")
    full_path = f"{base_prefix}{normalized_path}"
    return urlunsplit(
        (parsed_base.scheme.lower(), parsed_base.netloc, full_path, parsed_path.query, parsed_path.fragment)
    )


@dataclass(slots=True)
class KpiEntry:
    label: str
    value: str
    delta: str | None = None
    tone: str = "neutral"
    dataset_ref: str | None = None


@dataclass(slots=True)
class TableSection:
    title: str
    headers: list[str]
    rows: list[list[str]]
    truncated: bool = False
    restricted: bool = False
    dataset_ref: str | None = None


@dataclass(slots=True)
class BarEntry:
    label: str
    value: str
    ratio: float


@dataclass(slots=True)
class BarSection:
    title: str
    items: list[BarEntry]
    truncated: bool = False
    restricted: bool = False
    dataset_ref: str | None = None


@dataclass(slots=True)
class CalloutEntry:
    title: str | None
    text: str
    tone: str = "info"


@dataclass(slots=True)
class ProvenanceSummary:
    dataset_refs: list[str] = field(default_factory=list)
    metric_version_ids: list[str] = field(default_factory=list)
    total_rows: int = 0
    truncated: bool = False
    has_explore: bool = False
    restricted_refs: list[str] = field(default_factory=list)


@dataclass(slots=True)
class SurfaceDigest:
    title: str
    tone: str
    summaries: list[str]
    callouts: list[CalloutEntry]
    kpis: list[KpiEntry]
    bars: list[BarSection]
    tables: list[TableSection]
    provenance: ProvenanceSummary


@dataclass(slots=True)
class CompiledCard:
    platform: Platform
    payload: dict[str, Any]
    title: str
    watermark: str
    callback_url: str | None = None
    truncated: bool = False
    dataset_refs: list[str] = field(default_factory=list)
    metric_version_ids: list[str] = field(default_factory=list)


def normalize_datasets(datasets: dict[str, dict[str, Any]] | list[dict[str, Any]] | None) -> dict[str, dict[str, Any]]:
    """将字典或列表形式的数据集统一为 `{ref: dataset_dict}`。"""
    if not datasets:
        return {}
    if isinstance(datasets, dict):
        return {str(k): dict(v) for k, v in datasets.items() if isinstance(v, dict)}
    out: dict[str, dict[str, Any]] = {}
    for idx, item in enumerate(datasets, start=1):
        if not isinstance(item, dict):
            continue
        ref = str(item.get("ref") or f"D{item.get('seq', idx)}")
        out[ref] = dict(item)
    return out


def parse_surface_messages(
    messages: list[dict[str, Any]] | None,
    provenance: dict[str, dict[str, Any]] | None = None,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], dict[str, Any]]:
    """合并 A2UI v1.0 消息流，返回 `(nodes_by_id, merged_provenance, data_model)`。"""
    nodes: dict[str, dict[str, Any]] = {}
    merged_prov: dict[str, dict[str, Any]] = {}
    data_model: dict[str, Any] = {}

    for msg in messages or []:
        if not isinstance(msg, dict):
            continue
        for envelope_key in ("createSurface", "updateComponents"):
            env = msg.get(envelope_key)
            if isinstance(env, dict) and isinstance(env.get("components"), list):
                for raw in env["components"]:
                    if not isinstance(raw, dict):
                        continue
                    nid = raw.get("id")
                    if not isinstance(nid, str) or not nid:
                        continue
                    clean = {k: v for k, v in raw.items() if k not in _FORBIDDEN_INLINE_KEYS}
                    nodes[nid] = clean
                    if len(nodes) >= _MAX_NODES:
                        break
        dm = msg.get("updateDataModel")
        if isinstance(dm, dict) and isinstance(dm.get("value"), dict):
            val = dm["value"]
            if isinstance(val.get("provenance"), dict):
                for k, v in val["provenance"].items():
                    if isinstance(v, dict):
                        merged_prov[str(k)] = dict(v)
            for k, v in val.items():
                if k != "provenance":
                    data_model[str(k)] = v

    if provenance:
        for k, v in provenance.items():
            if isinstance(v, dict):
                merged_prov[str(k)] = dict(v)

    return nodes, merged_prov, data_model


def walk_surface_nodes(nodes: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """从 `root` 出发做有界 DFS，防环防重复；无 `root` 时按注册顺序遍历。"""
    ordered: list[dict[str, Any]] = []
    seen: set[str] = set()

    def visit(nid: str, depth: int) -> None:
        if depth > _MAX_DEPTH or nid in seen or nid not in nodes:
            return
        seen.add(nid)
        node = nodes[nid]
        ordered.append(node)
        children = node.get("children")
        if isinstance(children, list):
            for cid in children:
                if isinstance(cid, str):
                    visit(cid, depth + 1)
        tabs = node.get("tabs")
        if isinstance(tabs, list):
            for tab in tabs:
                if isinstance(tab, dict) and isinstance(tab.get("child"), str):
                    visit(tab["child"], depth + 1)

    if "root" in nodes:
        visit("root", 0)
    else:
        for nid in list(nodes.keys()):
            visit(nid, 0)
    return ordered


def _is_number(val: Any) -> bool:
    if isinstance(val, bool) or val is None:
        return False
    if isinstance(val, (int, float)):
        return math.isfinite(val)
    return False


def format_cell(val: Any) -> str:
    if val is None:
        return "—"
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, int):
        return f"{val:,}"
    if isinstance(val, float):
        if not math.isfinite(val):
            return "—"
        if abs(val) >= 1000 and val.is_integer():
            return f"{int(val):,}"
        if abs(val) >= 100:
            return f"{val:,.2f}".rstrip("0").rstrip(".")
        return f"{val:,.4f}".rstrip("0").rstrip(".")
    return str(val)


def _column_label(dataset: dict[str, Any], col: str) -> str:
    labels = dataset.get("column_labels")
    if isinstance(labels, dict) and isinstance(labels.get(col), str) and labels[col].strip():
        return labels[col].strip()
    meta = dataset.get("meta")
    if isinstance(meta, dict):
        docs = meta.get("column_docs")
        if isinstance(docs, dict):
            entry = docs.get(col)
            if isinstance(entry, dict) and isinstance(entry.get("comment"), str) and entry["comment"].strip():
                return entry["comment"].strip()
    return col


def _pick_columns(dataset: dict[str, Any]) -> tuple[list[str], list[str], list[str]]:
    """返回 `(dimension_cols, measure_cols, all_cols)`。"""
    cols = [str(c) for c in (dataset.get("columns") or [])]
    rows = dataset.get("rows") or []
    roles = dataset.get("column_roles") if isinstance(dataset.get("column_roles"), dict) else {}
    dims: list[str] = []
    measures: list[str] = []
    for idx, col in enumerate(cols):
        role_info = roles.get(col)
        role = role_info.get("role") if isinstance(role_info, dict) else role_info
        if role in {"dimension", "time"}:
            dims.append(col)
        elif role == "measure":
            measures.append(col)
        elif rows:
            sample = next(
                (r[idx] for r in rows if isinstance(r, (list, tuple)) and idx < len(r) and r[idx] is not None), None
            )
            if _is_number(sample):
                measures.append(col)
            else:
                dims.append(col)
        else:
            dims.append(col)
    return dims, measures, cols


def _dataset_rows_as_lists(dataset: dict[str, Any]) -> tuple[list[str], list[list[Any]]]:
    cols = [str(c) for c in (dataset.get("columns") or [])]
    raw_rows = dataset.get("rows") or []
    rows: list[list[Any]] = []
    for r in raw_rows:
        if isinstance(r, (list, tuple)):
            rows.append(list(r))
        elif isinstance(r, dict):
            rows.append([r.get(c) for c in cols])
    return cols, rows


def _extract_kpis_from_dataset(
    node: dict[str, Any],
    dataset: dict[str, Any],
    ref: str,
    locale: str,
) -> list[KpiEntry]:
    if dataset.get("restricted"):
        return [
            KpiEntry(label=node.get("title") or ref, value=_lbl(locale, "restricted"), tone="warn", dataset_ref=ref)
        ]
    cols, rows = _dataset_rows_as_lists(dataset)
    if not rows or not cols:
        return [
            KpiEntry(label=node.get("title") or ref, value=_lbl(locale, "empty_data"), tone="neutral", dataset_ref=ref)
        ]

    row_idx = int(node.get("row_index") or 0)
    row = rows[row_idx] if 0 <= row_idx < len(rows) else rows[0]
    dims, measures, _ = _pick_columns(dataset)
    target_cols = [c for c in (node.get("columns_filter") or []) if c in cols]
    if not target_cols:
        if node.get("measure") and node["measure"] in cols:
            target_cols = [node["measure"]]
        elif measures:
            target_cols = measures[:4]
        else:
            target_cols = cols[:4]

    entries: list[KpiEntry] = []
    for col in target_cols[:4]:
        idx = cols.index(col)
        val = row[idx] if idx < len(row) else None
        entries.append(
            KpiEntry(
                label=_column_label(dataset, col),
                value=format_cell(val),
                dataset_ref=ref,
            )
        )
    if not entries and dims:
        idx = cols.index(dims[0])
        entries.append(KpiEntry(label=_column_label(dataset, dims[0]), value=format_cell(row[idx]), dataset_ref=ref))
    return entries


def _extract_bar_section(
    node: dict[str, Any],
    dataset: dict[str, Any],
    ref: str,
    locale: str,
    truncated: bool,
) -> BarSection:
    title = str(node.get("title") or dataset.get("title") or ref)
    if dataset.get("restricted"):
        return BarSection(title=title, items=[], restricted=True, dataset_ref=ref)
    cols, rows = _dataset_rows_as_lists(dataset)
    if not rows or not cols:
        return BarSection(title=title, items=[], truncated=truncated, dataset_ref=ref)

    dims, measures, _ = _pick_columns(dataset)
    dim_col = node.get("dimension") if node.get("dimension") in cols else (dims[0] if dims else cols[0])
    val_col = node.get("measure") if node.get("measure") in cols else (measures[0] if measures else cols[-1])
    dim_idx = cols.index(dim_col)
    val_idx = cols.index(val_col)
    limit = min(int(node.get("limit") or 5), 10)
    reverse = node.get("order") != "asc"

    pairs: list[tuple[str, float | None, Any]] = []
    for r in rows:
        label = format_cell(r[dim_idx] if dim_idx < len(r) else None)
        raw_v = r[val_idx] if val_idx < len(r) else None
        num_v = float(raw_v) if _is_number(raw_v) else None
        pairs.append((label, num_v, raw_v))

    if any(p[1] is not None for p in pairs):
        pairs.sort(key=lambda p: (p[1] is None, -(p[1] or 0.0) if reverse else (p[1] or 0.0)))

    top = pairs[:limit]
    max_abs = max((abs(p[1]) for p in top if p[1] is not None), default=0.0)
    explicit_max = node.get("max_value")
    denom = float(explicit_max) if _is_number(explicit_max) and float(explicit_max) > 0 else max_abs
    items = [
        BarEntry(
            label=lbl,
            value=format_cell(raw_v),
            ratio=max(0.0, min(1.0, (abs(num_v) / denom) if (num_v is not None and denom > 0) else 0.0)),
        )
        for lbl, num_v, raw_v in top
    ]
    return BarSection(title=title, items=items, truncated=truncated or len(rows) > limit, dataset_ref=ref)


def _extract_table_section(
    node: dict[str, Any],
    dataset: dict[str, Any],
    ref: str,
    truncated: bool,
    *,
    max_rows: int = 6,
    max_cols: int = 5,
) -> TableSection:
    title = str(node.get("title") or dataset.get("title") or ref)
    if dataset.get("restricted"):
        return TableSection(title=title, headers=[], rows=[], restricted=True, dataset_ref=ref)
    cols, rows = _dataset_rows_as_lists(dataset)
    if not cols:
        return TableSection(title=title, headers=[], rows=[], truncated=truncated, dataset_ref=ref)

    selected_cols = [c for c in (node.get("columns_filter") or []) if c in cols] or cols
    selected_cols = selected_cols[:max_cols]
    col_indices = [cols.index(c) for c in selected_cols]
    headers = [_column_label(dataset, c) for c in selected_cols]
    limit = min(int(node.get("limit") or max_rows), max_rows)
    formatted_rows = [[format_cell(r[i] if i < len(r) else None) for i in col_indices] for r in rows[:limit]]
    return TableSection(
        title=title,
        headers=headers,
        rows=formatted_rows,
        truncated=truncated or len(rows) > limit,
        dataset_ref=ref,
    )


def _collect_provenance(
    ordered_nodes: list[dict[str, Any]],
    datasets_map: dict[str, dict[str, Any]],
    prov_map: dict[str, dict[str, Any]],
) -> ProvenanceSummary:
    summary = ProvenanceSummary()
    refs_seen: set[str] = set()
    versions_seen: set[str] = set()
    restricted_seen: set[str] = set()

    def register_ref(ref: str, prov_entry: dict[str, Any] | None = None) -> None:
        if ref not in refs_seen:
            refs_seen.add(ref)
            summary.dataset_refs.append(ref)
        ds = datasets_map.get(ref) or {}
        meta = ds.get("meta") if isinstance(ds.get("meta"), dict) else {}
        if ds.get("restricted"):
            if ref not in restricted_seen:
                restricted_seen.add(ref)
                summary.restricted_refs.append(ref)
            return
        row_count = int((prov_entry or {}).get("row_count") or len(ds.get("rows") or []))
        summary.total_rows += row_count
        if (prov_entry or {}).get("truncated") or ds.get("truncated"):
            summary.truncated = True
        kind = str((prov_entry or {}).get("kind") or ds.get("kind") or "governed")
        if kind == "explore":
            summary.has_explore = True
        for vid in (
            *((prov_entry or {}).get("metric_version_ids") or []),
            *(ds.get("metric_version_ids") or []),
            *(meta.get("metric_version_ids") or []),
        ):
            sv = str(vid)
            if sv and sv not in versions_seen:
                versions_seen.add(sv)
                summary.metric_version_ids.append(sv)

    for node in ordered_nodes:
        nid = str(node.get("id") or "")
        prov = prov_map.get(nid)
        ref = node.get("dataset") or (prov.get("dataset_ref") if isinstance(prov, dict) else None)
        if isinstance(ref, str) and ref:
            register_ref(ref, prov)

    if not summary.dataset_refs:
        for ref in datasets_map:
            register_ref(ref)

    return summary


def build_watermark(prov: ProvenanceSummary, locale: str = "zh-CN") -> str:
    parts: list[str] = []
    if prov.dataset_refs:
        parts.append(f"{_lbl(locale, 'datasets')}: {', '.join(prov.dataset_refs)}")
    if prov.metric_version_ids:
        parts.append(f"{_lbl(locale, 'versions')}: {', '.join(prov.metric_version_ids[:4])}")
    if prov.total_rows > 0:
        row_text = f"{prov.total_rows:,} {_lbl(locale, 'rows_unit')}"
        if prov.truncated:
            row_text += f" ({_lbl(locale, 'truncated')})"
        parts.append(row_text)
    elif prov.truncated:
        parts.append(_lbl(locale, "truncated"))
    parts.append(_lbl(locale, "explore_note") if prov.has_explore else _lbl(locale, "governed_note"))
    parts.append(_lbl(locale, "recompute_hint"))
    return " · ".join(parts)


def extract_surface_digest(
    messages: list[dict[str, Any]] | None,
    datasets: dict[str, dict[str, Any]] | list[dict[str, Any]] | None,
    provenance: dict[str, dict[str, Any]] | None = None,
    *,
    title: str | None = None,
    locale: str = "zh-CN",
) -> SurfaceDigest:
    """将 SurfaceV2 AST + 已授权数据集归约为平台无关的受治理卡片摘要。"""
    ds_map = normalize_datasets(datasets)
    nodes, prov_map, data_model = parse_surface_messages(messages, provenance)
    ordered = walk_surface_nodes(nodes)
    prov_summary = _collect_provenance(ordered, ds_map, prov_map)

    resolved_title = title
    tone = "info"
    summaries: list[str] = []
    callouts: list[CalloutEntry] = []
    kpis: list[KpiEntry] = []
    bars: list[BarSection] = []
    tables: list[TableSection] = []

    whatif_data = data_model.get("whatif") if isinstance(data_model.get("whatif"), dict) else {}

    for node in ordered:
        comp = str(node.get("component") or "")
        nid = str(node.get("id") or "")
        ref = node.get("dataset")
        if not ref and isinstance(prov_map.get(nid), dict):
            ref = prov_map[nid].get("dataset_ref")
        ds = ds_map.get(ref) if isinstance(ref, str) else None
        node_prov = prov_map.get(nid) or {}
        node_trunc = bool(node_prov.get("truncated") or (ds.get("truncated") if ds else False))

        if not resolved_title and node.get("title") and comp in {"Section", "Summary", "Grid"}:
            resolved_title = str(node["title"])

        if comp == "Summary":
            text = str(node.get("text") or "").strip()
            if text:
                summaries.append(text)
        elif comp == "Callout":
            text = str(node.get("text") or "").strip()
            ctone = str(node.get("tone") or "info")
            if ctone in {"bad", "warn"} and tone not in {"bad"}:
                tone = ctone
            if text:
                callouts.append(CalloutEntry(title=node.get("title"), text=text, tone=ctone))
        elif comp in {"KpiStrip", "StatGrid", "KeyValue"} and ds is not None and isinstance(ref, str):
            kpis.extend(_extract_kpis_from_dataset(node, ds, ref, locale))
        elif comp in {"BarList", "ProgressList"} and ds is not None and isinstance(ref, str):
            bars.append(_extract_bar_section(node, ds, ref, locale, node_trunc))
        elif (
            comp
            in {"DataTable", "CompareMatrix", "OperationView", "Timeline", "AttributionCard", "GovernanceImpactCard"}
            and ds is not None
            and isinstance(ref, str)
        ):
            tables.append(_extract_table_section(node, ds, ref, node_trunc))
        elif comp == "Chart" and ds is not None and isinstance(ref, str):
            dims, measures, _ = _pick_columns(ds)
            if dims and measures and not ds.get("restricted"):
                bars.append(
                    _extract_bar_section(
                        {**node, "title": node.get("title") or ds.get("title") or _lbl(locale, "chart_summary")},
                        ds,
                        ref,
                        locale,
                        node_trunc,
                    )
                )
            else:
                tables.append(_extract_table_section(node, ds, ref, node_trunc, max_rows=5))
        elif comp == "WhatIfSimulator" and ds is not None and isinstance(ref, str):
            proj = whatif_data.get(nid) if isinstance(whatif_data.get(nid), dict) else None
            if ds.get("restricted"):
                kpis.append(
                    KpiEntry(
                        label=node.get("title") or _lbl(locale, "whatif_baseline"),
                        value=_lbl(locale, "restricted"),
                        tone="warn",
                        dataset_ref=ref,
                    )
                )
            elif proj and isinstance(proj.get("controls"), list):
                for ctrl in proj["controls"][:4]:
                    if isinstance(ctrl, dict):
                        unit = f" {ctrl['unit']}" if ctrl.get("unit") else ""
                        kpis.append(
                            KpiEntry(
                                label=str(ctrl.get("label") or ctrl.get("key") or ""),
                                value=f"{format_cell(ctrl.get('baseline'))}{unit}",
                                dataset_ref=ref,
                            )
                        )
            else:
                kpis.extend(_extract_kpis_from_dataset(node, ds, ref, locale))

    if not resolved_title:
        resolved_title = next(
            (str(d.get("title")) for d in ds_map.values() if d.get("title")), _lbl(locale, "default_title")
        )

    return SurfaceDigest(
        title=resolved_title,
        tone=tone,
        summaries=summaries,
        callouts=callouts,
        kpis=kpis[:6],
        bars=bars[:3],
        tables=tables[:2],
        provenance=prov_summary,
    )


def _render_ascii_bar(ratio: float, width: int = 8) -> str:
    filled = max(0, min(width, round(ratio * width)))
    return "█" * filled + "░" * (width - filled)


def _digest_to_markdown(digest: SurfaceDigest, watermark: str, locale: str) -> str:
    lines: list[str] = [f"### {digest.title}"]
    for s in digest.summaries:
        lines.append(s)
    for c in digest.callouts:
        prefix = f"**{c.title}**: " if c.title else ""
        lines.append(f"> {prefix}{c.text}")
    if digest.kpis:
        lines.append("")
        for k in digest.kpis:
            delta = f" ({k.delta})" if k.delta else ""
            lines.append(f"- **{k.label}**: `{k.value}`{delta}")
    for section in digest.bars:
        lines.append(f"\n**{section.title}**")
        if section.restricted:
            lines.append(f"- {_lbl(locale, 'restricted')}")
        elif not section.items:
            lines.append(f"- {_lbl(locale, 'empty_data')}")
        else:
            for item in section.items:
                lines.append(f"- {item.label}: `{item.value}` `{_render_ascii_bar(item.ratio)}`")
    for tbl in digest.tables:
        lines.append(f"\n**{tbl.title}**")
        if tbl.restricted:
            lines.append(f"- {_lbl(locale, 'restricted')}")
        elif not tbl.rows:
            lines.append(f"- {_lbl(locale, 'empty_data')}")
        else:
            for row in tbl.rows:
                pairs = [f"{h}: {v}" for h, v in zip(tbl.headers, row, strict=False)]
                lines.append("- " + " | ".join(pairs))
    lines.append(f"\n---\n_{watermark}_")
    return "\n".join(lines)


def _compile_feishu(digest: SurfaceDigest, watermark: str, callback_url: str | None, locale: str) -> dict[str, Any]:
    template_map = {"bad": "red", "warn": "orange", "good": "green", "info": "indigo", "neutral": "grey"}
    elements: list[dict[str, Any]] = []

    for s in digest.summaries:
        elements.append({"tag": "markdown", "content": s})

    for c in digest.callouts:
        prefix = f"**{c.title}**\n" if c.title else ""
        elements.append({"tag": "markdown", "content": f"> {prefix}{c.text}"})

    if digest.kpis:
        columns = [
            {
                "tag": "column",
                "width": "weighted",
                "weight": 1,
                "elements": [
                    {
                        "tag": "markdown",
                        "content": f"<font color='grey'>{k.label}</font>\n**{k.value}**"
                        + (f" ({k.delta})" if k.delta else ""),
                    }
                ],
            }
            for k in digest.kpis[:4]
        ]
        elements.append({"tag": "column_set", "flex_mode": "bisect", "columns": columns})

    for section in digest.bars:
        if section.restricted:
            body = _lbl(locale, "restricted")
        elif not section.items:
            body = _lbl(locale, "empty_data")
        else:
            body = "\n".join(f"- **{it.label}**：`{it.value}` `{_render_ascii_bar(it.ratio)}`" for it in section.items)
        elements.append({"tag": "markdown", "content": f"**{section.title}**\n{body}"})

    for tbl in digest.tables:
        if tbl.restricted:
            elements.append({"tag": "markdown", "content": f"**{tbl.title}**\n{_lbl(locale, 'restricted')}"})
        elif not tbl.rows:
            elements.append({"tag": "markdown", "content": f"**{tbl.title}**\n{_lbl(locale, 'empty_data')}"})
        else:
            table_cols = [
                {"name": f"c{idx}", "display_name": header, "data_type": "text"}
                for idx, header in enumerate(tbl.headers)
            ]
            table_rows = [{f"c{idx}": val for idx, val in enumerate(r)} for r in tbl.rows]
            elements.append({"tag": "markdown", "content": f"**{tbl.title}**"})
            elements.append({"tag": "table", "page_size": len(table_rows), "columns": table_cols, "rows": table_rows})

    elements.append({"tag": "hr"})
    elements.append({"tag": "markdown", "content": f"<font color='grey'>{watermark}</font>"})

    if callback_url:
        elements.append(
            {
                "tag": "button",
                "text": {"tag": "plain_text", "content": _lbl(locale, "open_in_avelis")},
                "type": "primary",
                "behaviors": [{"type": "open_url", "default_url": callback_url}],
            }
        )

    return {
        "schema": "2.0",
        "config": {"wide_screen_mode": True, "enable_forward": True},
        "header": {
            "title": {"tag": "plain_text", "content": digest.title},
            "template": template_map.get(digest.tone, "indigo"),
        },
        "body": {"elements": elements},
    }


def _compile_dingtalk(digest: SurfaceDigest, watermark: str, callback_url: str | None, locale: str) -> dict[str, Any]:
    md = _digest_to_markdown(digest, watermark, locale)
    action_card: dict[str, Any] = {
        "title": digest.title,
        "text": md,
        "btnOrientation": "0",
    }
    if callback_url:
        action_card["btns"] = [{"title": _lbl(locale, "open_in_avelis"), "actionURL": callback_url}]
    return {
        "msgtype": "actionCard",
        "actionCard": action_card,
    }


def _compile_wecom(digest: SurfaceDigest, watermark: str, callback_url: str | None, locale: str) -> dict[str, Any]:
    horizontal: list[dict[str, str]] = []
    emphasis: dict[str, str] | None = None

    if digest.kpis:
        first = digest.kpis[0]
        emphasis = {"title": first.value[:30], "desc": first.label[:30]}
        for k in digest.kpis[1:6]:
            horizontal.append({"keyname": k.label[:20], "value": k.value[:30]})

    for section in digest.bars:
        if len(horizontal) >= 6:
            break
        if section.restricted:
            horizontal.append({"keyname": section.title[:20], "value": _lbl(locale, "restricted")[:30]})
        else:
            for item in section.items:
                if len(horizontal) >= 6:
                    break
                horizontal.append({"keyname": item.label[:20], "value": item.value[:30]})

    sub_parts = [*digest.summaries, *(c.text for c in digest.callouts)]
    sub_text = " ".join(sub_parts).strip()
    if not sub_text and digest.tables:
        first_tbl = digest.tables[0]
        if first_tbl.restricted:
            sub_text = _lbl(locale, "restricted")
        elif first_tbl.rows:
            sub_text = " / ".join(" | ".join(r) for r in first_tbl.rows[:2])
        else:
            sub_text = _lbl(locale, "empty_data")

    card: dict[str, Any] = {
        "card_type": "text_notice",
        "main_title": {
            "title": digest.title[:36],
            "desc": watermark[:120],
        },
        "sub_title_text": (sub_text or watermark)[:160],
        "horizontal_content_list": horizontal[:6],
        "quote_area": {
            "type": 0,
            "title": _lbl(locale, "governed_note")
            if not digest.provenance.has_explore
            else _lbl(locale, "explore_note"),
            "quote_text": watermark[:160],
        },
    }
    if emphasis:
        card["emphasis_content"] = emphasis
    if callback_url:
        card["jump_list"] = [{"type": 1, "url": callback_url, "title": _lbl(locale, "open_in_avelis")[:24]}]
        card["card_action"] = {"type": 1, "url": callback_url}
    else:
        card["card_action"] = {"type": 0}

    return {
        "msgtype": "template_card",
        "template_card": card,
    }


def _compile_slack(digest: SurfaceDigest, watermark: str, callback_url: str | None, locale: str) -> dict[str, Any]:
    blocks: list[dict[str, Any]] = [
        {"type": "header", "text": {"type": "plain_text", "text": digest.title[:150], "emoji": True}},
    ]
    for s in digest.summaries:
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": s}})
    for c in digest.callouts:
        prefix = f"*{c.title}*\n" if c.title else ""
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": f"> {prefix}{c.text}"}})

    if digest.kpis:
        fields = [
            {"type": "mrkdwn", "text": f"*{k.label}*\n`{k.value}`" + (f" ({k.delta})" if k.delta else "")}
            for k in digest.kpis[:6]
        ]
        blocks.append({"type": "section", "fields": fields})

    for section in digest.bars:
        if section.restricted:
            body = _lbl(locale, "restricted")
        elif not section.items:
            body = _lbl(locale, "empty_data")
        else:
            body = "\n".join(f"• *{it.label}*: `{it.value}` `{_render_ascii_bar(it.ratio)}`" for it in section.items)
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": f"*{section.title}*\n{body}"}})

    for tbl in digest.tables:
        if tbl.restricted:
            body = _lbl(locale, "restricted")
        elif not tbl.rows:
            body = _lbl(locale, "empty_data")
        else:
            body = "\n".join(
                "• " + " | ".join(f"{h}: {v}" for h, v in zip(tbl.headers, r, strict=False)) for r in tbl.rows
            )
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": f"*{tbl.title}*\n{body}"}})

    blocks.append({"type": "divider"})
    blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": watermark}]})

    if callback_url:
        blocks.append(
            {
                "type": "actions",
                "elements": [
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": _lbl(locale, "open_in_avelis")[:75], "emoji": True},
                        "url": callback_url,
                        "style": "primary",
                        "action_id": "avelis_open_governed_view",
                    }
                ],
            }
        )

    return {"text": digest.title, "blocks": blocks}


def _compile_teams(digest: SurfaceDigest, watermark: str, callback_url: str | None, locale: str) -> dict[str, Any]:
    style_map = {"bad": "attention", "warn": "warning", "good": "good", "info": "accent", "neutral": "default"}
    body: list[dict[str, Any]] = [
        {"type": "TextBlock", "text": digest.title, "size": "Large", "weight": "Bolder", "wrap": True},
    ]
    for s in digest.summaries:
        body.append({"type": "TextBlock", "text": s, "wrap": True, "spacing": "Small"})
    for c in digest.callouts:
        items = []
        if c.title:
            items.append({"type": "TextBlock", "text": c.title, "weight": "Bolder", "wrap": True})
        items.append({"type": "TextBlock", "text": c.text, "wrap": True})
        body.append({"type": "Container", "style": style_map.get(c.tone, "emphasis"), "items": items})

    if digest.kpis:
        cols = [
            {
                "type": "Column",
                "width": "stretch",
                "items": [
                    {"type": "TextBlock", "text": k.label, "isSubtle": True, "size": "Small", "wrap": True},
                    {"type": "TextBlock", "text": k.value, "size": "Medium", "weight": "Bolder", "wrap": True},
                ],
            }
            for k in digest.kpis[:4]
        ]
        body.append({"type": "ColumnSet", "columns": cols, "separator": True})

    for section in digest.bars:
        body.append({"type": "TextBlock", "text": section.title, "weight": "Bolder", "spacing": "Medium", "wrap": True})
        if section.restricted:
            body.append({"type": "TextBlock", "text": _lbl(locale, "restricted"), "isSubtle": True, "wrap": True})
        elif not section.items:
            body.append({"type": "TextBlock", "text": _lbl(locale, "empty_data"), "isSubtle": True, "wrap": True})
        else:
            body.append(
                {
                    "type": "FactSet",
                    "facts": [
                        {"title": it.label, "value": f"{it.value} {_render_ascii_bar(it.ratio)}"}
                        for it in section.items
                    ],
                }
            )

    for tbl in digest.tables:
        body.append({"type": "TextBlock", "text": tbl.title, "weight": "Bolder", "spacing": "Medium", "wrap": True})
        if tbl.restricted:
            body.append({"type": "TextBlock", "text": _lbl(locale, "restricted"), "isSubtle": True, "wrap": True})
        elif not tbl.rows:
            body.append({"type": "TextBlock", "text": _lbl(locale, "empty_data"), "isSubtle": True, "wrap": True})
        else:
            body.append(
                {
                    "type": "FactSet",
                    "facts": [
                        {
                            "title": r[0] if r else "—",
                            "value": " | ".join(f"{h}: {v}" for h, v in zip(tbl.headers[1:], r[1:], strict=False))
                            or (r[0] if r else "—"),
                        }
                        for r in tbl.rows
                    ],
                }
            )

    body.append(
        {
            "type": "TextBlock",
            "text": watermark,
            "isSubtle": True,
            "size": "Small",
            "wrap": True,
            "separator": True,
        }
    )

    card: dict[str, Any] = {
        "type": "AdaptiveCard",
        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
        "version": "1.5",
        "body": body,
    }
    if callback_url:
        card["actions"] = [{"type": "Action.OpenUrl", "title": _lbl(locale, "open_in_avelis"), "url": callback_url}]
    return card


_COMPILERS = {
    "feishu": _compile_feishu,
    "dingtalk": _compile_dingtalk,
    "wecom": _compile_wecom,
    "slack": _compile_slack,
    "teams": _compile_teams,
}


def compile_surface_card(
    platform: Platform,
    messages: list[dict[str, Any]] | None,
    datasets: dict[str, dict[str, Any]] | list[dict[str, Any]] | None,
    provenance: dict[str, dict[str, Any]] | None = None,
    *,
    title: str | None = None,
    public_url: str | None = None,
    callback_path: str | None = None,
    locale: str = "zh-CN",
) -> CompiledCard:
    """将 `avelis:ui:v2` Surface AST + 已授权数据集编译为目标企业 IM 平台原生卡片。"""
    if platform not in _COMPILERS:
        raise ValueError(f"不支持的企业触达平台：{platform}")
    safe_url = build_safe_callback_url(public_url, callback_path)
    digest = extract_surface_digest(messages, datasets, provenance, title=title, locale=locale)
    watermark = build_watermark(digest.provenance, locale=locale)
    payload = _COMPILERS[platform](digest, watermark, safe_url, locale)
    return CompiledCard(
        platform=platform,
        payload=payload,
        title=digest.title,
        watermark=watermark,
        callback_url=safe_url,
        truncated=digest.provenance.truncated,
        dataset_refs=list(digest.provenance.dataset_refs),
        metric_version_ids=list(digest.provenance.metric_version_ids),
    )
