"""定时报告高保真 HTML 渲染器：将 `avelis:ui:v2` Surface AST + 数据集 + 溯源渲染为自包含 HTML。

视觉规范严格对齐石墨·钴靛 v6 令牌（Graphite Cobalt）：
- 背景/表面：`#f3f4f6`（画布）、`#f7f8fa`（底）、`#ffffff`（卡面）、`#f1f3f5`（表头/浮起）
- 墨色三级：`#15171c` / `#4b5160` / `#5b6270`
- 品牌与语义：`#3a4fd0`（钴靛）、`#1a7650`（正常）、`#8a5800`（警告）、`#c0283f`（风险）
- 图表色板：直接复用 `avelis.analysis.export.VIZ_PALETTE` 与 `export_html._svg`（无外部资源、唯一 SVG ID）

安全底线：
- 所有文本、标题、列名、单元格值与属性全部经 `html.escape(..., quote=True)` 转义，杜绝 XSS；
- 零外部脚本、零外部字体/样式请求、零 `javascript:` / `data:` 链接；
- 数据组件全部从授权 `datasets` 现取现渲，忽略节点上的任何内联数字键；`restricted=True` 仅渲染无权限占位。
"""

from __future__ import annotations

from html import escape
from typing import Any

from avelis.analysis import export as analysis_export
from avelis.analysis import export_html
from avelis.charts import recommend
from avelis.delivery.card_compiler import (
    _collect_provenance,
    _column_label,
    _dataset_rows_as_lists,
    _is_number,
    _lbl,
    _pick_columns,
    build_safe_callback_url,
    build_watermark,
    format_cell,
    normalize_datasets,
    parse_surface_messages,
    walk_surface_nodes,
)

GRAPHITE_COBALT_TOKENS: dict[str, str] = {
    "bg_canvas": "#f3f4f6",
    "bg_base": "#f7f8fa",
    "bg_surface": "#ffffff",
    "bg_raised": "#f1f3f5",
    "bg_active": "#eaedfb",
    "line_subtle": "#eceef1",
    "line_default": "#e1e4e8",
    "line_strong": "#c8ccd3",
    "ink_primary": "#15171c",
    "ink_secondary": "#4b5160",
    "ink_tertiary": "#5b6270",
    "accent": "#3a4fd0",
    "accent_subtle": "rgba(58,79,208,0.09)",
    "ok": "#1a7650",
    "ok_subtle": "rgba(26,118,80,0.09)",
    "warn": "#8a5800",
    "warn_subtle": "rgba(138,88,0,0.09)",
    "danger": "#c0283f",
    "danger_subtle": "rgba(192,40,63,0.09)",
}

FONT_STACK = "Inter, 'Noto Sans SC', system-ui, -apple-system, 'PingFang SC', 'Microsoft YaHei', sans-serif"
MONO_STACK = "'JetBrains Mono', ui-monospace, 'SFMono-Regular', Menlo, Consolas, monospace"

