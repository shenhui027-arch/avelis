"""MCP Apps 跨宿主交互 UI 资源与受治理 Surface 投影器（SEP-1865 / modelcontextprotocol/ext-apps）。

职责边界：
- 仅暴露只读 `ui://avelis/*` HTML 资源，带严格 CSP 元数据（禁止外部脚本、外部连接、嵌套 frame 与任意外链）。
- 所有业务数据必须经过既有治理与权限过滤（OAuth Scope、域权限、行级安全、列脱敏与 `send_results` 外发开关），
  严禁内联编造数字或泄露受限数据集行。
- 保留原工具返回文本/JSON 100% 向下兼容，仅在 `apps_enabled` 时附加 `_meta.ui` 与 `_meta.avelis` 结构化载荷。
"""

from __future__ import annotations

import html
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mcp.server.mcpserver.utilities.func_metadata import _convert_to_content
from mcp.types import CallToolResult
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from avelis import modelcfg
from avelis.analysis import service as analysis_service
from avelis.analysis.genui_ops import validate_surface_text_safety
from avelis.analysis.ui import (
    CATALOG_V2,
    FORBIDDEN_INLINE_DATA_KEYS,
    V2_DATA_COMPONENTS,
    ProvenanceBinding,
)
from avelis.governance.errors import GovernanceError
from avelis.models import User

MCP_APP_MIME_TYPE = "text/html;profile=mcp-app"
MCP_APPS_VERSION = "1.13.0"

URI_METRIC_ANSWER = "ui://avelis/metric-answer"
URI_ANALYSIS_SURFACE = "ui://avelis/analysis-surface"
URI_LINEAGE_EXPLORER = "ui://avelis/lineage-explorer"

STATIC_BUNDLE_PATH = Path(__file__).resolve().parent / "static" / "mcp-app.html"

MAX_SNAPSHOT_ROWS = 200
MAX_LINEAGE_NODES = 200
MAX_LINEAGE_EDGES = 400
MAX_APP_PAYLOAD_BYTES = 512 * 1024

STRICT_CSP: dict[str, list[str]] = {
    "connectDomains": [],
    "resourceDomains": [],
    "frameDomains": [],
    "baseUriDomains": [],
}

_DATASET_WHITELIST_KEYS = (
    "columns",
    "rows",
    "row_count",
    "truncated",
    "column_roles",
    "units",
    "polarity",
    "charts",
    "insights",
    "time_aggregations",
    "share_labels",
    "column_docs",
)


@dataclass(frozen=True)
class McpAppResourceSpec:
    uri: str
    name: str
    title: str
    description: str
    view: str
    tool_name: str
    required_scope: str
    mode: str
    prefers_border: bool = True


APP_RESOURCES: tuple[McpAppResourceSpec, ...] = (
    McpAppResourceSpec(
        uri=URI_METRIC_ANSWER,
        name="avelis-metric-answer",
        title="Avelis Governed Metric Answer",
        description="受治理指标问数交互视图：图表、KPI、明细表与口径溯源（只读、零外链）。",
        view="metric-answer",
        tool_name="ask_metric",
        required_scope="ask:execute",
        mode="context",
    ),
    McpAppResourceSpec(
        uri=URI_ANALYSIS_SURFACE,
        name="avelis-analysis-surface",
        title="Avelis Governed Analysis Surface",
        description="受治理分析画布交互视图：多数据集图表、表格、假设推演、探索操作与确认交互（只读、零外链）。",
        view="analysis-surface",
        tool_name="get_analysis",
        required_scope="analysis:run",
        mode="delegation",
    ),
    McpAppResourceSpec(
        uri=URI_LINEAGE_EXPLORER,
        name="avelis-lineage-explorer",
        title="Avelis Governed Lineage Explorer",
        description="受治理数据血缘交互浏览器：上下游资产与字段级血缘拓扑（只读、零外链）。",
        view="lineage-explorer",
        tool_name="lineage_neighbors",
        required_scope="lineage:read",
        mode="context",
    ),
)

