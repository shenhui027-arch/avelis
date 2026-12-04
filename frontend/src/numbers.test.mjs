// Run: node src/numbers.test.mjs (from frontend/).
// 数值显示与后端 grounding.display 一致：量纲决定格式，cn / intl 都从绝对值 1 万起缩写。
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const ts = require("typescript");
const source = readFileSync(new URL("./numbers.ts", import.meta.url), "utf8")
  .replace(/^import \{ t \} from "\.\/i18n";$/m, "const t = (s) => s;");
const js = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;
const { formatValue, formatAxis, unitLabel, toNumber, localizeNumberText } = await import("data:text/javascript;base64," + Buffer.from(js).toString("base64"));

const yuan = { kind: "level", unit: "元" };
// 水平值：不到 1 万保留 2 位并去掉多余的零；1 万起按数字体系缩写，保留 2 位
assert.equal(formatValue("300.00", yuan, "cn"), "300元");
assert.equal(formatValue("24564274.23", yuan, "cn"), "2456.43万元");
assert.equal(formatValue("24564274.23", yuan, "intl"), "24.56M元");
assert.equal(formatValue(123456789, yuan, "cn"), "1.23亿元");
// unit_scale 先换算回基本单位（金额以分存储时 scale=0.01）
assert.equal(formatValue(150000, { kind: "level", unit: "元", scale: 0.01 }, "cn"), "1500元");
// 计数：整数
assert.equal(formatValue(97632, { kind: "count", unit: "件" }, "cn"), "9.76万件");
assert.equal(formatValue(33.4, { kind: "count", unit: "件" }, "cn"), "33件");
// 无单位的比率显示百分比，1 位小数；有单位的比率原值加单位
assert.equal(formatValue("0.0658203931659", { kind: "ratio" }, "cn"), "6.6%");
assert.equal(formatValue("10.6035674585", { kind: "ratio", unit: "元/单" }, "cn"), "10.6元/单");
// 差额、变化率带符号，负号用 U+2212
assert.equal(formatValue("-619439.05", { kind: "delta", unit: "元" }, "cn"), "−61.94万元");
assert.equal(formatValue("195963.09", { kind: "delta", unit: "元" }, "cn"), "+19.60万元");
assert.equal(formatValue("-0.0843", { kind: "rate_change" }, "cn"), "−8.4%");
assert.equal(formatValue("0.0404", { kind: "rate_change" }, "cn"), "+4.0%");
assert.equal(formatValue("0", { kind: "rate_change" }, "cn"), "0.0%");
// 比率之差：个百分点
assert.equal(formatValue("0.012", { kind: "delta", of_ratio: true }, "cn"), "+1.2个百分点");
// 未知量纲：最多 4 位小数、不带单位
assert.equal(formatValue("1.23456", { kind: "unknown", unit: "元" }, "cn"), "1.2346");
assert.equal(formatValue(undefined, yuan, "cn"), "—");
assert.equal(formatValue("成员甲", yuan, "cn"), "成员甲");
// 坐标轴：去零、不带单位
assert.equal(formatAxis(20000000, yuan, "cn"), "2000万");
assert.equal(formatAxis(0.065, { kind: "ratio" }, "cn"), "6.5%");
assert.equal(formatAxis(-5000, yuan, "intl"), "−5000");
assert.equal(formatAxis(0.05, { kind: "delta", of_ratio: true }, "cn"), "5个百分点");
assert.equal(formatAxis(-0.002, { kind: "delta", of_ratio: true }, "cn"), "−0.2个百分点");
assert.equal(unitLabel(yuan), "元");
assert.equal(unitLabel({ kind: "ratio" }), "");
assert.equal(toNumber(""), null);
assert.equal(toNumber("1e3"), 1000);
// 英文界面一律按 intl（useNumberStyle）：61.06万元 显示为 610.60K元，不再是“61.06×10,000元”
assert.equal(formatValue(610600, yuan, "intl"), "610.60K元");
// 后端落地的中文体系数值文字：英文重新缩写，保留 2 位、原文去过零的照样去零，符号与单位保留
assert.equal(localizeNumberText("61.06万元", "元", "en"), "610.60K元");
assert.equal(localizeNumberText("2189.58万元", "元", "en"), "21.90M元");
assert.equal(localizeNumberText("1.23亿", "", "en"), "123.00M");
assert.equal(localizeNumberText("12.5亿", undefined, "en"), "1.25B");
assert.equal(localizeNumberText("2000万", "", "en"), "20M");
assert.equal(localizeNumberText("1.5万件", "件", "en"), "15K件");
assert.equal(localizeNumberText("-61.94万元", "元", "en"), "-619.40K元");
assert.equal(localizeNumberText("+19.60万元", "元", "en"), "+196.00K元");
// 中文界面原样（测试里 t 是恒等函数，繁体的“萬”由语言包给出）；不是系统缩写的文字不动
assert.equal(localizeNumberText("61.06万元", "元", "zh-CN"), "61.06万元");
assert.equal(localizeNumberText("3489单", "单", "en"), "3489单");
assert.equal(localizeNumberText("1万", "万", "en"), "1万"); // 业务单位本身是“万”
assert.equal(localizeNumberText("10.6%", "", "en"), "10.6%");
assert.equal(localizeNumberText("约61.06万元", "元", "en"), "约61.06万元");
console.log("numbers: ok");