REPORT_CSS = f"""
:root {{ color-scheme: light; }}
* {{ box-sizing: border-box; }}
body {{
  margin: 0;
  background: {GRAPHITE_COBALT_TOKENS["bg_canvas"]};
  color: {GRAPHITE_COBALT_TOKENS["ink_primary"]};
  font-family: {FONT_STACK};
  font-size: 14px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}}
.av-report-shell {{
  max-width: 960px;
  margin: 24px auto;
  padding: 32px;
  background: {GRAPHITE_COBALT_TOKENS["bg_base"]};
  border: 1px solid {GRAPHITE_COBALT_TOKENS["line_default"]};
  border-radius: 12px;
}}
.av-report-hd {{
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px 16px;
  padding-bottom: 16px;
  margin-bottom: 20px;
  border-bottom: 1px solid {GRAPHITE_COBALT_TOKENS["line_default"]};
}}
.av-report-hd h1 {{
  margin: 0;
  font-size: 22px;
  line-height: 30px;
  font-weight: 600;
  letter-spacing: -0.02em;
}}
.av-report-meta {{
  margin: 4px 0 0;
  color: {GRAPHITE_COBALT_TOKENS["ink_tertiary"]};
  font-size: 12px;
}}
.av-surface-report {{ display: flex; flex-direction: column; gap: 16px; }}
.av-grid {{ display: grid; gap: 12px; grid-template-columns: repeat(var(--cols, 1), minmax(0, 1fr)); }}
.av-card {{
  background: {GRAPHITE_COBALT_TOKENS["bg_surface"]};
  border: 1px solid {GRAPHITE_COBALT_TOKENS["line_subtle"]};
  border-radius: 8px;
  padding: 16px;
  break-inside: avoid;
  page-break-inside: avoid;
}}
.av-card-hd {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 10px;
}}
.av-card-title {{
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: {GRAPHITE_COBALT_TOKENS["ink_primary"]};
}}
.av-card-sub {{
  margin: 2px 0 0;
  font-size: 12px;
  color: {GRAPHITE_COBALT_TOKENS["ink_tertiary"]};
}}
.av-chip {{
  display: inline-flex;
  align-items: center;
  height: 20px;
  padding: 0 8px;
  border-radius: 999px;
  background: {GRAPHITE_COBALT_TOKENS["bg_raised"]};
  color: {GRAPHITE_COBALT_TOKENS["accent"]};
  font-family: {MONO_STACK};
  font-size: 11px;
  font-weight: 500;
}}
.av-summary {{
  margin: 0;
  padding: 14px 16px;
  border-radius: 8px;
  background: {GRAPHITE_COBALT_TOKENS["bg_surface"]};
  border-left: 3px solid {GRAPHITE_COBALT_TOKENS["accent"]};
  font-size: 15px;
  line-height: 1.65;
}}
.av-callout {{
  padding: 12px 14px;
  border-radius: 8px;
  border: 1px solid {GRAPHITE_COBALT_TOKENS["line_default"]};
  background: {GRAPHITE_COBALT_TOKENS["bg_surface"]};
  font-size: 13px;
}}
.av-callout--info {{
  background: {GRAPHITE_COBALT_TOKENS["accent_subtle"]};
  border-color: {GRAPHITE_COBALT_TOKENS["accent"]};
}}
.av-callout--good {{
  background: {GRAPHITE_COBALT_TOKENS["ok_subtle"]};
  border-color: {GRAPHITE_COBALT_TOKENS["ok"]};
}}
.av-callout--warn {{
  background: {GRAPHITE_COBALT_TOKENS["warn_subtle"]};
  border-color: {GRAPHITE_COBALT_TOKENS["warn"]};
}}
.av-callout--bad {{
  background: {GRAPHITE_COBALT_TOKENS["danger_subtle"]};
  border-color: {GRAPHITE_COBALT_TOKENS["danger"]};
}}
.av-kpi-grid {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 10px;
}}
.av-kpi {{
  padding: 12px 14px;
  border-radius: 8px;
  background: {GRAPHITE_COBALT_TOKENS["bg_base"]};
  border: 1px solid {GRAPHITE_COBALT_TOKENS["line_subtle"]};
}}
.av-kpi-label {{
  display: block;
  font-size: 12px;
  color: {GRAPHITE_COBALT_TOKENS["ink_tertiary"]};
}}
.av-kpi-value {{
  display: block;
  margin-top: 4px;
  font-size: 22px;
  line-height: 28px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  color: {GRAPHITE_COBALT_TOKENS["ink_primary"]};
}}
.av-kv-grid {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 8px 16px;
  margin: 0;
}}
.av-kv-item dt {{ font-size: 12px; color: {GRAPHITE_COBALT_TOKENS["ink_tertiary"]}; }}
.av-kv-item dd {{ margin: 2px 0 0; font-size: 13px; font-weight: 500; font-variant-numeric: tabular-nums; }}
.av-bar-list {{ display: flex; flex-direction: column; gap: 10px; }}
.av-bar-row {{ display: flex; flex-direction: column; gap: 4px; }}
.av-bar-meta {{
  display: flex;
  justify-content: space-between;
  gap: 12px;
  font-size: 13px;
}}
.av-bar-val {{ font-weight: 500; font-variant-numeric: tabular-nums; }}
.av-bar-track {{
  height: 7px;
  border-radius: 4px;
  background: {GRAPHITE_COBALT_TOKENS["bg_raised"]};
  overflow: hidden;
}}
.av-bar-fill {{
  height: 100%;
  border-radius: 4px;
  background: {GRAPHITE_COBALT_TOKENS["accent"]};
}}
.av-table-scroll {{ overflow-x: auto; }}
table.av-tbl {{
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}}
table.av-tbl th, table.av-tbl td {{
  padding: 7px 10px;
  text-align: left;
  border-bottom: 1px solid {GRAPHITE_COBALT_TOKENS["line_subtle"]};
  vertical-align: top;
}}
table.av-tbl th {{
  background: {GRAPHITE_COBALT_TOKENS["bg_raised"]};
  color: {GRAPHITE_COBALT_TOKENS["ink_secondary"]};
  font-weight: 600;
}}
table.av-tbl td.is-num, table.av-tbl th.is-num {{
  text-align: right;
  font-variant-numeric: tabular-nums;
}}
.av-tone-ok {{ color: {GRAPHITE_COBALT_TOKENS["ok"]}; font-weight: 500; }}
.av-tone-bad {{ color: {GRAPHITE_COBALT_TOKENS["danger"]}; font-weight: 500; }}
.av-tone-warn {{ color: {GRAPHITE_COBALT_TOKENS["warn"]}; font-weight: 500; }}
.av-timeline {{
  list-style: none;
  margin: 0;
  padding: 0 0 0 14px;
  border-left: 2px solid {GRAPHITE_COBALT_TOKENS["line_default"]};
  display: flex;
  flex-direction: column;
  gap: 10px;
}}
.av-timeline li {{ position: relative; }}
.av-timeline-time {{
  font-size: 12px;
  color: {GRAPHITE_COBALT_TOKENS["ink_tertiary"]};
  font-variant-numeric: tabular-nums;
}}
.av-timeline-body {{ font-size: 13px; color: {GRAPHITE_COBALT_TOKENS["ink_primary"]}; }}
.av-steps {{ margin: 0; padding-left: 18px; display: flex; flex-direction: column; gap: 6px; font-size: 13px; }}
.av-note {{ margin: 8px 0 0; font-size: 12px; color: {GRAPHITE_COBALT_TOKENS["ink_tertiary"]}; }}
.av-report-ft {{
  margin-top: 20px;
  padding-top: 12px;
  border-top: 1px solid {GRAPHITE_COBALT_TOKENS["line_default"]};
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: {GRAPHITE_COBALT_TOKENS["ink_tertiary"]};
}}
.av-report-link {{
  color: {GRAPHITE_COBALT_TOKENS["accent"]};
  font-weight: 500;
  text-decoration: none;
}}
.av-report-link:hover {{ text-decoration: underline; }}
figure {{ margin: 8px 0 0; }}
svg {{ display: block; width: 100%; height: auto; max-width: 100%; }}
@media (max-width: 680px) {{
  .av-report-shell {{ margin: 0; border-radius: 0; border: 0; padding: 20px 16px; }}
  .av-grid {{ grid-template-columns: 1fr; }}
}}
@media print {{
  @page {{ margin: 14mm; }}
  body {{ background: #fff; font-size: 11pt; }}
  .av-report-shell {{ max-width: none; margin: 0; padding: 0; border: 0; background: #fff; }}
  .av-card, .av-kpi, figure, tr {{ break-inside: avoid; page-break-inside: avoid; }}
}}
"""