RESOURCES_BY_URI: dict[str, McpAppResourceSpec] = {spec.uri: spec for spec in APP_RESOURCES}
TOOL_UI_RESOURCES: dict[str, str] = {spec.tool_name: spec.uri for spec in APP_RESOURCES}
RESOURCE_SCOPES: dict[str, str] = {spec.uri: spec.required_scope for spec in APP_RESOURCES}


def resource_meta(*, prefers_border: bool = True) -> dict[str, Any]:
    """生成带严格 CSP 声明的资源 `_meta.ui`（禁止外部脚本、外部网络与任意外链）。"""
    return {
        "ui": {
            "csp": {key: list(domains) for key, domains in STRICT_CSP.items()},
            "prefersBorder": prefers_border,
        }
    }


def tool_ui_meta(tool_name: str, *, visibility: tuple[str, ...] = ("model", "app")) -> dict[str, Any] | None:
    """为支持 MCP Apps 的工具生成 `_meta.ui = {"resourceUri": ..., "visibility": [...]}`。"""
    uri = TOOL_UI_RESOURCES.get(tool_name)
    if uri is None:
        return None
    return {
        "ui": {
            "resourceUri": uri,
            "visibility": list(visibility),
        }
    }


def _safe_text(value: Any, *, max_length: int = 1200) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or not validate_surface_text_safety(text):
        return None
    return text[:max_length]


def _sanitize_dataset_snapshot(raw: dict[str, Any], *, max_rows: int = MAX_SNAPSHOT_ROWS) -> dict[str, Any]:
    """仅投影白名单展示字段并施加行数上限；不引入任何原始未授权字段。"""
    snapshot: dict[str, Any] = {}
    for key in _DATASET_WHITELIST_KEYS:
        if key not in raw or raw[key] is None:
            continue
        if key == "rows" and isinstance(raw["rows"], list):
            rows = raw["rows"][:max_rows]
            snapshot["rows"] = rows
        else:
            snapshot[key] = raw[key]
    rows_out = snapshot.get("rows")
    if isinstance(rows_out, list):
        raw_rows = raw.get("rows") if isinstance(raw.get("rows"), list) else rows_out
        snapshot["row_count"] = len(rows_out)
        snapshot["truncated"] = bool(raw.get("truncated") or len(raw_rows) > len(rows_out))
    return snapshot


def _enforce_payload_budget(payload: dict[str, Any], *, max_bytes: int = MAX_APP_PAYLOAD_BYTES) -> dict[str, Any]:
    """保证 `_meta.avelis` 体积严格受控（远低于宿主 1 MiB CallToolResult 上限）。"""
    encoded = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
    if len(encoded) <= max_bytes:
        return payload
    datasets = payload.get("datasets")
    if isinstance(datasets, dict) and datasets:
        for cap in (100, 50, 20, 5, 0):
            for ds in datasets.values():
                if isinstance(ds, dict) and isinstance(ds.get("rows"), list) and len(ds["rows"]) > cap:
                    ds["rows"] = ds["rows"][:cap]
                    ds["row_count"] = len(ds["rows"])
                    ds["truncated"] = True
            encoded = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
            if len(encoded) <= max_bytes:
                return payload
    if isinstance(payload.get("report_markdown"), str) and len(payload["report_markdown"]) > 16_000:
        payload["report_markdown"] = payload["report_markdown"][:16_000]
    return payload


