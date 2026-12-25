// Run: node src/components/charts/chartOption.test.mjs (from frontend/).
// 规格 → ECharts 配置：颜色按固定顺序、“其他”中性、变化按期望方向着色、长序列可缩放、横向条形第一名在上、单系列不出图例。
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const ts = require("typescript");
const url = (path, replace = (s) => s) => {
  const source = replace(readFileSync(new URL(path, import.meta.url), "utf8"));
  const js = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;
  return "data:text/javascript;base64," + Buffer.from(js).toString("base64");
};
// 保留占位符替换，让画廊的成员名和期间在测试中也各自唯一。
const withLocale = (source) => source.replace(/^import \{ t \} from "[^"]*\/i18n";$/m,
  'const t = (key, values = {}) => key.replace(/{{(\\w+)}}/g, (token, name) => values[name] ?? token);');
const numbers = url("../../numbers.ts", withLocale);
const mod = await import(url("./chartOption.ts", (s) => withLocale(s).replace('from "../../numbers"', `from "${numbers}"`)));
const { CHART_FIXTURES } = await import(url("./chartFixtures.ts", withLocale));

const theme = { series: ["#s1", "#s2", "#s3", "#s4", "#s5", "#s6", "#s7", "#s8"],
  seq: ["#eef1fd", "#c9d1fa", "#93a3f2", "#5b70e0", "#3a4fd0", "#26338f"],
  div: { neg: "#dneg", negSoft: "#dnegs", mid: "#dmid", posSoft: "#dposs", pos: "#dpos" },
  treeText: "#0f1419", neutral: "#n", good: "#g", bad: "#b", warn: "#warn", accent: "#accent", shadow: "0 4px 10px shadow",
  grid: "#grid", axis: "#axis", text: "#t", muted: "#m", surface: "#bg", font: "sans", mono: "mono" };
const unit = { kind: "level", unit: "元" };
const series = (name, values, extra = {}) => ({ name, column: "value", label: "指标", axis: 0, mark: "bar", unit, polarity: null, values, ...extra });
const spec = (extra) => ({ kind: "bar", orientation: "horizontal", reason: "ranking", title: null, x: { column: "d", label: "维度", role: "dimension", grain: null },
  categories: ["甲", "乙", "其他"], series: [series("指标", [3, 2, 1])], kpis: [], others: null, dropped_series: 0, ...extra });

// 横向条形：类目轴倒序（第一名在上），单系列不出图例，带数值标注（按量纲格式化）
let option = mod.chartOption(spec(), "cn", theme);
assert.equal(option.yAxis.type, "category");
assert.equal(option.yAxis.inverse, true);
assert.equal(option.legend, undefined);
assert.equal(option.series[0].label.formatter({ dataIndex: 0 }), "3元");
assert.equal(option.series[0].barMaxWidth, 24);

// 多系列：颜色按固定顺序；“其他”系列用中性色
option = mod.chartOption(spec({ kind: "line", orientation: "vertical", series: [series("甲", [1, 2]), series("乙", [2, 3]), series("其他", [1, 1], { other: true })], categories: ["01", "02"] }), "cn", theme);
assert.deepEqual(option.series.map((s) => s.color), ["#s1", "#s2", "#n"]);
assert.ok(option.legend);
assert.equal(option.dataZoom, undefined);

// 超过 60 个期间开启缩放
const days = Array.from({ length: 90 }, (_, i) => `d${i}`);
option = mod.chartOption(spec({ kind: "line", orientation: "vertical", categories: days, series: [series("指标", days.map((_, i) => i))] }), "cn", theme);
assert.ok(Array.isArray(option.dataZoom));

// 变化条：期望方向已知时按好坏取发散色两端（好 = 钴蓝正端、坏 = 朱负端，不用红绿），未知时中性；负值的 3px 圆角在左
const change = (polarity) => mod.chartOption(spec({ kind: "diverging_bar", categories: ["甲", "乙"], series: [series("变化", [5, -3], { polarity, unit: { kind: "delta", unit: "元" } })] }), "cn", theme);
assert.deepEqual(change("up_good").series[0].data.map((d) => d.itemStyle.color), ["#dpos", "#dneg"]);
assert.deepEqual(change("down_good").series[0].data.map((d) => d.itemStyle.color), ["#dneg", "#dpos"]);
assert.deepEqual(change(null).series[0].data.map((d) => d.itemStyle.color), ["#n", "#n"]);
assert.deepEqual(change("up_good").series[0].data[1].itemStyle.borderRadius, [3, 0, 0, 3]);
assert.deepEqual(change("up_good").series[0].data[0].itemStyle.borderRadius, [0, 3, 3, 0]);
assert.equal(mod.changeColorTone(0, "up_good"), "");

// 环形：“其他”是最后一个类目，用中性色
option = mod.chartOption(spec({ kind: "donut", others: { count: 3 } }), "cn", theme);
assert.deepEqual(option.series[0].data.map((d) => d.itemStyle.color), ["#s1", "#s2", "#n"]);

// 分图：每个度量一个面板，各自的纵轴
option = mod.chartOption(spec({ kind: "multiples", orientation: "vertical", categories: ["01", "02"],
  series: [series("金额", [1, 2], { axis: 0 }), series("比率", [0.1, 0.2], { axis: 1, unit: { kind: "ratio" } })] }), "cn", theme);
assert.equal(option.grid.length, 2);
assert.equal(option.yAxis[1].axisLabel.formatter(0.1), "10%");
assert.equal(mod.chartHeight(spec({ kind: "multiples", series: [series("a", []), series("b", [])] })), 324);

// 提示框：按量纲显示，名称转义
const tip = mod.chartOption(spec({ categories: ["<b>"], series: [series("指标", [12345])] }), "cn", theme).tooltip.formatter([{ seriesIndex: 0, dataIndex: 0, marker: "", name: "<b>", seriesName: "指标", value: 12345 }]);
assert.ok(tip.includes("&lt;b&gt;") && tip.includes("1.23万元"));
console.log("chartOption: ok");