def _esc(val: Any) -> str:
    return escape(str(val), quote=True).replace("\n", "<br>")


def _provenance_badge(ref: str | None, prov: dict[str, Any] | None, locale: str) -> str:
    if not ref:
        return ""
    bits = [ref]
    if prov:
        vids = prov.get("metric_version_ids") or []
        if vids:
            bits.append(str(vids[0]))
        if prov.get("truncated"):
            bits.append(_lbl(locale, "truncated"))
    return f'<span class="av-chip">{_esc(" · ".join(bits))}</span>'


def _card_wrap(
    title: str | None,
    body: str,
    *,
    subtitle: str | None = None,
    ref: str | None = None,
    prov: dict[str, Any] | None = None,
    locale: str = "zh-CN",
) -> str:
    header = ""
    if title or ref:
        sub_html = f'<p class="av-card-sub">{_esc(subtitle)}</p>' if subtitle else ""
        header = (
            '<div class="av-card-hd">'
            f'<div><h3 class="av-card-title">{_esc(title or ref or "")}</h3>{sub_html}</div>'
            f"{_provenance_badge(ref, prov, locale)}"
            "</div>"
        )
    return f'<article class="av-card">{header}{body}</article>'


def _render_kpi_or_stat_grid(
    node: dict[str, Any], ds: dict[str, Any], ref: str, prov: dict[str, Any], locale: str
) -> str:
    title = node.get("title") or ds.get("title") or ref
    if ds.get("restricted"):
        return _card_wrap(
            title, f'<p class="av-note">{_esc(_lbl(locale, "restricted"))}</p>', ref=ref, prov=prov, locale=locale
        )
    cols, rows = _dataset_rows_as_lists(ds)
    if not rows or not cols:
        return _card_wrap(
            title, f'<p class="av-note">{_esc(_lbl(locale, "empty_data"))}</p>', ref=ref, prov=prov, locale=locale
        )

    row_idx = int(node.get("row_index") or 0)
    row = rows[row_idx] if 0 <= row_idx < len(rows) else rows[0]
    _, measures, _ = _pick_columns(ds)
    chosen = [c for c in (node.get("columns_filter") or []) if c in cols] or measures[:6] or cols[:6]
    cards = []
    for col in chosen:
        idx = cols.index(col)
        val = row[idx] if idx < len(row) else None
        cards.append(
            '<div class="av-kpi">'
            f'<span class="av-kpi-label">{_esc(_column_label(ds, col))}</span>'
            f'<strong class="av-kpi-value">{_esc(format_cell(val))}</strong>'
            "</div>"
        )
    return _card_wrap(
        title,
        f'<div class="av-kpi-grid">{"".join(cards)}</div>',
        subtitle=node.get("subtitle"),
        ref=ref,
        prov=prov,
        locale=locale,
    )