def _build_dataset_surface(
    surface_id: str,
    datasets: dict[str, dict[str, Any]],
    provenance_meta: dict[str, dict[str, Any]],
    *,
    title: str | None = None,
    summary_text: str | None = None,
    callout_text: str | None = None,
    callout_tone: str = "info",
) -> list[dict[str, Any]]:
    """从已授权数据集快照生成零内联数字的 `avelis:ui:v2` Surface 消息列表。"""
    nodes: list[dict[str, Any]] = []
    root_children: list[str] = []
    provenance: dict[str, dict[str, Any]] = {}

    if summary_text or title:
        summary_node: dict[str, Any] = {"id": "summary", "component": "Summary"}
        if title:
            summary_node["title"] = title
        if summary_text:
            summary_node["text"] = summary_text
        nodes.append(summary_node)
        root_children.append("summary")

    if callout_text:
        nodes.append(
            {
                "id": "notice",
                "component": "Callout",
                "tone": callout_tone if callout_tone in ("info", "good", "warn", "bad", "neutral") else "info",
                "text": callout_text,
            }
        )
        root_children.append("notice")

    for ref, ds in datasets.items():
        charts = ds.get("charts") if isinstance(ds.get("charts"), list) else []
        rows = ds.get("rows") if isinstance(ds.get("rows"), list) else []
        columns = ds.get("columns") if isinstance(ds.get("columns"), list) else []
        pmeta = provenance_meta.get(ref) or {}
        ds_title = _safe_text(pmeta.get("title"), max_length=180)
        base_prov = ProvenanceBinding(
            dataset_ref=ref,
            metric_version_ids=[str(v) for v in (pmeta.get("metric_version_ids") or []) if v],
            kind=str(pmeta.get("kind") or "governed"),
            truncated=bool(ds.get("truncated")),
            denominator_ok=bool(pmeta.get("denominator_ok", True)),
            row_count=len(rows),
            title=ds_title,
            window=dict(pmeta.get("window") or {}) if isinstance(pmeta.get("window"), dict) else {},
        ).model_dump()

        has_kpi = any(isinstance(c, dict) and c.get("kind") == "kpi" for c in charts)
        non_kpi_charts = [c for c in charts if isinstance(c, dict) and c.get("kind") and c.get("kind") != "kpi"]

        if has_kpi or (len(rows) == 1 and columns):
            nid = f"kpi_{ref}"
            node: dict[str, Any] = {"id": nid, "component": "KpiStrip", "dataset": ref}
            if ds_title:
                node["title"] = ds_title
            nodes.append(node)
            root_children.append(nid)
            provenance[nid] = base_prov

        if non_kpi_charts:
            first_kind = str(non_kpi_charts[0]["kind"])
            nid = f"chart_{ref}"
            node = {"id": nid, "component": "Chart", "dataset": ref, "kind": first_kind}
            if ds_title:
                node["title"] = ds_title
            nodes.append(node)
            root_children.append(nid)
            provenance[nid] = base_prov

        if columns:
            nid = f"table_{ref}"
            node = {"id": nid, "component": "DataTable", "dataset": ref}
            if ds_title:
                node["title"] = ds_title
            nodes.append(node)
            root_children.append(nid)
            provenance[nid] = base_prov

    if not root_children:
        nodes.append({"id": "empty", "component": "Callout", "tone": "neutral", "text": "暂无可展示的受治理数据。"})
        root_children.append("empty")

    root = {"id": "root", "component": "Grid", "columns": 1, "children": root_children}
    messages: list[dict[str, Any]] = [
        {
            "version": "1.0",
            "createSurface": {
                "surfaceId": surface_id,
                "catalogId": CATALOG_V2,
                "components": [root, *nodes],
            },
        }
    ]
    if provenance:
        messages.append(
            {
                "version": "1.0",
                "updateDataModel": {
                    "surfaceId": surface_id,
                    "value": {"provenance": provenance},
                },
            }
        )
    return messages


