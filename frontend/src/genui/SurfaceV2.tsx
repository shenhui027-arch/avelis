// Frontend `avelis:ui:v2` renderer: handles createSurface, updateComponents, updateDataModel, SpecStream JSONL,
// and streaming ui_preview. Enforces surface budget, DAG acyclicity & canvas security guardrails,
// path-subscribed reactive stateStore + zero-eval directives ($cond/$filter/$sort/$format/$math/$aggregate),
// adaptive footprint layout, server-projected provenance & diagrams, Brushing & Linking, CrossHighlight, and DevTools.

import { useCallback, useEffect, useMemo, useRef, useSyncExternalStore, type ReactNode } from "react";

import { api, unwrap } from "../api/client";
import { ErrorBoundary } from "../components/ErrorBoundary";
import { Icon } from "../components/Icon";
import { t } from "../i18n";
import type { AskResult } from "../pages/ask/presentation";
import { withinSurfaceBudget } from "../pages/ask/surfaceBudget";
import { Badge } from "../ui";
import { A2uiPlaceholder } from "./A2uiPlaceholder";
import { validateSurfaceGraph } from "./canvasSecurity";
import { CATALOG_V2_ID, CATALOG_V2_LIMITS } from "./catalog.generated";
import { renderV2Node, type V2Node, type V2RenderContext } from "./components";
import { SurfaceDevtools } from "./Devtools";
import type { CausalFlowProjection, FormulaTreeProjection, GovernedDiagramSpec } from "./DiagramViews";
import { applyDatasetDirectives, evaluateFormat, type AggregateResult, type NodeDirectives } from "./directives";
import "./genui.css";
import { CrossHighlightProvider, LinkedProvider } from "./linked";
import type { ProvenanceBinding } from "./ProvenanceNote";
import { decodeSpecStream } from "./specStream";
import { createSurfaceStateStore, type SurfaceStateStore } from "./stateStore";
import { computeNodeFootprint, planGridLayout } from "./surfaceLayout";
import type { WhatIfProjection } from "./WhatIfSimulator";

export const CATALOG_V2 = CATALOG_V2_ID;
const MAX_V2_NODES = CATALOG_V2_LIMITS.maxNodes;
const MAX_V2_DEPTH = CATALOG_V2_LIMITS.maxDepth;

export interface UiPreviewFrame {
  catalogId?: string;
  preview?: boolean;
  pending?: string;
  components?: V2Node[];
  provenance?: Record<string, ProvenanceBinding>;
  dataModel?: Record<string, unknown>;
}

/** Detect whether an A2UI message array targets `avelis:ui:v2`. */
export function isV2Messages(messages: unknown): boolean {
  if (!Array.isArray(messages) || !messages.length) return false;
  return messages.some(
    (msg) =>
      typeof msg === "object" &&
      msg !== null &&
      "createSurface" in msg &&
      (msg as { createSurface?: { catalogId?: string } }).createSurface?.catalogId === CATALOG_V2,
  );
}

interface ParsedV2Surface {
  surfaceId: string;
  nodes: Map<string, V2Node>;
  provenance: Record<string, ProvenanceBinding>;
  whatifProjections: Record<string, WhatIfProjection>;
  operationCapabilities: Record<string, { allow_share?: boolean }>;
  formulaTrees: Record<string, FormulaTreeProjection>;
  causalFlows: Record<string, CausalFlowProjection>;
  diagrams: Record<string, GovernedDiagramSpec>;
  initialDataModel: Record<string, unknown>;
}

