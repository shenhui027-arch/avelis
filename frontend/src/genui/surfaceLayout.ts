/**
 * Adaptive footprint and responsive grid layout planner for `avelis:ui:v2`.
 * Mirrors Picus `surface.ts` bottom-up footprint measurement so compact tiles pack horizontally,
 * medium figures pair cleanly, and dense tables/operations automatically claim full width.
 */

export type LayoutFootprint = "compact" | "smallPlot" | "plot" | "stack";

export interface LayoutNodeLike {
  id: string;
  component: string;
  dataset?: string;
  children?: string[];
  columns?: number;
  tabs?: { title: string; child: string }[];
  limit?: number;
  columns_filter?: string[];
}

export interface LayoutDatasetSummary {
  columns?: string[];
  rows?: unknown[][];
  charts?: { kind?: string; series?: unknown[] }[];
}

const COMPACT_COMPONENTS = new Set(["ChoicePicker", "DateRangePicker"]);
const STACK_COMPONENTS = new Set([
  "KpiStrip",
  "WhatIfSimulator",
  "DataTable",
  "OperationView",
  "GovernanceImpactCard",
  "Section",
  "Tabs",
  "Summary",
  "Callout",
  "Steps",
  "FilterBar",
  "ActionBar",
]);

function isShortLabel(value: unknown): boolean {
  if (typeof value !== "string") return true;
  // CJK characters count as 2 columns visually.
  return value.replace(/[^\x00-\x7f]/gu, "xx").length <= 18;
}

/** Measure the natural horizontal footprint of a single node (bottom-up for container nodes). */
export function computeNodeFootprint(
  node: LayoutNodeLike | undefined,
  nodes: ReadonlyMap<string, LayoutNodeLike>,
  datasets?: Readonly<Record<string, LayoutDatasetSummary>>,
  depth = 0,
): LayoutFootprint {
  if (!node || depth > 16) return "stack";
  const ds = node.dataset && datasets ? datasets[node.dataset] : undefined;

  if (COMPACT_COMPONENTS.has(node.component)) return "compact";

  if (node.component === "StatGrid") {
    const colCount = node.columns_filter?.length ?? ds?.columns?.length ?? 2;
    return colCount <= 2 ? "compact" : "smallPlot";
  }

  if (node.component === "KeyValue") {
    const count = node.columns_filter?.length ?? ds?.columns?.length ?? ds?.rows?.length ?? 0;
    return count <= 8 ? "smallPlot" : "plot";
  }

  if (node.component === "ProgressList") {
    const count = Math.min(node.limit ?? 8, ds?.rows?.length ?? 8);
    return count <= 8 ? "smallPlot" : "plot";
  }

  if (node.component === "BarList" || node.component === "AttributionCard") {
    const rows = ds?.rows ?? [];
    const visible = rows.slice(0, node.limit ?? 8);
    const shortLabels = visible.every((r) => isShortLabel(r?.[0]));
    return visible.length <= 8 && shortLabels ? "smallPlot" : "plot";
  }

  if (node.component === "Chart") {
    const plotted = ds?.charts?.find((c) => c.kind !== "kpi");
    if (plotted?.series) {
      return plotted.series.length > 4 ? "stack" : "plot";
    }
    const colCount = ds?.columns?.length ?? 0;
    // Wide multi-series datasets (>5 columns) without explicit chart specs benefit from full stack width.
    return colCount > 5 ? "stack" : "plot";
  }

  if (
    node.component === "CompareMatrix" ||
    node.component === "Timeline" ||
    node.component === "FormulaTree" ||
    node.component === "CausalFlow" ||
    node.component === "GovernedDiagram"
  ) {
    return "plot";
  }

  if (node.component === "Tabs") {
    const panes = (node.tabs ?? []).map((t) => computeNodeFootprint(nodes.get(t.child), nodes, datasets, depth + 1));
    if (panes.includes("stack")) return "stack";
    if (panes.includes("plot")) return "plot";
    if (panes.includes("smallPlot")) return "smallPlot";
    return "stack";
  }

  if (node.component === "Grid") {
    const kids = (node.children ?? []).map((id) => computeNodeFootprint(nodes.get(id), nodes, datasets, depth + 1));
    if (kids.includes("stack")) return "stack";
    const hasPlot = kids.includes("plot") || kids.includes("smallPlot");
    if (hasPlot && kids.length > 1) return "stack";
    if (kids.includes("plot")) return "plot";
    if (kids.includes("smallPlot")) return "smallPlot";
    return "compact";
  }

  if (STACK_COMPONENTS.has(node.component)) return "stack";
  return "stack";
}