// 孤立观测（前后都为空）必须显示数据点，否则既无点也无线：分图与普通折线、长序列都适用
const sparse = (kind, n) => spec({ kind, orientation: "vertical", categories: Array.from({ length: n }, (_, i) => `m${i}`),
  series: [series("北", Array.from({ length: n }, (_, i) => i + 1), { mark: "line" }),
    series("南", Array.from({ length: n }, (_, i) => (i === 0 ? 2 : null)), { mark: "line", axis: kind === "multiples" ? 1 : 0 })] });
option = mod.chartOption(sparse("multiples", 2), "cn", theme);
assert.deepEqual(option.series.map((s) => s.showSymbol), [true, true]);
option = mod.chartOption(sparse("multiples", 30), "cn", theme);
assert.deepEqual(option.series.map((s) => s.showSymbol), [true, true]);
assert.ok(option.series[0].data.at(-1).symbolSize > option.series[0].data[0].symbolSize);
option = mod.chartOption(sparse("line", 30), "cn", theme);
assert.deepEqual(option.series.map((s) => s.showSymbol), [true, true]);
assert.ok(option.series[0].data.at(-1).symbolSize > option.series[0].data[0].symbolSize);
// 分图里的柱形面板不需要数据点
option = mod.chartOption(spec({ kind: "multiples", orientation: "vertical", categories: ["a", "b"], series: [series("甲", [1, null], { mark: "bar" })] }), "cn", theme);
assert.equal(option.series[0].showSymbol, false);
console.log("chartOption isolated-point tests ok");

// 已标数值的条形把极值并入一个标签，同时保留平均线。
const labelledMarks = [
  { type: "max", series: "value", series_index: 0, x: "甲", value: 3 },
  { type: "min", series: "value", series_index: 0, x: "其他", value: 1 },
  { type: "average", series: "value", series_index: 0, x: null, value: 2 },
];
for (const orientation of ["horizontal", "vertical"]) {
  const marked = mod.chartOption(spec({ orientation, marks: labelledMarks }), "cn", theme).series[0];
  assert.deepEqual([0, 1, 2].map(dataIndex => marked.label.formatter({ dataIndex })), ["3元 · 最高", "2元", "1元 · 最低"]);
  assert.ok(!marked.markPoint?.data?.length);
  for (const index of [0, 2]) assert.ok(marked.data[index].itemStyle.borderWidth > 0);
  assert.equal(marked.markLine.data[0][orientation === "horizontal" ? "xAxis" : "yAxis"], 2);
  assert.equal(marked.markLine.data[0].label.formatter, "平均 2元");
}
assert.equal(mod.chartOption(spec(), "cn", theme).series[0].markPoint, undefined);

// 突出类目：其余类目弱化，被突出的保持不透明
option = mod.chartOption(spec({ highlight: ["乙"] }), "cn", theme);
assert.deepEqual(option.series[0].data.map((d) => d.itemStyle.opacity), [0.32, 1, 0.32]);
option = mod.chartOption(spec({ kind: "donut", highlight: ["甲"] }), "cn", theme);
assert.deepEqual(option.series[0].data.map((d) => d.itemStyle.opacity), [1, 0.32, 0.32]);
console.log("chartOption marks / highlight: ok");

// 堆叠柱：第二个及之后系列的极值点指向本段末端（加上同方向前序段），标签仍是本段自身的值；正负分开堆叠；平均线不画在堆叠图上
const stackedSpec = (marks) => spec({ kind: "stacked_bar", orientation: "vertical", categories: ["1月", "2月"],
  series: [series("A", [100, -10]), series("B", [20, -30])], marks });
option = mod.chartOption(stackedSpec([
  { type: "max", series: "value", series_index: 1, x: "2月", value: -30 },
  { type: "min", series: "value", series_index: 1, x: "1月", value: 20 },
  { type: "average", series: "value", series_index: 1, x: null, value: -5 },
]), "cn", theme);
assert.deepEqual(option.series[1].markPoint.data.map((d) => d.coord), [["2月", -40], ["1月", 120]]);
assert.equal(option.series[1].markPoint.data[1].label.formatter, "最低 20元");
assert.equal(option.series[1].markLine, undefined);
// 非堆叠图对照：坐标就是原值
option = mod.chartOption(spec({ kind: "grouped_bar", orientation: "vertical", categories: ["1月"], series: [series("A", [100]), series("B", [20])],
  marks: [{ type: "max", series: "value", series_index: 1, x: "1月", value: 20 }] }), "cn", theme);
assert.deepEqual(option.series[1].markPoint.data[0].coord, ["1月", 20]);
console.log("chartOption stacked marks: ok");

// 折线突出某期：孤立观测（前后为空）保留弱化的小点，不被隐藏；分面板折线在期间多时也画出突出的点
const lineSpec = (extra) => spec({ kind: "line", orientation: "vertical", categories: ["1月", "2月", "3月"],
  series: [series("A", [null, 5, null], { mark: "line" })], ...extra });
option = mod.chartOption(lineSpec({ highlight: ["1月"] }), "cn", theme);
assert.deepEqual(option.series[0].data.map((d) => d.symbolSize), [10, 6, 0]);
assert.equal(option.series[0].data[1].itemStyle.opacity, 0.32);
const periods = Array.from({ length: 20 }, (_, i) => `D${i + 1}`);
option = mod.chartOption(spec({ kind: "multiples", orientation: "vertical", categories: periods, highlight: ["D5"],
  series: [series("A", periods.map((_, i) => i + 1), { mark: "line" })] }), "cn", theme);
assert.equal(option.series[0].showSymbol, true);
assert.equal(option.series[0].data[4].symbolSize, 10);
assert.equal(option.series[0].data[0].symbolSize, 0);
console.log("chartOption line highlight: ok");