def _sanitize_v2_messages(
    messages: Any,
    authorized_refs: set[str],
) -> list[dict[str, Any]] | None:
    """二次校验已有 `avelis:ui:v2` Surface：严禁引用受限数据集或携带内联数字字段。"""
    if not isinstance(messages, list) or not messages:
        return None
    has_v2_create = False
    cleaned_messages: list[dict[str, Any]] = []
    for raw in messages:
        if not isinstance(raw, dict):
            continue
        msg = dict(raw)
        create = msg.get("createSurface")
        if isinstance(create, dict):
            if create.get("catalogId") != CATALOG_V2:
                return None
            has_v2_create = True
            comps = create.get("components")
            if not isinstance(comps, list) or not comps:
                return None
            clean_comps: list[dict[str, Any]] = []
            for comp in comps:
                if not isinstance(comp, dict):
                    return None
                kind = comp.get("component")
                node = dict(comp)
                if kind in V2_DATA_COMPONENTS:
                    if FORBIDDEN_INLINE_DATA_KEYS & set(node.keys()):
                        return None
                    ref = node.get("dataset")
                    if not isinstance(ref, str) or ref not in authorized_refs:
                        return None
                clean_comps.append(node)
            msg["createSurface"] = {**create, "components": clean_comps}
        update = msg.get("updateComponents")
        if isinstance(update, dict) and isinstance(update.get("components"), list):
            clean_comps = []
            for comp in update["components"]:
                if not isinstance(comp, dict):
                    return None
                kind = comp.get("component")
                node = dict(comp)
                if kind in V2_DATA_COMPONENTS:
                    if FORBIDDEN_INLINE_DATA_KEYS & set(node.keys()):
                        return None
                    ref = node.get("dataset")
                    if not isinstance(ref, str) or ref not in authorized_refs:
                        return None
                clean_comps.append(node)
            msg["updateComponents"] = {**update, "components": clean_comps}
        data_update = msg.get("updateDataModel")
        if isinstance(data_update, dict) and isinstance(data_update.get("value"), dict):
            val = dict(data_update["value"])
            if isinstance(val.get("provenance"), dict):
                val["provenance"] = {
                    k: v
                    for k, v in val["provenance"].items()
                    if isinstance(v, dict) and v.get("dataset_ref") in authorized_refs
                }
            msg["updateDataModel"] = {**data_update, "value": val}
        cleaned_messages.append(msg)
    return cleaned_messages if has_v2_create else None


def project_metric_answer(
    response: dict[str, Any],
    *,
    arguments: dict[str, Any] | None = None,
    settings=None,
) -> dict[str, Any]:
    """将 `ask_metric` 响应投影为受治理 MCP App 载荷（仅使用已授权/已脱敏/已截断结果）。"""
    args = arguments or {}
    status = str(response.get("status") or "unknown")
    data_returned = bool(response.get("data_returned"))
    metric_refs = response.get("metrics") if isinstance(response.get("metrics"), list) else []
    metric_codes = [str(m.get("code")) for m in metric_refs if isinstance(m, dict) and m.get("code")]
    version_ids = [str(m.get("version_id")) for m in metric_refs if isinstance(m, dict) and m.get("version_id")]
    window = {
        k: str(args[k])
        for k in ("start_date", "end_date", "compare", "compare_start", "compare_end", "time_grain")
        if args.get(k) is not None
    }
    title = " · ".join(metric_codes) if metric_codes else None
    summary_text = _safe_text(response.get("message"))
    datasets: dict[str, dict[str, Any]] = {}
    prov_meta: dict[str, dict[str, Any]] = {}
    callout_text: str | None = None
    callout_tone = "info"

    raw_result = response.get("result")
    if data_returned and status == "answered" and isinstance(raw_result, dict):
        datasets["D1"] = _sanitize_dataset_snapshot(raw_result)
        prov_meta["D1"] = {
            "metric_version_ids": version_ids,
            "kind": "governed",
            "title": title,
            "window": window,
            "denominator_ok": not (datasets["D1"].get("truncated") and bool(args.get("share_by"))),
        }
    elif not data_returned:
        callout_text = summary_text or "数据外发已关闭或查询未返回明细行，仅展示元数据与状态。"
        callout_tone = "warn"
        summary_text = None

    surface_id = f"mcp-metric-{response.get('answer_id') or 'preview'}"
    surface = _build_dataset_surface(
        surface_id,
        datasets,
        prov_meta,
        title=title,
        summary_text=summary_text,
        callout_text=callout_text,
        callout_tone=callout_tone,
    )
    payload: dict[str, Any] = {
        "version": MCP_APPS_VERSION,
        "view": "metric-answer",
        "resourceUri": URI_METRIC_ANSWER,
        "surface": surface,
        "datasets": datasets,
        "meta": {
            "status": status,
            "data_returned": data_returned,
            "answer_id": response.get("answer_id"),
            "metrics": metric_refs,
            "freshness": response.get("freshness"),
            "warnings": response.get("warnings") if isinstance(response.get("warnings"), list) else [],
            "window": window,
            "number_style": getattr(settings, "number_style", "cn"),
        },
    }
    return _enforce_payload_budget(payload)


