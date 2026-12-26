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

const originalMount = hostContextRegistry.captureOwner();
const dashboard = hostContextRegistry.getState().active;
const mounted = {};
assert.equal(originalMount(), true);
hostContextRegistry.register(dashboard, () => ({}), mounted);
assert.equal(originalMount(), false);
const sameMount = hostContextRegistry.captureOwner();
hostContextRegistry.register({ ...dashboard, label: "Changed" }, () => ({}), mounted);
assert.equal(sameMount(), true);
hostContextRegistry.unregister("dashboard:d-1", {});
assert.equal(sameMount(), true);
hostContextRegistry.unregister("dashboard:d-1", mounted);
assert.equal(sameMount(), false);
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

const board = {
  active: { id: "dashboard:d1", subject: {kind:"dashboard", id:"d1", name:"Board"},
    hostState: {page:"dashboard",dashboard_id:"d1",card_ids:["c1","c2"],date_from:"2026-01-01",date_to:"2026-01-31"} },
  includeInChat: true,
};
const card = { kind: "dashboard_card", id: "c2", name: "Card" };
const scoped = mod.resolveChatContext(board, card);
assert.equal(scoped.subject.id, "c2");
assert.equal(scoped.subject.from_date, board.active.hostState.date_from);
assert.equal(scoped.hostState.selected_card_id, "c2");
assert.equal(mod.resolveChatContext(board, {...card,id:"other"}).subject.id, "d1");
assert.deepEqual(mod.resolveChatContext({...board,includeInChat:false}, card), {subject:null, hostState:null});
assert.equal(mod.resolveChatContext({...board,active:null}, card).subject, null);

for (const [page, field] of [["catalog", "selected_metric_ids"], ["changes", "selected_change_set_ids"]]) {
  for (const n of [50, 51, 100]) {
    const ids = Array.from({ length: n }, (_, index) => String(index));
    const snap = sanitizeHostState({page, [field]: ids});
    assert.equal(ids.length, n);
    assert.deepEqual(snap[field],ids.slice(0,50));
    assert.equal(snap.omitted_selection_count, n > 50 ? n - 50 : undefined);
    assert.deepEqual(sanitizeHostState(snap), snap);
  }
  const ids = Array.from({ length: 100 }, (_, i) => String(i) + "文".repeat(126));
  const snap = sanitizeHostState({page, [field]: ids});
  assert.ok(snap[field].length < 50);
  assert.equal(snap[field].length + snap.omitted_selection_count, 100);
  assert.deepEqual(snap[field],ids.slice(0,snap[field].length));
  assert.ok(Buffer.byteLength(JSON.stringify(snap)) <= MAX_HOST_STATE_BYTES);
}

const fixed = { ...card, from_date: "2026-02-01", to_date: "2026-02-07", dateLinked: false };
assert.equal(mod.resolveChatContext(board, fixed).hostState.date_from, fixed.from_date);
assert.equal(mod.resolveChatContext(board, fixed).subject.to_date, fixed.to_date);
const linked = {...fixed, dateLinked:true};
assert.equal(mod.resolveChatContext(board, linked).hostState.date_from, board.active.hostState.date_from);
const defaults = {...board, active:{...board.active, hostState:{...board.active.hostState, date_from:undefined, date_to:undefined}}};
assert.equal(mod.resolveChatContext(defaults, linked).subject.from_date, fixed.from_date);
assert.equal(mod.resolveChatContext(defaults, linked).hostState.date_to, fixed.to_date);