function parseV2Messages(messages: unknown[], fallbackSurfaceId: string): ParsedV2Surface | null {
  if (!withinSurfaceBudget(messages)) return null;
  let surfaceId = fallbackSurfaceId;
  const nodes = new Map<string, V2Node>();
  let provenance: Record<string, ProvenanceBinding> = {};
  let whatifProjections: Record<string, WhatIfProjection> = {};
  let operationCapabilities: Record<string, { allow_share?: boolean }> = {};
  let formulaTrees: Record<string, FormulaTreeProjection> = {};
  let causalFlows: Record<string, CausalFlowProjection> = {};
  let diagrams: Record<string, GovernedDiagramSpec> = {};
  const initialDataModel: Record<string, unknown> = {};

  for (const raw of messages) {
    if (!raw || typeof raw !== "object") continue;
    const msg = raw as Record<string, unknown>;
    const create = msg.createSurface as { surfaceId?: string; catalogId?: string; components?: V2Node[] } | undefined;
    if (create) {
      if (create.catalogId && create.catalogId !== CATALOG_V2) return null;
      if (typeof create.surfaceId === "string") surfaceId = create.surfaceId;
      for (const node of create.components ?? []) {
        if (node && typeof node.id === "string" && typeof node.component === "string") {
          nodes.set(node.id, node);
        }
      }
    }
    const update = msg.updateComponents as { surfaceId?: string; components?: V2Node[] } | undefined;
    if (update && Array.isArray(update.components)) {
      for (const node of update.components) {
        if (node && typeof node.id === "string" && typeof node.component === "string") {
          nodes.set(node.id, node);
        }
      }
    }
    const dataUpdate = msg.updateDataModel as { value?: Record<string, unknown> } | undefined;
    if (dataUpdate?.value && typeof dataUpdate.value === "object") {
      for (const [k, v] of Object.entries(dataUpdate.value)) {
        if (k === "provenance" && v && typeof v === "object") {
          provenance = { ...provenance, ...(v as Record<string, ProvenanceBinding>) };
        } else if (k === "whatif" && v && typeof v === "object") {
          whatifProjections = { ...whatifProjections, ...(v as Record<string, WhatIfProjection>) };
        } else if (k === "operations" && v && typeof v === "object") {
          operationCapabilities = {
            ...operationCapabilities,
            ...(v as Record<string, { allow_share?: boolean }>),
          };
        } else if (k === "formula_trees" && v && typeof v === "object") {
          formulaTrees = { ...formulaTrees, ...(v as Record<string, FormulaTreeProjection>) };
        } else if (k === "causal_flows" && v && typeof v === "object") {
          causalFlows = { ...causalFlows, ...(v as Record<string, CausalFlowProjection>) };
        } else if (k === "diagrams" && v && typeof v === "object") {
          diagrams = { ...diagrams, ...(v as Record<string, GovernedDiagramSpec>) };
        } else {
          initialDataModel[k] = v;
        }
      }
    }
  }

  const graphCheck = validateSurfaceGraph(nodes, { maxNodes: MAX_V2_NODES, maxDepth: MAX_V2_DEPTH });
  if (!graphCheck.ok) return null;

  return {
    surfaceId,
    nodes,
    provenance,
    whatifProjections,
    operationCapabilities,
    formulaTrees,
    causalFlows,
    diagrams,
    initialDataModel,
  };
}

export interface SurfaceV2Props {
  /** A2UI v1.0 wire messages targeting catalogId `avelis:ui:v2`. */
  messages?: unknown[];
  /** Optional compact JSONL SpecStream payload (decoded directly into v2 nodes + state). */
  specStream?: string | null;
  /** Optional live streaming `ui_preview` frame (renders read-only with FLIP entrance). */
  previewFrame?: UiPreviewFrame | null;
  /** Authorized datasets indexed by ref ("D1", "D2", or "answer:<id>"). */
  datasets: Record<string, AskResult>;
  runId?: string;
  answerId?: string;
  surfaceId?: string;
  streamed?: boolean;
  /** Show interactive runtime DevTools panel beneath the surface (e.g. in UiGallery). */
  showDevtools?: boolean;
  lookupWidgets?: Record<string, ReactNode>;
  onAction?: V2RenderContext["onAction"];
  onActionResult?: (result: unknown) => void;
  onOpenDataset?: (ref: string) => void;
  fallback?: ReactNode;
}