// 新图种：面积带渐变、帕累托右轴累计、瀑布浮动柱、热力 visualMap、散点气泡、柱线双轴
{
  const hex = { ...theme, series: ["#1e9df1", "#00b87a", "#f7b928", "#e0245e", "#8b5cf6", "#14b8c4", "#f97316", "#64748b"] };
  assert.equal(mod.fade("#1e9df1", 0.5), "rgba(30, 157, 241, 0.5)");
  let o = mod.chartOption(spec({ kind: "area", orientation: "vertical", categories: ["01", "02", "03"], series: [series("甲", [1, 2, 3])] }), "cn", hex);
  assert.equal(o.series[0].type, "line");
  assert.equal(o.series[0].areaStyle.color.type, "linear");

  o = mod.chartOption(spec({ kind: "pareto", orientation: "vertical", cumulative: [0.5, 0.83, 1] }), "cn", hex);
  assert.equal(o.series.length, 2);
  assert.equal(o.series[1].yAxisIndex, 1);
  assert.equal(o.yAxis[1].max, 1);

  o = mod.chartOption(spec({ kind: "waterfall", orientation: "vertical", series: [series("指标", [5, -2, 1])],
    waterfall: { start: { label: "上期", value: 10 }, end: { label: "本期", value: 14 } } }), "cn", hex);
  assert.deepEqual(o.series[0].data, [0, 10, 13, 13, 0]);
  assert.deepEqual(o.series[1].data.map((d) => d.value), [10, 5, 2, 1, 14]);
  assert.equal(o.xAxis.data.length, 5);
  // 累计跨到负值时退回变化条
  o = mod.chartOption(spec({ kind: "waterfall", orientation: "vertical", series: [series("指标", [-20, 1, 1])],
    waterfall: { start: { label: "上期", value: 10 }, end: { label: "本期", value: -8 } } }), "cn", hex);
  assert.equal(o.series[0].type, "bar");
  assert.equal(o.series.length, 1);

  o = mod.chartOption(spec({ kind: "heatmap", orientation: "vertical", categories: ["01", "02", "03"], series: [series("指标", [])],
    heatmap: { y: { column: "d", label: "维度" }, y_categories: ["甲", "乙"], cells: [[0, 0, 1], [1, 1, null]], min: 1, max: 1 } }), "cn", hex);
  assert.equal(o.series[0].type, "heatmap");
  assert.deepEqual(o.series[0].data[1], [1, 1, "-"]);
  assert.ok(o.visualMap.max > o.visualMap.min);
  assert.ok(mod.chartHeight({ kind: "heatmap", heatmap: { y_categories: Array(10) } }) >= 280);

  o = mod.chartOption(spec({ kind: "scatter", orientation: "vertical", series: [series("x", [1, 2, 3]), series("y", [3, 2, 1]), series("s", [1, 4, 9])],
    points: [{ name: "甲", x: 1, y: 3, size: 1 }, { name: "乙", x: 2, y: 2, size: 4 }, { name: "丙", x: 3, y: 1, size: 9 }] }), "cn", hex);
  assert.equal(o.series[0].type, "scatter");
  assert.ok(o.series[0].data[2].symbolSize > o.series[0].data[0].symbolSize);

  o = mod.chartOption(spec({ kind: "combo", orientation: "vertical", series: [series("额", [1, 2, 3]), series("率", [0.1, 0.2, 0.3], { mark: "line", axis: 1 })] }), "cn", hex);
  assert.equal(o.yAxis.length, 2);
  assert.deepEqual(o.series.map((s) => [s.type, s.yAxisIndex]), [["bar", 0], ["line", 1]]);
  console.log("chartOption new kinds: ok");
}

// 帕累托：chart 工具要求的极值与平均标注画在柱系列上
{
  const o = mod.chartOption(spec({ kind: "pareto", orientation: "vertical", cumulative: [0.5, 0.83, 1],
    marks: [{ type: "max", series: "指标", series_index: 0, x: "甲", value: 3 }, { type: "average", series: "指标", series_index: 0, x: null, value: 2 }] }), "cn", theme);
  assert.equal(o.series[0].markPoint.data.length, 1);
  assert.equal(o.series[0].markLine.data.length, 1);
  console.log("chartOption pareto marks: ok");
}

// 热力：突出期间时其余期间的格子弱化
{
  const o = mod.chartOption(spec({ kind: "heatmap", orientation: "vertical", categories: ["01", "02"], series: [series("指标", [])], highlight: ["02"],
    heatmap: { y: { column: "d", label: "维度" }, y_categories: ["甲"], cells: [[0, 0, 1], [1, 0, 2]], min: 1, max: 2 } }), "cn", theme);
  assert.equal(o.series[0].data[0].itemStyle.opacity < 1, true);
  assert.deepEqual(o.series[0].data[1], [1, 0, 2]);
  console.log("chartOption heatmap highlight: ok");
}

// 画廊通过与问数、报告相同的入口生成配置。合成系列（帕累托、哑铃等）也应支持图种切换。
const wide = { width: 800, height: 360 };
const narrow = { width: 320, height: 240 };
const smallCard = { width: 300, height: 200 };
const fixtureOf = (kind) => CHART_FIXTURES.find(f => f.spec.kind === kind).spec;
const render = (kind, size = wide) => mod.chartOption(fixtureOf(kind), "cn", theme, size);
const expectedSeries = {
  pie: ["pie"], column: ["bar"], dot_plot: ["scatter"], histogram: ["bar"], step_line: ["line"], sunburst: ["sunburst"],
  kpi: [], line: ["line"], area: ["line"], bar: ["bar"], grouped_bar: ["bar"], stacked_bar: ["bar"],
  diverging_bar: ["bar"], donut: ["pie"], multiples: ["line"], combo: ["bar", "line"],
  pareto: ["bar", "line"], waterfall: ["bar"], heatmap: ["heatmap"], scatter: ["scatter"],
  percent_stacked_bar: ["bar"], stacked_area: ["line"], funnel: ["funnel"], treemap: ["treemap"],
  sankey: ["sankey"], dumbbell: ["scatter"], radar: ["radar"], gauge: ["gauge"], calendar: ["heatmap"],
};
assert.deepEqual(new Set(CHART_FIXTURES.map(f => f.spec.kind)), new Set(Object.keys(expectedSeries)));
assert.equal(new Set(CHART_FIXTURES.map(f => f.name)).size, CHART_FIXTURES.length);
for (const { name, spec: example } of CHART_FIXTURES) {
  const opt = mod.chartOption(example, "cn", theme, wide);
  assert.equal(opt.aria.enabled, true, name);
  assert.equal(opt.animationEasing, "cubicOut", name);
  assert.ok(Array.isArray(opt.series), name);
  const types = opt.series.map(s => s.type);
  for (const type of expectedSeries[example.kind]) assert.ok(types.includes(type), name);
  for (const s of opt.series) {
    assert.ok(s.universalTransition === true || s.universalTransition?.enabled === true, name);
  }
}

