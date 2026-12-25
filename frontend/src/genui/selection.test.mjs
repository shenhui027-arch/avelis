import assert from "node:assert/strict";
import {
  computeRowRange,
  exceedsSelectionBudget,
  INITIAL_SELECTION_STATE,
  INITIAL_TABLE_DRAG_STATE,
  MAX_SELECTION_ROWS,
  MAX_SELECTIONS,
  reduceTableDrag,
  selectionReducer,
  toWireSelection,
} from "./selectionBudget.ts";

// 1. Budget checks: whole-request rejection on >32 items or >256 rows
const makeRef = (i, rows) => ({
  id: `ref-${i}`,
  run_id: "run-1",
  dataset_ref: "D1",
  kind: "rows",
  rows,
  label: `Row ${i}`,
});

assert.equal(exceedsSelectionBudget([makeRef(1, [0, 1, 2])]), false);
assert.equal(
  exceedsSelectionBudget(Array.from({ length: MAX_SELECTIONS }, (_, i) => makeRef(i, [i]))),
  false,
);
assert.equal(
  exceedsSelectionBudget(Array.from({ length: MAX_SELECTIONS + 1 }, (_, i) => makeRef(i, [i]))),
  true,
);
assert.equal(
  exceedsSelectionBudget([makeRef(1, Array.from({ length: MAX_SELECTION_ROWS }, (_, i) => i))]),
  false,
);
assert.equal(
  exceedsSelectionBudget([makeRef(1, Array.from({ length: MAX_SELECTION_ROWS + 1 }, (_, i) => i))]),
  true,
);
assert.equal(
  exceedsSelectionBudget([
    makeRef(1, Array.from({ length: 130 }, (_, i) => i)),
    makeRef(2, Array.from({ length: 127 }, (_, i) => i)),
  ]),
  true,
);

// 2. Reducer: add, dedup/replace, overflow leaves state unchanged with budgetError, clear + undo
let state = INITIAL_SELECTION_STATE;
state = selectionReducer(state, { type: "ADD", item: makeRef(1, [0, 2]), budgetMessage: "overflow" });
assert.equal(state.selections.length, 1);
assert.equal(state.budgetError, null);

// Adding an oversize selection rejects as a unit and preserves existing state
const overflowItem = makeRef(2, Array.from({ length: MAX_SELECTION_ROWS + 1 }, (_, i) => i));
const afterOverflow = selectionReducer(state, { type: "ADD", item: overflowItem, budgetMessage: "overflow" });
assert.equal(afterOverflow.selections.length, 1);
assert.equal(afterOverflow.budgetError, "overflow");

// Clear + Undo restores cleared selections
state = selectionReducer(state, { type: "ADD", item: makeRef(2, [3]), budgetMessage: "overflow" });
assert.equal(state.selections.length, 2);
state = selectionReducer(state, { type: "CLEAR" });
assert.equal(state.selections.length, 0);
state = selectionReducer(state, { type: "UNDO" });
assert.equal(state.selections.length, 2);

// 3. computeRowRange follows display order (sorted/filtered) while preserving original indices
assert.deepEqual(computeRowRange([5, 2, 8, 1], [5], 5, 8, false), [5, 2, 8]);
assert.deepEqual(computeRowRange([5, 2, 8, 1], [5, 2, 8, 1], 2, 8, true), [5, 1]);

// 4. toWireSelection strips local id/detail and maps cause -> message without numbers
const wire = toWireSelection({
  id: "cause-1",
  run_id: "r1",
  kind: "cause",
  label: "华东区下滑",
  detail: "贡献 -42%",
});
assert.equal(wire.kind, "message");
assert.equal("id" in wire, false);
assert.equal(wire.quote, "华东区下滑: 贡献 -42%");

// 5. Pointer Events table drag state machine: pointerup commits, pointercancel & blur always clean up preview
const order = [0, 1, 2, 3, 4];
let drag = INITIAL_TABLE_DRAG_STATE;
let res = reduceTableDrag(drag, { type: "START", pointerId: 7, rowIndex: 1, order, selected: [] });
drag = res.state;
assert.deepEqual(drag.preview, [1]);
assert.equal(res.commit, null);

// Non-matching pointerId is ignored during active drag
res = reduceTableDrag(drag, { type: "ENTER", pointerId: 99, rowIndex: 4, order, selected: [] });
assert.deepEqual(res.state.preview, [1]);

// Matching pointerId extends range and pointerup commits + clears preview
res = reduceTableDrag(drag, { type: "ENTER", pointerId: 7, rowIndex: 3, order, selected: [] });
drag = res.state;
assert.deepEqual(drag.preview, [1, 2, 3]);
res = reduceTableDrag(drag, { type: "POINTER_UP", pointerId: 7 });
assert.deepEqual(res.commit, [1, 2, 3]);
assert.equal(res.state.preview, null);
assert.equal(res.state.pointerId, null);

// pointercancel aborts drag cleanly without committing or sticking preview
drag = reduceTableDrag(INITIAL_TABLE_DRAG_STATE, { type: "START", pointerId: 11, rowIndex: 0, order, selected: [] }).state;
drag = reduceTableDrag(drag, { type: "ENTER", pointerId: 11, rowIndex: 2, order, selected: [] }).state;
assert.deepEqual(drag.preview, [0, 1, 2]);
res = reduceTableDrag(drag, { type: "POINTER_CANCEL", pointerId: 11 });
assert.equal(res.commit, null);
assert.equal(res.state.preview, null);
assert.equal(res.state.pointerId, null);

// window blur aborts drag cleanly without sticking preview
drag = reduceTableDrag(INITIAL_TABLE_DRAG_STATE, { type: "START", pointerId: 12, rowIndex: 2, order, selected: [2] }).state;
drag = reduceTableDrag(drag, { type: "ENTER", pointerId: 12, rowIndex: 4, order, selected: [2] }).state;
assert.deepEqual(drag.preview, []);
res = reduceTableDrag(drag, { type: "BLUR" });
assert.equal(res.commit, null);
assert.equal(res.state.preview, null);
assert.equal(res.state.pointerId, null);
