// Same-dataset Brushing & Linking + Cross-component & Prose↔Visual bidirectional hover highlight bus.
// Supports hovering any dimension member or dataset ref in prose citations, evidence chips, Chart, BarList,
// DataTable, OperationView, AttributionCard, StatGrid, KeyValue, ProgressList, or Timeline.

import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from "react";
import { useGenUiSelection } from "./selection";

/* -------------------------------------------------------------------------- */
/*  1. CrossHighlightProvider (Prose ↔ Chart/Table/Card bidirectional bus)    */
/* -------------------------------------------------------------------------- */

export interface CrossHighlightState {
  /** Active hovered/focused dimension member or entity name (e.g. "member_a"). */
  activeEntity: string | null;
  /** Active hovered/focused dataset reference (e.g. "D1" or "answer:123"). */
  activeDataset: string | null;
  setActiveEntity: (name: string | null, datasetRef?: string | null) => void;
  setActiveDataset: (datasetRef: string | null) => void;
  clearHighlight: () => void;
  matchesEntity: (candidate: string | null | undefined) => boolean;
  matchesDataset: (datasetRef: string | null | undefined) => boolean;
}

export function normalizeEntityName(value: string | null | undefined): string | null {
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed.toLowerCase() : null;
}

const noopCrossHighlight: CrossHighlightState = {
  activeEntity: null,
  activeDataset: null,
  setActiveEntity: () => undefined,
  setActiveDataset: () => undefined,
  clearHighlight: () => undefined,
  matchesEntity: () => false,
  matchesDataset: () => false,
};

const CrossHighlightContext = createContext<CrossHighlightState>(noopCrossHighlight);
const CrossHighlightPresentContext = createContext<boolean>(false);

/**
 * Bidirectional hover/focus highlight bus shared across prose citations, evidence rows,
 * and every GenUI surface inside a conversation turn or report.
 * Nesting-safe: if an ancestor CrossHighlightProvider already exists, inner providers reuse it
 * unless `isolate` is explicitly true.
 */
export function CrossHighlightProvider({
  children,
  isolate = false,
}: {
  children: ReactNode;
  isolate?: boolean;
}) {
  const hasParent = useContext(CrossHighlightPresentContext);
  const [activeEntity, setRawEntity] = useState<string | null>(null);
  const [activeDataset, setRawDataset] = useState<string | null>(null);

  const setActiveEntity = useCallback((name: string | null, datasetRef?: string | null) => {
    const trimmed = typeof name === "string" ? name.trim() : "";
    const nextEntity = trimmed.length > 0 ? trimmed : null;
    setRawEntity((prev) => (prev === nextEntity ? prev : nextEntity));
    if (datasetRef !== undefined) {
      const ds = typeof datasetRef === "string" && datasetRef.trim() ? datasetRef.trim() : null;
      setRawDataset((prev) => (prev === ds ? prev : ds));
    } else if (nextEntity === null) {
      setRawDataset(null);
    }
  }, []);

  const setActiveDataset = useCallback((datasetRef: string | null) => {
    const ds = typeof datasetRef === "string" && datasetRef.trim() ? datasetRef.trim() : null;
    setRawDataset((prev) => (prev === ds ? prev : ds));
  }, []);

  const clearHighlight = useCallback(() => {
    setRawEntity(null);
    setRawDataset(null);
  }, []);

  const normalizedActive = useMemo(() => normalizeEntityName(activeEntity), [activeEntity]);
  const normalizedDataset = useMemo(() => normalizeEntityName(activeDataset), [activeDataset]);

  const matchesEntity = useCallback(
    (candidate: string | null | undefined) => {
      if (!normalizedActive) return false;
      const target = normalizeEntityName(candidate);
      return target !== null && target === normalizedActive;
    },
    [normalizedActive],
  );

  const matchesDataset = useCallback(
    (datasetRef: string | null | undefined) => {
      if (!normalizedDataset) return false;
      const target = normalizeEntityName(datasetRef);
      return target !== null && target === normalizedDataset;
    },
    [normalizedDataset],
  );

  const value = useMemo<CrossHighlightState>(
    () => ({
      activeEntity,
      activeDataset,
      setActiveEntity,
      setActiveDataset,
      clearHighlight,
      matchesEntity,
      matchesDataset,
    }),
    [activeEntity, activeDataset, setActiveEntity, setActiveDataset, clearHighlight, matchesEntity, matchesDataset],
  );

  if (hasParent && !isolate) {
    return <>{children}</>;
  }

  return (
    <CrossHighlightPresentContext.Provider value={true}>
      <CrossHighlightContext.Provider value={value}>{children}</CrossHighlightContext.Provider>
    </CrossHighlightPresentContext.Provider>
  );
}