const trend = fixtureOf("kpi").kpis[0];
assert.equal(trend.value, trend.trend.values.at(-1));
assert.equal(trend.previous, trend.trend.values.at(-2));
assert.equal(trend.previous_label, trend.trend.categories.at(-2));
assert.equal(trend.change, trend.value - trend.previous);
assert.equal(trend.rate, Number((trend.change / trend.previous).toFixed(4)));

// 各尺寸都走同一份规格。单独缩窄和单独变矮均须进入紧凑档。
const smallLine = CHART_FIXTURES.find(f => f.name === "紧凑折线").spec;
function visible(component) {
  return component != null && component.show !== false;
}
const relaxedLine = mod.chartOption(smallLine, "cn", theme, wide);
assert.ok(visible(relaxedLine.legend));
assert.equal(relaxedLine.series[0].endLabel.show, true);
// 数据缩放后末端标签落在可见窗口的最后一点，数值取该点而不是整列最后一期
const endText = relaxedLine.series[0].endLabel.formatter;
assert.ok(endText({ value: 1234 }).includes("1234") || endText({ value: 1234 }).includes("1,234"));
assert.notEqual(endText({ value: 1234 }), endText({}));
// 日期缩放会改变最后一个可见点。已有极值标注的点只画一次，其他末点仍有系列名和读数。
for (const size of [wide, narrow]) {
  const markedTrend = mod.chartOption(spec({ kind: "line", orientation: "vertical", categories: ["1日", "2日", "3日"],
    series: [series("销售额", [120, 150, 95], { mark: "line" })], marks: [
      { type: "max", series_index: 0, x: "2日", value: 150 }, { type: "min", series_index: 0, x: "3日", value: 95 },
      { type: "average", series_index: 0, x: null, value: 121.67 },
    ] }), "cn", theme, size);
  const line = markedTrend.series[0];
  assert.deepEqual(line.markPoint.data.map(point => point.label.formatter), ["最高 150元", "最低 95元"]);
  assert.equal(line.markLine.data.length, 1);
  assert.equal(line.endLabel.formatter({ dataIndex: 2, value: 95 }), "");
  assert.equal(line.endLabel.formatter({ dataIndex: 1, value: 150 }), "");
  assert.match(line.endLabel.formatter({ dataIndex: 0, value: 120 }), /销售额\s+120元/);
  assert.equal(markedTrend.tooltip.trigger, "axis");
}
assert.ok(render("bar").series[0].showBackground);
for (const size of [{ width: 359, height: 360 }, { width: 800, height: 199 }, { width: 320, height: 180 }]) {
  const line = mod.chartOption(smallLine, "cn", theme, size);
  assert.ok(!visible(line.legend));
  assert.equal(line.series[0].showSymbol, false);
  assert.ok(visible(line.series[0].endLabel));
  assert.ok(line.yAxis.splitNumber >= 2 && line.yAxis.splitNumber <= 3);
  assert.ok(visible(render("bar", size).series[0].label));
  const pie = render("donut", size);
  assert.ok(!visible(pie.legend));
  const outside = pie.series.find(s => s.label?.position === "outside" && visible(s.label));
  assert.ok(outside?.silent && outside.labelLayout.hideOverlap);
  assert.ok(outside.label.formatter({ dataIndex: 0 }).includes(fixtureOf("donut").categories[0]));
}

// 横向图推荐高度可能不足 200px。宽面板在推荐高度应显示完整图例与标注，只有实际受挤压时才简化。
for (const [kind, count] of [["bar", 5], ["grouped_bar", 3], ["dumbbell", 3]]) {
  const original = fixtureOf(kind === "grouped_bar" ? "dumbbell" : kind);
  const ranked = { ...original, kind, categories: original.categories.slice(0, count),
    series: original.series.map(s => ({ ...s, values: s.values.slice(0, count) })) };
  const height = mod.chartHeight(ranked);
  assert.ok(height < 200);
  const full = mod.chartOption(ranked, "cn", theme, { width: 720, height });
  const squeezed = mod.chartOption(ranked, "cn", theme, { width: 720, height: height - 1 });
  if (kind === "bar") {
    assert.ok(visible(full.series[0].label));
    assert.ok(full.series[0].markLine?.data?.length);
    assert.equal(full.series[0].label.formatter({ dataIndex: 0 }), "3840 · 最高");
    assert.ok(full.series[0].label.fontSize > squeezed.series[0].label.fontSize);
  } else {
    assert.ok(visible(full.legend), kind);
    assert.ok(!visible(squeezed.legend), kind);
  }
}

// 横向类目为每根条/每对端点保留一行。时间轴可以抽选代表性期间。
for (const kind of ["bar", "dumbbell"]) {
  const axis = render(kind, narrow).yAxis;
  assert.equal(axis.data.length, fixtureOf(kind).categories.length);
  assert.equal(axis.axisLabel.interval, 0);
  assert.equal(axis.axisLabel.hideOverlap, false);
  assert.equal(axis.axisLabel.overflow, "truncate");
  assert.ok(axis.axisLabel.width > 0);
  assert.ok(axis.axisLabel.fontSize < render(kind).yAxis.axisLabel.fontSize);
}
const timeAxis = render("line", smallCard).xAxis;
const shownPeriods = timeAxis.data.map((_, i) => i).filter(i => timeAxis.axisLabel.interval(i));
assert.deepEqual(shownPeriods, [0, Math.round((timeAxis.data.length - 1) / 2), timeAxis.data.length - 1]);

// 平均线标签在小卡片里靠近图区上方，横条和纵柱的线段方向不同。
for (const orientation of ["horizontal", "vertical"]) {
  const ranking = { ...fixtureOf("bar"), orientation };
  const averageLabel = size => mod.chartOption(ranking, "cn", theme, size).series[0].markLine.data[0].label;
  assert.equal(averageLabel(smallCard).position, orientation === "horizontal" ? "start" : "insideEndTop");
  assert.equal(averageLabel(wide).position, orientation === "horizontal" ? "start" : "insideEndTop");
  if (orientation === "horizontal") assert.ok(mod.chartOption(ranking, "cn", theme, smallCard).grid.top >= 22);
}

