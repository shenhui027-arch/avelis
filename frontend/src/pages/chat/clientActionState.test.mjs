import assert from "node:assert/strict";
import { createActionStore } from "./clientActionState.ts";

const store = createActionStore();
const a = { action_id: "a1", tool: "navigate_to" };
const b = { action_id: "a2", tool: "set_dashboard_filter" };
let calls = 0, undos = 0;
const receipts = [];
const execute = () => {
  calls++;
  return { ok: true, message: "ok", undo: () => { undos++; } };
};
let offline = true;
const send = async (runId, result) => {
  if (offline) throw new Error("offline");
  receipts.push([runId, result.action_id, result.status]);
};
await Promise.all([store.perform("r", a, execute, send, "fail"), store.perform("r", a, execute, send, "fail")]);
assert.equal(calls, 1);
assert.equal(store.get("r", a).status, "applied");
offline = false;
store.get("r", a).retry();
await Promise.resolve();
assert.equal(calls, 1);
const first = store.top();
await store.perform("r", b, execute, send, "fail");
first.undo();
assert.equal(undos, 0);
const second = store.top();
second.undo();
second.undo();
assert.equal(undos, 1);
await Promise.resolve();
assert.equal(store.get("r", b).status, "undone");
assert.equal(store.top(), first);
first.undo();
await Promise.resolve();
assert.equal(undos, 2);
assert.deepEqual(receipts, [["r","a1","applied"],["r","a2","applied"],["r","a2","undone"],["r","a1","undone"]]);
await store.perform("r2", a, () => {throw Error("host unavailable")}, send, "fail");
assert.equal(store.get("r2", a).status,"failed");
store.clear();
assert.equal(store.get("r2", a),undefined);
// A route remount invalidates both the global button and any retained local handler.
let mounted = true;
await store.perform("r3", b, () => ({...execute(), canUndo: () => mounted}), send, "fail");
const oldUndo = store.top().undo;
mounted = false;
store.pruneUndos();
assert.equal(store.top(), undefined);
await oldUndo();
assert.equal(undos, 2);
assert.equal(store.get("r3", b).status,"applied");
assert.deepEqual(receipts.at(-1), ["r3","a2","applied"]);

// The router can reject navigation after an undo was requested.
await store.perform("r4", a, () => ({...execute(), undo: async () => { throw Error("cancelled"); }}), send, "fail");
await store.top().undo();
assert.equal(store.get("r4", a).status, "applied");
assert.deepEqual(receipts.at(-1), ["r4","a1","applied"]);
assert.equal(store.top(), undefined);
console.log("clientActionState: ok");
