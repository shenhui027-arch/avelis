import { A2uiSurface, createComponentImplementation, type ReactCatalogComponent } from "@a2ui/react";
import { Catalog, ChildListSchema, MessageProcessor, STRICT_VALIDATION, type AgentToRendererMessage, type SurfaceModel } from "@a2ui/web_core/v1_0";
import { createContext, lazy, Suspense, useContext, useEffect, useState, type ReactNode } from "react";
import { z } from "zod/v3";

import { isV2Messages } from "../../genui/SurfaceV2";
import type { AskResult } from "./presentation";
import { withinSurfaceBudget } from "./surfaceBudget";

const SurfaceV2 = lazy(() => import("../../genui/SurfaceV2"));

const componentNames = [
  "AnswerSummary", "MetricCards", "ResultChart", "ResultTable", "AnswerEvidence", "AnswerActions", "AnswerNarrative",
  "ResultRanking", "RowComparison", "RowFilter",
] as const;
export type AnswerWidgets = Record<(typeof componentNames)[number], ReactNode>;
const Widgets = createContext<Record<string, ReactNode>>({});
const SurfaceId = createContext("");
const ChartRenderer = createContext<((kind?: string) => ReactNode) | undefined>(undefined);

const column = (name: string) => createComponentImplementation(
  { name, schema: z.object({ children: ChildListSchema }) },
  ({ props, buildChild }) => (
    <div className="av-surface" data-a2ui-surface={useContext(SurfaceId)}>
      <div className="av-surface-grid">{props.children.map(child => {
        const id = typeof child === "string" ? child : child.id;
        return <div key={id} data-a2ui-slot={id}>
          {typeof child === "string" ? buildChild(child) : buildChild(id, child.basePath)}
        </div>;
      })}</div>
    </div>
  ),
);

// The protocol chooses which widgets to mount. Their data and handlers come
// from the existing permission-checked answer, without a second query.
const widget = (name: string) => createComponentImplementation(
  { name, schema: z.object({}) },
  function AnswerWidget() {
    const content = useContext(Widgets)[name];
    return content == null ? null : <div data-a2ui-component={name}>{content}</div>;
  },
);
const askCatalog = new Catalog<ReactCatalogComponent>("avelis:ask:v1", "1.0", [
  column("AskColumn"), ...componentNames.map(widget),
]);
const analysisCatalog = new Catalog<ReactCatalogComponent>("avelis:analysis:v1", "1.0", [
  column("AnalysisColumn"), ...["DatasetRanking", "DatasetCompare", "DatasetTable", "DatasetKpi", "DatasetText",
    "LookupMeta", "LookupNarrative", "LookupEvidence", "LookupActions"].map(widget),
  createComponentImplementation({ name: "DatasetChart", schema: z.object({ kind: z.string().optional() }) },
    function DatasetChart({ props }) {
      const renderChart = useContext(ChartRenderer);
      return <div data-a2ui-component="DatasetChart">{renderChart?.(props.kind)}</div>;
    }),
]);

export default function AskSurface({
  messages,
  widgets,
  fallback,
  surfaceId = "ask-result",
  renderChart,
  requiredComponent,
  datasets,
  runId,
  answerId,
  onOpenDataset,
  onActionResult,
}: {
  messages: unknown[];
  widgets: Record<string, ReactNode>;
  fallback: ReactNode;
  surfaceId?: string;
  requiredComponent?: string;
  renderChart?: (kind?: string, hasTable?: boolean) => ReactNode;
  datasets?: Record<string, AskResult>;
  runId?: string;
  answerId?: string;
  onOpenDataset?: (ref: string) => void;
  onActionResult?: (result: unknown) => void;
}) {
  const v2 = isV2Messages(messages);
  const [rendered, setRendered] = useState<{ messages: unknown[]; surface?: SurfaceModel<ReactCatalogComponent> }>();

  useEffect(() => {
    if (v2) return;
    if (!withinSurfaceBudget(messages)) {
      setRendered({ messages });
      return;
    }
    const isAsk = surfaceId === "ask-result";
    const processor = new MessageProcessor([isAsk ? askCatalog : analysisCatalog], undefined, { version: "1.0", validationConfig: STRICT_VALIDATION });
    try {
      // MessageProcessor validates the untrusted wire payload at runtime.
      processor.processMessages(messages as AgentToRendererMessage[]);
      const surface = processor.getSurfaces().get(surfaceId);
      if (surface?.componentsModel.get("root")?.type === (isAsk ? "AskColumn" : "AnalysisColumn")
        && (!requiredComponent || [...surface.componentsModel.values].some(node => node.type === requiredComponent))) {
        setRendered({ messages, surface });
      } else setRendered({ messages });
    } catch {
      // A malformed or unsupported surface leaves the regular answer usable.
      setRendered({ messages });
    }
    return () => processor.dispose();
  }, [messages, surfaceId, requiredComponent, v2]);

  if (v2 && datasets) {
    return (
      <Suspense fallback={fallback}>
        <SurfaceV2
          messages={messages}
          datasets={datasets}
          surfaceId={surfaceId}
          runId={runId}
          answerId={answerId}
          lookupWidgets={widgets}
          onOpenDataset={onOpenDataset}
          onActionResult={onActionResult}
          fallback={fallback}
        />
      </Suspense>
    );
  }

  if (rendered?.messages !== messages) return null;
  if (!rendered.surface) return fallback;
  const hasTable = [...rendered.surface.componentsModel.values].some(node => node.type === "DatasetTable");
  return (
    <SurfaceId.Provider value={surfaceId}><Widgets.Provider value={widgets}>
      <ChartRenderer.Provider value={kind => renderChart?.(kind, hasTable)}><A2uiSurface surface={rendered.surface} /></ChartRenderer.Provider>
    </Widgets.Provider></SurfaceId.Provider>
  );
}