// 帕累托的六个类目共享横轴宽度。缩小容器时每个名称可用的宽度也要缩小。
const paretoAxis = render("pareto", smallCard).xAxis;
assert.equal(paretoAxis.axisLabel.overflow, "truncate");
assert.equal(paretoAxis.axisLabel.hideOverlap, true);
assert.ok(paretoAxis.axisLabel.width > 0 && paretoAxis.axisLabel.width <= smallCard.width / paretoAxis.data.length);
assert.ok(paretoAxis.axisLabel.width < render("pareto", narrow).xAxis.axisLabel.width);
for (const size of [wide, smallCard]) {
  const axis = render("pareto", size).yAxis[1];
  assert.deepEqual([axis.min, axis.max, axis.interval], [0, 1, 0.25]);
  assert.deepEqual([0, 0.25, 0.5, 0.75, 1].map(axis.axisLabel.formatter), ["0%", "25%", "50%", "75%", "100%"]);
}

const panels = render("multiples", narrow);
for (const [i, grid] of panels.grid.entries()) {
  const heading = panels.title[i];
  assert.ok(grid.top >= heading.top + heading.textStyle.fontSize + 8);
  if (i + 1 < panels.grid.length) assert.ok(grid.top + grid.height <= panels.title[i + 1].top);
}

for (const kind of ["combo", "pareto"]) {
  const secondary = render(kind).series.find(s => s.yAxisIndex === 1);
  assert.equal(secondary.type, "line");
  assert.ok(!visible(secondary.endLabel), kind);
}

for (const size of [wide, narrow]) {
  const waterfall = render("waterfall", size);
  const label = waterfall.series[1].label;
  assert.ok(visible(label));
  assert.deepEqual([0, 1, 2, 4, 7].map(dataIndex => label.formatter({ dataIndex })),
    ["3690", "+160", "+106", "−64", "3970"]);
}

// 合计来自后端物化值；同一字段即使残留在不可加的规格里也不展示。
assert.equal(render("pie").series[0].radius[0], 0);
assert.equal(render("pie").series[0].label.show, false);
assert.equal(render("pie").series[0].emphasis.label.show, false);
assert.equal(render("pie").legend.textStyle.overflow, "truncate");
assert.equal(render("step_line").series[0].step, "end");
assert.equal(render("step_line").series[0].connectNulls, false);
assert.equal(render("histogram").series[0].barCategoryGap, "0%");
assert.equal(render("sunburst").series[0].nodeClick, "rootToNode");
assert.deepEqual(render("dot_plot").series[0].data.map(d => d.value[0]), fixtureOf("dot_plot").series[0].values);
const donut = fixtureOf("donut");
function hasCenterTotal(opt) {
  return opt.series.some(s => s.label?.position === "center" && visible(s.label)
    && typeof s.label.formatter === "function" && s.label.formatter({ dataIndex: 0 }).includes("合计"));
}
assert.ok(hasCenterTotal(render("donut")));
assert.ok(hasCenterTotal(render("donut", { width: 320, height: 180 })));
const narrowLabel = render("donut", { width: 252, height: 202 }).series[1].label.formatter({ dataIndex: 0 });
assert.match(narrowLabel, /\n[^\n]+%$/);
const ratioDonut = { ...donut, series: donut.series.map(s => ({ ...s, unit: { kind: "ratio", additive: false } })) };
assert.equal(hasCenterTotal(mod.chartOption(ratioDonut, "cn", theme, wide)), false);
const relaxedPie = render("donut");
assert.equal(relaxedPie.legend.orient, "vertical");
assert.equal(relaxedPie.series[0].emphasis.label.position, "center");
assert.ok(relaxedPie.series[0].emphasis.label.formatter({ dataIndex: 1 }).includes(donut.categories[1]));
assert.ok(relaxedPie.legend.formatter(donut.categories[0]).includes("%"));

