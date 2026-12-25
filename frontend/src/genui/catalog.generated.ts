// Auto-generated from `shared/genui/catalog.v2.json` by `scripts/gen_genui_catalog.py`.
// DO NOT EDIT MANUALLY. Run `uv run python scripts/gen_genui_catalog.py` to regenerate.

export const CATALOG_V2_ID = "avelis:ui:v2" as const;
export const CATALOG_V2_VERSION = "1.12.0" as const;

export const CATALOG_V2_LIMITS = {
  maxDatasets: 4,
  maxNodes: 64,
  maxDepth: 16,
  maxExprLength: 256,
  maxParseDepth: 32,
} as const;

export type V2ComponentName =
  | "Grid"
  | "Section"
  | "Tabs"
  | "Summary"
  | "Callout"
  | "Steps"
  | "KpiStrip"
  | "Chart"
  | "BarList"
  | "DataTable"
  | "CompareMatrix"
  | "AttributionCard"
  | "GovernanceImpactCard"
  | "WhatIfSimulator"
  | "OperationView"
  | "StatGrid"
  | "KeyValue"
  | "ProgressList"
  | "Timeline"
  | "FormulaTree"
  | "CausalFlow"
  | "GovernedDiagram"
  | "ChoicePicker"
  | "DateRangePicker"
  | "FilterBar"
  | "ActionBar";

export type V2ComponentCategory = "layout" | "data" | "interactive";
export type V2DefaultFootprint = "compact" | "smallPlot" | "plot" | "stack";

export const V2_LAYOUT_COMPONENTS: ReadonlySet<string> = new Set(["Grid", "Section", "Tabs", "Summary", "Callout", "Steps"]);
export const V2_DATA_COMPONENTS: ReadonlySet<string> = new Set(["KpiStrip", "Chart", "BarList", "DataTable", "CompareMatrix", "AttributionCard", "GovernanceImpactCard", "WhatIfSimulator", "OperationView", "StatGrid", "KeyValue", "ProgressList", "Timeline", "FormulaTree", "CausalFlow", "GovernedDiagram"]);
export const V2_INTERACTIVE_COMPONENTS: ReadonlySet<string> = new Set(["ChoicePicker", "DateRangePicker", "FilterBar", "ActionBar"]);
export const V2_ALL_COMPONENTS: ReadonlySet<string> = new Set(["Grid", "Section", "Tabs", "Summary", "Callout", "Steps", "KpiStrip", "Chart", "BarList", "DataTable", "CompareMatrix", "AttributionCard", "GovernanceImpactCard", "WhatIfSimulator", "OperationView", "StatGrid", "KeyValue", "ProgressList", "Timeline", "FormulaTree", "CausalFlow", "GovernedDiagram", "ChoicePicker", "DateRangePicker", "FilterBar", "ActionBar"]);

export const ALLOWED_DIRECTIVES: ReadonlySet<string> = new Set(
  ["$cond", "$filter", "$sort", "$format", "$math", "$aggregate"],
);

export const FORBIDDEN_INLINE_DATA_KEYS: ReadonlySet<string> = new Set(
  ["rows", "values", "series", "items", "kpis", "value", "points", "links", "data", "numbers", "cells", "metrics"],
);

export const COMPONENT_DEFAULT_FOOTPRINT: Readonly<Record<V2ComponentName, V2DefaultFootprint>> = {
  Grid: "stack",
  Section: "stack",
  Tabs: "stack",
  Summary: "stack",
  Callout: "stack",
  Steps: "stack",
  KpiStrip: "compact",
  Chart: "plot",
  BarList: "smallPlot",
  DataTable: "stack",
  CompareMatrix: "plot",
  AttributionCard: "smallPlot",
  GovernanceImpactCard: "stack",
  WhatIfSimulator: "plot",
  OperationView: "stack",
  StatGrid: "compact",
  KeyValue: "smallPlot",
  ProgressList: "smallPlot",
  Timeline: "plot",
  FormulaTree: "plot",
  CausalFlow: "plot",
  GovernedDiagram: "plot",
  ChoicePicker: "compact",
  DateRangePicker: "compact",
  FilterBar: "stack",
  ActionBar: "stack",
};

export interface CatalogComponentMeta {
  name: V2ComponentName;
  category: V2ComponentCategory;
  footprint: V2DefaultFootprint;
  requiresDataset: boolean;
  props: readonly string[];
}

