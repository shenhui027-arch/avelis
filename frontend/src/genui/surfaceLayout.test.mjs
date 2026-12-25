import assert from "node:assert/strict";
import { computeNodeFootprint, planGridLayout } from "./surfaceLayout.ts";

// 1. Compact tiles pack into 3-4 columns
const compactNodes = new Map([
  ["root", { id: "root", component: "Grid", children: ["k1", "k2", "k3"] }],
  ["k1", { id: "k1", component: "KpiStrip", dataset: "D1" }],
  ["k2", { id: "k2", component: "ChoicePicker" }],
  ["k3", { id: "k3", component: "DateRangePicker" }],
]);
const compactPlan = planGridLayout(compactNodes.get("root"), compactNodes);
assert.equal(compactPlan.columns, 3);
assert.deepEqual(compactPlan.spanFull, [false, false, false]);

// 2. Mixed plot + wide stack (OperationView / DataTable): 2-col grid, stack gets spanFull, isolated plot spans full
const mixedNodes = new Map([
  ["root", { id: "root", component: "Grid", children: ["c1", "b1", "op1", "w1"] }],
  ["c1", { id: "c1", component: "Chart", dataset: "D1" }],
  ["b1", { id: "b1", component: "BarList", dataset: "D1" }],
  ["op1", { id: "op1", component: "OperationView", dataset: "D1" }],
  ["w1", { id: "w1", component: "WhatIfSimulator", dataset: "D1" }],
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
assert.equal(computeNodeFootprint(mixedNodes.get("w1"), mixedNodes, datasets), "plot");

const mixedPlan = planGridLayout(mixedNodes.get("root"), mixedNodes, datasets);
assert.equal(mixedPlan.columns, 2);
// c1 & b1 pair side-by-side; op1 spans full; w1 alone after stack also spans full to avoid orphan half-row
assert.deepEqual(mixedPlan.spanFull, [false, false, true, true]);

// 3. Wide >5-col Chart automatically upgrades to stack footprint
const wideDataset = {
  D2: { columns: ["d", "m1", "m2", "m3", "m4", "m5"], rows: [["a", 1, 2, 3, 4, 5]] },
};
const wideChart = { id: "wc", component: "Chart", dataset: "D2" };
assert.equal(computeNodeFootprint(wideChart, new Map([["wc", wideChart]]), wideDataset), "stack");

console.log("surfaceLayout: ok");
