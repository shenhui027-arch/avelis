// Pure selection budget, identity, range math, and undoable reducer for Avelis GenUI v2.
// Zero React/DOM imports so Node unit tests can import directly.

export type AvelisSelectionKind =
  | "rows"
  | "time_range"
  | "members"
  | "cells"
  | "dataset"
  | "message"
  | "cause";

/** Coordinate-only selection reference. Never carries client-supplied business numbers. */
export interface AvelisSelectionRef {
  id: string;
  run_id?: string;
  answer_id?: string;
  dataset_ref?: string;
  component_id?: string;
  kind: AvelisSelectionKind;
  rows?: number[];
  dimension?: string;
  members?: string[];
  time_from?: string;
  time_to?: string;
  quote?: string;
  label: string;
  detail?: string;
}

export const MAX_SELECTIONS = 32;
export const MAX_SELECTION_ROWS = 256;
export const MAX_SELECTION_MEMBERS = 64;
const MAX_UNDO_HISTORY = 32;

/** Reject oversize selections as a unit; never silently truncate rows or points. */
export function exceedsSelectionBudget(refs: readonly AvelisSelectionRef[]): boolean {
  if (refs.length > MAX_SELECTIONS) return true;
  let totalRows = 0;
  for (const ref of refs) {
    if (ref.rows) {
      if (ref.rows.length > MAX_SELECTION_ROWS) return true;
      totalRows += ref.rows.length;
    }
    if (ref.members && ref.members.length > MAX_SELECTION_MEMBERS) return true;
  }
  return totalRows > MAX_SELECTION_ROWS;
}

export function selectionFingerprint(ref: AvelisSelectionRef): string {
  return JSON.stringify([
    ref.kind,
    ref.run_id ?? "",
    ref.answer_id ?? "",
    ref.dataset_ref ?? "",
    ref.component_id ?? "",
    ref.dimension ?? "",
    ref.members ? [...ref.members].sort() : null,
    ref.rows ? [...ref.rows].sort((a, b) => a - b) : null,
    ref.time_from ?? "",
    ref.time_to ?? "",
    ref.quote ?? "",
  ]);
}

/** Serialize to backend `AvelisSelectionRef` wire payload (coordinates only, zero numbers). */
export function toWireSelection(ref: AvelisSelectionRef): Record<string, unknown> {
  const wireKind = ref.kind === "cause" ? "message" : ref.kind;
  const out: Record<string, unknown> = {
    kind: wireKind,
    label: ref.label,
  };
  if (ref.run_id) out.run_id = ref.run_id;
  if (ref.answer_id) out.answer_id = ref.answer_id;
  if (ref.dataset_ref) out.dataset_ref = ref.dataset_ref;
  if (ref.component_id) out.component_id = ref.component_id;
  if (ref.rows?.length) out.rows = [...ref.rows];
  if (ref.dimension) out.dimension = ref.dimension;
  if (ref.members?.length) out.members = [...ref.members];
  if (ref.time_from) out.time_from = ref.time_from;
  if (ref.time_to) out.time_to = ref.time_to;
  if (ref.quote) out.quote = ref.quote;
  else if (ref.kind === "cause") out.quote = ref.detail ? `${ref.label}: ${ref.detail}` : ref.label;
  return out;
}

/** Compute next row indices for a Shift-range or vertical drag gesture in display order. */
export function computeRowRange(
  displayOrder: readonly number[],
  current: readonly number[],
  startRow: number,
  endRow: number,
  remove = false,
): number[] {
  const from = displayOrder.indexOf(startRow);
  const to = displayOrder.indexOf(endRow);
  if (from < 0 || to < 0) return [...current];
  const lo = Math.min(from, to);
  const hi = Math.max(from, to);
  const span = displayOrder.slice(lo, hi + 1);
  if (remove) {
    const drop = new Set(span);
    return current.filter((idx) => !drop.has(idx));
  }
  const merged = new Set(current);
  for (const idx of span) merged.add(idx);
  return [...merged];
}

export interface SelectionState {
  selections: AvelisSelectionRef[];
  history: AvelisSelectionRef[][];
  budgetError: string | null;
}

export type SelectionAction =
  | { type: "ADD"; item: AvelisSelectionRef; budgetMessage: string }
  | { type: "REPLACE"; id: string; item: AvelisSelectionRef | null; budgetMessage: string }
  | { type: "REMOVE"; id: string }
  | { type: "CLEAR" }
  | { type: "UNDO" }
  | { type: "CLEAR_ERROR" };

export const INITIAL_SELECTION_STATE: SelectionState = {
  selections: [],
  history: [],
  budgetError: null,
};

function pushHistory(history: AvelisSelectionRef[][], snapshot: AvelisSelectionRef[]): AvelisSelectionRef[][] {
  const next = [...history, snapshot];
  return next.length > MAX_UNDO_HISTORY ? next.slice(next.length - MAX_UNDO_HISTORY) : next;
}

