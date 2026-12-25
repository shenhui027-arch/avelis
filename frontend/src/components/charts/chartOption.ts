// 图表规格（后端 charts.recommend 产出，已排序、截断、合并“其他”）→ ECharts 配置。纯函数：不读 DOM，便于单测。
// 视觉规则（石墨·钴靛）：线宽 2px、面积渐变约 16% → 0、柱宽 ≤ 24px 且数据端 3px 圆角、网格线细虚线退后、
// 文字用文字色而不用系列色、数值用无衬线字体（tabular-nums 由 HTML 部分落实）、≥ 2 个系列才有图例；
// 矩形树图 / 热力用 6 档顺序色阶，跨零与正负变化用发散色（朱 ↔ 钴蓝），不用红绿。
import { t } from "../../i18n";
import { formatAxis, formatValue, type NumberStyle, type UnitMeta } from "../../numbers";

export type ChartKind = "kpi" | "line" | "area" | "bar" | "grouped_bar" | "stacked_bar" | "diverging_bar" | "donut" | "multiples"
  | "combo" | "pareto" | "waterfall" | "heatmap" | "scatter" | "percent_stacked_bar" | "stacked_area" | "funnel"
  | "pie" | "column" | "dot_plot" | "histogram" | "step_line" | "sunburst"
  | "treemap" | "sankey" | "dumbbell" | "radar" | "gauge" | "calendar";
type ChartUnit = UnitMeta & { additive?: boolean | null };
export type ChartSeries = { name: string; column: string; label: string; axis: number; mark: "bar" | "line";
  unit: ChartUnit; polarity: "up_good" | "down_good" | null; values: (number | null)[]; other?: boolean };
type Polarity = ChartSeries["polarity"];
export type ChartKpi = { label: string; column: string; unit: ChartUnit; polarity: "up_good" | "down_good" | null;
  value: number | null; previous: number | null; change: number | null; rate: number | null; previous_label: string | null;
  trend?: { categories: (string | number | null)[]; values: (number | null)[] } | null };
type TreeLeaf = { name: string; value: number };
export type ChartSpec = { kind: ChartKind; orientation: "vertical" | "horizontal"; reason: string; title?: string | null;
  x: { column: string; label: string; role: "time" | "dimension"; grain: string | null } | null;
  categories: (string | number | null)[]; series: ChartSeries[]; kpis: ChartKpi[];
  /** 二维堆叠可同时合并两个轴，category_count 是 count 中属于横轴类目的数量。 */
  others: { count: number; category_count?: number | null } | null; dropped_series: number;
  /** 未画出、也没合并进“其他”的类目：display_limit 为展示上限，top_n 为显式的前 N 设置。 */
  omitted_categories?: { count: number; reason: "display_limit" | "top_n" } | null;
  /** 模型经 chart 工具要求的标注：极值点与平均线，后端已按所示数据算好（series_index 指向 series 的下标）。 */
  marks?: ChartMark[] | null;
  /** 要突出的类目（完整显示值）；其余类目弱化。 */
  highlight?: string[] | null;
  /** 帕累托：与类目对齐的累计占比（0–1）。 */
  cumulative?: (number | null)[] | null;
  /** 瀑布：起点（上期合计）与终点（本期合计）；中间各柱为 series[0] 的变化量。 */
  waterfall?: { start: { label: string; value: number | null }; end: { label: string; value: number | null } } | null;
  /** 热力：categories 为横轴（时间），y_categories 为纵轴成员，cells 为 [横下标, 纵下标, 值]。 */
  heatmap?: { y: { column: string; label: string }; y_categories: (string | number | null)[];
    cells: [number, number, number | null][]; min: number | null; max: number | null } | null;
  /** 散点：series 依次为横轴、纵轴与（可选）气泡大小的度量。 */
  points?: { name: string; x: number | null; y: number | null; size: number | null }[] | null;
  shares?: (number | null)[][] | null;
  total?: number | null;
  totals?: (number | null)[] | null;
  conversion?: (number | null)[] | null;
  of_first?: (number | null)[] | null;
  tree?: (TreeLeaf & { children?: TreeLeaf[] | null })[] | null;
  flow?: { nodes: { name: string; depth: 0 | 1 }[]; links: { source: string; target: string; value: number }[] } | null;
  radar?: { indicators: { name: string; max: number; unit: ChartUnit }[]; series: { name: string; values: number[] }[] } | null;
  gauge?: { value: number; min: number; max: number; label: string; unit: ChartUnit } | null;
  calendar?: { range: [string, string]; cells: [string, number | null][]; min: number; max: number } | null };
export type ChartMark = { type: "max" | "min" | "average"; series: string; series_index: number;
  x: string | number | null; value: number | null };

/** 发散色阶：负端（朱）→ 中性 → 正端（钴蓝）。 */
export type DivergingScale = { neg: string; negSoft: string; mid: string; posSoft: string; pos: string };

/** 主题取值：由组件从 CSS 令牌读出后传入。 */
export type ChartTheme = { series: string[];
  /** 6 档顺序色阶（--viz-seq-1..6），由低到高。 */
  seq: string[];
  /** 发散色阶（--viz-div-*）。 */
  div: DivergingScale;
  treeText: string; neutral: string; good: string; bad: string; grid: string; axis: string;
  text: string; muted: string; surface: string; raised?: string; font: string; mono: string;
  /** 事件标注：上游变更用 warn，口径发布用 accent；缺省时退回分类色。 */
  warn?: string; accent?: string;
  /** 浮层阴影（--shadow-overlay），用于提示框。 */
  shadow?: string;
  /** 当前 <html data-theme>，决定注册的 ECharts 主题名。 */
  mode?: "light" | "dark";
  /** 字号比例：chartOption 按卡片尺寸算出，图表文字的设计字号都乘以它。 */
  scale?: number };

/** 时间序列事件标注：上游变更（change）或口径发布（release）。at 与横轴类目对齐（完全相同或前缀匹配）。 */
export type ChartEvent = { at: string; kind: "change" | "release"; label: string };
/** 区间框选结果：from / to 为首尾类目，indices 为框中的类目下标；单系列时带上系列名。 */
export type BrushRange = { series?: string; from: string; to: string; indices: number[] };
/** 可选的交互与标注；都不传时与旧配置完全一致。 */
export type ChartExtras = { brush?: boolean; events?: ChartEvent[] | null };

type Option = Record<string, unknown>;
export type ChartSize = { width: number; height: number };

const BAR = 24;
/** 柱子数据端圆角。 */
const RADIUS = 3;
/** 面积渐变顶端的不透明度。 */
const AREA = 0.16;
/** 网格线：细虚线。 */
const GRID_DASH = [3, 3];

/** 估算单行文字宽度（px）：汉字与全角符号约 1 个字号（等宽字体回退到中文字体时略宽）；等宽字体的半角字符都是 0.6 个字号；
 *  比例字体里标点与空格更窄、大写更宽。纯函数不量 DOM，各项都取略偏宽的值，挑字号和留边时不溢出。 */
