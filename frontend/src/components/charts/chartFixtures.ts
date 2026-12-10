// 开发画廊与纯函数测试共用，模拟 API 返回的物化规格。尺寸由画廊的容器提供。
import { t } from "../../i18n";
import type { ChartSeries, ChartSpec } from "./chartOption";

const member = (id: string) => t("成员 {{id}}", { id });
const measure = (id: number) => t("度量 {{id}}", { id });
const weeks = Array.from({ length: 8 }, (_, i) => t("第 {{n}} 周", { n: i + 1 }));
const members = ["A", "B", "C", "D", "E", "F"].map(member);
const time: ChartSpec["x"] = { column: "period", label: t("时间"), role: "time", grain: "week" };
const dimension: ChartSpec["x"] = { column: "member", label: t("成员"), role: "dimension", grain: null };
const count = { kind: "count", additive: true };
const ratio = { kind: "ratio", additive: false };
const delta = { kind: "delta", additive: true };

function series(id: number, values: (number | null)[], extra: Partial<ChartSeries> = {}): ChartSeries {
  return { column: `m${id}`, name: measure(id), label: measure(id), unit: count, axis: 0,
    polarity: "up_good", mark: "bar", values, ...extra };
}

function fixture(name: string, kind: ChartSpec["kind"], fields: Partial<ChartSpec>) {
  const spec: ChartSpec = { kind, orientation: "vertical", reason: "ranking", x: dimension,
    categories: [], series: [], kpis: [], others: null, dropped_series: 0, ...fields };
  return { name, spec };
}

const weekly = [1240, 1315, 1288, 1462, 1530, 1490, 1645, 1780];
const ratios = [0.65, 0.68, 0.67, 0.71, 0.73, 0.71, 0.74, 0.78];
const weeklySeries = series(1, weekly, { mark: "line" });
const ratioSeries = series(2, ratios, { axis: 1, mark: "line", unit: ratio });
const weeklyAxis = { reason: "time_series", x: time, categories: weeks };

const ranked = [3840, 2470, 1560, 960, 420, 210];
const ranking = { orientation: "horizontal" as const, categories: members, series: [series(1, ranked)] };
const total = ranked.reduce((sum, value) => sum + value, 0);
const rankedShares = ranked.map(value => value / total);
const splitValues = [
  [640, 682, 706, 751, 794, 817, 859, 912],
  [370, 389, 363, 427, 458, 449, 462, 521],
  [230, 244, 219, 284, 278, 224, 324, 347],
];
const splitTotals = weeks.map((_, i) => splitValues.reduce((sum, row) => sum + row[i], 0));
const split = {
  reason: "time_by_dimension", x: time, categories: weeks,
  series: splitValues.map((row, i) => series(1, row, { name: members[i] })),
  totals: splitTotals, shares: splitValues.map(row => row.map((v, i) => v / splitTotals[i])),
};
const prior = [820, 620, 730, 510, 580, 430];
const current = [980, 726, 802, 539, 557, 366];
const differences = current.map((n, i) => n - prior[i]);

const stages = [4800, 3360, 2310, 1720, 1260];
const tree = [
  { name: members[0], value: 4620, children: [
    { name: "A1", value: 2570 }, { name: "A2", value: 1430 }, { name: "A3", value: 620 }] },
  { name: members[1], value: 2760, children: [
    { name: "B1", value: 1970 }, { name: "B2", value: 790 }] },
  { name: members[2], value: 1540, children: [
    { name: "C1", value: 830 }, { name: "C2", value: 470 }, { name: t("其他"), value: 240 }] },
];
const flow: NonNullable<ChartSpec["flow"]> = {
  nodes: members.map((name, i) => ({ name, depth: i < 3 ? 0 : 1 })),
  links: [
    { source: members[0], target: members[3], value: 1420 },
    { source: members[1], target: members[4], value: 980 },
    { source: members[0], target: members[5], value: 620 },
    { source: members[2], target: members[4], value: 480 },
    { source: members[2], target: members[5], value: 310 },
    { source: members[1], target: members[3], value: 140 },
  ],
};

const radarRows = [[480, 0.82, 138, 0.64], [530, 0.74, 113, 0.76], [390, 0.88, 156, 0.71]];
const radar = {
  indicators: [530, 0.88, 156, 0.76].map((max, i) => ({ name: measure(i + 1), max, unit: i % 2 ? ratio : count })),
  series: radarRows.map((values, i) => ({ name: members[i], values })),
};
const coords = [[18, 0.61, 90], [24, 0.72, 135], [31, 0.69, 180],
  [36, 0.81, 200], [43, 0.79, 280], [52, 0.88, 380]];
const calendarCells: [string, number][] = Array.from({ length: 35 }, (_, i) => {
  const day = new Date(Date.UTC(2026, 9, 12 + i)).toISOString().slice(0, 10);
  return [day, [106, 128, 135, 147, 142, 88, 76][i % 7] + Math.floor(i / 7) * 6];
});
const calendarValues = calendarCells.map(([, v]) => v);
const heatCells = splitValues.flatMap((row, y) => row.map((v, x): [number, number, number] => [x, y, v]));

