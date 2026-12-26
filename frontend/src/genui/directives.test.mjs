import assert from "node:assert/strict";
import { registerHooks } from "node:module";

registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier.startsWith("./") && !/\.(?:ts|tsx|js|mjs)$/.test(specifier)) {
      return nextResolve(`${specifier}.ts`, context);
    }
    return nextResolve(specifier, context);
  },
});

const {
  applyDatasetDirectives,
  directiveBoundPaths,
  evaluateAggregate,
  evaluateCond,
  evaluateFormat,
  evaluateMath,
} = await import("./directives.ts");
const { createSurfaceStateStore, getPointerValue, isSafeStatePointer } = await import("./stateStore.ts");

// 1. Reactive path-subscribed state container
const stateHub = createSurfaceStateStore({ filter: { group: ["A"] }, threshold: 10 });
let groupHits = 0;
let otherHits = 0;
const unsubGroup = stateHub.subscribePath("/filter/group", () => {
  groupHits += 1;
});
const unsubOther = stateHub.subscribePath("/other", () => {
  otherHits += 1;
});

stateHub.set("/filter/group", ["A", "B"]);
assert.equal(groupHits, 1);
assert.equal(otherHits, 0);
assert.deepEqual(getPointerValue(stateHub.getSnapshot(), "/filter/group"), ["A", "B"]);
assert.equal(stateHub.getHistory().length, 1);

// Prototype pollution pointers are ignored safely
assert.equal(isSafeStatePointer("/__proto__/polluted"), false);
stateHub.set("/__proto__/polluted", true);
assert.equal(({}).polluted, undefined);
unsubGroup();
unsubOther();

// 2. $cond directive
assert.equal(evaluateCond({ path: "/filter/group", op: "not_empty" }, stateHub.getSnapshot()), true);
assert.equal(evaluateCond({ path: "/threshold", op: "eq", value: 10 }, stateHub.getSnapshot()), true);
assert.equal(evaluateCond({ path: "/threshold", op: "eq", value: 99 }, stateHub.getSnapshot()), false);

// 3. $filter + $sort + $aggregate + $math + local filter provenance
const dataset = {
  columns: ["group", "amount", "rate", "period"],
  rows: [
    ["A", 100, 0.12, "2026-01-01"],
    ["B", 250, 0.25, "2026-01-02"],
    ["C", 180, 0.18, "2026-01-03"],
  ],
  row_count: 3,
  truncated: false,
  units: {
    amount: { kind: "count" },
    rate: { kind: "rate" },
  },
};

const applied = applyDatasetDirectives(
  dataset,
  {
    $filter: { column: "group", bind_path: "/filter/group", op: "in" },
    $sort: { column: "amount", order: "desc" },
    $aggregate: { op: "sum", column: "amount" },
    $math: { expr: "aggregate / threshold", vars: { threshold: "/threshold" } },
  },
  stateHub.getSnapshot(),
  { dataset_ref: "D1", truncated: false, denominator_ok: true },
);

assert.equal(applied.visible, true);
assert.equal(applied.locallyFiltered, true);
assert.equal(applied.locallySorted, true);
assert.equal(applied.originalCount, 3);
assert.equal(applied.filteredCount, 2);
assert.deepEqual(
  applied.dataset.rows.map((r) => r[0]),
  ["B", "A"],
);
assert.equal(applied.aggregate?.value, 350);
assert.equal(applied.mathValue, 35);

// 4. Governed non-additive guard: blocks client-side `sum` on rate column OR truncated/denominator_ok=false dataset
const blockedRate = evaluateAggregate(
  { op: "sum", column: "rate" },
  dataset.columns,
  dataset.rows,
  dataset.units,
  { denominator_ok: true, truncated: false },
);
assert.equal(blockedRate?.blocked, true);
assert.equal(blockedRate?.value, null);

const blockedTrunc = evaluateAggregate(
  { op: "sum", column: "amount" },
  dataset.columns,
  dataset.rows,
  dataset.units,
  { denominator_ok: false, truncated: true },
);
assert.equal(blockedTrunc?.blocked, true);
assert.equal(blockedTrunc?.value, null);

// 5. $format & $math zero-eval security
assert.equal(evaluateFormat(0.156, { kind: "percent", decimals: 1 }), "15.6%");
assert.equal(evaluateFormat(12500, { kind: "compact", decimals: 1 }), "1.3万");
assert.equal(evaluateMath({ expr: "eval(1)", vars: {} }, {}), null);
assert.deepEqual(
  directiveBoundPaths({
    $cond: { path: "/mode" },
    $filter: { column: "group", bind_path: "/filter/group" },
  }),
  ["/mode", "/filter/group"],
);

console.log("directives: ok");

assert.equal(evaluateFormat(1200, {decimals:0}), "1200");
assert.equal(evaluateFormat(0, {decimals:0}), "0");
const partial = applyDatasetDirectives({...dataset,row_count:120}, {
  $aggregate:{op:"sum",column:"amount"},$math:{expr:"aggregate * 2"}
}, {}, {truncated:false});
assert.equal(partial.aggregate.blocked,true);
assert.equal(partial.mathValue,null);