const rawData = d => d && typeof d === "object" && "value" in d ? d.value : d;
const percentSpec = fixtureOf("percent_stacked_bar");
const percent = render("percent_stacked_bar");
for (const size of [wide, narrow]) {
  const axis = render("percent_stacked_bar", size).yAxis;
  assert.equal(axis.min, 0);
  assert.equal(axis.max, 1);
  assert.ok(axis.interval === 0.2 || axis.interval === 0.25);
}
for (const [i, s] of percent.series.entries()) {
  assert.deepEqual(s.data.map(rawData), percentSpec.shares[i]);
  assert.ok(s.stack);
}
for (let j = 0; j < percentSpec.categories.length; j++) {
  assert.ok(Math.abs(percentSpec.shares.reduce((sum, row) => sum + row[j], 0) - 1) < 1e-9);
}
// 故意逆序传入：数值行按原值降序，表头取规格里的显示期间，末行保留后端合计。
const hover = percentSpec.series.map((s, seriesIndex) => ({
  seriesIndex, dataIndex: 0, name: "raw-period", seriesName: s.name,
  value: percentSpec.shares[seriesIndex][0],
})).reverse();
const html = percent.tooltip.formatter(hover);
assert.ok(html.includes(percentSpec.categories[0]) && !html.includes("raw-period"));
for (const s of percentSpec.series) assert.ok(html.includes(s.name) && html.includes(String(s.values[0])));
assert.ok(html.indexOf(percentSpec.series[0].name) < html.indexOf(percentSpec.series[1].name));
assert.ok(html.includes("51.6%") && html.includes("1240") && html.includes("合计"));
const area = render("stacked_area");
assert.ok(area.series.every(s => s.stack && s.stack === area.series[0].stack && s.areaStyle));
assert.deepEqual(area.series[0].data.map(rawData), fixtureOf("stacked_area").series[0].values);
const funnel = render("funnel").series[0];
assert.equal(funnel.sort, "none");
assert.deepEqual(funnel.data.map(rawData), fixtureOf("funnel").series[0].values);
for (const kind of ["funnel", "treemap", "sankey"]) {
  const small = render(kind, narrow).series[0];
  assert.ok(visible(small.label), kind);
  assert.ok(small.label.fontSize < render(kind).series[0].label.fontSize, kind);
  if (kind === "treemap") {
    assert.ok(visible(small.upperLabel));
    assert.equal(small.upperLabel.color, theme.treeText);
    assert.equal(small.label.color, theme.treeText);
    // 不再是两档 treeRamp：节点颜色都来自 6 档顺序色阶，父节点取第 1 档作底
    assert.equal(small.levels[0].color, undefined);
    const nodes = small.data.flatMap((n) => [n, ...(n.children ?? [])]);
    for (const n of nodes) assert.ok(theme.seq.includes(n.itemStyle.color), n.name);
    for (const n of small.data.filter((n) => n.children?.length)) assert.equal(n.itemStyle.color, theme.seq[0]);
  }
}
for (const size of [wide, narrow]) {
  const { tooltip, series: [stage] } = render("funnel", size);
  const label = index => stage.label.formatter({ name: stage.data[index].name, dataIndex: index }).replaceAll(",", "");
  assert.match(label(0), /^成员 A\s+4800$/);
  assert.match(label(1), /^成员 B\s+3360\s*·\s*70\.0%$/);
  const details = tooltip.formatter({ dataIndex: 1 });
  assert.ok(details.includes("相对上一项") && details.includes("相对首项") && !details.includes("转化率"));
}
assert.ok(render("treemap").series[0].data.some(node => node.children?.length));
const flow = render("sankey").series[0];
assert.ok(flow.data.some(node => node.depth === 0) && flow.data.some(node => node.depth === 1));
assert.equal(flow.links.length, fixtureOf("sankey").flow.links.length);
assert.equal(render("dumbbell").series.filter(s => s.type === "scatter").length, 2);
assert.equal(render("dumbbell").series[0].markLine.data.length, fixtureOf("dumbbell").categories.length);
const comparison = fixtureOf("dumbbell");
const last = comparison.categories.length - 1;
const comparisonWithMarks = { ...comparison, marks: [
  { type: "max", series: comparison.series[1].column, series_index: 1, x: comparison.categories[0], value: 980 },
  { type: "min", series: comparison.series[1].column, series_index: 1, x: comparison.categories[last], value: 366 },
] };
for (const size of [wide, narrow]) {
  const [previous, current] = mod.chartOption(comparisonWithMarks, "cn", theme, size).series;
  assert.ok(visible(previous.label) && visible(current.label));
  assert.equal(current.label.formatter({ dataIndex: 0 }), "980 · 最高");
  assert.equal(current.label.formatter({ dataIndex: last }), "366 · 最低");
  assert.ok(!current.markPoint?.data?.length);
}
const radar = render("radar");
assert.deepEqual(radar.radar.indicator.map(i => i.max), fixtureOf("radar").radar.indicators.map(i => i.max));
assert.deepEqual(radar.series[0].data.map(s => s.value), fixtureOf("radar").radar.series.map(s => s.values));
const gauge = render("gauge").series[0];
assert.equal(gauge.pointer.show, false);
assert.equal(gauge.progress.show, true);
assert.equal(gauge.data[0].value, fixtureOf("gauge").gauge.value);
for (const size of [wide, narrow]) {
  const dial = render("gauge", size).series[0];
  assert.ok(visible(dial.axisLabel));
  assert.equal(dial.splitNumber, 1);
  assert.equal(dial.axisLabel.formatter(dial.min), "0.0%");
  assert.equal(dial.axisLabel.formatter(dial.max), "100.0%");
}
const calendar = render("calendar");
assert.equal(calendar.series[0].coordinateSystem, "calendar");
assert.deepEqual(calendar.calendar.range, fixtureOf("calendar").calendar.range);
// 同一份五周数据用不同容器绘制，格子始终是正方形，极值带有度量单位。
const observations = fixtureOf("calendar");
const withUnit = { ...observations, series: observations.series.map(s => ({ ...s, unit: { kind: "count", unit: "次" } })) };
for (const size of [wide, smallCard, narrow, { width: 200, height: 500 }]) {
  const opt = mod.chartOption(withUnit, "cn", theme, size);
  const [w, h] = opt.calendar.cellSize;
  assert.ok(w > 0 && w === h);
  assert.ok(w * 5 <= size.width && h * 7 <= size.height);
  assert.equal(opt.calendar.left, "center");
  const month = opt.calendar.monthLabel.formatter;
  assert.deepEqual(["10", "11"].map(MM => month({ yyyy: "2026", MM })),
    size === wide ? ["2026-10", "2026-11"] : ["10", "11"]);
  assert.ok(visible(opt.visualMap));
  assert.deepEqual(opt.visualMap.text, [withUnit.calendar.max + "次", withUnit.calendar.min + "次"]);
}
assert.ok(render("calendar", narrow).calendar.cellSize[0] < calendar.calendar.cellSize[0]);

