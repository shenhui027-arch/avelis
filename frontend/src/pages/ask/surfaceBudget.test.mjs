import assert from "node:assert/strict";
import { withinSurfaceBudget } from "./surfaceBudget.ts";

const children = Array.from({ length: 16 }, (_, i) => String(i));
const components = [{ id: "root", component: "AnalysisColumn", children },
  ...children.map(id => ({ id, component: "DatasetTable" }))];
assert.ok(withinSurfaceBudget([{ version: "1.0", createSurface: { surfaceId: "dashboard-1", catalogId: "avelis:analysis:v1", components } }]));
assert.equal(withinSurfaceBudget([{ createSurface: { components: Array(513) } }]), false);
assert.equal(withinSurfaceBudget([Array(32).fill(Array(16).fill(null))]), false);
assert.equal(withinSurfaceBudget([Array(18).fill(0).reduce(x => [x], null)]), false);
assert.equal(withinSurfaceBudget(Array(511).fill(null)), true);
assert.equal(withinSurfaceBudget(Array(512).fill(null)), false);