def project_analysis_surface(
    session: Session | None,
    user: User | None,
    settings,
    *,
    run_id: str | None,
    response: dict[str, Any],
) -> dict[str, Any]:
    """将 `get_analysis` 响应投影为受治理分析画布载荷（严格过滤 restricted 数据集与外发策略）。"""
    status = str(response.get("status") or "unknown")
    send_results = bool(modelcfg.policy(session)["send_results"]) if session is not None else False
    data_returned = bool(response.get("data_returned")) and send_results

    datasets: dict[str, dict[str, Any]] = {}
    prov_meta: dict[str, dict[str, Any]] = {}
    restricted_refs: list[str] = []
    surface: list[dict[str, Any]] | None = None
    view_title = _safe_text(response.get("title") or response.get("question"), max_length=180)

    if session is not None and user is not None and isinstance(run_id, str) and run_id and "run_id" in response:
        try:
            run = analysis_service.visible_run(session, user, run_id)
            view = analysis_service.run_view(session, run, user=user)
        except (GovernanceError, SQLAlchemyError):
            view = None
        if isinstance(view, dict):
            view_title = _safe_text(view.get("title") or view.get("question"), max_length=180) or view_title
            for ds in view.get("datasets") or []:
                if not isinstance(ds, dict):
                    continue
                ref = ds.get("ref")
                if not isinstance(ref, str) or not ref:
                    continue
                if ds.get("restricted"):
                    restricted_refs.append(ref)
                    continue
                if not data_returned:
                    continue
                datasets[ref] = _sanitize_dataset_snapshot(ds)
                prov_meta[ref] = {
                    "metric_version_ids": ds.get("metric_version_ids") or [],
                    "kind": ds.get("kind") or "governed",
                    "title": ds.get("title"),
                    "window": ds.get("window") or {},
                    "denominator_ok": True,
                }
            if data_returned and datasets:
                authorized_refs = set(datasets)
                for step in reversed(view.get("steps") or []):
                    if not isinstance(step, dict):
                        continue
                    if step.get("tool") != "show_ui" or step.get("status") != "ok":
                        continue
                    out = step.get("output")
                    if isinstance(out, dict) and out.get("catalog") == CATALOG_V2:
                        candidate = _sanitize_v2_messages(out.get("ui"), authorized_refs)
                        if candidate is not None:
                            surface = candidate
                            break

    if surface is None:
        callout_text: str | None = None
        callout_tone = "info"
        if status == "waiting":
            callout_text = "分析正在等待确认，可在下方查看待确认项并提交回复。"
            callout_tone = "warn"
        elif status in ("queued", "running"):
            callout_text = "分析正在执行中，可刷新获取最新进展。"
        elif status == "failed":
            callout_text = _safe_text(response.get("error")) or "分析执行失败。"
            callout_tone = "bad"
        elif not data_returned and status in ("succeeded", "stopped"):
            callout_text = "数据外发已关闭，仅展示分析状态与受限摘要。"
            callout_tone = "warn"
        elif restricted_refs and not datasets:
            callout_text = "关联数据集存在访问权限限制，当前视图已隐去受限明细。"
            callout_tone = "warn"
        surface = _build_dataset_surface(
            f"mcp-analysis-{run_id or 'preview'}",
            datasets,
            prov_meta,
            title=view_title,
            callout_text=callout_text,
            callout_tone=callout_tone,
        )

    payload: dict[str, Any] = {
        "version": MCP_APPS_VERSION,
        "view": "analysis-surface",
        "resourceUri": URI_ANALYSIS_SURFACE,
        "surface": surface,
        "datasets": datasets,
        "pending": response.get("pending") if status == "waiting" else None,
        "report_markdown": response.get("report_markdown") if data_returned else None,
        "meta": {
            "run_id": run_id or response.get("run_id"),
            "status": status,
            "title": view_title,
            "question": _safe_text(response.get("question"), max_length=500),
            "verified": response.get("verified"),
            "data_returned": data_returned,
            "restricted_datasets": restricted_refs,
            "next_poll_seconds": response.get("next_poll_seconds"),
            "number_style": getattr(settings, "number_style", "cn"),
        },
    }
    return _enforce_payload_budget(payload)


