// Run: node src/pages/ask/tableFormat.test.mjs (from frontend/).
// 结果表格的条件格式：条形只画在非负的量上，合计只加可加列，截断与单行不出合计。
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const ts = require("typescript");
const source = readFileSync(new URL("./tableFormat.ts", import.meta.url), "utf8");
const js = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;
const { barScales, barRatio, columnTotals } = await import("data:text/javascript;base64," + Buffer.from(js).toString("base64"));

const base = {
  columns: ["member", "amount", "share", "amount·变化", "avg"],
  rows: [["A", 120, 0.4, 12, 3.5], ["B", "60", 0.2, -8, 2], ["C", 120, 0.4, null, 4]],
  dimensions: 1,
  roles: { member: "dimension", amount: "measure", share: "measure", "amount·变化": "change", avg: "measure" },
  additive: { amount: true, share: false, "amount·变化": true, avg: false },
};

// 条形：维度与变化列没有；量列按本列最大值；字符串数字也算
assert.deepEqual(barScales(base), [null, 120, 0.4, null, 4]);
assert.equal(barRatio("60", 120), 0.5);
assert.equal(barRatio(null, 120), null);
assert.equal(barRatio(5, null), null);

// 有负值的列不画条形；少于两个数值不画
assert.deepEqual(barScales({ ...base, rows: [["A", -1, 0.1, 1, 1], ["B", 2, 0.2, 1, 1]] }).slice(1, 3), [null, 0.2]);
assert.deepEqual(barScales({ ...base, rows: [["A", 1, null, 1, 1], ["B", null, null, 1, 1]] }).slice(1, 3), [null, null]);

// 合计：只加可加的量列（变化列即使登记可加也不加），“合计”放在第一列
assert.deepEqual(columnTotals(base), { values: [null, 300, null, null, null], label: 0 });
// 截断或只有一行时不出合计；没有可加列时不出合计
assert.equal(columnTotals({ ...base, truncated: true }), null);
assert.equal(columnTotals({ ...base, rows: base.rows.slice(0, 1) }), null);
assert.equal(columnTotals({ ...base, additive: {} }), null);
// 没有维度列、第一列就是可加的量：合计照算，但不放“合计”标签
assert.deepEqual(columnTotals({ ...base, dimensions: 0, columns: ["amount"], rows: [[1], [2]], roles: { amount: "measure" }, additive: { amount: true } }),
  { values: [3], label: -1 });

console.log("tableFormat: ok");