export function textWidth(text: string, fontSize: number, mono = false): number {
  let em = 0;
  for (const ch of text) {
    if ((ch.codePointAt(0) ?? 0) >= 0x2e80) em += 1.05;
    else if (mono) em += 0.62;
    else if (/[\s.,:;'"!|()[\]-]/.test(ch)) em += 0.34;
    else if (/[A-Z%@#&mw]/.test(ch)) em += 0.72;
    else em += 0.58;
  }
  return em * fontSize;
}

/** 在 [min, max] 之间取能把最宽的一段文字放进 room 像素的最大整数字号；最小字号仍放不下时由标签截断兜底。 */
export function fitFont(texts: string[], room: number, max: number, min: number, mono = false): number {
  const widest = Math.max(0, ...texts.map((text) => textWidth(text, 1, mono)));
  return widest ? Math.max(min, Math.min(max, Math.floor(room / widest))) : max;
}

/** 没有量到尺寸时（单测、首帧）按推荐高度和常见宽度估算。 */
function boxOf(spec: ChartSpec, size?: ChartSize): ChartSize {
  return size ?? { width: 480, height: chartHeight(spec) };
}

/** 字号比例：以 560 宽、推荐高度为设计尺寸，按宽、高里更紧的一边缩放。分析页里的图保持设计字号；
 *  看板小卡缩小（最小 0.85），放大查看时放大（最大 1.3）。 */
export function fontScale(spec: ChartSpec, size?: ChartSize): number {
  if (!size) return 1;
  const ratio = Math.min(size.width / 560, size.height / chartHeight(spec));
  return Math.round(Math.min(1.3, Math.max(0.85, ratio)) * 100) / 100;
}

/** 设计字号按主题里的比例换算成像素；缩小时不低于 10px（设计字号本身更小的除外）。 */
export function px(theme: ChartTheme, base: number): number {
  return Math.max(Math.min(base, 10), Math.round(base * (theme.scale ?? 1)));
}

/** 折线末端标签要的宽度：按各系列名与末值实际长度留边，最多占图宽的四分之一左右，再长就截断。 */
function endLabelWidth(spec: ChartSpec, style: NumberStyle, theme: ChartTheme, compact: boolean, size?: ChartSize,
  series = spec.series): number {
  const font = px(theme, compact ? 10 : 11);
  const lines = series.flatMap((s) => {
    const last = s.values.findLastIndex((v) => v != null);
    const value = formatValue(last >= 0 ? s.values[last] : null, s.unit, style);
    return compact ? [s.name, value] : [`${s.name}  ${value}`];
  });
  const widest = Math.max(0, ...lines.map((line) => textWidth(line, font)));
  const cap = Math.max(compact ? 48 : 72, boxOf(spec, size).width * (compact ? 0.24 : 0.26));
  return Math.ceil(Math.min(widest + 4, cap));
}

/** 系列颜色按固定顺序分配，“其他”用中性色；颜色跟着系列走，不按排名。 */
export function seriesColor(spec: ChartSpec, index: number, theme: ChartTheme): string {
  return spec.series[index]?.other ? theme.neutral : theme.series[index % theme.series.length];
}

/** 变化的好坏只看期望方向：越高越好时上升为好；方向未知或没有变化时不着色。 */
export function changeColorTone(value: number | null, polarity: Polarity): "ok" | "danger" | "" {
  if (value == null || value === 0 || !polarity) return "";
  return (value > 0) === (polarity === "up_good") ? "ok" : "danger";
}

/** 变化条的颜色：用发散色而不是红绿；好为正端（钴蓝）、坏为负端（朱），未知为中性。 */
export function changeColor(value: number | null, polarity: Polarity, theme: ChartTheme): string {
  const tone = changeColorTone(value, polarity);
  return tone === "ok" ? theme.div.pos : tone === "danger" ? theme.div.neg : theme.neutral;
}

/** #rgb / #rrggbb / rgb() / rgba() → [r, g, b]（0–255）；其他写法返回 null。 */
function parseColor(color: string): [number, number, number] | null {
  const text = color.trim();
  const hex = /^#([0-9a-f]{3}|[0-9a-f]{6})([0-9a-f]{2})?$/i.exec(text);
  if (hex) {
    const h = hex[1].length === 3 ? hex[1].split("").map((c) => c + c).join("") : hex[1];
    const n = parseInt(h, 16);
    return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
  }
  const rgb = /^rgba?\(\s*([\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)/i.exec(text);
  return rgb ? [Number(rgb[1]), Number(rgb[2]), Number(rgb[3])] : null;
}

/** WCAG 相对亮度。 */
function luminance([r, g, b]: [number, number, number]): number {
  const ch = (c: number) => { const s = c / 255; return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4; };
  return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b);
}

/** 在两种文字色里挑与底色对比度更高的一个；颜色解析不了时用第一个。 */
export function inkOn(background: string, ink: string, alternative: string): string {
  const bg = parseColor(background), a = parseColor(ink), b = parseColor(alternative);
  if (!bg || !a || !b) return ink;
  const contrast = (x: number, y: number) => (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
  const l = luminance(bg);
  return contrast(l, luminance(a)) >= contrast(l, luminance(b)) ? ink : alternative;
}

/** 顺序色阶第 i 档（0 起），色阶不足 6 档时取最后一档。 */
function seqAt(theme: ChartTheme, i: number): string {
  return theme.seq[Math.max(0, Math.min(i, theme.seq.length - 1))];
}

/** 推荐高度：横向条按类目数，多图按面板数，其余固定。 */
export function chartHeight(spec: ChartSpec): number {
  if (spec.kind === "multiples") return spec.series.length * 150 + 24;
  if (spec.kind === "donut" || spec.kind === "pie") return 260;
  if (spec.orientation === "horizontal") return Math.max(160, spec.categories.length * (spec.series.length > 1 ? 40 : 28) + 56);
  if (spec.kind === "heatmap") return Math.max(200, (spec.heatmap?.y_categories.length ?? 4) * 28 + 96);
  if (spec.kind === "scatter") return 320;
  return 280;
}

/** #rrggbb / #rgb → rgba；其他写法（如 rgb()）原样返回，交给调用方用整体透明度兜底。 */
export function fade(color: string, alpha: number): string {
  const m = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(color.trim());
  if (!m) return color;
  const hex = m[1].length === 3 ? m[1].split("").map((c) => c + c).join("") : m[1];
  const n = parseInt(hex, 16);
  return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${alpha})`;
}

/** 面积的纵向渐变：线下由浓到无，比单色淡填充更有层次。 */
function areaFill(color: string, strength: number): Option {
  if (fade(color, 0) === color) return { opacity: strength * 0.5 };
  return { color: { type: "linear", x: 0, y: 0, x2: 0, y2: 1,
    colorStops: [{ offset: 0, color: fade(color, strength) }, { offset: 1, color: fade(color, 0) }] } };
}

function axisLabel(theme: ChartTheme) {
  return { color: theme.muted, fontFamily: theme.font, fontSize: px(theme, 11), hideOverlap: true };
}

function valueAxis(unit: UnitMeta, style: NumberStyle, theme: ChartTheme, extra: Option = {}): Option {
  return { type: "value", splitNumber: 4, axisLabel: { ...axisLabel(theme), formatter: (v: number) => formatAxis(v, unit, style) },
    splitLine: { lineStyle: { color: theme.grid, width: 1, type: GRID_DASH } }, axisLine: { show: false }, axisTick: { show: false }, ...extra };
}

function categoryAxis(spec: ChartSpec, theme: ChartTheme, extra: Option = {}): Option {
  return { type: "category", data: spec.categories.map((c) => (c == null ? "—" : String(c))), axisLabel: { ...axisLabel(theme), width: px(theme, 120), overflow: "truncate" },
    axisLine: { lineStyle: { color: theme.axis } }, axisTick: { show: false }, ...extra };
}

function tooltip(spec: ChartSpec, style: NumberStyle, theme: ChartTheme, trigger: "axis" | "item"): Option {
  return {
    ...tipBox(theme), trigger,
    axisPointer: { type: ["line", "area", "step_line", "stacked_area"].includes(spec.kind) ? "line" : "shadow", lineStyle: { color: theme.axis } },
    formatter: (params: unknown) => {
      const items = (Array.isArray(params) ? params : [params]) as { seriesIndex: number; dataIndex: number; name: string; seriesName: string; color?: string }[];
      if (!items.length) return "";
      const index = items[0].dataIndex;
      const rows = items.map((p) => {
        const s = spec.series[p.seriesIndex] ?? spec.series[0];
        const raw = s?.values[p.dataIndex] ?? null;
        const share = spec.shares?.[p.seriesIndex]?.[p.dataIndex];
        const suffix = share == null ? "" : ` · ${formatValue(share, { kind: "share" }, style)}`;
        const name = spec.series.length > 1 ? p.seriesName : s?.label ?? "";
        const color = typeof p.color === "string" ? p.color : seriesColor(spec, p.seriesIndex, theme);
        return { raw, html: tipRow(name, formatValue(raw, s?.unit, style) + suffix, theme, color) };
      }).sort((a, b) => (b.raw ?? -Infinity) - (a.raw ?? -Infinity));
      const total = spec.totals?.[index];
      const lines = rows.map((row) => row.html);
      if (total != null) lines.push(tipRow(t("合计"), formatValue(total, spec.series[0]?.unit, style), theme, theme.neutral));
      return tipHead(category(spec.categories[index] ?? items[0].name)) + lines.join("");
    },
  };
}

function legend(spec: ChartSpec, theme: ChartTheme): Option | undefined {
  if (spec.series.length < 2 || spec.kind === "multiples" || spec.kind === "donut") return undefined;
  return { type: "scroll", top: 0, left: 0, icon: "roundRect", itemWidth: 10, itemHeight: 10, itemGap: 16,
    textStyle: { color: theme.text, fontFamily: theme.font, fontSize: px(theme, 12) }, pageTextStyle: { color: theme.muted } };
}

const DIM = 0.32;

/** 前后都为空的孤立观测：折线画不出线段，只剩数据点，弱化时也不能把点藏掉。 */
function isolated(values: (number | null)[], j: number): boolean {
  return values[j] != null && values[j - 1] == null && values[j + 1] == null;
}

/** 放大末次观测；突出期间时优先保留突出点及孤立观测。 */
function lineAppearance(spec: ChartSpec, index: number, style: NumberStyle, theme: ChartTheme, compact: boolean,
  labelWidth: number, s = spec.series[index]): Option {
  const last = s.values.findLastIndex((v) => v != null);
  const highlighted = !!spec.highlight?.length;
  const data = s.values.map((value, j) => {
    const muted = dimmed(spec, j);
    let symbolSize = 0;
    if (!compact) {
      if (highlighted && !muted) symbolSize = 10;
      else if (j === last && !muted) symbolSize = 9;
      else if ((!highlighted && s.values.length <= 12) || isolated(s.values, j)) symbolSize = 6;
    } else if (value != null && ((highlighted && !muted) || isolated(s.values, j))) {
      symbolSize = 5;
    }
    return { name: category(spec.categories[j]), value, symbolSize, itemStyle: { opacity: muted ? DIM : 1 } };
  });
  const showEnd = spec.series.length <= 3 && last >= 0;
  const { extrema } = pointLabels(spec, index, style);
  return { data, smooth: false, connectNulls: false, symbol: "circle",
    showSymbol: !compact || data.some((point) => point.symbolSize > 0), showAllSymbol: true,
    endLabel: { show: showEnd, color: theme.text, fontFamily: theme.font, fontSize: px(theme, compact ? 10 : 11),
      width: labelWidth, overflow: "truncate",
      // 缩放后末点可变；该点已有极值标注时，只保留标注里的数值。
      formatter: (p?: { value?: unknown; dataIndex?: number }) => extrema.has(p?.dataIndex ?? last) ? "" :
        `${s.name}${compact ? "\n" : "  "}${formatValue(typeof p?.value === "number" ? p.value : s.values[last], s.unit, style)}` },
    labelLayout: { moveOverlap: "shiftY" }, emphasis: { focus: "series" },
    blur: { lineStyle: { opacity: 0.2 }, itemStyle: { opacity: 0.2 }, areaStyle: { opacity: 0.06 } } };
}

function category(c: string | number | null): string {
  return c == null ? "—" : String(c);
}

/** 突出类目时其余类目弱化；没有要求时全部正常。 */
function dimmed(spec: ChartSpec, index: number): boolean {
  return !!spec.highlight?.length && !spec.highlight.includes(category(spec.categories[index]));
}

/** 极值点与平均线：只画规格里给出的标注，位置与数值都来自后端，不在这里计算。 */
function markOptions(spec: ChartSpec, index: number, style: NumberStyle, theme: ChartTheme,
  { horizontal = false, extremaInLabel = false } = {}): Option {
  const s = spec.series[index];
  const marks = (spec.marks ?? []).filter((m) => m.series_index === index && m.value != null);
  if (!s || !marks.length) return {};
  const label = (m: ChartMark) => `${m.type === "max" ? t("最高") : m.type === "min" ? t("最低") : t("平均")} ${formatValue(m.value, s.unit, style)}`;
  const text = { color: theme.text, fontFamily: theme.font, fontSize: px(theme, 11) };
  const stacked = spec.kind === "stacked_bar";
  // 堆叠柱里标注要指向本段的末端：位置 = 同方向前序各段之和 + 本段值（正负分开堆叠，与 ECharts 一致）；标签仍是本段自身的值
  const end = (m: ChartMark) => {
    const v = m.value as number;
    if (!stacked) return v;
    const j = spec.categories.findIndex((c) => category(c) === category(m.x));
    return spec.series.slice(0, index).reduce((sum, other) => {
      const w = j >= 0 ? other.values[j] : null;
      return w != null && (w < 0) === (v < 0) ? sum + w : sum;
    }, v);
  };
  const points = marks.filter((m) => !extremaInLabel && m.type !== "average").map((m) => {
    const at = category(m.x);
    return { name: label(m), coord: horizontal ? [end(m), at] : [at, end(m)], value: m.value,
      label: { ...text, formatter: label(m), position: horizontal ? "right" : "top", distance: 10 } };
  });
  // 堆叠图上平均线画不到本段的位置，改在图下用文字给出（ChartPanel）
  // 横条的类目轴倒序，竖直平均线从图顶画向图底：标签横排在线的起点（图区上方），不压数值轴刻度，也不竖着压在条上。
  const averagePosition = horizontal ? "start" : "insideEndTop";
  const lines = marks.filter((m) => m.type === "average" && !stacked).map((m) => ({ name: label(m), ...(horizontal ? { xAxis: m.value } : { yAxis: m.value }),
    label: { ...text, formatter: label(m), position: averagePosition } }));
  return {
    markPoint: points.length ? { symbol: "circle", symbolSize: 9, itemStyle: { color: theme.surface, borderColor: theme.text, borderWidth: 2 },
      data: points, silent: true } : undefined,
    markLine: lines.length ? { symbol: "none", silent: true, lineStyle: { color: theme.muted, type: "dashed", width: 1 }, data: lines } : undefined,
  };
}

/** 带数值标签的条或端点只显示一份文字。类目显示名相同时，用物化的值定位被标注的观测。 */
function pointLabels(spec: ChartSpec, index: number, style: NumberStyle) {
  const s = spec.series[index];
  const extrema = new Map<number, string[]>();
  for (const mark of spec.marks ?? []) {
    if (mark.series_index !== index || mark.type === "average" || mark.value == null) continue;
    const j = spec.categories.findIndex((c, k) => category(c) === category(mark.x) && s.values[k] === mark.value);
    if (j < 0) continue;
    extrema.set(j, [...(extrema.get(j) ?? []), mark.type === "max" ? t("最高") : t("最低")]);
  }
  const formatter = ({ dataIndex }: { dataIndex: number }) =>
    [formatValue(s.values[dataIndex], s.unit, style), ...(extrema.get(dataIndex) ?? [])].join(" · ");
  return { extrema, formatter };
}

function escape(text: string): string {
  return text.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);
}

/** 横条旁逐行显示类目。紧凑时减少横轴刻度并缩小字号，保留每一行的名称。 */
function layoutAxes(axis: Option | Option[] | undefined, vertical: boolean, compact: boolean, theme: ChartTheme, width?: number,
  timeAxis = false): void {
  for (const a of axis == null ? [] : Array.isArray(axis) ? axis : [axis]) {
    if (compact && a.name) a.name = "";
    if (compact && a.type === "value" && a.interval == null) a.splitNumber = 2;
    if (a.type !== "category" || !Array.isArray(a.data)) continue;
    const label = a.axisLabel as Option;
    if (vertical) {
      const maxWidth = px(theme, compact ? 80 : 120);
      a.axisLabel = { ...label, interval: 0, hideOverlap: false, overflow: "truncate", fontSize: px(theme, compact ? 10 : 11),
        width: Math.min(maxWidth, Math.max(20, (width ?? 480) * 0.25)) };
    } else if (compact && timeAxis) {
      const last = a.data.length - 1;
      a.axisLabel = { ...label, fontSize: px(theme, 10),
        interval: (i: number) => i === 0 || i === Math.round(last / 2) || i === last };
    } else if (compact) {
      const band = (width ?? 320) * 0.75 / Math.max(1, a.data.length);
      a.axisLabel = { ...label, interval: 0, hideOverlap: true, overflow: "truncate", fontSize: px(theme, 10),
        width: Math.max(8, Math.floor(band) - 6) };
    }
  }
}

/** 规格 → ECharts 配置；KPI 用 HTML 渲染。所有图种共享动效、无障碍与紧凑档规则。
 *  extras：可选的区间框选与事件标注，只对横轴为类目 / 时间的图生效。 */
export function chartOption(spec: ChartSpec, style: NumberStyle, theme: ChartTheme, size?: ChartSize,
  extras: ChartExtras = {}): Option & { series: Option[] } {
  const compact = !!size && (size.width < 360 || size.height < Math.min(200, chartHeight(spec)));
  const scaled = { ...theme, scale: fontScale(spec, size) };
  const option = additionalOption(spec, style, scaled, compact, size) ?? standardOption(spec, style, scaled, compact, size);
  if (compact) option.legend = { show: false };
  layoutAxes(option.xAxis as Option | Option[] | undefined, false, compact, scaled, size?.width, spec.x?.role === "time");
  layoutAxes(option.yAxis as Option | Option[] | undefined, true, compact, scaled, size?.width);
  annotate(option, spec, scaled, extras, compact);
  const series = (option.series as Option[] | undefined) ?? [];
  const motion = { animationDuration: 250, animationDurationUpdate: 250, animationEasing: "cubicOut", animationEasingUpdate: "cubicOut" };
  return { ...option, color: theme.series, aria: { enabled: true }, backgroundColor: "transparent",
    textStyle: { fontFamily: theme.font, color: theme.text }, animation: true, ...motion,
    series: series.map((s, i) => {
      const delay = (j = 0) => Math.min(150, i * 16 + j * 5);
      // replaceMerge 重新应用整份系列配置，seriesKey 在两份配置间配对图形。
      return { ...s, ...motion, universalTransition: { enabled: true, seriesKey: `series-${i}` },
        animationDelay: delay, animationDelayUpdate: delay };
    }) };
}

function standardOption(spec: ChartSpec, style: NumberStyle, theme: ChartTheme, compact: boolean, size?: ChartSize): Option {
  const top = !compact && spec.series.length > 1 ? 36 : 12;
  const unit = spec.series[0]?.unit ?? {};
  const horizontal = spec.orientation === "horizontal";
  const radius = horizontal ? [0, RADIUS, RADIUS, 0] : [RADIUS, RADIUS, 0, 0];
  const many = spec.categories.length > 60;

  if (spec.kind === "kpi") return { series: [] };
  if (spec.kind === "donut" || spec.kind === "pie") return donutOption(spec, style, theme, compact, size);

  if (spec.kind === "multiples") {
    const n = spec.series.length;
    const height = size ? Math.min(150, size.height / Math.max(n, 1)) : 150;
    const titleHeight = px(theme, compact ? 14 : 16);
    const gap = titleHeight + 10;
    const endWidth = endLabelWidth(spec, style, theme, compact, size, spec.series.filter((s) => s.mark === "line"));
    return { tooltip: tooltip(spec, style, theme, "axis"), axisPointer: { link: [{ xAxisIndex: "all" }] },
      title: spec.series.map((s, i) => ({ text: s.name, top: i * height, left: 0, padding: 0,
        textStyle: { color: theme.text, fontFamily: theme.font, fontSize: px(theme, compact ? 10 : 12),
          lineHeight: titleHeight, fontWeight: 500 } })),
      grid: spec.series.map((s, i) => ({ left: 8, right: s.mark === "line" && n <= 3 ? endWidth + 12 : 16, top: i * height + gap,
        height: Math.max(1, height - gap - (compact ? 6 : 22)), containLabel: true })),
      xAxis: spec.series.map((_, i) => categoryAxis(spec, theme, { gridIndex: i, axisLabel: { ...axisLabel(theme), show: i === n - 1 } })),
      yAxis: spec.series.map((s, i) => valueAxis(s.unit, style, theme, { gridIndex: i, splitNumber: 2 })),
      series: spec.series.map((s, i) => ({ type: s.mark, name: s.name, xAxisIndex: i, yAxisIndex: i,
        ...(s.mark === "line" ? lineAppearance(spec, i, style, theme, compact, endWidth) : { showSymbol: false,
          data: s.values.map((v, j) => ({ name: category(spec.categories[j]), value: v, itemStyle: { opacity: dimmed(spec, j) ? DIM : 1 } })) }),
        color: seriesColor(spec, i, theme),
        lineStyle: { width: 2 }, barMaxWidth: BAR,
        itemStyle: s.mark === "bar" ? { borderRadius: [RADIUS, RADIUS, 0, 0] } : undefined, ...markOptions(spec, i, style, theme) })) };
  }

  if (spec.kind === "heatmap" && spec.heatmap) return heatmapOption(spec, spec.heatmap, style, theme, compact);
  if (spec.kind === "scatter" && spec.points) return scatterOption(spec, spec.points, style, theme, compact);
  if (spec.kind === "waterfall" && spec.waterfall) return waterfallOption(spec, spec.waterfall, style, theme, compact, size);
  if (spec.kind === "pareto" && spec.cumulative) return paretoOption(spec, spec.cumulative, style, theme, compact);
  if (spec.kind === "combo" && spec.series.length >= 2) return comboOption(spec, style, theme, compact, size);

  const negative = spec.series.some((s) => s.values.some((v) => v != null && v < 0));
  const lineLike = spec.kind === "line" || spec.kind === "area" || spec.kind === "step_line";
  const ranking = horizontal && spec.kind === "bar" && spec.reason === "ranking";
  const labelled = spec.series.length === 1 && !lineLike && (ranking || spec.categories.length <= 20);
  const barLabelSpace = px(theme, spec.marks?.some((m) => m.type !== "average") ? 90 : 56);
  const averaged = spec.kind !== "stacked_bar" && (spec.marks ?? []).some((m) => m.type === "average");
  const endWidth = endLabelWidth(spec, style, theme, compact, size);
  const grid = { left: 8, right: horizontal && labelled ? barLabelSpace : lineLike && spec.series.length <= 3 ? endWidth + 12 : 16,
    top: (!horizontal && labelled) || (horizontal && averaged) ? Math.max(top, 22) : top, bottom: many && !compact ? 48 : 8, containLabel: true };
  const cats = categoryAxis(spec, theme, horizontal ? { inverse: true } : { boundaryGap: !lineLike });
  if (ranking) cats.data = spec.categories.map((c, i) => ({ value: category(c), textStyle: { fontWeight: i < 3 ? 700 : 400 } }));
  // 负值的数值标注在条形外侧：数值轴向负方向留出余量，最长的负值条不顶到边，标注不压住类目轴文字
  const vals = valueAxis(unit, style, theme, labelled && negative ? { boundaryGap: ["18%", 0] } : {});
  const dataZoom = many && !horizontal ? [{ type: "inside" }, { type: "slider", show: !compact, height: 18, bottom: 8, borderColor: theme.grid,
    textStyle: { color: theme.muted }, fillerColor: fade(theme.neutral, 0.12), handleSize: 14 }] : undefined;

  const series = spec.series.map((s, i) => {
    const color = seriesColor(spec, i, theme);
    if (lineLike) {
      // 单条折线与面积图带纵向渐变（约 16% → 0）；多系列折线不填充，互相不遮挡
      const fill = spec.kind === "area" || (spec.kind === "line" && spec.series.length === 1) ? areaFill(color, AREA) : undefined;
      return { type: "line", name: s.name, color, ...lineAppearance(spec, i, style, theme, compact, endWidth),
        lineStyle: { width: 2 }, itemStyle: { borderColor: theme.surface, borderWidth: 2 },
        step: spec.kind === "step_line" ? "end" : undefined, areaStyle: fill,
        ...markOptions(spec, i, style, theme) };
    }
    if (spec.kind === "dot_plot") {
      return { type: "scatter", name: s.name, symbolSize: compact ? 7 : 10, color,
        data: s.values.map((v, j) => ({ value: [v, j], name: category(spec.categories[j]), itemStyle: { opacity: dimmed(spec, j) ? DIM : 1 } })) };
    }
    const histogram = spec.kind === "histogram";
    const diverging = spec.kind === "diverging_bar";
    const labels = labelled ? pointLabels(spec, i, style) : undefined;
    return { type: "bar", name: s.name, barMaxWidth: histogram ? undefined : BAR, stack: spec.kind === "stacked_bar" ? "total" : undefined,
      color, emphasis: { focus: "series" }, barGap: "18%", barCategoryGap: histogram ? "0%" : "32%", showBackground: ranking,
      backgroundStyle: { color: fade(theme.neutral, 0.1), borderRadius: radius },
      // 数值标注放在条形末端外侧：负值在左（或下），正值在右（或上）
      data: s.values.map((v, j) => ({ name: category(spec.categories[j]), value: v, label: labelled ? { position: v != null && v < 0 ? (horizontal ? "left" : "bottom") : (horizontal ? "right" : "top") } : undefined, itemStyle: {
        color: diverging ? changeColor(v, s.polarity, theme) : color, opacity: dimmed(spec, j) ? DIM : 1,
        borderRadius: diverging && v != null && v < 0 ? (horizontal ? [RADIUS, 0, 0, RADIUS] : [0, 0, RADIUS, RADIUS]) : spec.kind === "stacked_bar" || histogram ? 0 : radius,
        borderColor: labels?.extrema.has(j) ? theme.text : spec.kind === "stacked_bar" ? theme.surface : undefined,
        borderWidth: labels?.extrema.has(j) ? 2 : spec.kind === "stacked_bar" ? 1 : 0 } })),
      label: labels ? { show: true, position: horizontal ? "right" : "top", color: theme.muted, fontFamily: theme.font,
        fontSize: px(theme, compact ? 10 : 11), formatter: labels.formatter } : undefined,
      ...markOptions(spec, i, style, theme, { horizontal, extremaInLabel: labelled }) };
  });

  return { grid, legend: legend(spec, theme), tooltip: tooltip(spec, style, theme, "axis"), dataZoom,
    xAxis: horizontal ? vals : cats, yAxis: horizontal ? cats : vals, series };
}

function donutOption(spec: ChartSpec, style: NumberStyle, theme: ChartTheme, compact: boolean, size?: ChartSize): Option {
  const s = spec.series[0];
  const names = spec.categories.map(category);
  const sideLegend = !compact && (size?.width ?? 0) >= 560;
  const share = (i: number) => spec.shares?.[0]?.[i];
  const shareText = (i: number) => share(i) == null ? "" : formatValue(share(i), { kind: "share" }, style);
  const ring = spec.kind === "donut";
  const hasTotal = ring && s?.unit.additive === true && spec.total != null;
  const first = Math.max(0, s?.values.findIndex((v) => v != null && v > 0) ?? 0);
  const [inner, outer] = compact ? [0.42, 0.62] : [0.48, 0.68];
  const geometry = { type: "pie", stillShowZeroSum: false, radius: [ring ? `${inner * 100}%` : 0, `${outer * 100}%`],
    center: [sideLegend ? "33%" : "50%", sideLegend || compact ? "50%" : "43%"] };
  const data = names.map((name, i) => ({ name, value: s?.values[i],
    itemStyle: { color: spec.others && i === names.length - 1 ? theme.neutral : theme.series[i % theme.series.length],
      opacity: dimmed(spec, i) ? DIM : 1 } }));
  // 中心文字放进环的内圈：百分比半径以容器短边的一半为基准；两行文字顶边处的弦长约为内径的 95%，留出边距取 84%。
  // 合计与聚焦时各项的值共用一个字号，取最长的那个能放下的最大字号；名称过长时截断。
  const box = boxOf(spec, size);
  const room = Math.floor(inner * Math.min(box.width, box.height) * 0.84);
  const centerValues = [hasTotal ? formatValue(spec.total, s.unit, style) : "",
    ...(s?.values ?? []).map((v) => formatValue(v, s?.unit, style))].filter(Boolean);
  const valueSize = fitFont(centerValues, room, Math.min(32, Math.max(14, Math.round(room / 5))), 10);
  const captionSize = Math.max(10, Math.min(13, Math.round(valueSize * 0.55)));
  const rich = { value: { color: theme.text, fontFamily: theme.font, fontSize: valueSize, fontWeight: 600,
    lineHeight: Math.round(valueSize * 1.3) },
    caption: { color: theme.muted, fontFamily: theme.font, fontSize: captionSize, lineHeight: Math.round(captionSize * 1.5) } };
  const center = { position: "center", rich, width: room, overflow: "truncate", ellipsis: "…" };
  const centerText = (value: string, caption: string) => `{value|${value}}\n{caption|${caption}}`;
  // 环上的扇区自身绘制中心文字。聚焦一个扇区时其他扇区进入 blur，合计随之让位给该项。
  const series: Option[] = [{ ...geometry, name: s?.name, data, padAngle: 1, itemStyle: { borderRadius: 4 },
    labelLine: { show: false }, label: { show: hasTotal, ...center,
      formatter: ({ dataIndex }: { dataIndex: number }) => hasTotal && dataIndex === first
        ? centerText(formatValue(spec.total, s.unit, style), t("合计")) : "" },
    emphasis: { focus: "self", scaleSize: 3, label: { show: ring, ...center,
      formatter: ({ dataIndex }: { dataIndex: number }) => centerText(formatValue(s?.values[dataIndex], s?.unit, style), names[dataIndex]) } },
    blur: { label: { show: false }, itemStyle: { opacity: 0.55 } } }];
  // 极窄卡片将占比另起一行，避免数字尾部被省略。
  const labelGap = box.width < 280 ? "\n" : "  ";
  // ECharts 饼图普通态与聚焦态共用同一个标签位置。独立、不可交互的透明层只排外部标签。
  series.push({ ...geometry, silent: true, tooltip: { show: false }, legendHoverLink: false, emphasis: { disabled: true },
    data: names.map((name, i) => ({ name, value: s?.values[i], itemStyle: { color: "transparent" } })),
    label: { show: true, position: "outside", color: theme.text, fontFamily: theme.font, fontSize: px(theme, compact ? 10 : 11),
      ...(!sideLegend ? { alignTo: "edge", edgeDistance: compact ? 3 : 8, overflow: "truncate", ellipsis: "…" } : {}),
      formatter: ({ dataIndex }: { dataIndex: number }) => sideLegend ? shareText(dataIndex) : `${names[dataIndex]}${labelGap}${shareText(dataIndex)}`.trim() },
    labelLine: { show: true, length: compact ? 4 : 7, length2: compact ? 3 : 5, lineStyle: { color: theme.axis } },
    labelLayout: { hideOverlap: true } });
  return { tooltip: tooltip(spec, style, theme, "item"), series,
    legend: !compact && names.length >= 2 ? { type: "scroll", data: names, icon: "circle", itemWidth: 8, itemHeight: 8,
      selectedMode: false, ...(sideLegend ? { orient: "vertical", right: 8, top: "middle" } : { left: "center", bottom: 2 }),
      textStyle: { color: theme.text, fontFamily: theme.font, fontSize: px(theme, 11),
        width: Math.max(80, Math.floor(box.width * (sideLegend ? 0.31 : 0.4))), overflow: "truncate", ellipsis: "…" },
      formatter: (name: string) => {
        const i = names.indexOf(name);
        return sideLegend ? [name, formatValue(s?.values[i], s?.unit, style), shareText(i)].filter(Boolean).join("  ") : name;
      } } : undefined };
}

/** 提示框：bg-overlay 底、shadow-overlay、圆角 8px；阴影自带 1px 描边，不再画边框。 */
function tipBox(theme: ChartTheme): Option {
  const shadow = theme.shadow || `0 4px 20px ${fade(theme.neutral, 0.24)}`;
  return { confine: true, backgroundColor: theme.surface, borderColor: theme.shadow ? "transparent" : theme.grid,
    borderWidth: theme.shadow ? 0 : 1, padding: [10, 12],
    extraCssText: `border-radius:8px;box-shadow:${shadow};max-width:95%;font-variant-numeric:tabular-nums;`,
    textStyle: { color: theme.text, fontFamily: theme.font, fontSize: 12 } };
}

function tipHead(text: string): string {
  return `<div style="font-weight:500;margin-bottom:4px">${escape(text)}</div>`;
}

function tipRow(label: string, value: string, theme: ChartTheme, color = theme.series[0]): string {
  return `<div style="display:flex;align-items:center;gap:7px"><span style="width:8px;height:8px;border-radius:50%;flex:none;background:${escape(color)}"></span>` +
    `<span>${escape(label)}</span><span style="margin-left:auto;padding-left:12px;text-align:right;font-variant-numeric:tabular-nums;font-family:${escape(theme.font)}">${escape(value)}</span></div>`;
}

/** 热力：时间 × 成员，颜色用 6 档顺序色阶（跨零时用发散色），格子之间留缝。 */
function heatmapOption(spec: ChartSpec, h: NonNullable<ChartSpec["heatmap"]>, style: NumberStyle, theme: ChartTheme, compact: boolean): Option {
  const s = spec.series[0];
  const unit = s?.unit ?? {};
  const xs = spec.categories.map(category);
  const ys = h.y_categories.map(category);
  const scale = heatScale(h.min, h.max, theme);
  // 突出某些期间时，其余期间的格子弱化（highlight 按横轴类目匹配）
  const toCell = (i: number, j: number, v: number | null) => spec.highlight?.length && dimmed(spec, i)
    ? { value: [i, j, v ?? "-"], itemStyle: { opacity: DIM } } : [i, j, v ?? "-"];
  const data = h.cells.map(([i, j, v]) => toCell(i, j, v));
  // ECharts 热力系列会跳过 null / "-" 坐标，改用底层 custom 系列为空值坐标画淡底格
  const nonEmpty = new Set(h.cells.filter(([, , v]) => v != null).map(([i, j]) => `${i},${j}`));
  const emptyCells: [number, number][] = [];
  for (let i = 0; i < xs.length; i++) {
    for (let j = 0; j < ys.length; j++) {
      if (!nonEmpty.has(`${i},${j}`)) emptyCells.push([i, j]);
    }
  }
  const emptyFill = theme.raised || fade(theme.axis, 0.25);
  const series: Option[] = [{ type: "heatmap", name: s?.name, data,
    itemStyle: { borderColor: theme.surface, borderWidth: 2, borderRadius: 4 },
    emphasis: { itemStyle: { borderColor: theme.text, borderWidth: 1 } } }];
  if (emptyCells.length) {
    series.push({
      type: "custom", z: 1, silent: true, tooltip: { show: false }, data: emptyCells,
      renderItem: (_p: unknown, api: { value: (k: number) => number; coord: (v: [number, number]) => [number, number]; size: (v: [number, number]) => [number, number] }) => {
        const i = api.value(0), j = api.value(1);
        const [cx, cy] = api.coord([i, j]);
        const [bw, bh] = api.size([1, 1]);
        return {
          type: "rect",
          shape: { x: cx - bw / 2, y: cy - bh / 2, width: bw, height: bh, r: 4 },
          style: { fill: emptyFill, stroke: theme.surface, lineWidth: 2, opacity: spec.highlight?.length && dimmed(spec, i) ? DIM : 1 },
        };
      },
    });
  }
  return {
    tooltip: { ...tipBox(theme), trigger: "item", formatter: (p: { value: [number, number, number | string] }) => {
      const [i, j, v] = p.value;
      return tipHead(`${ys[j]} · ${xs[i]}`) + tipRow(s?.name ?? "", formatValue(typeof v === "number" ? v : null, unit, style), theme);
    } },
    grid: { left: 8, right: 16, top: 8, bottom: compact ? 8 : 48, containLabel: true },
    xAxis: { type: "category", data: xs, axisLabel: axisLabel(theme), axisLine: { show: false }, axisTick: { show: false }, splitArea: { show: false } },
    yAxis: { type: "category", data: ys, inverse: true, axisLabel: { ...axisLabel(theme), width: px(theme, 120), overflow: "truncate" },
      axisLine: { show: false }, axisTick: { show: false } },
    visualMap: { ...scale, show: !compact, type: "continuous", seriesIndex: 0, calculable: false, orient: "horizontal", left: "center", bottom: 0,
      itemWidth: 10, itemHeight: 160, text: [formatAxis(scale.max, unit, style), formatAxis(scale.min, unit, style)],
      textStyle: { color: theme.muted, fontFamily: theme.font, fontSize: px(theme, 11) } },
    series };
}

/** 散点 / 气泡：横纵轴各是一个度量，第三个度量决定气泡大小（面积与值成正比）。 */
function scatterOption(spec: ChartSpec, points: NonNullable<ChartSpec["points"]>, style: NumberStyle, theme: ChartTheme, compact: boolean): Option {
  const [sx, sy, ss] = spec.series;
  const color = theme.series[0];
  const biggest = Math.max(0, ...points.map((p) => Math.abs(p.size ?? 0)));
  const radius = (size: number | null) => ss && biggest && size != null ? 10 + 30 * Math.sqrt(Math.abs(size) / biggest) : 12;
  const name = (text: string | undefined) => ({ name: compact ? "" : text ?? "", nameTextStyle: { color: theme.muted, fontFamily: theme.font, fontSize: px(theme, 11) } });
  const labelled = points.length <= 15;
  return {
    tooltip: { ...tipBox(theme), trigger: "item", formatter: (p: { dataIndex: number }) => {
      const point = points[p.dataIndex];
      if (!point) return "";
      const values = [point.x, point.y, point.size];
      return tipHead(point.name) + [sx, sy, ss].flatMap((s, i) => s ? [{ s, v: values[i] }] : [])
        .sort((a, b) => (b.v ?? -Infinity) - (a.v ?? -Infinity))
        .map(({ s, v }) => tipRow(s.name, formatValue(v, s.unit, style), theme, color)).join("");
    } },
    grid: { left: 8, right: 24, top: compact ? 10 : 28, bottom: compact ? 8 : 28, containLabel: true },
    xAxis: valueAxis(sx?.unit ?? {}, style, theme, { scale: true, nameLocation: "middle", nameGap: 26, ...name(sx?.name) }),
    yAxis: valueAxis(sy?.unit ?? {}, style, theme, { scale: true, ...name(sy?.name) }),
    series: [{ type: "scatter", data: points.map((p, i) => ({ name: p.name, value: [p.x, p.y],
      symbolSize: radius(p.size),
      itemStyle: { color: fade(color, 0.55), borderColor: color, borderWidth: 1.5,
        opacity: spec.highlight?.length && !spec.highlight.includes(p.name) ? DIM : 1 },
      label: labelled ? { show: true, position: "right", formatter: () => p.name, color: theme.muted, fontFamily: theme.font,
        fontSize: px(theme, compact ? 10 : 11), width: compact ? 60 : 120, overflow: "truncate" } : undefined,
      z: points.length - i })),
      labelLayout: { hideOverlap: true }, emphasis: { focus: "self", itemStyle: { color } } }] };
}

/** 瀑布：上期合计 → 各成员的增减（浮动柱）→ 本期合计。累计跨到负值时退回为变化条。 */
function waterfallOption(spec: ChartSpec, w: NonNullable<ChartSpec["waterfall"]>, style: NumberStyle, theme: ChartTheme,
  compact: boolean, size?: ChartSize): Option {
  const s = spec.series[0];
  const unit = s?.unit ?? {};
  const levelUnit = unit.kind === "delta" ? { ...unit, kind: unit.of_ratio ? "ratio" : "level" } : unit;
  const deltaUnit = { ...unit, kind: "delta", of_ratio: unit.of_ratio || unit.kind === "share" };
  const deltas = s?.values ?? [];
  const floor: (number | null)[] = [0];
  let run = w.start.value ?? 0;
  for (const d of deltas) {
    floor.push(d == null ? null : d >= 0 ? run : run + d);
    run += d ?? 0;
  }
  floor.push(0);
  if ((w.start.value ?? 0) < 0 || (w.end.value ?? 0) < 0 || floor.some((v) => v != null && v < 0)) {
    return standardOption({ ...spec, kind: "diverging_bar", waterfall: null }, style, theme, compact, size);
  }
  // 期望方向已知时增减按好坏取发散色两端；未知时增为正端、减为负端，只表示方向
  const tone = (d: number) => s?.polarity ? changeColor(d, s.polarity, theme) : d >= 0 ? theme.div.pos : theme.div.neg;
  const cats = [w.start.label, ...spec.categories.map(category), w.end.label];
  const bars = [
    { value: w.start.value, delta: null as number | null, itemStyle: { color: theme.neutral, opacity: 1 } },
    ...deltas.map((d, j) => ({ value: d == null ? null : Math.abs(d), delta: d,
      itemStyle: { color: d == null || (spec.others && j === deltas.length - 1) ? theme.neutral : tone(d), opacity: dimmed(spec, j) ? DIM : 1 } })),
    { value: w.end.value, delta: null as number | null, itemStyle: { color: theme.series[0], opacity: 1 } },
  ];
  const text = (i: number) => i === 0 || i === bars.length - 1
    ? formatValue(bars[i].value, levelUnit, style) : formatValue(bars[i].delta, deltaUnit, style);
  return {
    tooltip: { ...tipBox(theme), trigger: "axis", axisPointer: { type: "shadow" }, formatter: (params: unknown) => {
      const p = (Array.isArray(params) ? params : [params])[0] as { dataIndex: number } | undefined;
      return p ? tipHead(cats[p.dataIndex]) + tipRow(s?.name ?? "", text(p.dataIndex), theme, bars[p.dataIndex].itemStyle.color) : "";
    } },
    grid: { left: 8, right: 16, top: 24, bottom: 8, containLabel: true },
    xAxis: categoryAxis({ ...spec, categories: cats }, theme),
    yAxis: valueAxis(levelUnit, style, theme),
    series: [
      { type: "bar", stack: "waterfall", data: floor, itemStyle: { color: "transparent" }, silent: true, tooltip: { show: false },
        emphasis: { disabled: true } },
      { type: "bar", stack: "waterfall", name: s?.name, barMaxWidth: 32, data: bars.map(({ value, itemStyle }) => ({ value, itemStyle })),
        itemStyle: { borderRadius: RADIUS },
        labelLayout: { hideOverlap: true },
        label: { show: cats.length <= 16, position: "top", color: theme.muted, fontFamily: theme.font, fontSize: px(theme, compact ? 10 : 11),
          formatter: (p: { dataIndex: number }) => text(p.dataIndex) } },
    ] };
}

/** 帕累托：降序柱 + 累计占比折线（右轴 0–100%），80% 处一条参考虚线。 */
function paretoOption(spec: ChartSpec, cumulative: (number | null)[], style: NumberStyle, theme: ChartTheme, compact: boolean): Option {
  const s = spec.series[0];
  const color = seriesColor(spec, 0, theme);
  const share = t("累计占比");
  return {
    legend: { top: 0, left: 0, icon: "roundRect", itemWidth: 10, itemHeight: 10, itemGap: 16, data: [s?.name ?? "", share],
      textStyle: { color: theme.text, fontFamily: theme.font, fontSize: px(theme, 12) } },
    tooltip: { ...tipBox(theme), trigger: "axis", axisPointer: { type: "shadow" }, formatter: (params: unknown) => {
      const p = (Array.isArray(params) ? params : [params])[0] as { dataIndex: number; name: string } | undefined;
      if (!p) return "";
      const c = cumulative[p.dataIndex], v = s?.values[p.dataIndex];
      const valueRow = tipRow(s?.name ?? "", formatValue(v, s?.unit, style), theme, color);
      const shareRow = tipRow(share, formatValue(c, { kind: "share" }, style), theme, theme.series[2]);
      return tipHead(p.name) + ((c ?? -Infinity) > (v ?? -Infinity) ? shareRow + valueRow : valueRow + shareRow);
    } },
    grid: { left: 8, right: 16, top: compact ? 12 : 36, bottom: 8, containLabel: true },
    xAxis: categoryAxis(spec, theme),
    yAxis: [valueAxis(s?.unit ?? {}, style, theme),
      { type: "value", min: 0, max: 1, interval: 0.25, splitLine: { show: false }, axisLine: { show: false }, axisTick: { show: false },
        axisLabel: { ...axisLabel(theme), formatter: (v: number) => `${Math.round(v * 100)}%` } }],
    series: [
      { type: "bar", name: s?.name, barMaxWidth: BAR, color, data: (s?.values ?? []).map((v, j) => ({ value: v, itemStyle: {
        color: spec.others && j === spec.categories.length - 1 ? theme.neutral : color, opacity: dimmed(spec, j) ? DIM : 1,
        borderRadius: [RADIUS, RADIUS, 0, 0] } })), ...markOptions(spec, 0, style, theme) },
      { type: "line", name: share, yAxisIndex: 1, color: theme.series[2], lineStyle: { width: 2 },
        ...lineAppearance(spec, 0, style, theme, compact, 0, { ...s, name: share, unit: { kind: "share" }, values: cumulative }),
        endLabel: { show: false },
        itemStyle: { borderColor: theme.surface, borderWidth: 2 },
        markLine: { symbol: "none", silent: true, lineStyle: { color: theme.muted, type: "dashed", width: 1 },
          label: { color: theme.muted, fontFamily: theme.font, fontSize: px(theme, 11), formatter: "80%", position: "insideEndTop" }, data: [{ yAxis: 0.8 }] } },
    ] };
}

/** 柱线组合：mark 决定画法，axis 决定左右轴；两个单位不同的度量放在一张图里对照。 */
function comboOption(spec: ChartSpec, style: NumberStyle, theme: ChartTheme, compact: boolean, size?: ChartSize): Option {
  const axes = Math.min(2, Math.max(...spec.series.map((s) => s.axis)) + 1);
  const unitOf = (axis: number) => spec.series.find((s) => s.axis === axis)?.unit ?? {};
  const yAxis = Array.from({ length: axes }, (_, i) => valueAxis(unitOf(i), style, theme, i ? { splitLine: { show: false } } : {}));
  const primaryEndLabel = spec.series.length <= 3 && spec.series.some(s => s.mark === "line" && s.axis === 0);
  const endWidth = endLabelWidth(spec, style, theme, compact, size, spec.series.filter((s) => s.mark === "line" && s.axis === 0));
  return { grid: { left: 8, right: primaryEndLabel ? endWidth + 12 : 16, top: compact ? 12 : 36, bottom: 8, containLabel: true },
    legend: legend(spec, theme), tooltip: tooltip(spec, style, theme, "axis"),
    xAxis: categoryAxis(spec, theme), yAxis,
    series: spec.series.map((s, i) => {
      const color = seriesColor(spec, i, theme);
      const axis = Math.min(s.axis, axes - 1);
      return s.mark === "line"
        ? { type: "line", name: s.name, yAxisIndex: axis, ...lineAppearance(spec, i, style, theme, compact, endWidth), color, lineStyle: { width: 2 },
          ...(axis === 1 ? { endLabel: { show: false } } : {}),
          itemStyle: { borderColor: theme.surface, borderWidth: 2 }, z: 3, ...markOptions(spec, i, style, theme) }
        : { type: "bar", name: s.name, yAxisIndex: axis, barMaxWidth: BAR, color,
          data: s.values.map((v, j) => ({ name: category(spec.categories[j]), value: v, itemStyle: { color, opacity: dimmed(spec, j) ? DIM : 1, borderRadius: [RADIUS, RADIUS, 0, 0] } })),
          ...markOptions(spec, i, style, theme) };
    }) };
}

/** 只消费后端的原值和占比。零合计时占比为空，保留类目位置。 */
function splitStackOption(spec: ChartSpec, style: NumberStyle, theme: ChartTheme, compact: boolean, size?: ChartSize): Option {
  const area = spec.kind === "stacked_area";
  const horizontal = !area && spec.orientation === "horizontal";
  const hasLegend = !compact && spec.series.length > 1;
  const hasEndLabels = area && spec.series.length <= 3;
  const endWidth = endLabelWidth(spec, style, theme, compact, size);
  const cats = categoryAxis(spec, theme, { boundaryGap: !area, inverse: horizontal });
  const axis = area
    ? valueAxis(spec.series[0]?.unit ?? {}, style, theme, { min: 0 })
    : valueAxis({ kind: "share" }, style, theme, { min: 0, max: 1, interval: 0.25, splitNumber: 4 });
  return {
    legend: hasLegend ? legend(spec, theme) : undefined,
    tooltip: tooltip(spec, style, theme, "axis"),
    grid: { left: 8, right: hasEndLabels ? endWidth + 12 : 12, top: hasLegend ? 36 : 12, bottom: 8, containLabel: true },
    xAxis: horizontal ? axis : cats,
    yAxis: horizontal ? cats : axis,
    series: spec.series.map((s, i) => {
      const color = seriesColor(spec, i, theme);
      if (area) {
        const paint = areaCategoryColor(spec, s.values, color);
        return { type: "line", name: s.name, stack: "total", color,
          ...lineAppearance(spec, i, style, theme, compact, endWidth),
          areaStyle: { color: paint, opacity: 0.48 }, lineStyle: { color: paint, width: 2 },
          itemStyle: { borderColor: theme.surface, borderWidth: 1.5 } };
      }
      return { type: "bar", name: s.name, stack: "total", barMaxWidth: BAR, barGap: "12%", barCategoryGap: "36%",
        color, emphasis: { focus: "series" }, blur: { itemStyle: { opacity: 0.18 } },
        data: (spec.shares?.[i] ?? []).map((value, j) => ({ name: category(spec.categories[j]), value,
          itemStyle: { opacity: dimmed(spec, j) ? DIM : 1 } })) };
    }),
  };
}

/** 面积没有逐点透明度，按类目中点切换填色。小卡不画折线点时仍能辨别突出期间。 */
function areaCategoryColor(spec: ChartSpec, values: (number | null)[], color: string) {
  if (!spec.highlight?.length) return color;
  const first = values.findIndex((v) => v != null);
  const last = values.findLastIndex((v) => v != null);
  if (first < 0) return color;
  const muted = fade(color, DIM);
  let current = dimmed(spec, first) ? muted : color;
  if (last === first) return current;
  const colorStops = [{ offset: 0, color: current }];
  for (let j = first + 1; j <= last; j++) {
    const next = dimmed(spec, j) ? muted : color;
    if (next === current) continue;
    const offset = (j - first - 0.5) / (last - first);
    colorStops.push({ offset, color: current }, { offset, color: next });
    current = next;
  }
  colorStops.push({ offset: 1, color: current });
  return { type: "linear", x: 0, y: 0, x2: 1, y2: 0, colorStops };
}

function funnelOption(spec: ChartSpec, style: NumberStyle, theme: ChartTheme, compact: boolean, size?: ChartSize): Option {
  const s = spec.series[0];
  const share = (value: number | null | undefined) => formatValue(value, { kind: "share" }, style);
  const color = (i: number) => theme.series[i % theme.series.length];
  const labelRoom = compact ? 0.48 : 0.39;
  return {
    tooltip: { ...tipBox(theme), trigger: "item", formatter: (p: { dataIndex: number }) => {
      const i = p.dataIndex;
      return tipHead(category(spec.categories[i])) + [
        tipRow(s.label, formatValue(s.values[i], s.unit, style), theme, color(i)),
        tipRow(t("相对上一项"), share(spec.conversion?.[i]), theme, color(i)),
        tipRow(t("相对首项"), share(spec.of_first?.[i]), theme, color(i)),
      ].join("");
    } },
    series: [{ type: "funnel", name: s.name, top: 8, bottom: 8, left: "3%",
      right: `${labelRoom * 100}%`, gap: 3, min: 0, sort: "none", funnelAlign: "center",
      itemStyle: { borderColor: theme.surface, borderWidth: 1 },
      label: { show: true, position: "right", color: theme.text, fontFamily: theme.font, fontSize: px(theme, compact ? 10 : 11),
        width: size ? Math.max(1, Math.floor(size.width * labelRoom) - 16) : undefined, overflow: "truncate",
        formatter: (p: { name: string; dataIndex: number }) => {
          const rate = spec.conversion?.[p.dataIndex];
          const item = `${p.name} ${formatValue(s.values[p.dataIndex], s.unit, style)}`;
          return p.dataIndex === 0 ? item : `${item} · ${share(rate)}`;
        } },
      labelLine: { show: true, length: compact ? 5 : 10, lineStyle: { color: theme.axis } },
      labelLayout: { hideOverlap: true }, emphasis: { focus: "self" },
      data: spec.categories.map((c, i) => ({ name: category(c), value: s.values[i],
        itemStyle: { color: color(i), opacity: dimmed(spec, i) ? DIM : 1 } })) }],
  };
}

/** 矩形树图着色：父节点取顺序色阶第 1 档作底，叶子按值在全部叶子的范围里线性落到第 2–6 档；
 *  同一颜色代表同一量级。标签色按底色在文字色与底面色里挑对比更高的一个。 */
export function treeColors(tree: NonNullable<ChartSpec["tree"]>, theme: ChartTheme) {
  const leaves = tree.flatMap((node) => node.children?.length ? node.children.map((c) => c.value) : [node.value]);
  const lo = Math.min(...leaves), hi = Math.max(...leaves);
  const tier = (v: number) => hi > lo ? 1 + Math.min(4, Math.floor(((v - lo) / (hi - lo)) * 5)) : 3;
  const paint = (color: string) => {
    const ink = inkOn(color, theme.treeText, theme.surface);
    return { itemStyle: { color }, label: { color: ink }, upperLabel: { color: ink } };
  };
  return tree.map((node) => node.children?.length
    ? { ...node, ...paint(seqAt(theme, 0)), children: node.children.map((c) => ({ ...c, ...paint(seqAt(theme, tier(c.value))) })) }
    : { ...node, ...paint(seqAt(theme, tier(node.value))) });
}

function treemapOption(spec: ChartSpec, style: NumberStyle, theme: ChartTheme, compact: boolean): Option {
  const s = spec.series[0];
  type TreeItem = { name: string; value: number; treeAncestors?: { name: string }[]; treePathInfo?: { name: string }[] };
  const label = { color: theme.treeText, fontFamily: theme.font, fontSize: px(theme, compact ? 10 : 11), overflow: "truncate" };
  return {
    tooltip: { ...tipBox(theme), trigger: "item", formatter: (p: TreeItem) => {
      const path = (p.treeAncestors ?? p.treePathInfo)?.slice(1).map((item) => item.name).join(" / ");
      return tipHead(path || p.name) + tipRow(s?.label ?? "", formatValue(p.value, s?.unit, style), theme);
    } },
    series: spec.kind === "sunburst" ? [{ type: "sunburst", name: s?.label, data: spec.tree, radius: ["12%", "93%"],
      sort: null, nodeClick: "rootToNode", minAngle: 0, itemStyle: { borderColor: theme.surface, borderWidth: 1 },
      label: { fontFamily: theme.font, fontSize: px(theme, compact ? 10 : 12), minAngle: 15, overflow: "truncate" },
      emphasis: { focus: "ancestor" } }] : [{ type: "treemap", name: s?.label, data: treeColors(spec.tree ?? [], theme), left: 4, right: 4, top: 4, bottom: compact ? 4 : 30,
      sort: false, nodeClick: "zoomToNode", roam: false, visibleMin: 0,
      label: { ...label, show: true, padding: compact ? 2 : 3,
        formatter: (p: TreeItem) => `${p.name}\n${formatValue(p.value, s?.unit, style)}` },
      upperLabel: { ...label, show: true, height: px(theme, compact ? 14 : 18), fontWeight: 600 },
      labelLayout: { hideOverlap: true },
      // 第 0 层是虚拟根，不能为它的标签预留一行。颜色已在节点上按 6 档顺序色阶写好。
      levels: [{ upperLabel: { show: false }, itemStyle: { borderWidth: 0, gapWidth: 3 } },
        { itemStyle: { borderColor: theme.surface, borderWidth: 1, gapWidth: 2 } }],
      breadcrumb: { show: !compact, left: 4, bottom: 3, height: 20, itemStyle: { color: theme.surface,
        borderColor: theme.grid, textStyle: { color: theme.text, fontFamily: theme.font, fontSize: px(theme, 11) } } },
      emphasis: { focus: "descendant", itemStyle: { borderColor: theme.series[0] } } }],
  };
}

function sankeyOption(spec: ChartSpec, flow: NonNullable<ChartSpec["flow"]>, style: NumberStyle,
  theme: ChartTheme, compact: boolean): Option {
  const s = spec.series[0];
  const color = (depth: number) => theme.series[depth % theme.series.length];
  type FlowItem = { dataType: string; name: string; value: number;
    data: { name?: string; depth?: number; source?: string; target?: string; value?: number } };
  return {
    tooltip: { ...tipBox(theme), trigger: "item", formatter: (p: FlowItem) => {
      const edge = p.dataType === "edge";
      const title = edge ? `${p.data.source} → ${p.data.target}` : p.name;
      return tipHead(title) + tipRow(s?.label ?? "", formatValue(p.value, s?.unit, style), theme, color(p.data.depth ?? 0));
    } },
    series: [{ type: "sankey", name: s?.label, top: 8, bottom: 8, left: 8, right: 8,
      nodeWidth: compact ? 7 : 12, nodeGap: compact ? 2 : 4, draggable: false, nodeAlign: "justify",
      data: flow.nodes.map((n) => ({ name: n.name, depth: n.depth, itemStyle: { color: color(n.depth) },
        label: { position: n.depth === 0 ? "right" : "left" } })),
      links: flow.links, lineStyle: { color: "gradient", opacity: 0.3, curveness: 0.5 },
      label: { show: true, color: theme.text, fontFamily: theme.font, fontSize: px(theme, compact ? 10 : 11),
        textBorderColor: theme.surface, textBorderWidth: 2, width: px(theme, compact ? 82 : 100), overflow: "truncate" },
      labelLayout: { hideOverlap: true }, emphasis: { focus: "adjacency", lineStyle: { opacity: 0.7 } } }],
  };
}

/** 每对观测共用一条类目轴。空端点保留缺口，不用 0 补线。 */
function dumbbellOption(spec: ChartSpec, style: NumberStyle, theme: ChartTheme, compact: boolean): Option {
  const [previous, current] = spec.series;
  const links = spec.categories.flatMap((_, j) => {
    const a = previous.values[j], b = current.values[j];
    return a == null || b == null ? [] : [[
      { coord: [a, j], lineStyle: { opacity: dimmed(spec, j) ? DIM : 1 } },
      { coord: [b, j] },
    ]];
  });
  return {
    legend: compact ? undefined : { ...legend(spec, theme), selectedMode: false },
    tooltip: tooltip(spec, style, theme, "axis"),
    grid: { left: 8, right: 16, top: compact ? 10 : 36, bottom: 8, containLabel: true },
    xAxis: valueAxis(current.unit, style, theme, { scale: true, boundaryGap: ["24%", "24%"] }),
    yAxis: categoryAxis(spec, theme, { inverse: true }),
    series: spec.series.map((s, i) => {
      const color = seriesColor(spec, i, theme);
      const labels = pointLabels(spec, i, style);
      return { type: "scatter", name: s.name, symbol: "circle", symbolSize: i === 0 ? 10 : 7, z: 3 + i,
        data: s.values.map((v, j) => {
          const other = spec.series[1 - i].values[j];
          const left = v == null || other == null || v === other ? i === 0 : v < other;
          // 窄卡片里标签放在点上方：朝左的标签会压到类目轴文字上
          return { name: category(spec.categories[j]), value: [v, j], label: { position: compact ? "top" : left ? "left" : "right" },
            itemStyle: { opacity: dimmed(spec, j) ? DIM : 1,
              ...(labels.extrema.has(j) ? { borderColor: theme.text, borderWidth: 3 } : {}) } };
        }),
        label: { show: true, formatter: labels.formatter, fontSize: px(theme, compact ? 10 : 11),
          color: theme.text, fontFamily: theme.font },
        labelLayout: { hideOverlap: true },
        itemStyle: { color: i === 0 ? theme.surface : color, borderColor: color, borderWidth: 2 },
        markLine: i === 0 ? { symbol: "none", silent: true, label: { show: false }, lineStyle: {
          color: theme.neutral, type: "solid", width: 2 }, data: links, z: 1 } : undefined };
    }),
  };
}

function radarOption(spec: ChartSpec, radar: NonNullable<ChartSpec["radar"]>, style: NumberStyle,
  theme: ChartTheme, compact: boolean): Option {
  const hasLegend = !compact && radar.series.length > 1;
  return {
    legend: hasLegend ? { ...legend(spec, theme), type: "scroll", top: 0, left: 0,
      textStyle: { color: theme.text, fontFamily: theme.font }, data: radar.series.map((s) => s.name) } : undefined,
    tooltip: { ...tipBox(theme), trigger: "item", formatter: (p: { dataIndex: number }) => {
      const s = radar.series[p.dataIndex];
      const color = theme.series[p.dataIndex % theme.series.length];
      return tipHead(s.name) + radar.indicators.map((ind, i) =>
        tipRow(ind.name, formatValue(s.values[i], ind.unit, style), theme, color)).join("");
    } },
    radar: { indicator: radar.indicators.map(({ name, max }) => ({ name, min: 0, max })), shape: "polygon",
      center: ["50%", hasLegend ? "56%" : "50%"], radius: compact ? "60%" : "63%", splitNumber: compact ? 2 : 4,
      axisName: { color: theme.text, fontFamily: theme.font, fontSize: px(theme, compact ? 10 : 11), width: px(theme, 76), overflow: "truncate" },
      axisNameGap: compact ? 4 : 8, axisLine: { lineStyle: { color: theme.axis } },
      splitLine: { lineStyle: { color: theme.grid } }, splitArea: { show: false } },
    series: [{ type: "radar", symbolSize: compact ? 3 : 5, lineStyle: { width: 2 }, emphasis: { focus: "self" },
      data: radar.series.map((s, i) => {
        const color = theme.series[i % theme.series.length];
        return { name: s.name, value: s.values, itemStyle: { color }, lineStyle: { color },
          areaStyle: { color, opacity: 0.10 } };
      }) }],
  };
}

function gaugeOption(spec: ChartSpec, gauge: NonNullable<ChartSpec["gauge"]>, style: NumberStyle,
  theme: ChartTheme, compact: boolean, size?: ChartSize): Option {
  const width = compact ? 7 : 10;
  const valueText = (v: number) => formatValue(v, gauge.unit, style);
  // 读数与名称放在弧线内圈：半径 80% 以容器短边的一半为基准，横排可用宽度取内圈直径的 80%。
  const box = boxOf(spec, size);
  const radius = 0.8 * Math.min(box.width, box.height) / 2;
  const room = Math.max(40, Math.floor((radius - width - 4) * 2 * 0.8));
  const valueSize = fitFont([valueText(gauge.value)], room, Math.min(34, Math.max(14, Math.round(radius / 3.8))), 12);
  return {
    tooltip: { ...tipBox(theme), trigger: "item",
      formatter: () => tipRow(gauge.label, valueText(gauge.value), theme) },
    series: [{ type: "gauge", name: gauge.label, min: gauge.min, max: gauge.max, radius: "80%",
      startAngle: 220, endAngle: -40, axisLine: { roundCap: true, lineStyle: { width, color: [[1, theme.grid]] } },
      progress: { show: true, roundCap: true, width, itemStyle: { color: theme.series[0] } },
      pointer: { show: false }, splitNumber: 1, axisTick: { show: false }, splitLine: { show: false, length: 0, distance: 0 },
      axisLabel: { show: true, distance: width + 4, formatter: valueText,
        color: theme.muted, fontFamily: theme.font, fontSize: px(theme, compact ? 10 : 11) },
      detail: { formatter: valueText, valueAnimation: false, offsetCenter: [0, "-4%"],
        color: theme.text, fontFamily: theme.font, fontSize: valueSize, fontWeight: 600, width: room, overflow: "truncate" },
      title: { offsetCenter: [0, "30%"], color: theme.muted, fontFamily: theme.font, fontSize: px(theme, compact ? 10 : 12),
        width: room, overflow: "truncate" }, data: [{ name: gauge.label, value: gauge.value }] }],
  };
}

/** 跨零时用发散色阶并围绕零对称，保证中性色对应零；否则用 6 档顺序色阶。常数区间也给 visualMap 非零跨度。 */
function heatScale(min: number | null, max: number | null, theme: ChartTheme) {
  const low = min ?? 0;
  const high = max ?? low;
  if (low < 0 && high > 0) {
    const extent = Math.max(-low, high);
    const d = theme.div;
    return { min: -extent, max: extent, inRange: { color: [d.neg, d.negSoft, d.mid, d.posSoft, d.pos] } };
  }
  return { min: low, max: high === low ? low + 1 : high, inRange: { color: [...theme.seq] } };
}

function calendarOption(spec: ChartSpec, cal: NonNullable<ChartSpec["calendar"]>, style: NumberStyle,
  theme: ChartTheme, compact: boolean, size?: ChartSize): Option {
  const s = spec.series[0];
  const weekdays = [t("周日"), t("周一"), t("周二"), t("周三"), t("周四"), t("周五"), t("周六")];
  const [start, end] = cal.range.map((day) => new Date(day));
  // 按周一开列，首尾不足一周也各占一列；ISO 日期用 UTC 计算，避免夏令时改变天数。
  const firstDay = 1;
  const offset = (start.getUTCDay() - firstDay + 7) % 7;
  const days = (end.getTime() - start.getTime()) / 86_400_000 + 1;
  const weeks = Math.ceil((offset + days) / 7);
  const top = 26, bottom = 34;
  const availableHeight = (size?.height ?? chartHeight(spec)) - top - bottom;
  const availableWidth = (size?.width ?? 360) - 2 * (compact ? 26 : 36);
  const side = Math.max(1, Math.floor(Math.min(availableHeight / 7, availableWidth / weeks)));
  const weekdayStep = Math.max(1, Math.ceil(11 / side));
  const monthLabelWidth = compact ? 18 : 44;
  const monthStep = Math.max(1, Math.ceil(monthLabelWidth / (side * 4)));
  const scale = heatScale(cal.min, cal.max, theme);
  const valueText = (v: number) => formatValue(v, s?.unit, style);
  return {
    tooltip: { ...tipBox(theme), trigger: "item", formatter: (p: { dataIndex: number }) => {
      const [date, value] = cal.cells[p.dataIndex];
      return tipHead(date) + tipRow(s?.label ?? "", formatValue(value, s?.unit, style), theme);
    } },
    calendar: { range: cal.range, top, left: "center",
      cellSize: [side, side], splitLine: { show: false },
      itemStyle: { color: theme.surface, borderColor: theme.grid, borderWidth: 1 },
      dayLabel: { show: true, firstDay, margin: compact ? 4 : 8,
        nameMap: weekdays.map((name, i) => (i - firstDay + 7) % 7 % weekdayStep === 0 ? name : ""),
        color: theme.muted, fontFamily: theme.font, fontSize: px(theme, compact ? 9 : 10) },
      yearLabel: { show: false }, monthLabel: { show: true, color: theme.text, fontFamily: theme.font, fontSize: px(theme, 10),
        formatter: (p: { yyyy: string; MM: string }) => {
          const monthsSinceStart = (Number(p.yyyy) - start.getUTCFullYear()) * 12 + Number(p.MM) - 1 - start.getUTCMonth();
          if (monthsSinceStart % monthStep !== 0) return "";
          return compact ? p.MM : `${p.yyyy}-${p.MM}`;
        } } },
    visualMap: { type: "continuous", show: true, calculable: false, orient: "horizontal",
      left: "center", bottom: 0, itemWidth: 8, itemHeight: compact ? 64 : 82, dimension: 1, seriesIndex: 0,
      textStyle: { color: theme.muted, fontFamily: theme.font, fontSize: px(theme, 10) },
      formatter: valueText, text: [valueText(scale.max), valueText(scale.min)], ...scale },
    series: [{ type: "heatmap", name: s?.name, coordinateSystem: "calendar",
      data: cal.cells.map(([date, v]) => [date, v ?? "-"]), itemStyle: { borderColor: theme.surface, borderWidth: 1 },
      emphasis: { itemStyle: { borderColor: theme.text, borderWidth: 1.5 } } }],
  };
}

/** 横轴为类目 / 时间、可以框选区间和画事件标注的图种。 */
const TIMELINE = new Set<ChartKind>(["line", "area", "step_line", "bar", "column", "grouped_bar", "stacked_bar", "diverging_bar",
  "histogram", "combo", "pareto", "multiples", "stacked_area", "percent_stacked_bar"]);

/** 是否支持区间框选 / 事件标注：纵向、横轴为类目且至少两个类目。 */
export function brushable(spec: ChartSpec): boolean {
  return TIMELINE.has(spec.kind) && (spec.orientation !== "horizontal" || spec.kind === "stacked_area") && spec.categories.length > 1;
}

/** 事件落在哪个类目：先找完全相同的，再找互为前缀的（如 2026-03-15 落到月粒度的 2026-03）；找不到返回 -1。 */
export function eventIndex(spec: ChartSpec, at: string): number {
  const names = spec.categories.map(category);
  const exact = names.indexOf(at);
  if (exact >= 0) return exact;
  return names.findIndex((name) => name !== "—" && (at.startsWith(name) || name.startsWith(at)));
}

/** 框选的类目下标区间 → 回调参数；下标取整并裁到类目范围内，区间无效时返回 null。 */
export function brushRange(spec: ChartSpec, a: number, b: number): BrushRange | null {
  if (!Number.isFinite(a) || !Number.isFinite(b) || !spec.categories.length) return null;
  const last = spec.categories.length - 1;
  const lo = Math.max(0, Math.min(last, Math.round(Math.min(a, b))));
  const hi = Math.max(0, Math.min(last, Math.round(Math.max(a, b))));
  const indices = Array.from({ length: hi - lo + 1 }, (_, k) => lo + k);
  const range: BrushRange = { from: category(spec.categories[lo]), to: category(spec.categories[hi]), indices };
  if (spec.series.length === 1 && spec.series[0]) range.series = spec.series[0].name;
  return range;
}

/** 区间框选与事件标注：都是可选的，只加在横轴为类目的图上，不改变已有的系列与标注。 */
function annotate(option: Option, spec: ChartSpec, theme: ChartTheme, extras: ChartExtras, compact: boolean): void {
  if (!brushable(spec)) return;
  const series = (option.series as Option[] | undefined) ?? [];
  const accent = theme.accent || theme.series[0];
  if (extras.brush) {
    option.brush = { toolbox: [], xAxisIndex: spec.kind === "multiples" ? "all" : 0, brushType: "lineX", brushMode: "single",
      transformable: false, removeOnClick: true, throttleType: "debounce", throttleDelay: 120,
      brushStyle: { borderWidth: 1, color: fade(accent, 0.12), borderColor: fade(accent, 0.6) }, outOfBrush: { colorAlpha: 0.35 } };
    // 拖动用于框选：内置缩放只保留滚轮，不再拖动平移
    if (Array.isArray(option.dataZoom)) {
      option.dataZoom = (option.dataZoom as Option[]).map((z) => z.type === "inside" ? { ...z, moveOnMouseMove: false } : z);
    }
  }
  const events = (extras.events ?? []).flatMap((event) => {
    const j = eventIndex(spec, event.at);
    return j < 0 ? [] : [{ ...event, x: category(spec.categories[j]) }];
  });
  if (!events.length || !series.length) return;
  const showLabel = !compact && events.length <= 6;
  const fontSize = px(theme, 10);
  const targets = spec.kind === "multiples" ? series : series.slice(0, 1);
  targets.forEach((s, i) => {
    const data = events.map((event) => {
      const color = event.kind === "change" ? theme.warn || theme.series[1] : accent;
      return { name: event.label, xAxis: event.x, lineStyle: { color, type: "dashed", width: 1 }, itemStyle: { color },
        label: { show: showLabel && i === 0, position: "end", formatter: event.label, color, fontFamily: theme.font, fontSize,
          width: px(theme, 96), overflow: "truncate", distance: 4 } };
    });
    const existing = s.markLine as Option | undefined;
    // 顶部小标记画在线的终点；已有的平均线等显式不画端点。
    const kept = ((existing?.data as Option[] | undefined) ?? []).map((d) => ({ symbol: "none", ...d }));
    s.markLine = { silent: true, lineStyle: { color: theme.muted, type: "dashed", width: 1 }, ...existing,
      symbol: ["none", "diamond"], symbolSize: 7, data: [...kept, ...data] };
  });
  if (showLabel && option.grid && !Array.isArray(option.grid)) {
    const grid = option.grid as Option;
    grid.top = (typeof grid.top === "number" ? grid.top : 12) + fontSize + 8;
  }
}

/** 注册给 ECharts 的主题（avelis-light / avelis-dark）：配置里没写到的组件也跟随令牌。 */
export function echartsTheme(theme: ChartTheme): Option {
  const text = { color: theme.text, fontFamily: theme.font };
  const axis = { axisLine: { show: true, lineStyle: { color: theme.axis } }, axisTick: { show: false },
    axisLabel: { color: theme.muted, fontFamily: theme.font }, splitArea: { show: false },
    splitLine: { show: true, lineStyle: { color: theme.grid, width: 1, type: GRID_DASH } } };
  return {
    color: theme.series, backgroundColor: "transparent", textStyle: text,
    title: { textStyle: { color: theme.text, fontFamily: theme.font, fontWeight: 500 }, subtextStyle: { color: theme.muted } },
    legend: { textStyle: text, pageTextStyle: { color: theme.muted }, pageIconColor: theme.text, pageIconInactiveColor: theme.axis },
    tooltip: tipBox(theme),
    categoryAxis: { ...axis, splitLine: { show: false } }, valueAxis: { ...axis, axisLine: { show: false } }, timeAxis: axis, logAxis: axis,
    line: { lineStyle: { width: 2 }, symbol: "circle", symbolSize: 6, smooth: false },
    bar: { itemStyle: { borderRadius: RADIUS } },
    visualMap: { color: [...theme.seq].reverse(), textStyle: { color: theme.muted } },
    dataZoom: { borderColor: theme.grid, fillerColor: fade(theme.neutral, 0.12), textStyle: { color: theme.muted } },
    markLine: { lineStyle: { color: theme.muted, type: "dashed", width: 1 } },
  };
}

function additionalOption(spec: ChartSpec, style: NumberStyle, theme: ChartTheme, compact: boolean,
  size?: ChartSize): Option | undefined {
  switch (spec.kind) {
    case "percent_stacked_bar":
    case "stacked_area":
      return splitStackOption(spec, style, theme, compact, size);
    case "funnel":
      return funnelOption(spec, style, theme, compact, size);
    case "sunburst":
    case "treemap":
      return treemapOption(spec, style, theme, compact);
    case "sankey":
      return spec.flow ? sankeyOption(spec, spec.flow, style, theme, compact) : undefined;
    case "dumbbell":
      return dumbbellOption(spec, style, theme, compact);
    case "radar":
      return spec.radar ? radarOption(spec, spec.radar, style, theme, compact) : undefined;
    case "gauge":
      return spec.gauge ? gaugeOption(spec, spec.gauge, style, theme, compact, size) : undefined;
    case "calendar":
      return spec.calendar ? calendarOption(spec, spec.calendar, style, theme, compact, size) : undefined;
  }
}