def _render_key_value(node: dict[str, Any], ds: dict[str, Any], ref: str, prov: dict[str, Any], locale: str) -> str:
    title = node.get("title") or ds.get("title") or ref
    if ds.get("restricted"):
        return _card_wrap(
            title, f'<p class="av-note">{_esc(_lbl(locale, "restricted"))}</p>', ref=ref, prov=prov, locale=locale
        )
    cols, rows = _dataset_rows_as_lists(ds)
    if not rows or not cols:
        return _card_wrap(
            title, f'<p class="av-note">{_esc(_lbl(locale, "empty_data"))}</p>', ref=ref, prov=prov, locale=locale
        )
    row_idx = int(node.get("row_index") or 0)
    row = rows[row_idx] if 0 <= row_idx < len(rows) else rows[0]
    chosen = [c for c in (node.get("columns_filter") or []) if c in cols] or cols
    items = []
    for col in chosen:
        idx = cols.index(col)
        val = row[idx] if idx < len(row) else None
        items.append(
            f'<div class="av-kv-item"><dt>{_esc(_column_label(ds, col))}</dt><dd>{_esc(format_cell(val))}</dd></div>'
        )
    return _card_wrap(
        title,
        f'<dl class="av-kv-grid">{"".join(items)}</dl>',
        subtitle=node.get("subtitle"),
        ref=ref,
        prov=prov,
        locale=locale,
    )


def _render_bar_or_progress(
    node: dict[str, Any],
    ds: dict[str, Any],
    ref: str,
    prov: dict[str, Any],
    locale: str,
    *,
    is_progress: bool = False,
) -> str:
    title = node.get("title") or ds.get("title") or ref
    if ds.get("restricted"):
        return _card_wrap(
            title, f'<p class="av-note">{_esc(_lbl(locale, "restricted"))}</p>', ref=ref, prov=prov, locale=locale
        )
    cols, rows = _dataset_rows_as_lists(ds)
    if not rows or not cols:
        return _card_wrap(
            title, f'<p class="av-note">{_esc(_lbl(locale, "empty_data"))}</p>', ref=ref, prov=prov, locale=locale
        )

    dims, measures, _ = _pick_columns(ds)
    dim_col = node.get("dimension") if node.get("dimension") in cols else (dims[0] if dims else cols[0])
    val_col = node.get("measure") if node.get("measure") in cols else (measures[0] if measures else cols[-1])
    target_col = node.get("target_column") if node.get("target_column") in cols else None
    dim_idx = cols.index(dim_col)
    val_idx = cols.index(val_col)
    tgt_idx = cols.index(target_col) if target_col else None
    limit = min(int(node.get("limit") or 10), 25)
    reverse = node.get("order") != "asc"

    entries: list[tuple[str, float | None, Any, float | None]] = []
    for r in rows:
        lbl = format_cell(r[dim_idx] if dim_idx < len(r) else None)
        raw_v = r[val_idx] if val_idx < len(r) else None
        num_v = float(raw_v) if _is_number(raw_v) else None
        tgt_v = float(r[tgt_idx]) if (tgt_idx is not None and tgt_idx < len(r) and _is_number(r[tgt_idx])) else None
        entries.append((lbl, num_v, raw_v, tgt_v))

    if not is_progress and any(e[1] is not None for e in entries):
        entries.sort(key=lambda e: (e[1] is None, -(e[1] or 0.0) if reverse else (e[1] or 0.0)))

    top = entries[:limit]
    max_abs = max((abs(e[1]) for e in top if e[1] is not None), default=0.0)
    explicit_max = (
        float(node["max_value"]) if _is_number(node.get("max_value")) and float(node["max_value"]) > 0 else None
    )

    bar_rows: list[str] = []
    for idx, (lbl, num_v, raw_v, tgt_v) in enumerate(top):
        denom = tgt_v if (tgt_v and tgt_v > 0) else (explicit_max if explicit_max else max_abs)
        pct = max(
            0.0, min(100.0, ((abs(num_v) / denom) * 100.0) if (num_v is not None and denom and denom > 0) else 0.0)
        )
        color = (
            analysis_export.VIZ_PALETTE[0]
            if not is_progress
            else analysis_export.VIZ_PALETTE[idx % len(analysis_export.VIZ_PALETTE)]
        )
        val_display = (
            f"{format_cell(raw_v)} ({pct:.1f}%)" if (is_progress and denom and denom > 0) else format_cell(raw_v)
        )
        bar_rows.append(
            '<div class="av-bar-row">'
            f'<div class="av-bar-meta"><span>{_esc(lbl)}</span>'
            f'<span class="av-bar-val">{_esc(val_display)}</span></div>'
            '<div class="av-bar-track">'
            f'<div class="av-bar-fill" style="width:{pct:.1f}%;background:{color}"></div>'
            "</div>"
            "</div>"
        )
    note = (
        f'<p class="av-note">{_esc(_lbl(locale, "truncated"))}</p>'
        if (prov.get("truncated") or len(rows) > limit)
        else ""
    )
    return _card_wrap(
        title,
        f'<div class="av-bar-list">{"".join(bar_rows)}</div>{note}',
        subtitle=node.get("subtitle"),
        ref=ref,
        prov=prov,
        locale=locale,
    )