export const CHART_FIXTURES: { name: string; spec: ChartSpec }[] = [
  fixture(t("指标卡趋势"), "kpi", { reason: "time_series", x: time, kpis: [{
    column: "m1", label: measure(1), unit: count, polarity: "up_good",
    value: 1780, previous: 1645, change: 135, rate: 0.0821, previous_label: weeks[6],
    trend: { categories: weeks, values: weekly },
  }] }),
  fixture(t("折线"), "line", { ...weeklyAxis, series: [weeklySeries] }),
  fixture(t("面积"), "area", { ...weeklyAxis, series: [weeklySeries] }),
  fixture(t("条形"), "bar", { ...ranking, highlight: [members[0]], marks: [
    { type: "max", series: "m1", series_index: 0, x: members[0], value: 3840 },
    { type: "average", series: "m1", series_index: 0, x: null, value: total / members.length },
  ] }),
  fixture(t("分组柱"), "grouped_bar", { ...weeklyAxis,
    series: [series(1, weekly), series(2, [1130, 1250, 1335, 1384, 1421, 1405, 1528, 1670])] }),
  fixture(t("堆叠柱"), "stacked_bar", split),
  fixture(t("变化"), "diverging_bar", { ...ranking, reason: "change", series: [series(1, differences, { unit: delta })] }),
  fixture(t("环形"), "donut", { ...ranking, orientation: "vertical", reason: "composition", total, shares: [rankedShares] }),
  fixture(t("饼图"), "pie", { ...ranking, orientation: "vertical", reason: "composition", total, shares: [rankedShares] }),
  fixture(t("柱形"), "column", { ...ranking, orientation: "vertical" }),
  fixture(t("分类点图"), "dot_plot", ranking),
  fixture(t("阶梯线"), "step_line", { ...weeklyAxis, series: [weeklySeries] }),
  fixture(t("直方图"), "histogram", { reason: "distribution", categories: ["[0, 1000)", "[1000, 2000)", "[2000, 3000)", "[3000, 4000]"],
    series: [series(1, [3, 1, 1, 1], { name: t("分组数"), label: t("分组数") })] }),
  fixture(t("旭日图"), "sunburst", { reason: "composition", categories: tree.map(n => n.name),
    series: [series(1, tree.map(n => n.value))], tree }),
  fixture(t("分图"), "multiples", { ...weeklyAxis, reason: "multi_measure", series: [weeklySeries, ratioSeries] }),
  fixture(t("柱线"), "combo", { ...weeklyAxis, reason: "multi_measure", series: [series(1, weekly), ratioSeries] }),
  fixture(t("帕累托"), "pareto", { ...ranking, orientation: "vertical", reason: "composition",
    cumulative: ranked.map((_, i) => ranked.slice(0, i + 1).reduce((sum, v) => sum + v, 0) / total) }),
  fixture(t("瀑布"), "waterfall", { reason: "change", categories: ["A", "B", "C", "F", "D", "E"].map(member),
    series: [series(1, [160, 106, 72, -64, 29, -23], { unit: delta })], waterfall: {
      start: { label: t("上期"), value: 3690 }, end: { label: t("本期"), value: 3970 },
    } }),
  fixture(t("热力"), "heatmap", { ...weeklyAxis, reason: "time_by_dimension", series: [series(1, [])],
    heatmap: { y: { column: "member", label: t("成员") }, y_categories: members.slice(0, 3),
      cells: heatCells, min: 219, max: 912 } }),
  fixture(t("散点"), "scatter", { reason: "multi_measure", categories: members,
    series: [0, 1, 2].map(i => series(i + 1, coords.map(row => row[i]), { axis: i, mark: "line", unit: i === 1 ? ratio : count })),
    points: coords.map(([x, y, size], i) => ({ name: members[i], x, y, size })) }),
  fixture(t("百分比堆叠柱"), "percent_stacked_bar", split),
  fixture(t("堆叠面积"), "stacked_area", { ...split, series: split.series.map(s => ({ ...s, mark: "line" })) }),
  fixture(t("漏斗"), "funnel", { reason: "composition", categories: members.slice(0, stages.length),
    series: [series(1, stages)], conversion: stages.map((v, i) => i ? v / stages[i - 1] : null),
    of_first: stages.map(v => v / stages[0]) }),
  fixture(t("矩形树图"), "treemap", { reason: "composition", categories: tree.map(n => n.name),
    series: [series(1, tree.map(n => n.value))], tree }),
  fixture(t("桑基图"), "sankey", { reason: "composition", series: [series(1, [])], flow }),
  fixture(t("哑铃图"), "dumbbell", { ...ranking, reason: "comparison", series: [
    series(1, prior, { column: "m1_previous", name: t("上期") }), series(1, current, { name: t("本期") }),
  ] }),
  fixture(t("雷达图"), "radar", { reason: "multi_measure", categories: members.slice(0, 3),
    series: radar.indicators.map((axis, i) => series(i + 1, radarRows.map(row => row[i]), { axis: i, unit: axis.unit })),
    radar }),
  fixture(t("仪表盘"), "gauge", { reason: "kpi", x: null,
    gauge: { value: 0.738, min: 0, max: 1, label: measure(1), unit: ratio } }),
  fixture(t("日历热力图"), "calendar", { reason: "time_series", x: { ...time, grain: "day" },
    categories: calendarCells.map(([date]) => date), series: [series(1, calendarValues)],
    calendar: { range: [calendarCells[0][0], calendarCells[34][0]], cells: calendarCells,
      min: Math.min(...calendarValues), max: Math.max(...calendarValues) } }),
  fixture(t("紧凑折线"), "line", { ...weeklyAxis, series: [weeklySeries, series(2, splitValues[0], { mark: "line" })] }),
];
