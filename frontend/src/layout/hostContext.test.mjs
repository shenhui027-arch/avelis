// Run: node src/layout/hostContext.test.mjs (from frontend/).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const ts = require("typescript");

const raw = readFileSync(new URL("./hostContext.ts", import.meta.url), "utf8")
  .replace('import { useEffect, useRef, useSyncExternalStore } from "react";', "const useEffect = () => {}; const useRef = (v) => ({ current: v }); const useSyncExternalStore = (_s, g) => g();")
  .replace('import { t } from "../i18n";', 'const t = (key, params) => key.replace(/\\{\\{(\\w+)\\}\\}/g, (_, k) => String(params?.[k] ?? ""));')
  .replace('import type { PageSubject } from "./askDock";', "");

const js = ts.transpileModule(raw, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
}).outputText;

const mod = await import("data:text/javascript;base64," + Buffer.from(js).toString("base64"));
const { hostContextRegistry, sanitizeHostState, summarizeHostState, MAX_HOST_STATE_BYTES } = mod;

hostContextRegistry.reset();

// 1. Register / toggle / unregister lifecycle
let notified = 0;
hostContextRegistry.register({
  id: "dashboard:d-1",
  subject: { kind: "dashboard", id: "d-1", name: "Summary Board" },
  hostState: {
    page: "dashboard",
    dashboard_id: "d-1",
    title: "Summary Board",
    card_ids: ["c-1", "c-2"],
  },
  handlers: {
    setDashboardFilter: () => {
      notified += 1;
    },
  },
});

assert.equal(hostContextRegistry.getState().active?.id, "dashboard:d-1");
assert.equal(hostContextRegistry.getState().includeInChat, true);
hostContextRegistry.getHandlers()?.setDashboardFilter?.({ dashboard_id: "d-1", clear: true });
assert.equal(notified, 1);

hostContextRegistry.toggleIncludeInChat();
assert.equal(hostContextRegistry.getState().includeInChat, false);

// Unregistering another id does not remove current active host
hostContextRegistry.unregister("dashboard:other");
assert.equal(hostContextRegistry.getState().active?.id, "dashboard:d-1");

hostContextRegistry.unregister("dashboard:d-1");
assert.equal(hostContextRegistry.getState().active, null);

// 2. Sanitization removes raw SQL and secret values/keys and enforces 8KB budget
const sanitized = sanitizeHostState({
  page: "catalog",
  section: "metrics",
  entity_id: "m-1",
  search: "SELECT * FROM metric_table",
  token: "Bearer supersecrettoken12345",
});
assert.deepEqual(sanitized, { page: "catalog", section: "metrics", entity_id: "m-1" });

const oversizedIds = Array.from({ length: 60 }, (_, i) => `metric-${i}-${"a".repeat(160)}`);
const trimmed = sanitizeHostState({
  page: "catalog",
  section: "metrics",
  entity_id: "m-1",
  selected_metric_ids: oversizedIds,
});
assert.ok(new TextEncoder().encode(JSON.stringify(trimmed)).length <= MAX_HOST_STATE_BYTES);
assert.equal(trimmed.page, "catalog");
assert.equal(trimmed.entity_id, "m-1");

// 3. Human-readable summaries for all 4 host pages
const dashSum = summarizeHostState({
  page: "dashboard",
  dashboard_id: "d-1",
  title: "Board One",
  member_filter: { dimension: "group_a", value: "alpha" },
  card_ids: ["c1", "c2", "c3"],
});
assert.equal(dashSum.pageLabel, "看板");
assert.equal(dashSum.detail, "Board One");
assert.ok(dashSum.chips.includes("group_a=alpha"));

const linSum = summarizeHostState({
  page: "lineage",
  selected_asset_id: "asset-9",
  direction: "upstream",
  depth: 3,
});
assert.equal(linSum.pageLabel, "血缘");
assert.ok(linSum.chips.includes("上游"));
assert.ok(linSum.chips.includes("3 层"));

const catSum = summarizeHostState({ page: "catalog", section: "metrics", selected_metric_ids: ["m1", "m2"] });
assert.equal(catSum.pageLabel, "治理中心");
assert.ok(catSum.chips.includes("已选 2 项"));

const chgSum = summarizeHostState({ page: "changes", view: "sets", active_change_set_id: "cs-7" });
assert.equal(chgSum.pageLabel, "变更");
assert.equal(chgSum.detail, "cs-7");

console.log("hostContext: ok");
