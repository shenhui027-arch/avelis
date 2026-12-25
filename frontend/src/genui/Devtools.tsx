// Runtime SurfaceV2 DevTools panel (`SurfaceDevtools`).
// Inspects DAG nodes & adaptive footprints, reactive `dataModel` state & mutation log,
// server-projected `ProvenanceBinding`s, and compact SpecStream JSONL wire savings.

import { useMemo } from "react";

import { Icon } from "../components/Icon";
import { t } from "../i18n";
import { Badge, Disclosure, Tabs, TabsContent, TabsList, TabsTrigger } from "../ui";
import type { V2Node } from "./components";
import type { ProvenanceBinding } from "./ProvenanceNote";
import { encodeSpecStream, type SpecStreamNode } from "./specStream";
import type { StateChangeRecord } from "./stateStore";
import type { LayoutFootprint } from "./surfaceLayout";

export interface SurfaceDevtoolsProps {
  surfaceId: string;
  catalogId: string;
  nodes: readonly V2Node[];
  provenance: Readonly<Record<string, ProvenanceBinding>>;
  dataModel: Readonly<Record<string, unknown>>;
  stateHistory?: readonly StateChangeRecord[];
  footprintOf?: (id: string) => LayoutFootprint;
  specStreamRaw?: string | null;
  defaultOpen?: boolean;
}

export function SurfaceDevtools({
  surfaceId,
  catalogId,
  nodes,
  provenance,
  dataModel,
  stateHistory = [],
  footprintOf,
  specStreamRaw,
  defaultOpen = false,
}: SurfaceDevtoolsProps) {
  const wireStats = useMemo(() => {
    const jsonEnvelope = JSON.stringify(
      [
        { version: "1.0", createSurface: { surfaceId, catalogId, components: nodes } },
        ...(Object.keys(dataModel).length ? [{ version: "1.0", updateDataModel: { surfaceId, value: dataModel } }] : []),
      ],
      null,
      2,
    );
    const streamText =
      specStreamRaw ??
      encodeSpecStream(
        nodes as unknown as SpecStreamNode[],
        Object.keys(dataModel).length ? (dataModel as Record<string, unknown>) : undefined,
      );
    const jsonChars = Math.max(1, jsonEnvelope.length);
    const streamChars = streamText.length;
    const savedPct = Math.max(0, Math.round((1 - streamChars / jsonChars) * 100));
    return { jsonChars, streamChars, savedPct, streamText };
  }, [surfaceId, catalogId, nodes, dataModel, specStreamRaw]);

  const provEntries = Object.entries(provenance);

  return (
    <div className="av-genui-devtools" data-genui-devtools="true">
      <Disclosure
        title={t("GenUI 运行时检视器")}
        summary={`${catalogId} · ${nodes.length} nodes · SpecStream -${wireStats.savedPct}%`}
        variant="card"
        defaultOpen={defaultOpen}
      >
        <Tabs defaultValue="dag" variant="line">
          <TabsList>
            <TabsTrigger value="dag">{t("节点与布局")}</TabsTrigger>
            <TabsTrigger value="state">{t("响应式状态")}</TabsTrigger>
            <TabsTrigger value="provenance">{t("溯源绑定")}</TabsTrigger>
            <TabsTrigger value="stream">SpecStream</TabsTrigger>
          </TabsList>

          <TabsContent value="dag">
            <div className="av-genui-devtools__list pt-2">
              {nodes.map((node) => {
                const fp = footprintOf?.(node.id) ?? "stack";
                const directiveKeys = node.directives ? Object.keys(node.directives) : [];
                return (
                  <div key={node.id} className="av-genui-devtools__row">
                    <span className="inline-flex items-center gap-1.5">
                      <Icon name="chip" small />
                      <code className="text-mono-micro text-fg">{node.id}</code>
                      <Badge tone="accent" variant="soft" size="sm">
                        {node.component}
                      </Badge>
                    </span>
                    <span className="inline-flex flex-wrap items-center gap-1.5">
                      {node.dataset ? (
                        <Badge tone="neutral" variant="soft" size="sm">
                          {node.dataset}
                        </Badge>
                      ) : null}
                      <Badge tone="neutral" variant="outline" size="sm">
                        {fp}
                      </Badge>
                      {directiveKeys.map((dk) => (
                        <Badge key={dk} tone="ok" variant="soft" size="sm">
                          {dk}
                        </Badge>
                      ))}
                    </span>
                  </div>
                );
              })}
            </div>
          </TabsContent>

          <TabsContent value="state">
            <div className="flex flex-col gap-2 pt-2">
              <pre className="av-genui-devtools__pre text-mono-micro text-fg-secondary">
                {JSON.stringify(dataModel, null, 2)}
              </pre>
              {stateHistory.length > 0 ? (
                <div className="flex flex-col gap-1">
                  <span className="text-micro text-fg-tertiary">{t("状态变更记录")}</span>
                  {stateHistory.slice(-6).reverse().map((rec) => (
                    <div key={rec.seq} className="av-genui-devtools__row">
                      <code className="text-mono-micro text-fg">
                        #{rec.seq} {rec.path}
                      </code>
                      <code className="text-mono-micro text-fg-tertiary">{JSON.stringify(rec.value)}</code>
                    </div>
                  ))}
                </div>
              ) : null}
            </div>
          </TabsContent>

          <TabsContent value="provenance">
            <div className="av-genui-devtools__list pt-2">
              {provEntries.length === 0 ? (
                <span className="text-caption text-fg-tertiary">{t("当前无数据绑定节点")}</span>
              ) : (
                provEntries.map(([nid, prov]) => (
                  <div key={nid} className="av-genui-devtools__row">
                    <span className="inline-flex items-center gap-1.5">
                      <code className="text-mono-micro text-fg">{nid}</code>
                      <Badge tone="neutral" variant="soft" size="sm">
                        {prov.dataset_ref}
                      </Badge>
                    </span>
                    <span className="inline-flex flex-wrap items-center gap-1.5">
                      <Badge tone={prov.denominator_ok === false ? "warn" : "ok"} variant="soft" size="sm">
                        {prov.denominator_ok === false ? t("分母需核验") : t("分母完整")}
                      </Badge>
                      {prov.truncated ? (
                        <Badge tone="warn" variant="soft" size="sm">
                          {t("已截断")}
                        </Badge>
                      ) : null}
                      <span className="text-micro tabular-nums text-fg-tertiary">{prov.row_count} rows</span>
                    </span>
                  </div>
                ))
              )}
            </div>
          </TabsContent>

          <TabsContent value="stream">
            <div className="flex flex-col gap-2 pt-2">
              <div className="flex flex-wrap items-center gap-2">
                <Badge tone="ok" variant="soft" size="sm">
                  {t("字符节省")} {wireStats.savedPct}%
                </Badge>
                <span className="text-caption tabular-nums text-fg-tertiary">
                  JSON {wireStats.jsonChars} chars → SpecStream {wireStats.streamChars} chars
                </span>
              </div>
              <pre className="av-genui-devtools__pre text-mono-micro text-fg-secondary">
                {wireStats.streamText}
              </pre>
            </div>
          </TabsContent>
        </Tabs>
      </Disclosure>
    </div>
  );
}