// 文字自适应：字号随卡片尺寸缩放（分析页设计尺寸不变），环形图中心与仪表读数按内圈宽度挑字号，末端标签按实际长度留边。
{
  const fontsOf = (opt) => {
    const sizes = [];
    const walk = (node, key) => {
      if (Array.isArray(node)) node.forEach((item) => walk(item, key));
      else if (node && typeof node === "object") for (const [k, v] of Object.entries(node)) walk(v, k);
      else if (key === "fontSize" && typeof node === "number") sizes.push(node);
    };
    walk({ ...opt, tooltip: undefined });
    return sizes;
  };
  assert.equal(mod.fontScale(fixtureOf("line")), 1);
  assert.equal(mod.fontScale(fixtureOf("line"), { width: 900, height: 280 }), 1);
  assert.equal(mod.fontScale(fixtureOf("line"), { width: 1400, height: 800 }), 1.3);
  assert.equal(mod.fontScale(fixtureOf("line"), { width: 300, height: 160 }), 0.85);
  for (const kind of ["line", "bar", "funnel", "treemap", "sankey", "radar", "heatmap", "calendar", "dumbbell"]) {
    const base = Math.max(...fontsOf(render(kind, { width: 560, height: 360 })));
    const big = Math.max(...fontsOf(render(kind, { width: 1400, height: 900 })));
    const small = fontsOf(render(kind, { width: 300, height: 160 }));
    assert.ok(big > base, `${kind}: 大卡字号应放大 ${big} > ${base}`);
    assert.ok(Math.min(...small) >= 9, `${kind}: 小卡字号不低于 9px`);
  }

  const longDonut = { ...donut, total: 21895812.34,
    series: donut.series.map((s) => ({ ...s, unit: { kind: "level", unit: "元", additive: true } })) };
  const centerOf = (size) => mod.chartOption(longDonut, "cn", theme, size).series[0].label;
  const fits = (label) => {
    const text = label.formatter({ dataIndex: 0 }).match(/\{value\|([^}]*)\}/)[1];
    return mod.textWidth(text, label.rich.value.fontSize) <= label.width;
  };
  const cardSizes = [{ width: 380, height: 250 }, { width: 300, height: 200 }, { width: 900, height: 520 }];
  for (const size of cardSizes) assert.ok(fits(centerOf(size)), `环形图中心合计放得进内圈：${JSON.stringify(size)}`);
  assert.ok(centerOf(cardSizes[1]).rich.value.fontSize < centerOf(cardSizes[2]).rich.value.fontSize);
  assert.equal(centerOf(cardSizes[0]).overflow, "truncate");

  const gaugeSpec = fixtureOf("gauge");
  for (const size of [narrow, wide, { width: 260, height: 180 }]) {
    const detail = mod.chartOption(gaugeSpec, "cn", theme, size).series[0].detail;
    assert.ok(mod.textWidth(detail.formatter(gaugeSpec.gauge.value), detail.fontSize) <= detail.width);
  }

  const named = (name) => ({ ...smallLine, series: smallLine.series.slice(0, 1).map((s) => ({ ...s, name })) });
  const rightOf = (name) => mod.chartOption(named(name), "cn", theme, wide).grid.right;
  assert.ok(rightOf("甲") < rightOf("华东区域线上渠道"), "末端标签按名称长度留边");
  assert.ok(rightOf("华东区域线上渠道合计（含退款冲减后的净额口径）") <= wide.width * 0.26 + 12, "末端标签留边有上限");
}
console.log("chartOption gallery, responsive layout and materialized specs: ok");

// 石墨·钴靛视觉规范：线宽 2px、面积渐变约 16% → 0、柱圆角 3px、网格细虚线、数值标签无衬线、提示框 overlay + 阴影 + 数字右对齐。
{
  const hex = { ...theme, series: ["#3a4fd0", "#b26b00", "#0f8282", "#c2512b", "#a1457f", "#5f7f1f", "#6f55c8", "#6b7280"] };
  const area = mod.chartOption(fixtureOf("area"), "cn", hex, wide).series[0];
  assert.equal(area.lineStyle.width, 2);
  const stops = area.areaStyle.color.colorStops;
  assert.equal(stops[0].color, mod.fade(hex.series[0], 0.16));
  assert.equal(stops.at(-1).color, mod.fade(hex.series[0], 0));
  assert.equal(render("line").series[0].lineStyle.width, 2);

  const columns = mod.chartOption({ ...fixtureOf("bar"), orientation: "vertical" }, "cn", theme, wide);
  assert.deepEqual(columns.series[0].data[0].itemStyle.borderRadius, [3, 3, 0, 0]);
  assert.deepEqual(render("combo").series.find((s) => s.type === "bar").data[0].itemStyle.borderRadius, [3, 3, 0, 0]);
  assert.deepEqual(columns.yAxis.splitLine.lineStyle.type, [3, 3]);
  assert.equal(columns.yAxis.splitLine.lineStyle.width, 1);

  // 数值标签、末端标签、环形中心、仪表读数都用无衬线字体，不再用等宽
  assert.equal(render("bar").series[0].label.fontFamily, "sans");
  assert.equal(render("line").series[0].endLabel.fontFamily, "sans");
  assert.equal(render("waterfall").series[1].label.fontFamily, "sans");
  assert.equal(render("dumbbell").series[1].label.fontFamily, "sans");
  assert.equal(render("donut").series[0].label.rich.value.fontFamily, "sans");
  assert.equal(render("gauge").series[0].detail.fontFamily, "sans");
  const fonts = [];
  const collect = (node) => {
    if (Array.isArray(node)) node.forEach(collect);
    else if (node && typeof node === "object") for (const [k, v] of Object.entries(node)) k === "fontFamily" ? fonts.push(v) : collect(v);
  };
  for (const { spec: example } of CHART_FIXTURES) collect(mod.chartOption(example, "cn", theme, wide));
  assert.ok(fonts.length && !fonts.includes("mono"), "图表里不再出现等宽字体");

  const box = render("line").tooltip;
  assert.equal(box.backgroundColor, theme.surface);
  assert.match(box.extraCssText, /border-radius:8px/);
  assert.ok(box.extraCssText.includes(`box-shadow:${theme.shadow}`));
  const row = mod.chartOption(spec({ categories: ["甲"], series: [series("指标", [12])] }), "cn", theme)
    .tooltip.formatter([{ seriesIndex: 0, dataIndex: 0, name: "甲", seriesName: "指标" }]);
  assert.ok(row.includes("text-align:right") && row.includes("tabular-nums") && !row.includes("mono"));

  // 热力：非负用 6 档顺序色阶，跨零用发散色阶（朱 ↔ 钴蓝）
  const heat = (min, max) => mod.chartOption(spec({ kind: "heatmap", orientation: "vertical", categories: ["01"], series: [series("指标", [])],
    heatmap: { y: { column: "d", label: "维度" }, y_categories: ["甲"], cells: [[0, 0, max]], min, max } }), "cn", theme).visualMap.inRange.color;
  assert.deepEqual(heat(1, 9), theme.seq);
  assert.equal(heat(1, 9).length, 6);
  assert.deepEqual(heat(-3, 9), ["#dneg", "#dnegs", "#dmid", "#dposs", "#dpos"]);
  assert.deepEqual(render("calendar").visualMap.inRange.color, theme.seq);

  // 矩形树图：叶子按值落到第 2–6 档，值越大档位越高；标签色按底色挑对比更高的那个
  const tree = mod.treeColors([{ name: "A", value: 10, children: [{ name: "a1", value: 1 }, { name: "a2", value: 9 }] },
    { name: "B", value: 5 }], { ...theme, treeText: "#15171c", surface: "#ffffff" });
  assert.equal(tree[0].itemStyle.color, theme.seq[0]);
  assert.equal(tree[0].children[0].itemStyle.color, theme.seq[1]);
  assert.equal(tree[0].children[1].itemStyle.color, theme.seq[5]);
  assert.equal(tree[1].itemStyle.color, theme.seq[3]);
  assert.equal(tree[0].children[0].label.color, "#15171c");
  assert.equal(tree[0].children[1].label.color, "#ffffff");
  assert.equal(mod.inkOn("#1a2040", "#eceef2", "#202329"), "#eceef2");
  assert.equal(mod.inkOn("#d4dbff", "#eceef2", "#202329"), "#202329");

  // 注册给 ECharts 的主题沿用同一套令牌
  const registered = mod.echartsTheme(theme);
  assert.deepEqual(registered.color, theme.series);
  assert.equal(registered.line.lineStyle.width, 2);
  assert.equal(registered.bar.itemStyle.borderRadius, 3);
  assert.deepEqual(registered.valueAxis.splitLine.lineStyle.type, [3, 3]);
  assert.equal(registered.tooltip.backgroundColor, theme.surface);
  console.log("chartOption visual spec: ok");
}