export interface GridPlan {
  columns: 1 | 2 | 3 | 4;
  mode: LayoutFootprint;
  footprints: LayoutFootprint[];
  spanFull: boolean[];
}

/**
 * Container-relative intrinsic flex-basis (mirrors Picus `layout.tsx::cellBasis`).
 * Adapts to the actual row width (including 360px AskDrawer, 720px split chat, or 1040px wide canvas)
 * without relying on viewport `@media` breakpoints.
 */
export function cellBasis(columns: number, mode?: LayoutFootprint): string {
  if (mode === "stack") return "100%";
  const n = Math.min(4, Math.max(1, Math.round(columns)));
  if (n <= 1) return "100%";
  const least =
    mode === "compact"
      ? "11rem"
      : mode === "smallPlot"
        ? "20rem"
        : "24rem";
  return `min(100%, max(${least}, calc((100% - ${n - 1} * var(--space-3)) / ${n})))`;
}

/**
 * Compute optimal responsive grid columns and per-item full-width spans for a `Grid` node.
 * Respects explicit `node.columns` when provided, otherwise adapts to child footprints.
 */
export function planGridLayout(
  node: LayoutNodeLike,
  nodes: ReadonlyMap<string, LayoutNodeLike>,
  datasets?: Readonly<Record<string, LayoutDatasetSummary>>,
): GridPlan {
  const kids = node.children ?? [];
  const footprints = kids.map((id) => computeNodeFootprint(nodes.get(id), nodes, datasets));

  let columns: 1 | 2 | 3 | 4;
  if (typeof node.columns === "number" && Number.isFinite(node.columns)) {
    columns = Math.min(4, Math.max(1, Math.trunc(node.columns))) as 1 | 2 | 3 | 4;
  } else if (kids.length <= 1) {
    columns = 1;
  } else if (footprints.every((f) => f === "compact")) {
    columns = Math.min(4, Math.max(2, kids.length)) as 1 | 2 | 3 | 4;
  } else if (footprints.every((f) => f === "smallPlot")) {
    columns = Math.min(3, Math.max(2, kids.length)) as 1 | 2 | 3 | 4;
  } else if (footprints.some((f) => f === "plot" || f === "smallPlot" || f === "compact")) {
    columns = 2;
  } else {
    columns = 1;
  }

  const mode: LayoutFootprint = footprints.every((f) => f === "compact")
    ? "compact"
    : footprints.every((f) => f === "smallPlot")
      ? "smallPlot"
      : footprints.some((f) => f === "plot" || f === "smallPlot")
        ? "plot"
        : "stack";

  const spanFull = footprints.map((fp, idx) => {
    if (columns <= 1) return false;
    if (fp === "stack") return true;
    // Avoid lonely orphan plot/smallPlot sandwiched between full-width stack blocks.
    if (fp === "plot" || fp === "smallPlot") {
      const prevIsStack = idx === 0 || footprints[idx - 1] === "stack";
      const nextIsStack = idx === footprints.length - 1 || footprints[idx + 1] === "stack";
      if (prevIsStack && nextIsStack) return true;
    }
    return false;
  });

  return { columns, mode, footprints, spanFull };
}