def _render_table(node: dict[str, Any], ds: dict[str, Any], ref: str, prov: dict[str, Any], locale: str) -> str:
    title = node.get("title") or ds.get("title") or ref
    if ds.get("restricted"):
        return _card_wrap(
            title, f'<p class="av-note">{_esc(_lbl(locale, "restricted"))}</p>', ref=ref, prov=prov, locale=locale
        )
    cols, rows = _dataset_rows_as_lists(ds)
    if not cols or not rows:
        return _card_wrap(
            title, f'<p class="av-note">{_esc(_lbl(locale, "empty_data"))}</p>', ref=ref, prov=prov, locale=locale
        )

    _, measures, _ = _pick_columns(ds)
    measure_set = set(measures)
    chosen = [c for c in (node.get("columns_filter") or []) if c in cols] or cols
    indices = [cols.index(c) for c in chosen]

    # OperationView 安全排序/筛选/限行
    op = node.get("operation") if isinstance(node.get("operation"), dict) else {}
    working_rows = list(rows)
    filter_col = op.get("filter_column")
    filter_vals = op.get("filter_values")
    if isinstance(filter_col, str) and filter_col in cols and isinstance(filter_vals, list) and filter_vals:
        f_idx = cols.index(filter_col)
        allowed = {str(v) for v in filter_vals}
        working_rows = [r for r in working_rows if f_idx < len(r) and str(r[f_idx]) in allowed]
    sort_by = op.get("sort_by")
    if isinstance(sort_by, str) and sort_by in cols:
        s_idx = cols.index(sort_by)
        desc = op.get("order") != "asc"
        working_rows.sort(
            key=lambda r: (
                r[s_idx] is None if s_idx < len(r) else True,
                -(float(r[s_idx]))
                if (desc and s_idx < len(r) and _is_number(r[s_idx]))
                else (
                    float(r[s_idx])
                    if (s_idx < len(r) and _is_number(r[s_idx]))
                    else str(r[s_idx] if s_idx < len(r) else "")
                ),
            )
        )

    limit = min(int(op.get("limit") or node.get("limit") or 20), 50)
    shown = working_rows[:limit]

    head_cells = "".join(
        f'<th scope="col" class="{"is-num" if c in measure_set else ""}">{_esc(_column_label(ds, c))}</th>'
        for c in chosen
    )
    body_rows = []
    for r in shown:
        tds = []
        for c, idx in zip(chosen, indices, strict=True):
            raw = r[idx] if idx < len(r) else None
            cls = "is-num" if c in measure_set else ""
            tds.append(f'<td class="{cls}">{_esc(format_cell(raw))}</td>')
        body_rows.append(f"<tr>{''.join(tds)}</tr>")

    table_html = (
        '<div class="av-table-scroll">'
        f'<table class="av-tbl"><thead><tr>{head_cells}</tr></thead><tbody>{"".join(body_rows)}</tbody></table>'
        "</div>"
    )
    note = ""
    if prov.get("truncated") or len(working_rows) > limit:
        rows_unit = _lbl(locale, "rows_unit")
        trunc_lbl = _lbl(locale, "truncated")
        note = f'<p class="av-note">{_esc(f"{len(shown)} / {len(working_rows)} {rows_unit} ({trunc_lbl})")}</p>'
    return _card_wrap(title, table_html + note, subtitle=node.get("subtitle"), ref=ref, prov=prov, locale=locale)


