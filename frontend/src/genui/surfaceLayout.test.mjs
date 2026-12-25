import assert from "node:assert/strict";
import { cellBasis, computeNodeFootprint, planGridLayout } from "./surfaceLayout.ts";

// 1. Compact tiles pack into 2-4 columns; KpiStrip & WhatIfSimulator always claim full stack width
const compactNodes = new Map([
  ["root", { id: "root", component: "Grid", children: ["k1", "k2", "k3"] }],
  ["k1", { id: "k1", component: "ChoicePicker" }],
  ["k2", { id: "k2", component: "DateRangePicker" }],
  ["k3", { id: "k3", component: "StatGrid", dataset: "D1" }],
]);
const twoColDs = { D1: { columns: ["a", "b"], rows: [["x", 1]] } };
const compactPlan = planGridLayout(compactNodes.get("root"), compactNodes, twoColDs);
assert.equal(compactPlan.columns, 3);
assert.equal(compactPlan.mode, "compact");
assert.deepEqual(compactPlan.spanFull, [false, false, false]);

// 2. KpiStrip & WhatIfSimulator claim full stack width so multi-card strips & sliders never crush into half-columns
const fullWidthNodes = new Map([
  ["root", { id: "root", component: "Grid", columns: 2, children: ["kpi", "c1", "c2", "w1"] }],
  ["kpi", { id: "kpi", component: "KpiStrip", dataset: "D1" }],
  ["c1", { id: "c1", component: "Chart", dataset: "D1" }],
  ["c2", { id: "c2", component: "Chart", dataset: "D1" }],
  ["w1", { id: "w1", component: "WhatIfSimulator", dataset: "D1" }],
]);
assert.equal(computeNodeFootprint(fullWidthNodes.get("kpi"), fullWidthNodes, twoColDs), "stack");
assert.equal(computeNodeFootprint(fullWidthNodes.get("w1"), fullWidthNodes, twoColDs), "stack");
const fullPlan = planGridLayout(fullWidthNodes.get("root"), fullWidthNodes, twoColDs);
assert.equal(fullPlan.columns, 2);
// kpi spans full; c1 & c2 pair side-by-side when wide (and wrap cleanly when narrow); w1 spans full
assert.deepEqual(fullPlan.spanFull, [true, false, false, true]);

// 3. Mixed plot + wide stack: isolated plot after stack expands to spanFull to avoid orphan half-row
const mixedNodes = new Map([
  ["root", { id: "root", component: "Grid", children: ["c1", "b1", "op1", "ft1"] }],
  ["c1", { id: "c1", component: "Chart", dataset: "D1" }],
  ["b1", { id: "b1", component: "BarList", dataset: "D1" }],
  ["op1", { id: "op1", component: "OperationView", dataset: "D1" }],
  ["ft1", { id: "ft1", component: "FormulaTree", dataset: "D1" }],
]);
const datasets = {
  D1: {
    columns: ["region", "sales"],
    rows: [
      ["华东", 120],
      ["华北", 95],
    ],
  },
};
assert.equal(computeNodeFootprint(mixedNodes.get("b1"), mixedNodes, datasets), "smallPlot");
assert.equal(computeNodeFootprint(mixedNodes.get("op1"), mixedNodes, datasets), "stack");
assert.equal(computeNodeFootprint(mixedNodes.get("ft1"), mixedNodes, datasets), "plot");

const mixedPlan = planGridLayout(mixedNodes.get("root"), mixedNodes, datasets);
assert.equal(mixedPlan.columns, 2);
assert.deepEqual(mixedPlan.spanFull, [false, false, true, true]);

// 4. Wide >5-col Chart automatically upgrades to stack footprint
const wideDataset = {
  D2: { columns: ["d", "m1", "m2", "m3", "m4", "m5"], rows: [["a", 1, 2, 3, 4, 5]] },
};
const wideChart = { id: "wc", component: "Chart", dataset: "D2" };
assert.equal(computeNodeFootprint(wideChart, new Map([["wc", wideChart]]), wideDataset), "stack");

// 5. Container-relative cellBasis formulas never depend on viewport media queries
assert.equal(cellBasis(2, "stack"), "100%");
assert.match(cellBasis(2, "plot"), /^min\(100%, max\(24rem,/);
assert.match(cellBasis(3, "compact"), /^min\(100%, max\(11rem,/);

console.log("surfaceLayout: ok");
