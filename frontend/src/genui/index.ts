// Unified Avelis GenUI v2 (`avelis:ui:v2`) barrel export.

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

export { FlowRow, type FlowItem } from "./FlowRow";
export { ProvenanceNote, type ProvenanceBinding } from "./ProvenanceNote";
export { A2uiFallback, A2uiPlaceholder } from "./A2uiPlaceholder";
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
export { renderV2Node, type V2ComponentName, type V2Node, type V2RenderContext } from "./components";
export { CATALOG_V2, isV2Messages, SurfaceV2, type SurfaceV2Props, type UiPreviewFrame } from "./SurfaceV2";
