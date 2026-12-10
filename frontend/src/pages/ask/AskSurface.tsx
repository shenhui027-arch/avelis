import { A2uiSurface, createComponentImplementation, type ReactCatalogComponent } from "@a2ui/react";
import { Catalog, ChildListSchema, MessageProcessor, STRICT_VALIDATION, type AgentToRendererMessage, type SurfaceModel } from "@a2ui/web_core/v1_0";
import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { z } from "zod";

const SURFACE_ID = "ask-result";
const componentNames = [
  "AnswerSummary", "MetricCards", "ResultChart", "ResultTable", "AnswerEvidence", "AnswerActions", "AnswerNarrative",
] as const;
export type AnswerWidgets = Record<(typeof componentNames)[number], ReactNode>;
const Widgets = createContext<AnswerWidgets | null>(null);

const Column = createComponentImplementation(
  { name: "AskColumn", schema: z.object({ children: ChildListSchema }) },
  ({ props, buildChild }) => (
    <div className="av-doc__section" data-a2ui-surface={SURFACE_ID}>
      {props.children.map((child) => typeof child === "string" ? buildChild(child) : buildChild(child.id, child.basePath))}
    </div>
  ),
);

// The protocol chooses which widgets to mount. Their data and handlers come
// from the existing permission-checked answer, without a second query.
const catalog = new Catalog<ReactCatalogComponent>("avelis:ask:v1", "1.0", [
  Column,
  ...componentNames.map((name) => createComponentImplementation(
    { name, schema: z.object({}) },
    function AnswerWidget() {
      const content = useContext(Widgets)?.[name];
      return content == null ? null : <div className="av-doc__section" data-a2ui-component={name}>{content}</div>;
    },
  )),
]);

export default function AskSurface({ messages, widgets, fallback }: {
  messages: unknown[];
  widgets: AnswerWidgets;
  fallback: ReactNode;
}) {
  const [rendered, setRendered] = useState<{ messages: unknown[]; surface: SurfaceModel<ReactCatalogComponent> }>();

  useEffect(() => {
    const processor = new MessageProcessor([catalog], undefined, { version: "1.0", validationConfig: STRICT_VALIDATION });
    try {
      // MessageProcessor validates the untrusted wire payload at runtime.
      processor.processMessages(messages as AgentToRendererMessage[]);
      const surface = processor.getSurfaces().get(SURFACE_ID);
      if (surface?.componentsModel.get("root")?.type === "AskColumn") setRendered({ messages, surface });
    } catch {
      // A malformed or unsupported surface leaves the regular answer usable.
      processor.dispose();
      return;
    }
    return () => processor.dispose();
  }, [messages]);

  if (rendered?.messages !== messages) return fallback;
  return (
    <Widgets.Provider value={widgets}>
      <A2uiSurface surface={rendered.surface} />
    </Widgets.Provider>
  );
}
