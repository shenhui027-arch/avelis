import assert from "node:assert/strict";
import { extractPanelId, mergeSurfaceMessages, projectPanels } from "./panels.ts";

const makeSurface = (surfaceId, nodes) => [
  {
    version: "1.0",
    createSurface: {
      surfaceId,
      catalogId: "avelis:ui:v2",
      components: nodes,
    },
  },
];

// 1. extractPanelId prefers output.panel_id -> args.panel_id -> surfaceId prefix
assert.equal(extractPanelId({ seq: 1, output: { panel_id: "p1" } }), "p1");
assert.equal(extractPanelId({ seq: 1, args: { panel_id: "p2" } }), "p2");
assert.equal(
  extractPanelId({ seq: 1, output: { ui: makeSurface("analysis-panel-exec", []) } }),
  "exec",
);

// 2. projectPanels revises matching panel_id in-place, preserving original slot order
const steps = [
  {
    id: "s1",
    seq: 1,
    tool: "show_ui",
    status: "ok",
    output: {
      panel_id: "overview",
      datasets: ["D1"],
      ui: makeSurface("analysis-panel-overview", [{ id: "root", component: "Summary", title: "初版" }]),
    },
  },
  {
    id: "s2",
    seq: 2,
    tool: "show_ui",
    status: "ok",
    output: {
      datasets: ["D2"],
      ui: makeSurface("analysis-ui-2", [{ id: "root", component: "DataTable", dataset: "D2" }]),
    },
  },
  {
    id: "s3",
    seq: 3,
    tool: "show_ui",
    status: "ok",
    output: {
      panel_id: "overview",
      datasets: ["D1", "D3"],
      ui: [
        {
          version: "1.0",
          updateComponents: {
            surfaceId: "analysis-panel-overview",
            components: [{ id: "root", component: "Summary", title: "修订版" }],
          },
        },
      ],
    },
  },
  // Duplicate standalone figure without panel_id should be deduplicated
  {
    id: "s4",
    seq: 4,
    tool: "show_ui",
    status: "ok",
    output: {
      datasets: ["D2"],
      ui: makeSurface("analysis-ui-4", [{ id: "root", component: "DataTable", dataset: "D2" }]),
    },
  },
  // Non-show_ui or failed step ignored
  { id: "s5", seq: 5, tool: "query_metric", status: "ok", output: { ui: [] } },
  { id: "s6", seq: 6, tool: "show_ui", status: "error", output: { ui: makeSurface("bad", []) } },
];

const projected = projectPanels(steps);
assert.equal(projected.length, 2);
// Slot 0 remains the revised "overview" panel
assert.equal(projected[0].key, "panel:overview");
assert.equal(projected[0].revised, true);
assert.equal(projected[0].revisionCount, 2);
assert.deepEqual(projected[0].datasets, ["D1", "D3"]);
assert.equal(projected[0].messages.length, 2); // base createSurface + updateComponents delta
// Slot 1 is the deduplicated standalone table
assert.equal(projected[1].key, "step:s2");
assert.equal(projected[1].revised, false);

// 3. mergeSurfaceMessages replaces when next contains createSurface, appends on delta
const base = makeSurface("analysis-panel-p", [{ id: "root", component: "Summary" }]);
const delta = [{ version: "1.0", updateDataModel: { surfaceId: "analysis-panel-p", value: { k: 1 } } }];
assert.equal(mergeSurfaceMessages(base, delta).length, 2);
const replacement = makeSurface("analysis-panel-p", [{ id: "root", component: "KpiStrip" }]);
assert.equal(mergeSurfaceMessages(base, replacement).length, 1);

console.log("panels: ok");