def _render_compare_matrix(
    node: dict[str, Any], ds: dict[str, Any], ref: str, prov: dict[str, Any], locale: str
) -> str:
    title = node.get("title") or ds.get("title") or ref
    if ds.get("restricted"):
        return _card_wrap(
            title, f'<p class="av-note">{_esc(_lbl(locale, "restricted"))}</p>', ref=ref, prov=prov, locale=locale
        )
    cols, rows = _dataset_rows_as_lists(ds)
    if len(rows) < 2 or not cols:
        return _render_table(node, ds, ref, prov, locale)

    dims, measures, _ = _pick_columns(ds)
    dim_col = dims[0] if dims else cols[0]
    dim_idx = cols.index(dim_col)
    m_cols = measures[:4] or [c for c in cols if c != dim_col][:4]
    a, b = rows[0], rows[1]
    a_lbl = format_cell(a[dim_idx] if dim_idx < len(a) else None)
    b_lbl = format_cell(b[dim_idx] if dim_idx < len(b) else None)

    head = (
        f'<th scope="col">{_esc(_column_label(ds, dim_col))}</th>'
        f'<th scope="col" class="is-num">{_esc(a_lbl)}</th>'
        f'<th scope="col" class="is-num">{_esc(b_lbl)}</th>'
        f'<th scope="col" class="is-num">{_esc(_lbl(locale, "compare_delta"))}</th>'
    )
    trs = []
    for mc in m_cols:
        idx = cols.index(mc)
        va = a[idx] if idx < len(a) else None
        vb = b[idx] if idx < len(b) else None
        delta_html = "—"
        if _is_number(va) and _is_number(vb):
            diff = float(va) - float(vb)
            cls = "av-tone-ok" if diff > 0 else "av-tone-bad" if diff < 0 else ""
            sign = "+" if diff > 0 else ""
            delta_html = f'<span class="{cls}">{_esc(sign + format_cell(diff))}</span>'
        trs.append(
            f"<tr><td>{_esc(_column_label(ds, mc))}</td>"
            f'<td class="is-num">{_esc(format_cell(va))}</td>'
            f'<td class="is-num">{_esc(format_cell(vb))}</td>'
            f'<td class="is-num">{delta_html}</td></tr>'
        )
    html = (
        '<div class="av-table-scroll">'
        f'<table class="av-tbl"><thead><tr>{head}</tr></thead>'
        f"<tbody>{''.join(trs)}</tbody></table></div>"
    )
    return _card_wrap(title, html, subtitle=node.get("subtitle"), ref=ref, prov=prov, locale=locale)


def _render_timeline(node: dict[str, Any], ds: dict[str, Any], ref: str, prov: dict[str, Any], locale: str) -> str:
    title = node.get("title") or ds.get("title") or ref
    if ds.get("restricted"):
        return _card_wrap(
            title, f'<p class="av-note">{_esc(_lbl(locale, "restricted"))}</p>', ref=ref, prov=prov, locale=locale
        )
    cols, rows = _dataset_rows_as_lists(ds)
    if not rows or not cols:
        return _card_wrap(
            title, f'<p class="av-note">{_esc(_lbl(locale, "empty_data"))}</p>', ref=ref, prov=prov, locale=locale
        )

    time_col = node.get("time_column") if node.get("time_column") in cols else cols[0]
    t_idx = cols.index(time_col)
    other_cols = [c for c in cols if c != time_col][:3]
    other_indices = [cols.index(c) for c in other_cols]
    limit = min(int(node.get("limit") or 12), 25)
    lis = []
    for r in rows[:limit]:
        ts = format_cell(r[t_idx] if t_idx < len(r) else None)
        body = " · ".join(
            f"{_column_label(ds, c)}: {format_cell(r[i] if i < len(r) else None)}"
            for c, i in zip(other_cols, other_indices, strict=True)
        )
        lis.append(
            f'<li><div class="av-timeline-time">{_esc(ts)}</div>'
            f'<div class="av-timeline-body">{_esc(body or ts)}</div></li>'
        )
    return _card_wrap(
        title,
        f'<ol class="av-timeline">{"".join(lis)}</ol>',
        subtitle=node.get("subtitle"),
        ref=ref,
        prov=prov,
        locale=locale,
    )


