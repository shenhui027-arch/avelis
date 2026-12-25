// Unified Avelis GenUI v2 (`avelis:ui:v2`, 26 governed components) barrel export.

export {
  ALLOWED_DIRECTIVES,
  CATALOG_V2_COMPONENTS,
  CATALOG_V2_ID,
  CATALOG_V2_LIMITS,
  CATALOG_V2_VERSION,
  COMPONENT_DEFAULT_FOOTPRINT,
  FORBIDDEN_INLINE_DATA_KEYS,
  V2_ALL_COMPONENTS,
  V2_DATA_COMPONENTS,
  V2_INTERACTIVE_COMPONENTS,
  V2_LAYOUT_COMPONENTS,
  type CatalogComponentMeta,
  type V2ComponentCategory,
  type V2ComponentName,
  type V2DefaultFootprint,
} from "./catalog.generated";

export {
  computeRowRange,
  exceedsSelectionBudget,
  figureTarget,
  INITIAL_TABLE_DRAG_STATE,
  MAX_SELECTION_MEMBERS,
  MAX_SELECTION_ROWS,
  MAX_SELECTIONS,
  reduceTableDrag,
  selectionFingerprint,
  SelectionProvider,
  selectionReducer,
  toWireSelection,
  useFigureSelection,
  useGenUiSelection,
  useTableSelection,
  type AvelisSelectionKind,
  type AvelisSelectionRef,
  type FigureScope,
  type FigureSelectionHandle,
  type SelectionContextValue,
  type SelectionProviderProps,
  type SelectionState,
  type TableDragEvent,
  type TableDragState,
  type TableSelectionOptions,
} from "./selection";

export {
  CrossHighlightProvider,
  LinkedProvider,
  normalizeEntityName,
  useCrossHighlight,
  useLinkedDataset,
  type CrossHighlightState,
  type LinkedSignal,
} from "./linked";

export {
  createSurfaceStateStore,
  getPointerValue,
  isSafeStatePointer,
  normalizePointer,
  setPointerValue,
  type StateChangeRecord,
  type SurfaceStateStore,
} from "./stateStore";

export {
  applyDatasetDirectives,
  directiveBoundPaths,
  evaluateAggregate,
  evaluateCond,
  evaluateFormat,
  evaluateMath,
  type AggregateDirective,
  type AggregateResult,
  type AppliedDatasetDirectives,
  type CondDirective,
  type DirectiveDatasetLike,
  type DirectiveProvenanceLike,
  type FilterRule,
  type FormatDirective,
  type MathDirective,
  type NodeDirectives,
  type SortDirective,
} from "./directives";

export {
  createSpecStreamDecoder,
  decodeSpecStream,
  encodeSpecStream,
  type DecodedSpecStream,
  type SpecStreamNode,
  type SpecStreamOpLog,
} from "./specStream";

export { FlowRow, type FlowItem } from "./FlowRow";
export {
  formatDatasetTitle,
  formatDimensionName,
  isTechnicalDimension,
  ProvenanceNote,
  type ProvenanceBinding,
} from "./ProvenanceNote";
export { A2uiFallback, A2uiPlaceholder } from "./A2uiPlaceholder";
export { SurfaceDevtools, type SurfaceDevtoolsProps } from "./Devtools";
export {
  extractPanelId,
  mergeSurfaceMessages,
  projectPanels,
  type PanelStepLike,
  type ProjectedPanel,
} from "./panels";
export {
  computeNodeFootprint,
  planGridLayout,
  type GridPlan,
  type LayoutDatasetSummary,
  type LayoutFootprint,
  type LayoutNodeLike,
} from "./surfaceLayout";
export {
  ALLOWED_EXPR_FUNCTIONS,
  evaluateSafeExpr,
  MAX_EXPR_LENGTH,
  MAX_PARSE_DEPTH,
  validateSafeExpr,
} from "./safeExpr";
export {
  isSafeCanvasCSS,
  isSafeCanvasHTML,
  isSafeCanvasScript,
  isSafeJsonPointer,
  isSafeSurfaceUrl,
  validateSurfaceGraph,
  withinPayloadDepth,
  type SurfaceGraphCheck,
  type SurfaceGraphNode,
} from "./canvasSecurity";
export {
  computeWhatIfTone,
  WhatIfSimulatorView,
  type WhatIfControlSpec,
  type WhatIfMetricSpec,
  type WhatIfProjection,
  type WhatIfSimulatorProps,
  type WhatIfTone,
} from "./WhatIfSimulator";
export { OperationView, type DerivedMode, type OperationConfig, type OperationViewProps } from "./OperationView";
export {
  KeyValueView,
  ProgressListView,
  StatGridView,
  TimelineView,
  type GovernedScalarProps,
} from "./ScalarViews";
export {
  CausalFlowView,
  FormulaTreeView,
  GovernedDiagramView,
  type CausalFlowDriver,
  type CausalFlowProjection,
  type CausalFlowViewProps,
  type DiagramEdgeSpec,
  type DiagramNodeSpec,
  type DiagramTone,
  type FormulaNodeSpec,
  type FormulaTreeProjection,
  type FormulaTreeViewProps,
  type GovernedDiagramSpec,
  type GovernedDiagramViewProps,
} from "./DiagramViews";
export { renderV2Node, type V2Node, type V2RenderContext } from "./components";
export { CATALOG_V2, isV2Messages, SurfaceV2, type SurfaceV2Props, type UiPreviewFrame } from "./SurfaceV2";