export const CATALOG_V2_COMPONENTS: readonly CatalogComponentMeta[] = [
  {
    name: "Grid",
    category: "layout",
    footprint: "stack",
    requiresDataset: false,
    props: ["children", "columns", "directives"],
  },
  {
    name: "Section",
    category: "layout",
    footprint: "stack",
    requiresDataset: false,
    props: ["title", "subtitle", "children", "collapsible", "directives"],
  },
  {
    name: "Tabs",
    category: "layout",
    footprint: "stack",
    requiresDataset: false,
    props: ["tabs", "directives"],
  },
  {
    name: "Summary",
    category: "layout",
    footprint: "stack",
    requiresDataset: false,
    props: ["title", "subtitle", "text", "tone", "children", "directives"],
  },
  {
    name: "Callout",
    category: "layout",
    footprint: "stack",
    requiresDataset: false,
    props: ["title", "text", "tone", "directives"],
  },
  {
    name: "Steps",
    category: "layout",
    footprint: "stack",
    requiresDataset: false,
    props: ["title", "steps", "directives"],
  },
  {
    name: "KpiStrip",
    category: "data",
    footprint: "compact",
    requiresDataset: true,
    props: ["dataset", "title", "directives"],
  },
  {
    name: "Chart",
    category: "data",
    footprint: "plot",
    requiresDataset: true,
    props: ["dataset", "kind", "title", "directives"],
  },
  {
    name: "BarList",
    category: "data",
    footprint: "smallPlot",
    requiresDataset: true,
    props: ["dataset", "title", "measure", "order", "limit", "directives"],
  },
  {
    name: "DataTable",
    category: "data",
    footprint: "stack",
    requiresDataset: true,
    props: ["dataset", "title", "directives"],
  },
  {
    name: "CompareMatrix",
    category: "data",
    footprint: "plot",
    requiresDataset: true,
    props: ["dataset", "title", "directives"],
  },
  {
    name: "AttributionCard",
    category: "data",
    footprint: "smallPlot",
    requiresDataset: true,
    props: ["dataset", "title", "limit", "directives"],
  },
  {
    name: "GovernanceImpactCard",
    category: "data",
    footprint: "stack",
    requiresDataset: true,
    props: ["dataset", "title", "text", "directives"],
  },
  {
    name: "WhatIfSimulator",
    category: "data",
    footprint: "plot",
    requiresDataset: true,
    props: ["dataset", "title", "subtitle", "text", "whatif_controls", "whatif_metrics", "directives"],
  },
  {
    name: "OperationView",
    category: "data",
    footprint: "stack",
    requiresDataset: true,
    props: ["dataset", "title", "subtitle", "measure", "dimension", "operation", "directives"],
  },
  {
    name: "StatGrid",
    category: "data",
    footprint: "compact",
    requiresDataset: true,
    props: ["dataset", "title", "subtitle", "columns_filter", "row_index", "tone", "directives"],
  },
  {
    name: "KeyValue",
    category: "data",
    footprint: "smallPlot",
    requiresDataset: true,
    props: ["dataset", "title", "subtitle", "columns_filter", "row_index", "limit", "directives"],
  },
  {
    name: "ProgressList",
    category: "data",
    footprint: "smallPlot",
    requiresDataset: true,
    props: ["dataset", "title", "subtitle", "dimension", "measure", "target_column", "max_value", "limit", "order", "directives"],
  },
  {
    name: "Timeline",
    category: "data",
    footprint: "plot",
    requiresDataset: true,
    props: ["dataset", "title", "subtitle", "time_column", "dimension", "measure", "limit", "directives"],
  },
  {
    name: "FormulaTree",
    category: "data",
    footprint: "plot",
    requiresDataset: true,
    props: ["dataset", "title", "subtitle", "formula_nodes", "directives"],
  },
  {
    name: "CausalFlow",
    category: "data",
    footprint: "plot",
    requiresDataset: true,
    props: ["dataset", "title", "subtitle", "dimension", "measure", "limit", "directives"],
  },
  {
    name: "GovernedDiagram",
    category: "data",
    footprint: "plot",
    requiresDataset: true,
    props: ["dataset", "title", "subtitle", "diagram_spec", "directives"],
  },
  {
    name: "ChoicePicker",
    category: "interactive",
    footprint: "compact",
    requiresDataset: false,
    props: ["title", "subtitle", "options", "bind_path", "selection_mode", "directives"],
  },
  {
    name: "DateRangePicker",
    category: "interactive",
    footprint: "compact",
    requiresDataset: false,
    props: ["title", "bind_path", "directives"],
  },
  {
    name: "FilterBar",
    category: "interactive",
    footprint: "stack",
    requiresDataset: false,
    props: ["title", "options", "bind_path", "directives"],
  },
  {
    name: "ActionBar",
    category: "interactive",
    footprint: "stack",
    requiresDataset: false,
    props: ["actions", "directives"],
  },
];
