// Frontend `avelis:ui:v2` renderer: handles createSurface, updateComponents, updateDataModel, and streaming ui_preview.
// Enforces surface budget, DAG acyclicity & canvas security guardrails, adaptive footprint layout,
// server-projected provenance & What-If baselines, Brushing & Linking, CrossHighlight, and HITL action dispatch.

import { useCallback, useMemo, useState, type ReactNode } from "react";

import { api, unwrap } from "../api/client";
import { ErrorBoundary } from "../components/ErrorBoundary";
import { t } from "../i18n";
import type { AskResult } from "../pages/ask/presentation";
import { withinSurfaceBudget } from "../pages/ask/surfaceBudget";
import { Badge } from "../ui";
import { A2uiPlaceholder } from "./A2uiPlaceholder";
import { validateSurfaceGraph } from "./canvasSecurity";
import { renderV2Node, type V2Node, type V2RenderContext } from "./components";
import "./genui.css";
import { CrossHighlightProvider, LinkedProvider } from "./linked";
import type { ProvenanceBinding } from "./ProvenanceNote";
import { computeNodeFootprint, planGridLayout } from "./surfaceLayout";
import type { WhatIfProjection } from "./WhatIfSimulator";

export const CATALOG_V2 = "avelis:ui:v2";
const MAX_V2_NODES = 64;
const MAX_V2_DEPTH = 16;

export interface UiPreviewFrame {
  catalogId?: string;
  preview?: boolean;
  pending?: string;
  components?: V2Node[];
  provenance?: Record<string, ProvenanceBinding>;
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
  initialDataModel: Record<string, unknown>;
}

function parseV2Messages(messages: unknown[], fallbackSurfaceId: string): ParsedV2Surface | null {
  if (!withinSurfaceBudget(messages)) return null;
  let surfaceId = fallbackSurfaceId;
  const nodes = new Map<string, V2Node>();
  let provenance: Record<string, ProvenanceBinding> = {};
  let whatifProjections: Record<string, WhatIfProjection> = {};
  let operationCapabilities: Record<string, { allow_share?: boolean }> = {};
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
        } else {
          initialDataModel[k] = v;
        }
      }
    }
  }

  const graphCheck = validateSurfaceGraph(nodes, { maxNodes: MAX_V2_NODES, maxDepth: MAX_V2_DEPTH });
  if (!graphCheck.ok) return null;

  return { surfaceId, nodes, provenance, whatifProjections, operationCapabilities, initialDataModel };
}

function setNestedPath(obj: Record<string, unknown>, path: string, value: unknown): Record<string, unknown> {
  const segs = path.split("/").filter(Boolean);
  if (!segs.length || segs.some((s) => s === "__proto__" || s === "prototype" || s === "constructor")) {
    return obj;
  }
  const clone = { ...obj };
  let cur: Record<string, unknown> = clone;
  for (let i = 0; i < segs.length - 1; i++) {
    const key = segs[i];
    const existing = cur[key];
    cur[key] = existing && typeof existing === "object" && !Array.isArray(existing) ? { ...(existing as Record<string, unknown>) } : {};
    cur = cur[key] as Record<string, unknown>;
  }
  cur[segs[segs.length - 1]] = value;
  return clone;
}

export interface SurfaceV2Props {
  /** A2UI v1.0 wire messages targeting catalogId `avelis:ui:v2`. */
  messages?: unknown[];
  /** Optional live streaming `ui_preview` frame (renders read-only with FLIP entrance). */
  previewFrame?: UiPreviewFrame | null;
  /** Authorized datasets indexed by ref ("D1", "D2", or "answer:<id>"). */
  datasets: Record<string, AskResult>;
  runId?: string;
  answerId?: string;
  surfaceId?: string;
  streamed?: boolean;
  lookupWidgets?: Record<string, ReactNode>;
  onAction?: V2RenderContext["onAction"];
  onActionResult?: (result: unknown) => void;
  onOpenDataset?: (ref: string) => void;
  fallback?: ReactNode;
}

export function SurfaceV2({
  messages,
  previewFrame,
  datasets,
  runId,
  answerId,
  surfaceId = "avelis-v2",
  streamed = false,
  lookupWidgets,
  onAction,
  onActionResult,
  onOpenDataset,
  fallback = null,
}: SurfaceV2Props) {
  const isPreview = Boolean(previewFrame && (!messages || !messages.length));

  const parsed = useMemo<ParsedV2Surface | null>(() => {
    if (messages?.length) {
      return parseV2Messages(messages, surfaceId);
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
        initialDataModel: {},
      };
    }
    return null;
  }, [messages, previewFrame, surfaceId]);

  const [dataModelOverrides, setDataModelOverrides] = useState<Record<string, unknown>>({});
  const dataModel = useMemo(
    () => ({ ...(parsed?.initialDataModel ?? {}), ...dataModelOverrides }),
    [parsed?.initialDataModel, dataModelOverrides],
  );

  const setDataValue = useCallback((path: string, value: unknown) => {
    setDataModelOverrides((prev) => setNestedPath(prev, path, value));
  }, []);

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

    const ctx: V2RenderContext = {
      surfaceId: parsed.surfaceId,
      runId,
      answerId,
      preview: isPreview,
      streamed,
      datasets,
      provenance: parsed.provenance,
      whatifProjections: parsed.whatifProjections,
      operationCapabilities: parsed.operationCapabilities,
      dataModel,
      setDataValue,
      onAction: isPreview ? undefined : defaultAction,
      onOpenDataset,
      renderChild: (childId) => renderNodeSafe(childId, nextVisited, depth + 1),
      footprintOf: (childId) => computeNodeFootprint(parsed.nodes.get(childId), parsed.nodes, datasets),
      planGrid: (gridNode) => planGridLayout(gridNode, parsed.nodes, datasets),
      lookupWidgets,
    };

    return (
      <div key={id} data-a2ui-node={id} data-a2ui-component={node.component}>
        {renderV2Node(node, ctx)}
      </div>
    );
  };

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
          </div>
        </LinkedProvider>
      </CrossHighlightProvider>
    </ErrorBoundary>
  );
}

export default SurfaceV2;
