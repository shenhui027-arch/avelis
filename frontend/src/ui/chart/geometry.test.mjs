// Run: node src/ui/chart/geometry.test.mjs (from frontend/).
// 指标卡涨跌着色跟随期望方向；迷你趋势线的几何：空值断线、目标值计入值域、常数序列居中。
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const ts = require("typescript");
const source = readFileSync(new URL("./geometry.ts", import.meta.url), "utf8");
const js = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;
const mod = await import("data:text/javascript;base64," + Buffer.from(js).toString("base64"));

// 涨跌：up-good 上升为好，down-good 下降为好，neutral / 无变化 / 无法比较一律中性
assert.equal(mod.deltaTone(5, "up-good"), "ok");
assert.equal(mod.deltaTone(-5, "up-good"), "danger");
assert.equal(mod.deltaTone(5, "down-good"), "danger");
assert.equal(mod.deltaTone(-5, "down-good"), "ok");
assert.equal(mod.deltaTone(5, "neutral"), "neutral");
assert.equal(mod.deltaTone(5), "neutral");
assert.equal(mod.deltaTone(0, "up-good"), "neutral");
assert.equal(mod.deltaTone(null, "up-good"), "neutral");
assert.equal(mod.deltaTone(Number.NaN, "up-good"), "neutral");
assert.deepEqual([3, -2.5, 0].map(mod.signed), ["+3", "−2.5", "0"]);

// 几何：首末点贴住左右边，最大值在上（y 小），最小值在下
let g = mod.sparkGeometry([1, 3, 2], 32);
assert.match(g.line, /^M0 29 L50 3 L100 16$/);
assert.deepEqual(g.last, { x: 100, y: 16 });
assert.ok(g.area.startsWith("M0 32 ") && g.area.endsWith(" L100 32 Z"));
assert.equal(g.target, null);

// 空值断线：两段各自从 M 开始；孤立点画成可见的极短线段，面积跳过孤立点
g = mod.sparkGeometry([1, 2, null, 3, null, null, 4], 20);
assert.equal((g.line.match(/M/g) ?? []).length, 3);
assert.ok(g.line.includes("h0.01"));
assert.equal((g.area.match(/M/g) ?? []).length, 1);

// 目标值计入值域：目标高于所有观测时，目标线在最上方
g = mod.sparkGeometry([1, 2, 3], 30, 10);
assert.equal(g.target, 3);
assert.ok(g.line.split(" ").filter((part) => /^\d/.test(part)).every((y) => Number(y) >= 0));

// 常数序列居中、单点居中、全空不画
assert.equal(mod.sparkGeometry([5, 5, 5], 24).last.y, 12);
assert.deepEqual(mod.sparkGeometry([7], 24).last, { x: 50, y: 12 });
assert.deepEqual(mod.sparkGeometry([null, undefined], 24), { line: "", area: "", last: null, target: null });
console.log("ui/chart geometry: ok");