def project_lineage_explorer(
    response: dict[str, Any],
    *,
    arguments: dict[str, Any] | None = None,
    settings=None,
) -> dict[str, Any]:
    """将 `lineage_neighbors` 响应投影为受治理血缘浏览器载荷（仅含当前用户有权读取的资产与边）。"""
    args = arguments or {}
    raw_nodes = response.get("nodes") if isinstance(response.get("nodes"), list) else []
    raw_edges = response.get("edges") if isinstance(response.get("edges"), list) else []

    nodes = [
        {
            "id": str(node["id"]),
            "qualified": str(node.get("qualified") or node["id"]),
            "domain_id": node.get("domain_id"),
        }
        for node in raw_nodes[:MAX_LINEAGE_NODES]
        if isinstance(node, dict) and node.get("id")
    ]
    visible_ids = {node["id"] for node in nodes}
    edges = [
        {
            "id": str(edge["id"]),
            "source_asset_id": str(edge["source_asset_id"]),
            "source_column": edge.get("source_column"),
            "target_asset_id": str(edge["target_asset_id"]),
            "target_column": edge.get("target_column"),
            "relation": edge.get("relation"),
            "origin": edge.get("origin"),
        }
        for edge in raw_edges[:MAX_LINEAGE_EDGES]
        if isinstance(edge, dict)
        and edge.get("id")
        and str(edge.get("source_asset_id") or "") in visible_ids
        and str(edge.get("target_asset_id") or "") in visible_ids
    ]

    payload: dict[str, Any] = {
        "version": MCP_APPS_VERSION,
        "view": "lineage-explorer",
        "resourceUri": URI_LINEAGE_EXPLORER,
        "lineage": {
            "root_asset_id": str(args["asset_id"]) if args.get("asset_id") else None,
            "column": str(args["column"]) if args.get("column") else None,
            "direction": str(args.get("direction") or "both"),
            "depth": int(args.get("depth") or 1),
            "nodes": nodes,
            "edges": edges,
            "truncated": len(raw_nodes) > len(nodes) or len(raw_edges) > len(edges),
        },
        "meta": {
            "node_count": len(nodes),
            "edge_count": len(edges),
            "number_style": getattr(settings, "number_style", "cn"),
        },
    }
    return _enforce_payload_budget(payload)


def build_tool_call_result(
    tool_name: str,
    raw_result: dict[str, Any],
    app_payload: dict[str, Any] | None,
) -> CallToolResult:
    """构造 100% 向下兼容的 `CallToolResult`：保留原有 text/structuredContent，仅附加 `_meta`。"""
    meta = tool_ui_meta(tool_name) or {}
    if app_payload is not None:
        meta = {**meta, "avelis": app_payload}
    return CallToolResult(
        content=_convert_to_content(raw_result),
        structured_content=raw_result,
        _meta=meta or None,
    )