def _render_chart(
    node: dict[str, Any],
    ds: dict[str, Any],
    ref: str,
    prov: dict[str, Any],
    locale: str,
    chart_counter: list[int],
) -> str:
    title = node.get("title") or ds.get("title") or _lbl(locale, "chart_summary")
    if ds.get("restricted"):
        return _card_wrap(
            title, f'<p class="av-note">{_esc(_lbl(locale, "restricted"))}</p>', ref=ref, prov=prov, locale=locale
        )
    cols, rows = _dataset_rows_as_lists(ds)
    if not rows or not cols:
        return _card_wrap(
            title, f'<p class="av-note">{_esc(_lbl(locale, "empty_data"))}</p>', ref=ref, prov=prov, locale=locale
        )

    svg_markup = ""
    spec = None
    charts = ds.get("charts")
    preferred_kind = node.get("kind")
    if isinstance(charts, list):
        if preferred_kind:
            spec = next((c for c in charts if isinstance(c, dict) and c.get("kind") == preferred_kind), None)
        if spec is None:
            spec = next((c for c in charts if isinstance(c, dict) and c.get("kind") != "kpi"), None)
    if spec is None:
        meta = ds.get("meta") if isinstance(ds.get("meta"), dict) else {}
        roles = ds.get("column_roles") if isinstance(ds.get("column_roles"), dict) else {}
        if roles:
            try:
                recs = recommend(
                    cols, rows, roles, meta.get("units") or {}, meta.get("polarity") or {}, meta.get("intent")
                )
                if preferred_kind:
                    spec = next((c for c in recs if c.get("kind") == preferred_kind), None)
                if spec is None:
                    spec = next((c for c in recs if c.get("kind") != "kpi"), None)
            except Exception:
                spec = None

    if spec is not None:
        try:
            font, _ = analysis_export.pdf_font()
            drawing = analysis_export._spec_chart(spec, font, title=str(title))
            if drawing is not None:
                chart_counter[0] += 1
                svg_markup = export_html._svg(drawing, f"surface-chart-{chart_counter[0]}")
        except Exception:
            svg_markup = ""

    if svg_markup:
        return _card_wrap(title, svg_markup, subtitle=node.get("subtitle"), ref=ref, prov=prov, locale=locale)
    # 静态图表不可生成时，退化为受治理柱状列表/数据表（零脚本、100% 保留真实数值）
    dims, measures, _ = _pick_columns(ds)
    if dims and measures:
        return _render_bar_or_progress(node, ds, ref, prov, locale)
    return _render_table(node, ds, ref, prov, locale)


def _render_whatif(
    node: dict[str, Any],
    ds: dict[str, Any],
    ref: str,
    prov: dict[str, Any],
    data_model: dict[str, Any],
    locale: str,
) -> str:
    title = node.get("title") or _lbl(locale, "whatif_baseline")
    if ds.get("restricted"):
        return _card_wrap(
            title, f'<p class="av-note">{_esc(_lbl(locale, "restricted"))}</p>', ref=ref, prov=prov, locale=locale
        )
    nid = str(node.get("id") or "")
    whatif_map = data_model.get("whatif") if isinstance(data_model.get("whatif"), dict) else {}
    proj = whatif_map.get(nid) if isinstance(whatif_map.get(nid), dict) else None
    if proj and isinstance(proj.get("controls"), list):
        items = []
        for ctrl in proj["controls"]:
            if not isinstance(ctrl, dict):
                continue
            unit = f" {ctrl['unit']}" if ctrl.get("unit") else ""
            items.append(
                f'<div class="av-kv-item"><dt>{_esc(ctrl.get("label") or ctrl.get("key") or "")}</dt>'
                f"<dd>{_esc(format_cell(ctrl.get('baseline')) + unit)}</dd></div>"
            )
        return _card_wrap(
            title,
            f'<dl class="av-kv-grid">{"".join(items)}</dl>',
            subtitle=node.get("subtitle"),
            ref=ref,
            prov=prov,
            locale=locale,
        )
    return _render_kpi_or_stat_grid(node, ds, ref, prov, locale)


