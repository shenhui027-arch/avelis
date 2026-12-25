// Shared GenUI v2 selection context, figure/table selection hooks, and keyboard/drag targets.
// Uses createElement (no JSX) so this `.ts` contract is cleanly consumable across Wave 2 modules.

import {
  createContext,
  createElement,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useReducer,
  useRef,
  useState,
  type KeyboardEvent,
  type MouseEvent,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from "react";

import { t } from "../i18n";
import {
  computeRowRange,
  exceedsSelectionBudget,
  INITIAL_SELECTION_STATE,
  INITIAL_TABLE_DRAG_STATE,
  MAX_SELECTION_MEMBERS,
  MAX_SELECTION_ROWS,
  MAX_SELECTIONS,
  reduceTableDrag,
  selectionFingerprint,
  selectionReducer,
  toWireSelection,
  type AvelisSelectionKind,
  type AvelisSelectionRef,
  type SelectionState,
  type TableDragEvent,
  type TableDragState,
} from "./selectionBudget";

export {
  computeRowRange,
  exceedsSelectionBudget,
  INITIAL_TABLE_DRAG_STATE,
  MAX_SELECTION_MEMBERS,
  MAX_SELECTION_ROWS,
  MAX_SELECTIONS,
  reduceTableDrag,
  selectionFingerprint,
  selectionReducer,
  toWireSelection,
  type AvelisSelectionKind,
  type AvelisSelectionRef,
  type SelectionState,
  type TableDragEvent,
  type TableDragState,
};

export interface SelectionContextValue {
  selections: AvelisSelectionRef[];
  addSelection: (ref: AvelisSelectionRef) => boolean;
  replaceSelection: (id: string, ref: AvelisSelectionRef | null) => boolean;
  removeSelection: (id: string) => void;
  clearSelections: () => void;
  undoSelection: () => void;
  canUndo: boolean;
  budgetError: string | null;
  clearBudgetError: () => void;
  enabled: boolean;
}

const NOOP_CONTEXT: SelectionContextValue = {
  selections: [],
  addSelection: () => false,
  replaceSelection: () => false,
  removeSelection: () => undefined,
  clearSelections: () => undefined,
  undoSelection: () => undefined,
  canUndo: false,
  budgetError: null,
  clearBudgetError: () => undefined,
  enabled: false,
};

const SelectionContext = createContext<SelectionContextValue>(NOOP_CONTEXT);

export interface SelectionProviderProps {
  children: ReactNode;
  initialSelections?: AvelisSelectionRef[];
  onChange?: (selections: AvelisSelectionRef[]) => void;
  /** Enable global Escape (clear) and Ctrl/Cmd+Z (undo) when focus is not inside a text input. */
  enableShortcuts?: boolean;
}

function isEditableElement(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  const tag = target.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || target.isContentEditable;
}

export function SelectionProvider({
  children,
  initialSelections,
  onChange,
  enableShortcuts = true,
}: SelectionProviderProps) {
  const [state, dispatch] = useReducer(
    selectionReducer,
    initialSelections,
    (init): SelectionState => ({
      ...INITIAL_SELECTION_STATE,
      selections: init ? [...init] : [],
    }),
  );

  const onChangeRef = useRef(onChange);
  onChangeRef.current = onChange;
  const mounted = useRef(false);
  useEffect(() => {
    if (!mounted.current) {
      mounted.current = true;
      return;
    }
    onChangeRef.current?.(state.selections);
  }, [state.selections]);

  const stateRef = useRef(state);
  stateRef.current = state;

  const budgetMessage = () =>
    t("引用选区超出上限（最多 {{max}} 条、累计 {{rows}} 行）", {
      max: MAX_SELECTIONS,
      rows: MAX_SELECTION_ROWS,
    });

  const addSelection = useCallback((ref: AvelisSelectionRef) => {
    const cur = stateRef.current.selections;
    const fp = selectionFingerprint(ref);
    const idx = cur.findIndex((s) => s.id === ref.id || selectionFingerprint(s) === fp);
    const candidate = idx >= 0 ? cur.map((s, i) => (i === idx ? ref : s)) : [...cur, ref];
    const ok = !exceedsSelectionBudget(candidate);
    dispatch({ type: "ADD", item: ref, budgetMessage: budgetMessage() });
    return ok;
  }, []);

  const replaceSelection = useCallback((id: string, ref: AvelisSelectionRef | null) => {
    if (ref !== null) {
      const cur = stateRef.current.selections;
      const idx = cur.findIndex((s) => s.id === id);
      const candidate = idx >= 0 ? cur.map((s, i) => (i === idx ? ref : s)) : [...cur, ref];
      const ok = !exceedsSelectionBudget(candidate);
      dispatch({ type: "REPLACE", id, item: ref, budgetMessage: budgetMessage() });
      return ok;
    }
    dispatch({ type: "REPLACE", id, item: null, budgetMessage: "" });
    return true;
  }, []);

  const removeSelection = useCallback((id: string) => dispatch({ type: "REMOVE", id }), []);
  const clearSelections = useCallback(() => dispatch({ type: "CLEAR" }), []);
  const undoSelection = useCallback(() => dispatch({ type: "UNDO" }), []);
  const clearBudgetError = useCallback(() => dispatch({ type: "CLEAR_ERROR" }), []);

  useEffect(() => {
    if (!enableShortcuts || typeof window === "undefined") return;
    const onKeyDown = (event: globalThis.KeyboardEvent) => {
      if (event.defaultPrevented || event.isComposing) return;
      if (isEditableElement(event.target)) return;
      if (event.key === "Escape" && stateRef.current.selections.length > 0) {
        event.preventDefault();
        dispatch({ type: "CLEAR" });
      } else if (
        (event.ctrlKey || event.metaKey) &&
        !event.shiftKey &&
        !event.altKey &&
        event.key.toLowerCase() === "z" &&
        stateRef.current.history.length > 0
      ) {
        event.preventDefault();
        dispatch({ type: "UNDO" });
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [enableShortcuts]);

  const value = useMemo<SelectionContextValue>(
    () => ({
      selections: state.selections,
      addSelection,
      replaceSelection,
      removeSelection,
      clearSelections,
      undoSelection,
      canUndo: state.history.length > 0,
      budgetError: state.budgetError,
      clearBudgetError,
      enabled: true,
    }),
    [
      state.selections,
      state.history.length,
      state.budgetError,
      addSelection,
      replaceSelection,
      removeSelection,
      clearSelections,
      undoSelection,
      clearBudgetError,
    ],
  );

  return createElement(SelectionContext.Provider, { value }, children);
}

export function useGenUiSelection(): SelectionContextValue {
  return useContext(SelectionContext);
}

// --- Scoped figure selection hook & accessible interactive target props --------------------------

export interface FigureScope {
  run_id?: string;
  answer_id?: string;
  dataset_ref?: string;
  component_id: string;
  label: string;
  dimension?: string;
  order?: readonly number[];
  formatItem?: (index: number) => string | undefined;
}

export interface FigureSelectionHandle {
  enabled: boolean;
  active: boolean;
  whole: boolean;
  indices: number[];
  members: string[];
  timeRange: [string, string] | null;
  toggle: (index?: number, shiftKey?: boolean) => void;
  setIndices: (indices: number[], detail?: string) => boolean;
  selectMembers: (dimension: string, members: string[], detail?: string) => boolean;
  selectTimeRange: (from: string, to: string, detail?: string) => boolean;
  clear: () => void;
}

function scopeId(scope: Pick<FigureScope, "run_id" | "answer_id" | "dataset_ref" | "component_id">): string {
  return [scope.run_id ?? scope.answer_id ?? "local", scope.dataset_ref ?? "", scope.component_id].join(":");
}

export function useFigureSelection(scope: FigureScope | null): FigureSelectionHandle {
  const ctx = useGenUiSelection();
  const anchor = useRef<number | null>(null);
  const id = scope ? scopeId(scope) : "";
  const enabled = Boolean(ctx.enabled && scope && scope.component_id && (scope.run_id || scope.answer_id));

  const current = useMemo(
    () => (enabled ? ctx.selections.find((s) => s.id === id) : undefined),
    [enabled, ctx.selections, id],
  );

  const whole = current?.kind === "dataset";
  const indices = current?.rows ?? [];
  const members = current?.members ?? [];
  const timeRange =
    current?.kind === "time_range" && current.time_from && current.time_to
      ? ([current.time_from, current.time_to] as [string, string])
      : null;
  const active = Boolean(current);

  const clear = useCallback(() => {
    if (!enabled) return;
    anchor.current = null;
    ctx.removeSelection(id);
  }, [enabled, ctx, id]);

  const setIndices = useCallback(
    (nextRows: number[], detail?: string) => {
      if (!enabled || !scope) return false;
      const clean = [...new Set(nextRows.filter((i) => Number.isInteger(i) && i >= 0))];
      if (!clean.length) {
        ctx.removeSelection(id);
        return true;
      }
      const examples =
        detail ??
        clean
          .slice(0, 3)
          .map((i) => scope.formatItem?.(i))
          .filter(Boolean)
          .join("、");
      return ctx.replaceSelection(id, {
        id,
        run_id: scope.run_id,
        answer_id: scope.answer_id,
        dataset_ref: scope.dataset_ref,
        component_id: scope.component_id,
        kind: "rows",
        rows: clean,
        label: `${scope.label} · ${t("已选 {{count}} 项", { count: clean.length })}`,
        detail: examples || undefined,
      });
    },
    [enabled, scope, ctx, id],
  );

  const toggle = useCallback(
    (index?: number, shiftKey = false) => {
      if (!enabled || !scope) return;
      if (index === undefined) {
        if (whole) {
          ctx.removeSelection(id);
        } else {
          ctx.replaceSelection(id, {
            id,
            run_id: scope.run_id,
            answer_id: scope.answer_id,
            dataset_ref: scope.dataset_ref,
            component_id: scope.component_id,
            kind: "dataset",
            label: scope.label,
          });
        }
        return;
      }
      if (shiftKey && anchor.current !== null && scope.order?.length) {
        const next = computeRowRange(scope.order, indices, anchor.current, index, false);
        setIndices(next);
        anchor.current = index;
        return;
      }
      anchor.current = index;
      const exists = indices.includes(index);
      const next = exists ? indices.filter((i) => i !== index) : [...indices, index];
      setIndices(next);
    },
    [enabled, scope, whole, indices, setIndices, ctx, id],
  );

  const selectMembers = useCallback(
    (dimension: string, nextMembers: string[], detail?: string) => {
      if (!enabled || !scope) return false;
      const clean = [...new Set(nextMembers.filter(Boolean))];
      if (!clean.length) {
        ctx.removeSelection(id);
        return true;
      }
      return ctx.replaceSelection(id, {
        id,
        run_id: scope.run_id,
        answer_id: scope.answer_id,
        dataset_ref: scope.dataset_ref,
        component_id: scope.component_id,
        kind: "members",
        dimension,
        members: clean,
        label: `${scope.label} · ${clean.slice(0, 2).join("、")}${clean.length > 2 ? ` +${clean.length - 2}` : ""}`,
        detail: detail ?? clean.join("、"),
      });
    },
    [enabled, scope, ctx, id],
  );

  const selectTimeRange = useCallback(
    (from: string, to: string, detail?: string) => {
      if (!enabled || !scope) return false;
      const [lo, hi] = from <= to ? [from, to] : [to, from];
      return ctx.replaceSelection(id, {
        id,
        run_id: scope.run_id,
        answer_id: scope.answer_id,
        dataset_ref: scope.dataset_ref,
        component_id: scope.component_id,
        kind: "time_range",
        time_from: lo,
        time_to: hi,
        label: `${scope.label} · ${lo} ~ ${hi}`,
        detail: detail ?? `${lo} ~ ${hi}`,
      });
    },
    [enabled, scope, ctx, id],
  );

  return {
    enabled,
    active,
    whole,
    indices,
    members,
    timeRange,
    toggle,
    setIndices,
    selectMembers,
    selectTimeRange,
    clear,
  };
}

const INTERACTIVE_CONTROLS = "a,button,input,textarea,select,summary,[contenteditable]";

function fromInnerControl(event: MouseEvent | KeyboardEvent): boolean {
  const target = event.target;
  return (
    !(target instanceof Element) ||
    !event.currentTarget.contains(target) ||
    !!target.closest(INTERACTIVE_CONTROLS) ||
    target.closest("[data-figure-target]") !== event.currentTarget
  );
}

/** Accessible selection props for any figure/row/card. Never intercepts inner controls or text selection. */
export function figureTarget(choice: FigureSelectionHandle, index?: number, group = false) {
  if (!choice.enabled) return undefined;
  const selected = index === undefined ? choice.whole : choice.indices.includes(index);
  return {
    "data-figure-target": index ?? "whole",
    "data-figure-picked": selected || undefined,
    role: group ? ("group" as const) : ("button" as const),
    tabIndex: 0,
    "aria-pressed": group ? undefined : selected,
    onMouseDown(event: MouseEvent) {
      if (event.shiftKey && event.button === 0 && !fromInnerControl(event)) event.preventDefault();
    },
    onClick(event: MouseEvent) {
      if (event.defaultPrevented || fromInnerControl(event)) return;
      const sel = window.getSelection();
      if (sel && !sel.isCollapsed && sel.containsNode(event.currentTarget, true)) return;
      event.stopPropagation();
      choice.toggle(index, event.shiftKey);
    },
    onKeyDown(event: KeyboardEvent) {
      if (event.defaultPrevented || event.target !== event.currentTarget || fromInnerControl(event)) return;
      if (event.key === "Escape" && choice.active) {
        event.preventDefault();
        event.stopPropagation();
        choice.clear();
        return;
      }
      if (event.key !== "Enter" && event.key !== " ") return;
      event.preventDefault();
      event.stopPropagation();
      if (!event.repeat) choice.toggle(index, event.shiftKey);
    },
    onContextMenu(event: MouseEvent) {
      if (!event.altKey || !choice.active || fromInnerControl(event)) return;
      event.preventDefault();
      event.stopPropagation();
      if (index === undefined || choice.whole) choice.clear();
      else if (selected) choice.toggle(index);
    },
  };
}

// --- Table selection hook: checkboxes, Shift range, vertical drag-select, keyboard navigation ---

export interface TableSelectionOptions {
  enabled: boolean;
  /** Row indices in current display order (after sort/filter). */
  order: readonly number[];
  /** Currently selected original row indices. */
  selected: readonly number[];
  whole: boolean;
  onCommit: (rows: number[]) => void;
  onClear: () => void;
}

export function useTableSelection({
  enabled,
  order,
  selected,
  whole,
  onCommit,
  onClear,
}: TableSelectionOptions) {
  const anchor = useRef<number | null>(null);
  const dragRef = useRef<TableDragState>(INITIAL_TABLE_DRAG_STATE);
  const [preview, setPreview] = useState<number[] | null>(null);
  const [focusedPos, setFocusedPos] = useState<number>(-1);

  const onCommitRef = useRef(onCommit);
  onCommitRef.current = onCommit;

  const dispatchDrag = useCallback((event: TableDragEvent) => {
    const { state, commit } = reduceTableDrag(dragRef.current, event);
    dragRef.current = state;
    setPreview(state.preview);
    if (commit) onCommitRef.current(commit);
  }, []);

  useEffect(() => {
    if (preview === null) return;
    const onPointerUp = (event: globalThis.PointerEvent) => {
      dispatchDrag({ type: "POINTER_UP", pointerId: event.pointerId });
    };
    const onPointerCancel = (event: globalThis.PointerEvent) => {
      dispatchDrag({ type: "POINTER_CANCEL", pointerId: event.pointerId });
    };
    const onMouseUp = () => {
      // Fallback for legacy mouse-only callers that start drag via onRowMouseDown.
      if (dragRef.current.pointerId === -1) {
        dispatchDrag({ type: "POINTER_UP", pointerId: -1 });
      }
    };
    const onBlur = () => {
      dispatchDrag({ type: "BLUR" });
    };
    window.addEventListener("pointerup", onPointerUp);
    window.addEventListener("pointercancel", onPointerCancel);
    window.addEventListener("mouseup", onMouseUp);
    window.addEventListener("blur", onBlur);
    return () => {
      window.removeEventListener("pointerup", onPointerUp);
      window.removeEventListener("pointercancel", onPointerCancel);
      window.removeEventListener("mouseup", onMouseUp);
      window.removeEventListener("blur", onBlur);
    };
  }, [preview !== null, dispatchDrag]);

  const choose = useCallback(
    (rowIndex: number, shiftKey = false) => {
      if (!enabled) return;
      if (shiftKey && anchor.current !== null) {
        const next = computeRowRange(order, selected, anchor.current, rowIndex, false);
        onCommit(next);
        anchor.current = rowIndex;
        return;
      }
      anchor.current = rowIndex;
      const next = selected.includes(rowIndex)
        ? selected.filter((i) => i !== rowIndex)
        : [...selected, rowIndex];
      onCommit(next);
    },
    [enabled, order, selected, onCommit],
  );

  const onRowPointerDown = useCallback(
    (rowIndex: number, event: ReactPointerEvent) => {
      if (!enabled || !event.isPrimary || event.shiftKey) return;
      if (event.pointerType === "mouse" && event.button !== 0) return;
      const target = event.target;
      if (target instanceof Element && target.closest(INTERACTIVE_CONTROLS)) return;
      // Only start drag-select when pointer starts on the row handle or with Alt; keep horizontal text copy native.
      if (!event.altKey && !(target instanceof Element && target.closest("[data-row-select-handle]"))) return;
      event.preventDefault();
      anchor.current = rowIndex;
      dispatchDrag({ type: "START", pointerId: event.pointerId, rowIndex, order, selected });
    },
    [enabled, order, selected, dispatchDrag],
  );

  const onRowPointerEnter = useCallback(
    (rowIndex: number, event?: ReactPointerEvent) => {
      if (dragRef.current.preview === null) return;
      dispatchDrag({
        type: "ENTER",
        pointerId: event ? event.pointerId : null,
        rowIndex,
        order,
        selected,
      });
    },
    [order, selected, dispatchDrag],
  );

  const onTablePointerMove = useCallback(
    (event: ReactPointerEvent) => {
      if (dragRef.current.preview === null || !event.isPrimary) return;
      if (dragRef.current.pointerId !== null && event.pointerId !== dragRef.current.pointerId) return;
      if (typeof document === "undefined" || typeof document.elementFromPoint !== "function") return;
      const hit = document.elementFromPoint(event.clientX, event.clientY);
      const rowEl = hit?.closest<HTMLElement>("[data-table-row-index]");
      if (!rowEl) return;
      const idx = Number(rowEl.dataset.tableRowIndex);
      if (Number.isInteger(idx) && idx >= 0) {
        dispatchDrag({ type: "ENTER", pointerId: event.pointerId, rowIndex: idx, order, selected });
      }
    },
    [order, selected, dispatchDrag],
  );

  /** Backward-compatible mouse delegate for callers still wiring onMouseDown/onMouseEnter. */
  const onRowMouseDown = useCallback(
    (rowIndex: number, event: MouseEvent) => {
      if (!enabled || event.button !== 0 || event.shiftKey) return;
      const target = event.target;
      if (target instanceof Element && target.closest(INTERACTIVE_CONTROLS)) return;
      if (!event.altKey && !(target instanceof Element && target.closest("[data-row-select-handle]"))) return;
      event.preventDefault();
      anchor.current = rowIndex;
      dispatchDrag({ type: "START", pointerId: -1, rowIndex, order, selected });
    },
    [enabled, order, selected, dispatchDrag],
  );

  const onRowMouseEnter = useCallback(
    (rowIndex: number) => {
      if (dragRef.current.preview === null) return;
      dispatchDrag({ type: "ENTER", pointerId: null, rowIndex, order, selected });
    },
    [order, selected, dispatchDrag],
  );

  const onKeyDown = useCallback(
    (event: KeyboardEvent) => {
      if (!enabled || !order.length) return;
      if (event.key === "Escape" && (selected.length > 0 || whole)) {
        event.preventDefault();
        event.stopPropagation();
        onClear();
        return;
      }
      if (event.key === "ArrowDown") {
        event.preventDefault();
        setFocusedPos((p) => Math.min(order.length - 1, p < 0 ? 0 : p + 1));
      } else if (event.key === "ArrowUp") {
        event.preventDefault();
        setFocusedPos((p) => Math.max(0, p <= 0 ? 0 : p - 1));
      } else if (event.key === "Home") {
        event.preventDefault();
        setFocusedPos(0);
      } else if (event.key === "End") {
        event.preventDefault();
        setFocusedPos(order.length - 1);
      } else if ((event.key === " " || event.key === "Enter") && focusedPos >= 0 && focusedPos < order.length) {
        const target = event.target;
        if (target instanceof Element && target.closest("input,button,a")) return;
        event.preventDefault();
        choose(order[focusedPos], event.shiftKey);
      }
    },
    [enabled, order, selected.length, whole, focusedPos, choose, onClear],
  );

  return {
    preview,
    focusedRow: focusedPos >= 0 && focusedPos < order.length ? order[focusedPos] : -1,
    choose,
    onRowPointerDown,
    onRowPointerEnter,
    onTablePointerMove,
    onRowMouseDown,
    onRowMouseEnter,
    onKeyDown,
  };
}