export function useCrossHighlight(): CrossHighlightState {
  return useContext(CrossHighlightContext);
}

/* -------------------------------------------------------------------------- */
/*  2. LinkedProvider (Same-dataset row/member/time Brushing & Linking)       */
/* -------------------------------------------------------------------------- */

export interface LinkedSignal {
  datasetRef: string;
  sourceId: string;
  rows?: number[];
  members?: string[];
  timeRange?: [string, string];
}

interface LinkedContextValue {
  hover: LinkedSignal | null;
  setHover: (signal: LinkedSignal | null) => void;
  /** Resolve linked row indices / member names / time ranges for a target component on the same dataset. */
  resolveFor: (datasetRef: string | undefined, componentId: string) => {
    rows: ReadonlySet<number>;
    members: ReadonlySet<string>;
    timeRanges: [string, string][];
    datasetHighlighted: boolean;
  };
}

const LinkedContext = createContext<LinkedContextValue>({
  hover: null,
  setHover: () => undefined,
  resolveFor: () => ({ rows: new Set(), members: new Set(), timeRanges: [], datasetHighlighted: false }),
});

export function LinkedProvider({ children }: { children: ReactNode }) {
  const [hover, setHoverState] = useState<LinkedSignal | null>(null);
  const { selections } = useGenUiSelection();
  const cross = useCrossHighlight();

  const setHover = useCallback(
    (signal: LinkedSignal | null) => {
      setHoverState((prev) => {
        if (prev === null && signal === null) return prev;
        if (
          prev &&
          signal &&
          prev.datasetRef === signal.datasetRef &&
          prev.sourceId === signal.sourceId &&
          JSON.stringify(prev.rows ?? null) === JSON.stringify(signal.rows ?? null) &&
          JSON.stringify(prev.members ?? null) === JSON.stringify(signal.members ?? null) &&
          JSON.stringify(prev.timeRange ?? null) === JSON.stringify(signal.timeRange ?? null)
        ) {
          return prev;
        }
        return signal;
      });
      if (signal?.members?.length) {
        cross.setActiveEntity(signal.members[0], signal.datasetRef);
      } else if (signal === null) {
        cross.clearHighlight();
      }
    },
    [cross],
  );

  const resolveFor = useCallback(
    (datasetRef: string | undefined, componentId: string) => {
      const rows = new Set<number>();
      const members = new Set<string>();
      const timeRanges: [string, string][] = [];
      let datasetHighlighted = false;
      if (!datasetRef) return { rows, members, timeRanges, datasetHighlighted };

      if (hover && hover.datasetRef === datasetRef && hover.sourceId !== componentId) {
        for (const r of hover.rows ?? []) rows.add(r);
        for (const m of hover.members ?? []) members.add(m);
        if (hover.timeRange) timeRanges.push(hover.timeRange);
      }

      // Bridge CrossHighlightProvider active entity & dataset from prose/other panels into this surface.
      if (cross.activeEntity) {
        if (!cross.activeDataset || normalizeEntityName(cross.activeDataset) === normalizeEntityName(datasetRef)) {
          members.add(cross.activeEntity);
        }
      }
      if (cross.matchesDataset(datasetRef) && (!hover || hover.sourceId !== componentId)) {
        datasetHighlighted = true;
      }

      for (const sel of selections) {
        if (sel.dataset_ref !== datasetRef || sel.component_id === componentId) continue;
        for (const r of sel.rows ?? []) rows.add(r);
        for (const m of sel.members ?? []) members.add(m);
        if (sel.kind === "time_range" && sel.time_from && sel.time_to) {
          timeRanges.push([sel.time_from, sel.time_to]);
        }
      }
      return { rows, members, timeRanges, datasetHighlighted };
    },
    [hover, selections, cross],
  );

  const value = useMemo(() => ({ hover, setHover, resolveFor }), [hover, setHover, resolveFor]);
  return <LinkedContext.Provider value={value}>{children}</LinkedContext.Provider>;
}

export function useLinkedDataset(datasetRef: string | undefined, componentId: string) {
  const ctx = useContext(LinkedContext);
  const linked = useMemo(() => ctx.resolveFor(datasetRef, componentId), [ctx, datasetRef, componentId]);

  const hoverRow = useCallback(
    (rowIndex: number | null, member?: string) => {
      if (!datasetRef) return;
      if (rowIndex === null && !member) {
        ctx.setHover(null);
        return;
      }
      ctx.setHover({
        datasetRef,
        sourceId: componentId,
        rows: rowIndex !== null ? [rowIndex] : undefined,
        members: member ? [member] : undefined,
      });
    },
    [ctx, datasetRef, componentId],
  );

  const clearHover = useCallback(() => ctx.setHover(null), [ctx]);

  return { ...linked, hoverRow, clearHover };
}