// 区间框选与事件标注：可选、只对横轴为类目 / 时间的图生效，不传时配置与以前一致。
{
  const line = fixtureOf("line");
  const plain = mod.chartOption(line, "cn", theme, wide);
  assert.equal(plain.brush, undefined);
  assert.deepEqual(mod.chartOption(line, "cn", theme, wide, {}).series[0].markLine, plain.series[0].markLine);

  const brushed = mod.chartOption(line, "cn", theme, wide, { brush: true });
  assert.equal(brushed.brush.brushType, "lineX");
  assert.equal(brushed.brush.xAxisIndex, 0);
  assert.equal(brushed.brush.brushMode, "single");
  assert.equal(mod.chartOption(fixtureOf("multiples"), "cn", theme, wide, { brush: true }).brush.xAxisIndex, "all");
  for (const kind of ["donut", "treemap", "scatter", "heatmap", "radar", "funnel", "sankey"]) {
    assert.equal(mod.chartOption(fixtureOf(kind), "cn", theme, wide, { brush: true }).brush, undefined, kind);
  }
  assert.equal(mod.chartOption(fixtureOf("bar"), "cn", theme, wide, { brush: true }).brush, undefined, "横向条形不框选");
  const zoomed = mod.chartOption(spec({ kind: "line", orientation: "vertical", categories: days, series: [series("指标", days.map((_, i) => i))] }),
    "cn", theme, wide, { brush: true });
  assert.equal(zoomed.dataZoom.find((z) => z.type === "inside").moveOnMouseMove, false);

  const range = mod.brushRange(line, 3.4, 1.2);
  assert.deepEqual(range.indices, [1, 2, 3]);
  assert.equal(range.from, String(line.categories[1]));
  assert.equal(range.to, String(line.categories[3]));
  assert.equal(range.series, line.series.length === 1 ? line.series[0].name : undefined);
  assert.deepEqual(mod.brushRange(line, -5, 999).indices.length, line.categories.length);
  assert.equal(mod.brushRange(line, NaN, 2), null);
  const multi = spec({ kind: "line", orientation: "vertical", categories: ["1月", "2月"], series: [series("甲", [1, 2]), series("乙", [2, 3])] });
  assert.equal(mod.brushRange(multi, 0, 1).series, undefined);
  assert.equal(mod.brushRange(spec({ kind: "line", orientation: "vertical", categories: ["1月", "2月"] }), 0, 1).series, "指标");

  // 事件：change 用 warn、release 用 accent；虚线 + 顶部小标记；对不上类目的事件跳过；已有平均线保留且不画端点
  const months = ["2026-01", "2026-02", "2026-03", "2026-04"];
  const trend = spec({ kind: "line", orientation: "vertical", categories: months, series: [series("指标", [1, 2, 3, 4], { mark: "line" })],
    marks: [{ type: "average", series: "value", series_index: 0, x: null, value: 2.5 }] });
  const events = [{ at: "2026-02", kind: "change", label: "上游表结构变更" }, { at: "2026-03-15", kind: "release", label: "口径 v2" },
    { at: "2030-01", kind: "change", label: "不在图上" }];
  const marked = mod.chartOption(trend, "cn", theme, wide, { events });
  const ml = marked.series[0].markLine;
  assert.deepEqual(ml.symbol, ["none", "diamond"]);
  assert.equal(ml.data.length, 3);
  assert.equal(ml.data[0].symbol, "none");
  assert.equal(ml.data[0].yAxis, 2.5);
  const [changeLine, releaseLine] = ml.data.slice(1);
  assert.deepEqual([changeLine.xAxis, releaseLine.xAxis], ["2026-02", "2026-03"]);
  assert.deepEqual([changeLine.lineStyle.color, releaseLine.lineStyle.color], ["#warn", "#accent"]);
  assert.equal(changeLine.lineStyle.type, "dashed");
  assert.equal(changeLine.label.formatter, "上游表结构变更");
  assert.equal(changeLine.label.fontFamily, "sans");
  assert.ok(marked.grid.top > mod.chartOption(trend, "cn", theme, wide).grid.top, "事件标签在图区上方留出一行");
  assert.equal(mod.eventIndex(trend, "2026-04"), 3);
  assert.equal(mod.eventIndex(trend, "2026-04-30"), 3);
  assert.equal(mod.eventIndex(trend, "1999"), -1);
  // 横向条形、环形等不画事件
  assert.equal(mod.chartOption(fixtureOf("donut"), "cn", theme, wide, { events }).series[0].markLine, undefined);
  // 分图：每个面板都画事件线，标签只在第一个面板
  const panelsWithEvents = mod.chartOption({ ...fixtureOf("multiples") }, "cn", theme, wide,
    { events: [{ at: String(fixtureOf("multiples").categories[1]), kind: "release", label: "发布" }] });
  assert.ok(panelsWithEvents.series.every((s) => s.markLine.data.some((d) => d.label?.formatter === "发布")));
  assert.deepEqual(panelsWithEvents.series.map((s) => s.markLine.data.at(-1).label.show), panelsWithEvents.series.map((_, i) => i === 0));
  console.log("chartOption brush / events: ok");
}