def _fallback_shell_html(spec: McpAppResourceSpec) -> str:
    """当单文件前端 bundle 尚未构建时提供的受控降级静态壳（零外部依赖、严格 CSP、无 eval）。"""
    safe_title = html.escape(spec.title, quote=True)
    safe_view = html.escape(spec.view, quote=True)
    safe_uri = html.escape(spec.uri, quote=True)
    return (
        "<!doctype html>"
        '<html lang="zh-CN">'
        "<head>"
        '<meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta http-equiv="Content-Security-Policy" '
        "content=\"default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
        'img-src data: blob:; font-src data:;">'
        f'<meta name="avelis-mcp-view" content="{safe_view}">'
        f'<meta name="avelis-mcp-uri" content="{safe_uri}">'
        f"<title>{safe_title}</title>"
        "<style>"
        ":root{color-scheme:dark;font-family:system-ui,-apple-system,sans-serif;"
        "--bg:#0e0f12;--surface:#15171b;--line:#2a2e35;--fg:#eceef2;--muted:#9ea6b3;--accent:#93a4ff}"
        ":root[data-theme='light']{color-scheme:light;--bg:#f7f8fa;--surface:#ffffff;"
        "--line:#e1e4e8;--fg:#15171c;--muted:#5b6270;--accent:#3a4fd0}"
        "body{margin:0;padding:16px;background:var(--bg);color:var(--fg);font-size:14px;line-height:1.5}"
        ".card{background:var(--surface);border:1px solid var(--line);border-radius:8px;padding:14px}"
        ".title{font-weight:600;margin:0 0 6px;font-size:15px}"
        ".muted{color:var(--muted);font-size:12px;margin:0 0 10px}"
        "pre{margin:0;padding:10px;border-radius:6px;background:var(--bg);border:1px solid var(--line);"
        "overflow:auto;max-height:420px;font-size:12px;white-space:pre-wrap;word-break:break-word}"
        "</style>"
        "</head>"
        "<body>"
        '<main class="card" data-avelis-fallback="true">'
        f'<h1 class="title">{safe_title}</h1>'
        '<p class="muted" id="status">等待宿主传递受治理工具结果…</p>'
        '<pre id="output" hidden></pre>'
        "</main>"
        "<script>"
        "(function(){"
        "var statusEl=document.getElementById('status');"
        "var outEl=document.getElementById('output');"
        "function applyTheme(ctx){"
        "if(ctx&&typeof ctx.theme==='string'){"
        "document.documentElement.dataset.theme=ctx.theme==='light'?'light':'dark';"
        "}"
        "}"
        "window.addEventListener('message',function(ev){"
        "var m=ev&&ev.data;"
        "if(!m||typeof m!=='object'||m.jsonrpc!=='2.0')return;"
        "if(m.id===1&&m.result){"
        "applyTheme(m.result.hostContext);"
        "window.parent.postMessage({jsonrpc:'2.0',method:'ui/notifications/initialized',params:{}},'*');"
        "return;"
        "}"
        "if(m.method==='ui/notifications/host-context-changed'){applyTheme(m.params);return;}"
        "if(m.method==='ui/notifications/tool-result'){"
        "statusEl.textContent='已接收受治理结果（降级静态视图）';"
        "outEl.hidden=false;"
        "outEl.textContent=JSON.stringify(m.params&&m.params.structuredContent||m.params||{},null,2);"
        "}"
        "});"
        "window.parent.postMessage({jsonrpc:'2.0',id:1,method:'ui/initialize',params:{"
        "protocolVersion:'2026-01-26',appCapabilities:{},"
        f"appInfo:{{name:'avelis-mcp-app',version:'{MCP_APPS_VERSION}'}}"
        "}},'*');"
        "})();"
        "</script>"
        "</body>"
        "</html>"
    )


def render_app_html(uri: str, *, bundle_path: Path | None = None) -> str:
    """读取已构建的单文件 MCP App HTML，若未构建则返回受控降级静态壳。"""
    spec = RESOURCES_BY_URI.get(uri)
    if spec is None:
        raise ValueError(f"Unknown MCP App resource URI: {uri}")
    path = bundle_path if bundle_path is not None else STATIC_BUNDLE_PATH
    if path.is_file():
        content = path.read_text(encoding="utf-8")
        if content.strip():
            meta_tags = (
                f'<meta name="avelis-mcp-view" content="{html.escape(spec.view, quote=True)}">'
                f'<meta name="avelis-mcp-uri" content="{html.escape(spec.uri, quote=True)}">'
            )
            if "</head>" in content:
                return content.replace("</head>", meta_tags + "</head>", 1)
            return meta_tags + content
    return _fallback_shell_html(spec)