export function SurfaceV2({
  messages,
  specStream,
  previewFrame,
  datasets,
  runId,
  answerId,
  surfaceId = "avelis-v2",
  streamed = false,
  showDevtools = false,
  lookupWidgets,
  onAction,
  onActionResult,
  onOpenDataset,
  fallback = null,
}: SurfaceV2Props) {
  const isPreview = Boolean(previewFrame && (!messages || !messages.length) && !specStream);

  const parsed = useMemo<ParsedV2Surface | null>(() => {
    if (messages?.length) {
      return parseV2Messages(messages, surfaceId);
    }
    if (specStream?.trim()) {
      try {
        const decoded = decodeSpecStream(specStream, { allowPartial: false });
        const map = new Map<string, V2Node>();
        for (const node of decoded.nodes) {
          map.set(node.id, node as unknown as V2Node);
        }
        const graphCheck = validateSurfaceGraph(map, { maxNodes: MAX_V2_NODES, maxDepth: MAX_V2_DEPTH });
        if (!graphCheck.ok) return null;
        return {
          surfaceId,
          nodes: map,
          provenance: {},
          whatifProjections: {},
          operationCapabilities: {},
          formulaTrees: {},
          causalFlows: {},
          diagrams: {},
          initialDataModel: decoded.dataModel,
        };
      } catch {
        return null;
      }
    }
    if (previewFrame?.components?.length) {
      const map = new Map<string, V2Node>();
      for (const node of previewFrame.components) {
        if (node && typeof node.id === "string" && typeof node.component === "string") {
          map.set(node.id, node);
        }
      }
      const graphCheck = validateSurfaceGraph(map, { maxNodes: MAX_V2_NODES, maxDepth: MAX_V2_DEPTH });
      if (!graphCheck.ok) return null;
      return {
        surfaceId: `${surfaceId}-preview`,
        nodes: map,
        provenance: previewFrame.provenance ?? {},
        whatifProjections: {},
        operationCapabilities: {},
        formulaTrees: {},
        causalFlows: {},
        diagrams: {},
        initialDataModel: previewFrame.dataModel ?? {},
      };
    }
    return null;
  }, [messages, specStream, previewFrame, surfaceId]);

  const initialKey = useMemo(
    () => JSON.stringify([parsed?.surfaceId ?? "", parsed?.initialDataModel ?? {}]),
    [parsed?.surfaceId, parsed?.initialDataModel],
  );
  const storeRef = useRef<SurfaceStateStore | null>(null);
  if (!storeRef.current) {
    storeRef.current = createSurfaceStateStore(parsed?.initialDataModel ?? {});
  }
  const stateHolder = storeRef.current;

  useEffect(() => {
    stateHolder.reset(parsed?.initialDataModel ?? {});
  }, [stateHolder, initialKey, parsed?.initialDataModel]);

  const dataModel = useSyncExternalStore(stateHolder.subscribeAll, stateHolder.getSnapshot, stateHolder.getSnapshot);

  const setDataValue = useCallback(
    (path: string, value: unknown) => {
      stateHolder.set(path, value);
    },
    [stateHolder],
  );

  const defaultAction = useCallback<NonNullable<V2RenderContext["onAction"]>>(
    async (req) => {
      if (onAction) {
        await onAction(req);
        return;
      }
      if (!runId) return;
      const response = await unwrap(
        api.POST("/api/analysis/runs/{run_id}/a2ui-action" as never, {
          params: { path: { run_id: runId } },
          body: req,
        } as never),
      );
      onActionResult?.(response);
    },
    [onAction, runId, onActionResult],
  );

  if (isPreview && previewFrame?.pending && !parsed) {
    return <A2uiPlaceholder shape={previewFrame.pending} />;
  }

  if (!parsed) return <>{fallback}</>;

  const renderNodeSafe = (id: string, visited: Set<string>, depth: number): ReactNode => {
    if (depth > MAX_V2_DEPTH || visited.has(id)) return null;
    const node = parsed.nodes.get(id);
    if (!node) return null;
    const nextVisited = new Set(visited);
    nextVisited.add(id);

    const dsRef = node.dataset;
    const applied = applyDatasetDirectives(
      dsRef ? datasets[dsRef] : undefined,
      node.directives,
      dataModel,
      parsed.provenance[id],
    );
    if (!applied.visible) return null;

    const effectiveDatasets =
      dsRef && (applied.locallyFiltered || applied.locallySorted)
        ? { ...datasets, [dsRef]: applied.dataset }
        : datasets;

    const ctx: V2RenderContext = {
      surfaceId: parsed.surfaceId,
      runId,
      answerId,
      preview: isPreview,
      streamed,
      datasets: effectiveDatasets,
      provenance: parsed.provenance,
      whatifProjections: parsed.whatifProjections,
      operationCapabilities: parsed.operationCapabilities,
      formulaTrees: parsed.formulaTrees,
      causalFlows: parsed.causalFlows,
      diagrams: parsed.diagrams,
      dataModel,
      setDataValue,
      onAction: isPreview ? undefined : defaultAction,
      onOpenDataset,
      renderChild: (childId) => renderNodeSafe(childId, nextVisited, depth + 1),
      footprintOf: (childId) => computeNodeFootprint(parsed.nodes.get(childId), parsed.nodes, effectiveDatasets),
      planGrid: (gridNode) => planGridLayout(gridNode, parsed.nodes, effectiveDatasets),
      lookupWidgets,
    };

    return (
      <div
        key={id}
        data-a2ui-node={id}
        data-a2ui-component={node.component}
        data-locally-filtered={applied.locallyFiltered ? "true" : undefined}
      >
        {applied.locallyFiltered && dsRef ? (
          <div className="av-genui-local-filter-badge">
            <Badge tone="accent" variant="soft" size="sm">
              <Icon name="filter" small />
              {t("本地筛选")} · {t("源自")} {dsRef} ({applied.filteredCount}/{applied.originalCount})
            </Badge>
          </div>
        ) : null}
        {dsRef && !isPreview && node.directives && (applied.aggregate || node.directives.$math) ? (
          <LocalCalculations source={dsRef} aggregate={applied.aggregate} mathValue={applied.mathValue}
            directives={node.directives} />
        ) : null}
        {renderV2Node(node, ctx)}
      </div>
    );
  };

  const nodeList = [...parsed.nodes.values()];

  return (
    <ErrorBoundary resetKey={parsed.surfaceId} fallback={fallback}>
      <CrossHighlightProvider>
        <LinkedProvider>
          <div
            className="av-genui-surface"
            data-a2ui-surface={parsed.surfaceId}
            data-a2ui-catalog={CATALOG_V2}
            data-preview={isPreview ? "true" : undefined}
          >
            {renderNodeSafe("root", new Set(), 0)}
            {isPreview ? (
              <div className="flex items-center gap-1.5 text-caption text-fg-tertiary" role="status">
                <Badge tone="neutral" variant="soft" size="sm" dot>
                  {t("实时预览中")}
                </Badge>
              </div>
            ) : null}
            {showDevtools ? (
              <SurfaceDevtools
                surfaceId={parsed.surfaceId}
                catalogId={CATALOG_V2}
                nodes={nodeList}
                provenance={parsed.provenance}
                dataModel={dataModel}
                stateHistory={stateHolder.getHistory()}
                footprintOf={(nid) => computeNodeFootprint(parsed.nodes.get(nid), parsed.nodes, datasets)}
                specStreamRaw={specStream}
              />
            ) : null}
          </div>
        </LinkedProvider>
      </CrossHighlightProvider>
    </ErrorBoundary>
  );
}

export default SurfaceV2;

function LocalCalculations({ source, aggregate, mathValue, directives }: {
  source: string; aggregate?: AggregateResult; mathValue?: number | null; directives: NodeDirectives;
}) {
  const names = { sum: t("合计"), avg: t("平均值"), min: t("最小值"), max: t("最大值"), count: t("行数") };
  const reason = aggregate?.reason === "non_additive_or_truncated"
    ? t("数据不完整或指标不可加，无法计算合计")
    : t("缺少可计算的字段");
  return (
    <div data-local-calculation={source} className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-caption text-fg-secondary">
      <span>{t("当前行集计算")} · {source}</span>
      {aggregate?.blocked ? <span role="status">{reason}</span> : (
        <>
          {aggregate && <span>{names[aggregate.op]} <strong className="tabular-nums text-fg">
            {evaluateFormat(aggregate.value, aggregate.op === "count" ? undefined : directives.$format)}
          </strong></span>}
          {directives.$math && <span>{t("公式结果")} <strong className="tabular-nums text-fg">
            {mathValue == null ? t("无法计算") : evaluateFormat(mathValue, directives.$format)}
          </strong></span>}
        </>
      )}
    </div>
  );
}