export function selectionReducer(state: SelectionState, action: SelectionAction): SelectionState {
  switch (action.type) {
    case "ADD": {
      const fp = selectionFingerprint(action.item);
      const existingIdx = state.selections.findIndex(
        (s) => s.id === action.item.id || selectionFingerprint(s) === fp,
      );
      const next =
        existingIdx >= 0
          ? state.selections.map((s, i) => (i === existingIdx ? action.item : s))
          : [...state.selections, action.item];
      if (exceedsSelectionBudget(next)) {
        return { ...state, budgetError: action.budgetMessage };
      }
      return {
        selections: next,
        history: pushHistory(state.history, state.selections),
        budgetError: null,
      };
    }
    case "REPLACE": {
      const idx = state.selections.findIndex((s) => s.id === action.id);
      if (action.item === null) {
        if (idx < 0) return { ...state, budgetError: null };
        return {
          selections: state.selections.filter((_, i) => i !== idx),
          history: pushHistory(state.history, state.selections),
          budgetError: null,
        };
      }
      const fp = selectionFingerprint(action.item);
      const duplicate = state.selections.some((s, i) => i !== idx && selectionFingerprint(s) === fp);
      if (duplicate) {
        const next = idx >= 0 ? state.selections.filter((_, i) => i !== idx) : state.selections;
        return {
          selections: next,
          history: pushHistory(state.history, state.selections),
          budgetError: null,
        };
      }
      const next =
        idx >= 0
          ? state.selections.map((s, i) => (i === idx ? action.item! : s))
          : [...state.selections, action.item];
      if (exceedsSelectionBudget(next)) {
        return { ...state, budgetError: action.budgetMessage };
      }
      return {
        selections: next,
        history: pushHistory(state.history, state.selections),
        budgetError: null,
      };
    }
    case "REMOVE": {
      if (!state.selections.some((s) => s.id === action.id)) return state;
      return {
        selections: state.selections.filter((s) => s.id !== action.id),
        history: pushHistory(state.history, state.selections),
        budgetError: null,
      };
    }
    case "CLEAR": {
      if (!state.selections.length && !state.budgetError) return state;
      return {
        selections: [],
        history: state.selections.length ? pushHistory(state.history, state.selections) : state.history,
        budgetError: null,
      };
    }
    case "UNDO": {
      if (!state.history.length) return state;
      const previous = state.history[state.history.length - 1];
      return {
        selections: previous,
        history: state.history.slice(0, -1),
        budgetError: null,
      };
    }
    case "CLEAR_ERROR":
      return state.budgetError ? { ...state, budgetError: null } : state;
    default:
      return state;
  }
}

// --- Pure Pointer Drag State Machine (for useTableSelection: pointerup / pointercancel / blur) ---

export interface TableDragState {
  pointerId: number | null;
  start: number;
  remove: boolean;
  preview: number[] | null;
}

export const INITIAL_TABLE_DRAG_STATE: TableDragState = {
  pointerId: null,
  start: -1,
  remove: false,
  preview: null,
};

export type TableDragEvent =
  | { type: "START"; pointerId: number; rowIndex: number; order: readonly number[]; selected: readonly number[] }
  | { type: "ENTER"; pointerId: number | null; rowIndex: number; order: readonly number[]; selected: readonly number[] }
  | { type: "POINTER_UP"; pointerId: number | null }
  | { type: "POINTER_CANCEL"; pointerId: number | null }
  | { type: "BLUR" };

export function reduceTableDrag(
  state: TableDragState,
  event: TableDragEvent,
): { state: TableDragState; commit: number[] | null } {
  switch (event.type) {
    case "START": {
      const remove = event.selected.includes(event.rowIndex);
      const preview = computeRowRange(event.order, event.selected, event.rowIndex, event.rowIndex, remove);
      return {
        state: { pointerId: event.pointerId, start: event.rowIndex, remove, preview },
        commit: null,
      };
    }
    case "ENTER": {
      if (state.preview === null) return { state, commit: null };
      if (event.pointerId !== null && state.pointerId !== null && event.pointerId !== state.pointerId) {
        return { state, commit: null };
      }
      const preview = computeRowRange(event.order, event.selected, state.start, event.rowIndex, state.remove);
      return { state: { ...state, preview }, commit: null };
    }
    case "POINTER_UP": {
      if (state.preview === null) return { state, commit: null };
      if (event.pointerId !== null && state.pointerId !== null && event.pointerId !== state.pointerId) {
        return { state, commit: null };
      }
      return { state: INITIAL_TABLE_DRAG_STATE, commit: state.preview };
    }
    case "POINTER_CANCEL": {
      if (state.preview === null) return { state, commit: null };
      if (event.pointerId !== null && state.pointerId !== null && event.pointerId !== state.pointerId) {
        return { state, commit: null };
      }
      return { state: INITIAL_TABLE_DRAG_STATE, commit: null };
    }
    case "BLUR": {
      if (state.preview === null) return { state, commit: null };
      return { state: INITIAL_TABLE_DRAG_STATE, commit: null };
    }
  }
}
