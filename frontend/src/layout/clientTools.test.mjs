// Run: node src/layout/clientTools.test.mjs (from frontend/).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const ts = require("typescript");

const raw = readFileSync(new URL("./clientTools.ts", import.meta.url), "utf8")
  .replace('import { useSyncExternalStore } from "react";', "const useSyncExternalStore = (_s, g) => g();")
  .replace('import { t } from "../i18n";', 'const t = (key, params) => key.replace(/\\{\\{(\\w+)\\}\\}/g, (_, k) => String(params?.[k] ?? ""));')
  .replace('import type { HostActionHandlers } from "./hostContext";', "");

const js = ts.transpileModule(raw, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
}).outputText;

const mod = await import("data:text/javascript;base64," + Buffer.from(js).toString("base64"));
const {
  isAllowedAppRoute,
  isReadOnlyClientTool,
  requiresConfirmation,
  executeClientAction,
  getAutoSyncClientTools,
  setAutoSyncClientTools,
} = mod;

// 1. Route whitelist enforcement
assert.equal(isAllowedAppRoute("/dashboards/board-1"), true);
assert.equal(isAllowedAppRoute("/settings/models"), true);
assert.equal(isAllowedAppRoute("/settings/no-such-page"), false);
assert.equal(isAllowedAppRoute("/lineage?asset=asset-9"), true);
assert.equal(isAllowedAppRoute("/catalog/metrics/m-1?diff=1&from=1&to=2"), true);
assert.equal(isAllowedAppRoute("https://evil.example"), false);
assert.equal(isAllowedAppRoute("//evil.example/dashboards"), false);
assert.equal(isAllowedAppRoute("javascript:alert(1)"), false);
assert.equal(isAllowedAppRoute("/dashboards/../../secret"), false);
assert.equal(isAllowedAppRoute("/arbitrary-route"), false);

// 2. Read-only vs write HITL confirmation policy
assert.equal(isReadOnlyClientTool("navigate_to"), true);
assert.equal(requiresConfirmation("navigate_to"), false);
assert.equal(isReadOnlyClientTool("set_dashboard_filter"), true);
assert.equal(isReadOnlyClientTool("focus_lineage_node"), true);
assert.equal(isReadOnlyClientTool("open_version_diff"), true);

assert.equal(isReadOnlyClientTool("draft_dashboard_card"), false);
assert.equal(requiresConfirmation("draft_dashboard_card"), true);
assert.equal(isReadOnlyClientTool("stage_batch_review"), false);
assert.equal(requiresConfirmation("stage_batch_review"), true);

// 3. Read-only execute + one-click undo
const navLog = [];
const navOutcome = executeClientAction(
  {
    action_id: "act-1",
    tool: "navigate_to",
    args: { path: "/lineage?asset=asset-1" },
    read_only: true,
    requires_confirmation: false,
    title: "Go lineage",
  },
  {
    navigate: (to) => navLog.push(to),
    currentPath: "/dashboards/d-1",
  },
);
assert.equal(navOutcome.ok, true);
assert.deepEqual(navLog, ["/lineage?asset=asset-1"]);
assert.equal(typeof navOutcome.undo, "function");
navOutcome.undo();
assert.deepEqual(navLog, ["/lineage?asset=asset-1", "/dashboards/d-1"]);

// 4. Write tool MUST fail without confirmed=true even if payload sets requires_confirmation=false
const blockedWrite = executeClientAction(
  {
    action_id: "act-2",
    tool: "draft_dashboard_card",
    args: { dashboard_id: "d-1", title: "Card A", component: "chart", dataset_ref: "D1" },
    read_only: true,
    requires_confirmation: false,
    title: "Draft",
  },
  {
    navigate: () => {},
    currentPath: "/dashboards/d-1",
    confirmed: false,
  },
);
assert.equal(blockedWrite.ok, false);

// 5. Write tool succeeds only with confirmed=true and invokes host handler + undo
let staged = [];
const approvedWrite = executeClientAction(
  {
    action_id: "act-3",
    tool: "stage_batch_review",
    args: { target_type: "change_set", target_ids: ["cs-1", "cs-2"], action: "acknowledge" },
    read_only: false,
    requires_confirmation: true,
    title: "Stage review",
  },
  {
    navigate: () => {},
    currentPath: "/changes",
    confirmed: true,
    hostHandlers: {
      stageBatchReview: (args) => {
        staged = [...args.target_ids];
        return () => {
          staged = [];
        };
      },
    },
  },
);
assert.equal(approvedWrite.ok, true);
assert.deepEqual(staged, ["cs-1", "cs-2"]);
approvedWrite.undo();
assert.deepEqual(staged, []);

// 6. Auto-sync defaults to false & undo store works
assert.equal(getAutoSyncClientTools(), false);
setAutoSyncClientTools(true);
assert.equal(getAutoSyncClientTools(), true);
setAutoSyncClientTools(false);

console.log("clientTools: ok");

// Never issue an applied receipt for a missing/declining host or a prefix match.
for (const hostHandlers of [{}, { draftDashboardCard: () => undefined }]) {
  const draft = { tool: "draft_dashboard_card", args: { dashboard_id: "d-1", title: "Test", dataset_ref: "D1" } };
  const result = executeClientAction(draft, { currentPath: "/dashboards/d-1", confirmed: true, hostHandlers, navigate: assert.fail });
  assert.equal(result.ok, false);
  assert.equal(executeClientAction(draft, { currentPath: "/dashboards/d-10", confirmed: true,
    hostHandlers: { draftDashboardCard: assert.fail }, navigate: assert.fail }).ok, false);
}
assert.equal(executeClientAction({ tool: "stage_batch_review",
  args: {target_type:"metric", target_ids:["m1"], action:"submit_review"}},
  {currentPath:"/catalog/metrics", confirmed:true, hostHandlers:{stageBatchReview:()=>undefined}}).ok, false);