def render_surface_fragment(
    messages: list[dict[str, Any]] | None,
    datasets: dict[str, dict[str, Any]] | list[dict[str, Any]] | None,
    provenance: dict[str, dict[str, Any]] | None = None,
    *,
    locale: str = "zh-CN",
) -> str:
    """将 `avelis:ui:v2` Surface AST 渲染为可嵌入邮件/报告页面的自包含 HTML 片段（不含外层 `<html>`）。"""
    ds_map = normalize_datasets(datasets)
    nodes, prov_map, data_model = parse_surface_messages(messages, provenance)
    chart_counter = [0]
    visited: set[str] = set()

    def render_node(nid: str, depth: int) -> str:
        if depth > 16 or nid in visited or nid not in nodes:
            return ""
        visited.add(nid)
        node = nodes[nid]
        comp = str(node.get("component") or "")
        ref = node.get("dataset")
        node_prov = prov_map.get(nid) or {}
        if not ref and isinstance(node_prov.get("dataset_ref"), str):
            ref = node_prov["dataset_ref"]
        ds = ds_map.get(ref) if isinstance(ref, str) else None

        if comp == "Grid":
            cols = max(1, min(int(node.get("columns") or 1), 4))
            inner = "".join(render_node(c, depth + 1) for c in (node.get("children") or []) if isinstance(c, str))
            return f'<div class="av-grid" style="--cols:{cols}">{inner}</div>'
        if comp == "Section":
            inner = "".join(render_node(c, depth + 1) for c in (node.get("children") or []) if isinstance(c, str))
            heading = f'<h2 class="av-card-title">{_esc(node["title"])}</h2>' if node.get("title") else ""
            sub = f'<p class="av-card-sub">{_esc(node["subtitle"])}</p>' if node.get("subtitle") else ""
            return f'<section class="av-surface-report">{heading}{sub}{inner}</section>'
        if comp == "Tabs":
            parts = []
            for tab in node.get("tabs") or []:
                if not isinstance(tab, dict) or not isinstance(tab.get("child"), str):
                    continue
                body = render_node(tab["child"], depth + 1)
                if body:
                    tab_title = _esc(tab.get("title") or "")
                    parts.append(
                        f'<section class="av-surface-report"><h3 class="av-card-title">{tab_title}</h3>{body}</section>'
                    )
            return "".join(parts)
        if comp == "Summary":
            text = str(node.get("text") or "").strip()
            return f'<p class="av-summary">{_esc(text)}</p>' if text else ""
        if comp == "Callout":
            tone = str(node.get("tone") or "info")
            if tone not in {"info", "good", "warn", "bad", "neutral"}:
                tone = "info"
            head = f"<strong>{_esc(node['title'])}</strong><br>" if node.get("title") else ""
            return f'<div class="av-callout av-callout--{tone}">{head}{_esc(node.get("text") or "")}</div>'
        if comp == "Steps":
            lis = []
            for step in node.get("steps") or []:
                if not isinstance(step, dict):
                    continue
                detail = f' — <span class="av-note">{_esc(step["detail"])}</span>' if step.get("detail") else ""
                lis.append(f"<li><strong>{_esc(step.get('title') or '')}</strong>{detail}</li>")
            return (
                _card_wrap(node.get("title"), f'<ol class="av-steps">{"".join(lis)}</ol>', locale=locale) if lis else ""
            )

        if ds is None or not isinstance(ref, str):
            return ""

        if comp in {"KpiStrip", "StatGrid"}:
            return _render_kpi_or_stat_grid(node, ds, ref, node_prov, locale)
        if comp == "KeyValue":
            return _render_key_value(node, ds, ref, node_prov, locale)
        if comp == "BarList":
            return _render_bar_or_progress(node, ds, ref, node_prov, locale, is_progress=False)
        if comp == "ProgressList":
            return _render_bar_or_progress(node, ds, ref, node_prov, locale, is_progress=True)
        if comp == "CompareMatrix":
            return _render_compare_matrix(node, ds, ref, node_prov, locale)
        if comp == "Timeline":
            return _render_timeline(node, ds, ref, node_prov, locale)
        if comp == "Chart":
            return _render_chart(node, ds, ref, node_prov, locale, chart_counter)
        if comp == "WhatIfSimulator":
            return _render_whatif(node, ds, ref, node_prov, data_model, locale)
        return _render_table(node, ds, ref, node_prov, locale)

    if "root" in nodes:
        content = render_node("root", 0)
    else:
        content = "".join(render_node(nid, 0) for nid in list(nodes.keys()))
    return f'<div class="av-surface-report">{content}</div>'


def render_surface_html(
    messages: list[dict[str, Any]] | None,
    datasets: dict[str, dict[str, Any]] | list[dict[str, Any]] | None,
    provenance: dict[str, dict[str, Any]] | None = None,
    *,
    title: str | None = None,
    subtitle: str | None = None,
    public_url: str | None = None,
    callback_path: str | None = None,
    locale: str = "zh-CN",
) -> str:
    """渲染完整的自包含 Graphite Cobalt v6 HTML 定时报告文档（零外部资源、严格转义）。"""
    ds_map = normalize_datasets(datasets)
    nodes, prov_map, _ = parse_surface_messages(messages, provenance)
    ordered = walk_surface_nodes(nodes)
    prov_summary = _collect_provenance(ordered, ds_map, prov_map)
    watermark = build_watermark(prov_summary, locale=locale)
    safe_url = build_safe_callback_url(public_url, callback_path)

    doc_title = title or next(
        (str(n["title"]) for n in ordered if n.get("title")),
        _lbl(locale, "default_title"),
    )
    fragment = render_surface_fragment(messages, datasets, provenance, locale=locale)
    sub_html = f'<p class="av-report-meta">{_esc(subtitle)}</p>' if subtitle else ""
    link_html = (
        f'<a class="av-report-link" href="{escape(safe_url, quote=True)}" rel="noopener noreferrer">'
        f"{_esc(_lbl(locale, 'open_in_avelis'))}</a>"
        if safe_url
        else ""
    )

    return "\n".join(
        [
            "<!doctype html>",
            f'<html lang="{escape(locale, quote=True)}">',
            "<head>",
            '<meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            f"<title>{escape(doc_title, quote=True)}</title>",
            f"<style>{REPORT_CSS}</style>",
            "</head>",
            "<body>",
            '<main class="av-report-shell">',
            f'<header class="av-report-hd"><div><h1>{_esc(doc_title)}</h1>{sub_html}</div></header>',
            fragment,
            f'<footer class="av-report-ft"><span>{_esc(watermark)}</span>{link_html}</footer>',
            "</main>",
            "</body>",
            "</html>",
        ]
    )
