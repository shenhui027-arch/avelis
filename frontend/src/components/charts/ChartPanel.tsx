// 结果的图：后端给出默认图与可切换的候选（同一份数据），这里只负责切换、渲染与导出。KPI 用 HTML，其余懒加载 ECharts。
import { lazy, Suspense, useContext, useMemo, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { createPortal } from "react-dom";

import { useNumberStyle } from "../../api/hooks";
import { Select } from "../controls";
import { ErrorBoundary } from "../ErrorBoundary";
import { Icon } from "../Icon";
import { t } from "../../i18n";
import { formatValue } from "../../numbers";
import { changeColorTone, textWidth, type ChartKind, type ChartKpi, type ChartSpec } from "./chartOption";
import type { EChartHandle } from "./EChart";
import { chartMember, MemberSelection } from "./MemberSelection";

const EChart = lazy(() => import("./EChart"));

export const KIND_LABEL: Record<ChartKind, string> = {
  kpi: t("指标卡"), line: t("折线"), bar: t("条形"), grouped_bar: t("分组柱"), stacked_bar: t("堆叠柱"),
  pie: t("饼图"), column: t("柱形"), dot_plot: t("分类点图"), step_line: t("阶梯线"), histogram: t("直方图"), sunburst: t("旭日图"),
  diverging_bar: t("变化"), donut: t("环形"), multiples: t("多图并排"),
  area: t("面积"), combo: t("柱线"), pareto: t("帕累托"), waterfall: t("瀑布"), heatmap: t("热力"), scatter: t("散点"),
  percent_stacked_bar: t("百分比堆叠"), stacked_area: t("堆叠面积"), funnel: t("漏斗"), treemap: t("矩形树图"), sankey: t("桑基"),
  dumbbell: t("哑铃"), radar: t("雷达"), gauge: t("仪表盘"), calendar: t("日历"),
};

/** 分段按钮里直接列出的候选数；其余放进“更多图表”下拉，窄卡片里也不换成多行。 */
const INLINE_KINDS = 3;

/**
 * 图与表切换：view 为 "table" 时只显示 children（表格）。
 * fill：图随容器高度伸缩（看板卡片、放大查看）。toolbar：不传时切换条在图上方；传入元素时把图种切换与导出收进
 * 这个工具位（看板卡片标题栏），图区只留图本身；传 null 时不显示工具（编辑画布、工具位尚未挂载）。
 */
export function ChartPanel({ charts, title, children, fill = false, toolbar, hideTable = false }: {
  charts: ChartSpec[]; title: string; children?: ReactNode; fill?: boolean; toolbar?: HTMLElement | null; hideTable?: boolean;
}) {
  const style = useNumberStyle();
  const [index, setIndex] = useState(0);
  const [view, setView] = useState<"chart" | "table">("chart");
  const canvas = useRef<EChartHandle>(null);
  const actions = useContext(MemberSelection);
  const selected = actions?.selected;
  const original = charts[Math.min(index, charts.length - 1)];
  const spec = useMemo(() => selected && original?.x?.column === selected.dimension
    ? { ...original, highlight: [selected.value] } : original, [original, selected]);
  if (!spec) return <>{children}</>;
  // 报告插图没有原始结果表：规格里只有画出来的类目，省略了的要去数据集里看
  const table = children ?? <>{spec.omitted_categories ? <p className="av-caption av-chartpanel__note">
    {t("表格只列出图中的类目，完整数据见下方数据集")}</p> : null}<SpecTable spec={spec} /></>;
  // 只有指标卡一个候选时不出切换条；有仪表盘等其他候选时照常可切换
  if (spec.kind === "kpi" && charts.length === 1) return <KpiCards kpis={spec.kpis} />;
  const pick = (i: number) => { setIndex(i); setView("chart"); };
  const more = charts.slice(INLINE_KINDS);
  const download = async () => {
    const url = await canvas.current?.png(textMarks(spec, style) || undefined);
    if (!url) return;
    const a = document.createElement("a");
    a.href = url; a.download = `${title || "chart"}.png`; a.click();
  };
  const inline = toolbar === undefined;
  const pngButton = view === "chart" && spec.kind !== "kpi" ? (!inline
    ? <button type="button" className="av-btn av-btn--ghost av-btn--icon av-btn--sm" onClick={() => void download()}
      title={t("下载图片")} aria-label={t("下载图片")}><Icon name="download" small /></button>
    : <button type="button" className="av-btn av-btn--ghost av-btn--sm" onClick={() => void download()} title={t("下载图片")}>
      <Icon name="download" small />PNG</button>) : null;
  // 外部工具位：一个下拉列出全部图种与表格，旁边是导出；卡片里不再占一行
  const compactBar = toolbar ? createPortal(<span className="av-chartpanel__tools" onClick={(e) => e.stopPropagation()}>
    <Select className="av-chartpanel__pick" label={t("切换图种")} value={view === "table" ? "table" : String(index)}
      onChange={(v) => { if (v === "table") setView("table"); else pick(Number(v)); }}>
      {charts.map((c, i) => <option key={c.kind} value={String(i)}>{KIND_LABEL[c.kind]}</option>)}
      {hideTable ? null : <option value="table">{t("表格")}</option>}
    </Select>
    {pngButton}
  </span>, toolbar) : null;
  return (
    <section className={`av-chartpanel${fill ? " av-chartpanel--fill" : ""}`} aria-label={t("图表")}>
      {compactBar}
      {inline ? <div className="av-chartpanel__bar" onClick={(e) => e.stopPropagation()}>
        <div className="av-chartpanel__kinds">
          <div className="av-seg" role="group" aria-label={t("视图")}>
            {charts.slice(0, INLINE_KINDS).map((c, i) => <button key={c.kind} type="button" aria-pressed={view === "chart" && i === index}
              onClick={() => pick(i)}>{KIND_LABEL[c.kind]}</button>)}
            {hideTable ? null : <button type="button" aria-pressed={view === "table"} onClick={() => setView("table")}><Icon name="table" small />{t("表格")}</button>}
          </div>
          {more.length ? <Select className="av-chartpanel__more" label={t("更多图表")}
            value={view === "chart" && index >= INLINE_KINDS ? String(index) : ""} onChange={(v) => { if (v) pick(Number(v)); }}>
            <option value="" disabled>{t("更多图表")}</option>
            {more.map((c, j) => <option key={c.kind} value={String(INLINE_KINDS + j)}>{KIND_LABEL[c.kind]}</option>)}
          </Select> : null}
        </div>
        {pngButton}
      </div> : null}
      {view === "chart" && spec.title && spec.kind !== "kpi" && inline ? <h3 className="av-chartpanel__title">{spec.title}</h3> : null}
      {view === "table" ? table : spec.kind === "kpi" ? <KpiCards kpis={spec.kpis} /> : <>
        <ErrorBoundary compact label={t("图表渲染失败")}>
          <Suspense fallback={<div className="av-chartpanel__loading" />}>
            <EChart ref={canvas} spec={spec} style={style} label={title} fill={fill}
              onSelectIndex={actions ? index => {
                const member = chartMember(spec, index);
                if (member) actions.select(member.dimension, member.value);
              } : undefined} />
          </Suspense>
        </ErrorBoundary>
        <ChartNote spec={spec} fullTable={children != null} />
      </>}
    </section>
  );
}

/** 图的表格视图：没有原始结果表时（如报告插图），按规格里的类目与系列列出数值。 */
export function SpecTable({ spec }: { spec: ChartSpec }) {
  const style = useNumberStyle();
  // 热力图的值在 cells 里（横 = 时间，纵 = 成员），按成员一行、时间一列铺开
  if (spec.kind === "heatmap" && spec.heatmap) {
    const h = spec.heatmap;
    const value = new Map(h.cells.map(([i, j, v]) => [`${i}:${j}`, v]));
    const unit = spec.series[0]?.unit;
    return (
      <div className="av-table-wrap"><table className="av-table av-spec-table">
        <thead><tr><th>{h.y.label}</th>{spec.categories.map((c, i) => <th key={i} className="av-spec-table__num">{c == null ? "—" : String(c)}</th>)}</tr></thead>
        <tbody>{h.y_categories.map((m, j) => <tr key={j}><td>{m == null ? "—" : String(m)}</td>
          {spec.categories.map((_, i) => <td key={i} className="av-spec-table__num">{formatValue(value.get(`${i}:${j}`) ?? null, unit, style)}</td>)}</tr>)}</tbody>
      </table></div>
    );
  }
  // 桑基图的值在流向里，矩形树图的第二层在 tree 里，仪表盘只有一个值：按各自结构铺成表格
  const unit = spec.series[0]?.unit;
  const name = spec.series[0]?.name ?? "";
  const rows: [string, string, number | null][] | null = spec.kind === "sankey" && spec.flow
    ? spec.flow.links.map((l) => [l.source, l.target, l.value])
    : (spec.kind === "treemap" || spec.kind === "sunburst") && spec.tree?.some((n) => n.children?.length)
      ? spec.tree.flatMap((n) => n.children?.length ? n.children.map((c): [string, string, number] => [n.name, c.name, c.value]) : [[n.name, "", n.value]])
      : null;
  if (rows) {
    return (
      <div className="av-table-wrap"><table className="av-table av-spec-table">
        <thead><tr><th>{spec.kind === "sankey" ? t("来源") : spec.x?.label ?? ""}</th><th>{spec.kind === "sankey" ? t("去向") : t("细分")}</th>
          <th className="av-spec-table__num">{name}</th></tr></thead>
        <tbody>{rows.map(([a, b, v], i) => <tr key={i}><td>{a}</td><td>{b || "—"}</td>
          <td className="av-spec-table__num">{formatValue(v, unit, style)}</td></tr>)}</tbody>
      </table></div>
    );
  }
  if (spec.kind === "gauge" && spec.gauge) {
    const g = spec.gauge;
    return (
      <div className="av-table-wrap"><table className="av-table av-spec-table">
        <thead><tr><th>{g.label}</th><th className="av-spec-table__num">{t("下限")}</th><th className="av-spec-table__num">{t("上限")}</th></tr></thead>
        <tbody><tr><td>{formatValue(g.value, g.unit, style)}</td><td className="av-spec-table__num">{formatValue(g.min, g.unit, style)}</td>
          <td className="av-spec-table__num">{formatValue(g.max, g.unit, style)}</td></tr></tbody>
      </table></div>
    );
  }
  return (
    <div className="av-table-wrap"><table className="av-table av-spec-table">
      <thead><tr><th>{spec.x?.label ?? ""}</th>{spec.series.map((s, i) => <th key={i} className="av-spec-table__num">{s.name}</th>)}</tr></thead>
      <tbody>{spec.categories.map((c, row) => <tr key={row}><td>{c == null ? "—" : String(c)}</td>
        {spec.series.map((s, i) => <td key={i} className="av-spec-table__num">{formatValue(s.values[row], s.unit, style)}</td>)}</tr>)}</tbody>
    </table></div>
  );
}

/** fullTable：表格视图是否为完整结果（问数结果表）；报告插图的表格只含图里的系列，未画出的要去数据集里看。 */
function ChartNote({ spec, fullTable }: { spec: ChartSpec; fullTable: boolean }) {
  const style = useNumberStyle();
  const notes = [
    spec.others ? t("其余 {{count}} 项合并为“其他”", { count: spec.others.count }) : "",
    spec.dropped_series ? (fullTable ? t("另有 {{count}} 个系列未画出，见表格", { count: spec.dropped_series })
      : t("另有 {{count}} 个系列未画出，见下方数据集", { count: spec.dropped_series })) : "",
    omitted(spec, fullTable),
    textMarks(spec, style),
  ].filter(Boolean);
  return notes.length ? <p className="av-caption av-chartpanel__note">{notes.join(" · ")}</p> : null;
}

/** 图上画不出的标注改在图下用文字给出（数值来自规格）：环形图的全部标注，堆叠图的平均值。 */
function textMarks(spec: ChartSpec, style: ReturnType<typeof useNumberStyle>): string {
  if (spec.kind === "stacked_bar") {
    return (spec.marks ?? []).filter((m) => m.type === "average" && m.value != null).map((m) => {
      const s = spec.series[m.series_index];
      return t("{{name}} 平均 {{value}}", { name: s?.name ?? m.series, value: formatValue(m.value, s?.unit, style) });
    }).join(" · ");
  }
  if ((spec.kind !== "donut" && spec.kind !== "pie") || !spec.marks?.length) return "";
  const unit = spec.series[0]?.unit;
  return spec.marks.filter((m) => m.value != null).map((m) => m.type === "average"
    ? t("平均 {{value}}", { value: formatValue(m.value, unit, style) })
    : m.type === "max" ? t("最高 {{x}} {{value}}", { x: m.x == null ? "—" : String(m.x), value: formatValue(m.value, unit, style) })
      : t("最低 {{x}} {{value}}", { x: m.x == null ? "—" : String(m.x), value: formatValue(m.value, unit, style) }))
    .join(" · ");
}

/** 类目截断：展示上限截掉的要说出去哪里看全；前 N 是用户自己的设置，只说明还有几项。 */
function omitted(spec: ChartSpec, fullTable: boolean): string {
  const o = spec.omitted_categories;
  if (!o?.count) return "";
  if (o.reason === "top_n") return t("按前 N 项显示，另有 {{count}} 项未列出", { count: o.count });
  return fullTable ? t("另有 {{count}} 个类目未画出，见表格", { count: o.count })
    : t("另有 {{count}} 个类目未画出，见下方数据集", { count: o.count });
}

/** 差额的量纲：比率之差显示为“个百分点”，其余沿用原单位。 */
/** 差额沿用本期值的单位；无单位的比率、占比、变化率之差用百分点（与后端 measures.like 一致）。 */
function deltaUnit(unit: ChartKpi["unit"]): ChartKpi["unit"] {
  const ofRatio = ["ratio", "share", "rate_change"].includes(String(unit.kind)) && !unit.unit;
  return ofRatio ? { kind: "delta", of_ratio: true } : { ...unit, kind: "delta" };
}

/** 指标卡：本期值为主，有对比期时给出对比值、差额与变化率；颜色只看期望方向，未知时不着色。有走势时在底部画迷你折线。 */
export function KpiCards({ kpis }: { kpis: ChartKpi[] }) {
  const style = useNumberStyle();
  return (
    <div className="av-kpis">
      {kpis.map((k) => {
        const tone = changeColorTone(k.change, k.polarity);
        const value = formatValue(k.value, k.unit, style);
        // 数值字号随卡片宽度与数值本身的长度缩放（--em 为估算的字宽，单位是字号），长数值不截断
        const fit = { "--em": textWidth(value, 1).toFixed(2) } as CSSProperties;
        return (
          <div key={k.column} className={`av-kpi${k.trend ? " has-trend" : ""}`}>
            <span className="av-kpi__label">{k.label}</span>
            <span className="av-kpi__value is-fit" style={fit} title={value}>{value}</span>
            {k.previous != null || k.change != null ? (
              <span className="av-kpi__delta">
                {k.change != null ? <span className={`av-kpi__chg${tone ? ` is-${tone}` : ""}`}>
                  {k.change > 0 ? "▲ " : k.change < 0 ? "▼ " : ""}{formatValue(k.change, deltaUnit(k.unit), style)}
                  {k.rate != null ? ` · ${formatValue(k.rate, { kind: "rate_change" }, style)}` : ""}</span> : null}
                {k.previous != null ? <span className="av-kpi__prev">{k.previous_label ?? t("对比期")} {formatValue(k.previous, k.unit, style)}</span> : null}
              </span>
            ) : null}
            {k.trend ? <Sparkline values={k.trend.values} tone={tone} label={t("{{label}} 走势：{{from}} 至 {{to}}", {
              label: k.label, from: periodText(k.trend.categories[0]), to: periodText(k.trend.categories[k.trend.categories.length - 1]) })} /> : null}
          </div>
        );
      })}
    </div>
  );
}

function periodText(value: string | number | null | undefined): string {
  return value == null ? "—" : String(value);
}

/**
 * 指标卡底部的迷你走势：按期次等距排开，缺测处断开，末点加圆点；只有一个连续段时在线下铺浅色面积。
 * 纯 SVG、随卡片宽度拉伸（线宽不随拉伸变粗），不加载 ECharts。
 */
export function Sparkline({ values, tone, label }: { values: (number | null)[]; tone: string; label: string }) {
  const W = 200, H = 40, PAD = 4;
  const finite = (v: number | null): v is number => v != null && Number.isFinite(v);
  const present = values.filter(finite);
  if (present.length < 2) return null;
  const min = Math.min(...present), max = Math.max(...present), span = max - min || 1;
  const x = (i: number) => PAD + (i * (W - PAD * 2)) / Math.max(1, values.length - 1);
  const y = (v: number) => H - PAD - ((v - min) / span) * (H - PAD * 2);
  let line = "", pen = false, segments = 0, last = -1;
  values.forEach((v, i) => {
    if (!finite(v)) { pen = false; return; }
    if (!pen) segments += 1;
    line += `${pen ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`;
    pen = true; last = i;
  });
  const first = values.findIndex(finite);
  const area = segments === 1 ? `${line}L${x(last).toFixed(1)},${H}L${x(first).toFixed(1)},${H}Z` : "";
  return (
    <svg className={`av-kpi__spark${tone ? ` is-${tone}` : ""}`} viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" role="img" aria-label={label}>
      {area ? <path className="av-kpi__spark-area" d={area} /> : null}
      <path className="av-kpi__spark-line" d={line} vectorEffect="non-scaling-stroke" />
      <path className="av-kpi__spark-dot" d={`M${x(last).toFixed(1)},${y(values[last] as number).toFixed(1)}h0`} vectorEffect="non-scaling-stroke" />
    </svg>
  );
}
