// All 17 governed `avelis:ui:v2` component implementations.
// Every data component binds strictly to authorized `datasetsByRef[node.dataset]` + server-projected `ProvenanceNote`.

import { useVirtualizer } from "@tanstack/react-virtual";
import { lazy, Suspense, useContext, useMemo, useRef, useState, type CSSProperties, type ReactNode } from "react";

import { useNumberStyle } from "../api/hooks";
import { KIND_LABEL } from "../components/charts/ChartPanel";
import type { BrushRange, ChartSpec } from "../components/charts/chartOption";
import type { EChartHandle } from "../components/charts/EChart";
import { chartMember, MemberSelection } from "../components/charts/MemberSelection";
import { ErrorBoundary } from "../components/ErrorBoundary";
import { Icon } from "../components/Icon";
import { t } from "../i18n";
import { formatValue, toNumber } from "../numbers";
import { cellText, changeTone, columnLabel, columnRole, type AskResult } from "../pages/ask/presentation";
import {
  Badge,
  Button,
  ChartFrame,
  Checkbox,
  CopyButton,
  DateRange,
  Disclosure,
  Input,
  KpiCard,
  Notice,
  Panel,
  Select,
  Table,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  TBody,
  Td,
  Th,
  THead,
  Tr,
  type DateRangeValue,
  type SortDirection,
} from "../ui";
import type { V2ComponentName } from "./catalog.generated";
import {
  CausalFlowView,
  FormulaTreeView,
  GovernedDiagramView,
  type CausalFlowProjection,
  type FormulaNodeSpec,
  type FormulaTreeProjection,
  type GovernedDiagramSpec,
} from "./DiagramViews";
import type { NodeDirectives } from "./directives";
import { FlowRow, type FlowItem } from "./FlowRow";
import { useCrossHighlight, useLinkedDataset } from "./linked";
import { OperationView, type OperationConfig } from "./OperationView";
import { ProvenanceNote, type ProvenanceBinding } from "./ProvenanceNote";
import { KeyValueView, ProgressListView, StatGridView, TimelineView } from "./ScalarViews";
import { figureTarget, useFigureSelection, useTableSelection } from "./selection";
import type { GridPlan, LayoutFootprint } from "./surfaceLayout";
import {
  WhatIfSimulatorView,
  type WhatIfControlSpec,
  type WhatIfMetricSpec,
  type WhatIfProjection,
} from "./WhatIfSimulator";

const EChart = lazy(() => import("../components/charts/EChart"));

export type { V2ComponentName };

export interface V2Node {
  id: string;
  component: V2ComponentName | string;
  dataset?: string;
  children?: string[];
  columns?: number;
  title?: string;
  subtitle?: string;
  text?: string;
  tone?: "info" | "good" | "warn" | "bad" | "neutral";
  kind?: string;
  tabs?: { title: string; child: string }[];
  steps?: { title: string; detail?: string; state?: "done" | "current" | "pending" | "failed" }[];
  options?: { label: string; value: string }[];
  actions?: { name: string; label: string; variant?: "primary" | "secondary" | "ghost"; dataset?: string; payload?: Record<string, unknown> }[];
  whatif_controls?: WhatIfControlSpec[];
  whatif_metrics?: WhatIfMetricSpec[];
  operation?: OperationConfig;
  formula_nodes?: FormulaNodeSpec[];
  diagram_spec?: GovernedDiagramSpec;
  directives?: NodeDirectives;
  bind_path?: string;
  selection_mode?: "single" | "multiple";
  limit?: number;
  order?: "asc" | "desc";
  measure?: string;
  dimension?: string;
  target_column?: string;
  time_column?: string;
  columns_filter?: string[];
  row_index?: number;
  max_value?: number;
  collapsible?: boolean;
}

export interface V2RenderContext {
  surfaceId: string;
  runId?: string;
  answerId?: string;
  preview?: boolean;
  streamed?: boolean;
  datasets: Record<string, AskResult>;
  provenance: Record<string, ProvenanceBinding>;
  whatifProjections?: Record<string, WhatIfProjection>;
  operationCapabilities?: Record<string, { allow_share?: boolean }>;
  formulaTrees?: Record<string, FormulaTreeProjection>;
  causalFlows?: Record<string, CausalFlowProjection>;
  diagrams?: Record<string, GovernedDiagramSpec>;
  dataModel: Record<string, unknown>;
  setDataValue: (path: string, value: unknown) => void;
  onAction?: (action: {
    action: string;
    component_id: string;
    surface_id: string;
    payload: Record<string, unknown>;
  }) => Promise<void> | void;
  onOpenDataset?: (ref: string) => void;
  renderChild: (id: string) => ReactNode;
  footprintOf: (id: string) => LayoutFootprint;
  planGrid?: (node: V2Node) => GridPlan;
  lookupWidgets?: Record<string, ReactNode>;
}

const BADGE_TONE: Record<string, "neutral" | "accent" | "ok" | "warn" | "danger"> = {
  info: "accent",
  good: "ok",
  warn: "warn",
  bad: "danger",
  neutral: "neutral",
};

const NOTICE_TONE: Record<string, "info" | "ok" | "warn" | "danger"> = {
  info: "info",
  good: "ok",
  warn: "warn",
  bad: "danger",
  neutral: "info",
};

function getPathValue(obj: Record<string, unknown>, path?: string): unknown {
  if (!path) return undefined;
  const segs = path.split("/").filter(Boolean);
  let cur: unknown = obj;
  for (const seg of segs) {
    if (!cur || typeof cur !== "object" || !Object.hasOwn(cur, seg)) return undefined;
    cur = (cur as Record<string, unknown>)[seg];
  }
  return cur;
}

function rowDimensionIndices(result: AskResult): number[] {
  return (result.columns ?? []).flatMap((c, i) =>
    ["dimension", "time"].includes(columnRole(result, c) ?? "") ? [i] : [],
  );
}

function rowDisplayLabel(row: unknown[], dims: number[]): string {
  return dims.map((i) => String(row[i] ?? "—")).join(" · ");
}

function toKpiPolarity(polarity: "up_good" | "down_good" | null | undefined): "up-good" | "down-good" | "neutral" {
  return polarity === "up_good" ? "up-good" : polarity === "down_good" ? "down-good" : "neutral";
}

// --- Layout & Narrative Components (1-6) ---------------------------------------------------------

function GridView({ node, ctx }: { node: V2Node; ctx: V2RenderContext }) {
  const kids = node.children ?? [];
  const plan = ctx.planGrid?.(node);
  const footprints = plan?.footprints ?? kids.map((id) => ctx.footprintOf(id));
  const autoCols: 1 | 2 | 3 | 4 = plan
    ? plan.columns
    : node.columns
      ? (Math.min(4, Math.max(1, node.columns)) as 1 | 2 | 3 | 4)
      : footprints.every((f) => f === "compact")
        ? (Math.min(4, Math.max(1, kids.length)) as 1 | 2 | 3 | 4)
        : footprints.every((f) => f === "smallPlot" || f === "plot") && kids.length > 1
          ? 2
          : 1;

  const items: FlowItem[] = kids.map((childId, idx) => ({
    key: childId,
    spanFull: plan ? plan.spanFull[idx] : autoCols > 1 && footprints[idx] === "stack",
    footprint: footprints[idx],
    content: ctx.renderChild(childId),
  }));

  return <FlowRow items={items} columns={autoCols} mode={plan?.mode} streamed={ctx.streamed || ctx.preview} />;
}

function SectionView({ node, ctx }: { node: V2Node; ctx: V2RenderContext }) {
  const body = (
    <div className="flex flex-col gap-3">
      {(node.children ?? []).map((id) => (
        <div key={id}>{ctx.renderChild(id)}</div>
      ))}
    </div>
  );
  if (node.collapsible) {
    return (
      <Disclosure title={node.title ?? t("小节")} summary={node.subtitle} variant="card" defaultOpen>
        {body}
      </Disclosure>
    );
  }
  return (
    <Panel title={node.title} description={node.subtitle} variant="card">
      {body}
    </Panel>
  );
}

function TabsView({ node, ctx }: { node: V2Node; ctx: V2RenderContext }) {
  const tabs = node.tabs ?? [];
  if (!tabs.length) return null;
  return (
    <Tabs defaultValue={tabs[0].child} variant="line">
      <TabsList>
        {tabs.map((tab) => (
          <TabsTrigger key={tab.child} value={tab.child}>
            {tab.title}
          </TabsTrigger>
        ))}
      </TabsList>
      {tabs.map((tab) => (
        <TabsContent key={tab.child} value={tab.child}>
          <div className="pt-3">{ctx.renderChild(tab.child)}</div>
        </TabsContent>
      ))}
    </Tabs>
  );
}

function SummaryView({ node, ctx }: { node: V2Node; ctx: V2RenderContext }) {
  const tone = node.tone ?? "neutral";
  const iconName = tone === "good" ? "verified" : tone === "warn" || tone === "bad" ? "alert" : "sparkle";
  return (
    <div className="av-genui-summary-hero" data-tone={tone}>
      <span className="av-genui-summary-hero__icon" aria-hidden="true">
        <Icon name={iconName} small />
      </span>
      <div className="flex min-w-0 flex-1 flex-col gap-1.5">
        <div className="flex flex-wrap items-center gap-2">
          {node.title ? <h3 className="m-0 text-title-md font-semibold tracking-tight text-fg">{node.title}</h3> : null}
          {node.tone ? (
            <Badge tone={BADGE_TONE[node.tone] ?? "neutral"} variant="soft" size="sm" dot>
              {node.tone === "warn" ? t("需关注") : node.tone === "bad" ? t("异常") : t("结论")}
            </Badge>
          ) : null}
        </div>
        {node.subtitle ? <p className="m-0 text-caption text-fg-tertiary">{node.subtitle}</p> : null}
        {node.text ? <p className="m-0 text-body text-fg-secondary">{node.text}</p> : null}
        {node.children?.length ? (
          <div className="mt-2 flex flex-col gap-3">
            {node.children.map((id) => (
              <div key={id}>{ctx.renderChild(id)}</div>
            ))}
          </div>
        ) : null}
      </div>
    </div>
  );
}

function CalloutView({ node }: { node: V2Node }) {
  return (
    <Notice tone={NOTICE_TONE[node.tone ?? "info"] ?? "info"} title={node.title}>
      {node.text ?? node.subtitle}
    </Notice>
  );
}

function StepsView({ node }: { node: V2Node }) {
  const steps = node.steps ?? [];
  return (
    <Panel variant="card" title={node.title ?? t("分析步骤")}>
      <ol className="av-genui-steps">
        {steps.map((step, i) => {
          const tone =
            step.state === "failed"
              ? "danger"
              : step.state === "current"
                ? "accent"
                : step.state === "pending"
                  ? "neutral"
                  : "ok";
          return (
            <li key={i} className="av-genui-steps__item">
              <Badge tone={tone} variant="soft" size="sm" numeric>
                {i + 1}
              </Badge>
              <div className="min-w-0 flex-1">
                <div className="text-body-compact-strong text-fg">{step.title}</div>
                {step.detail ? <div className="text-caption text-fg-tertiary">{step.detail}</div> : null}
              </div>
            </li>
          );
        })}
      </ol>
    </Panel>
  );
}

// --- Governed Data & BI Components (7-13) --------------------------------------------------------

function KpiStripView({ node, ctx }: { node: V2Node; ctx: V2RenderContext }) {
  const style = useNumberStyle();
  const dsRef = node.dataset;
  const result = dsRef ? ctx.datasets[dsRef] : undefined;
  const prov = ctx.provenance[node.id];
  const choice = useFigureSelection(
    dsRef
      ? {
          run_id: ctx.runId,
          answer_id: ctx.answerId,
          dataset_ref: dsRef,
          component_id: node.id,
          label: node.title ?? prov?.title ?? dsRef,
        }
      : null,
  );
  const linked = useLinkedDataset(dsRef, node.id);

  if (!result) {
    return (
      <Notice tone="warn" title={node.title ?? t("关键指标")}>
        {t("数据不可用或无权访问")}
      </Notice>
    );
  }

  const kpiChart = result.charts?.find((c) => c.kind === "kpi" && c.kpis?.length) ?? result.charts?.find((c) => c.kpis?.length);
  const kpis = kpiChart?.kpis ?? [];
  const columns = result.columns ?? [];
  const rows = result.rows ?? [];
  const dims = rowDimensionIndices(result);
  const fallbackEntity = !kpis.length && rows.length > 1 && dims.length && rows[0] ? rowDisplayLabel(rows[0], dims) : "";

  // Build commercial KpiCard items from backend ChartKpi or fallback to single-row numeric measures.
  const cards = kpis.length
    ? kpis.map((k) => {
        const deltaText =
          k.rate != null
            ? formatValue(k.rate, { kind: "rate_change" }, style)
            : k.change != null
              ? formatValue(k.change, { ...k.unit, kind: "delta" }, style)
              : undefined;
        return {
          key: k.column,
          title: k.label,
          value: formatValue(k.value, k.unit, style),
          delta:
            k.change != null || k.rate != null
              ? { value: k.change ?? k.rate, text: deltaText, label: k.previous_label ?? t("对比期") }
              : undefined,
          polarity: toKpiPolarity(k.polarity),
          trend: k.trend?.values,
        };
      })
    : columns
        .map((c, idx) => ({ c, idx }))
        .filter(({ c }) => columnRole(result, c) === "measure" || columns.length === 1)
        .slice(0, 4)
        .map(({ c, idx }) => ({
          key: c,
          title: columnLabel(result, c),
          value: rows[0] ? cellText(result, c, rows[0][idx], false, style) : "—",
          delta: undefined,
          polarity: toKpiPolarity(result.polarity?.[c]),
          trend: undefined,
        }));

  const cols: 1 | 2 | 3 | 4 = Math.min(4, Math.max(1, cards.length)) as 1 | 2 | 3 | 4;

  return (
    <div
      className="av-genui-metric-strip"
      data-linked={linked.datasetHighlighted || linked.rows.size > 0 || linked.members.size > 0 ? "true" : undefined}
      {...figureTarget(choice, undefined, true)}
    >
      {fallbackEntity ? (
        <div className="flex items-center gap-1.5 border-b border-line-subtle px-3.5 py-1.5 text-caption text-fg-tertiary">
          <span>{t("首行")}</span>
          <Badge tone="neutral" variant="soft" size="sm">
            {fallbackEntity}
          </Badge>
        </div>
      ) : null}
      <div className="av-genui-metric-strip__cells" style={{ "--kpi-cols": cols } as CSSProperties}>
        {cards.map((item) => (
          <KpiCard
            key={item.key}
            variant="strip"
            title={item.title}
            value={item.value}
            delta={item.delta}
            polarity={item.polarity}
            trend={item.trend}
          />
        ))}
      </div>
      {prov ? (
        <div className="av-genui-metric-strip__footer">
          <ProvenanceNote provenance={prov} result={result} onOpenDataset={ctx.onOpenDataset} />
        </div>
      ) : null}
    </div>
  );
}

function ChartV2View({ node, ctx }: { node: V2Node; ctx: V2RenderContext }) {
  const style = useNumberStyle();
  const dsRef = node.dataset;
  const result = dsRef ? ctx.datasets[dsRef] : undefined;
  const prov = ctx.provenance[node.id];
  const drillActions = useContext(MemberSelection);
  const canvas = useRef<EChartHandle>(null);

  const charts = useMemo(() => {
    const all = (result?.charts ?? []).filter((c) => c.kind !== "kpi");
    const measureCount = (result?.columns ?? []).filter((c) => columnRole(result ?? {}, c) === "measure").length;
    const compactSingleMetric = measureCount <= 1 && (result?.rows?.length ?? 0) <= 3;
    const filtered = compactSingleMetric
      ? all.filter((c) => c.kind === node.kind || (c.kind !== "radar" && c.kind !== "scatter"))
      : all;
    const base = filtered.length ? filtered : all;
    if (!node.kind) return base;
    const preferred = base.find((c) => c.kind === node.kind);
    return preferred ? [preferred, ...base.filter((c) => c !== preferred)] : base;
  }, [result, node.kind]);

  const [selectedKind, setSelectedKind] = useState<string>(charts[0]?.kind ?? "");
  const [showTable, setShowTable] = useState(false);

  const activeSpec: ChartSpec | undefined = useMemo(() => {
    const found = charts.find((c) => c.kind === selectedKind) ?? charts[0];
    return found;
  }, [charts, selectedKind]);

  const linked = useLinkedDataset(dsRef, node.id);
  const cross = useCrossHighlight();
  const choice = useFigureSelection(
    dsRef
      ? {
          run_id: ctx.runId,
          answer_id: ctx.answerId,
          dataset_ref: dsRef,
          component_id: node.id,
          label: node.title ?? activeSpec?.title ?? prov?.title ?? dsRef,
          dimension: activeSpec?.x?.column,
        }
      : null,
  );

  // Merge active selection + linked members + cross-highlight entity into ECharts highlight prop for 60fps cross-linking.
  const displaySpec = useMemo(() => {
    if (!activeSpec) return undefined;
    const highlights = new Set<string>();
    for (const m of choice.members) highlights.add(m);
    for (const m of linked.members) highlights.add(m);
    if (cross.activeEntity) {
      for (const cat of activeSpec.categories ?? []) {
        if (cross.matchesEntity(String(cat))) highlights.add(String(cat));
      }
    }
    if (drillActions?.selected && activeSpec.x?.column === drillActions.selected.dimension) {
      highlights.add(drillActions.selected.value);
    }
    return highlights.size > 0 ? { ...activeSpec, highlight: [...highlights] } : activeSpec;
  }, [activeSpec, choice.members, linked.members, cross, drillActions?.selected]);

  if (!result || !displaySpec) {
    return (
      <Notice tone="warn" title={node.title ?? t("图表")}>
        {t("当前数据集没有可展示的图表")}
      </Notice>
    );
  }

  const handleBrush = (range: BrushRange) => {
    if (!choice.enabled) return;
    if (displaySpec.x?.role === "time") {
      choice.selectTimeRange(String(range.from), String(range.to));
    } else if (displaySpec.x?.role === "dimension" && range.indices.length > 0) {
      const members = range.indices
        .map((idx) => displaySpec.categories[idx])
        .filter((v): v is string | number => v != null && v !== "")
        .map(String);
      if (members.length > 0) {
        choice.selectMembers(displaySpec.x.column, members);
      }
    }
  };

  const handleSelectIndex = (index: number) => {
    const member = chartMember(displaySpec, index);
    if (member) {
      drillActions?.select(member.dimension, member.value);
      if (choice.enabled) {
        const exists = choice.members.includes(member.value);
        const next = exists ? choice.members.filter((m) => m !== member.value) : [...choice.members, member.value];
        choice.selectMembers(member.dimension, next);
      }
    }
  };

  const handleDownload = async () => {
    const url = await canvas.current?.png();
    if (!url) return;
    const a = document.createElement("a");
    a.href = url;
    a.download = `${node.title ?? displaySpec.title ?? "chart"}.png`;
    a.click();
  };

  const frameTypes = charts.slice(0, 4).map((c) => ({
    value: c.kind,
    label: KIND_LABEL[c.kind] ?? c.kind,
  }));

  const plottedMetrics = displaySpec.series
    ?.map((s) => s.label)
    .filter((label): label is string => Boolean(label))
    .slice(0, 2)
    .join(" · ");

  return (
    <ChartFrame
      title={node.title ?? displaySpec.title ?? prov?.title ?? t("图表")}
      meta={
        plottedMetrics || choice.active ? (
          <div className="flex flex-wrap items-center gap-1.5">
            {plottedMetrics ? <span className="text-caption text-fg-tertiary">{plottedMetrics}</span> : null}
            {choice.active ? (
              <Badge tone="accent" variant="soft" size="sm">
                {choice.timeRange
                  ? `${choice.timeRange[0]} ~ ${choice.timeRange[1]}`
                  : t("已选 {{count}} 项", { count: choice.members.length || choice.indices.length })}
              </Badge>
            ) : null}
          </div>
        ) : undefined
      }
      types={frameTypes}
      type={showTable ? "table" : displaySpec.kind}
      onTypeChange={(v) => {
        setShowTable(false);
        setSelectedKind(v);
      }}
      onDownload={() => void handleDownload()}
      fullscreen
      actions={
        <div className="flex items-center gap-1">
          {choice.active ? (
            <Button size="xs" variant="ghost" onClick={choice.clear}>
              {t("清除")}
            </Button>
          ) : null}
          <Button size="xs" variant="ghost" onClick={() => setShowTable((v) => !v)}>
            <Icon name={showTable ? "chart" : "table"} small />
            {showTable ? t("图表") : t("表格")}
          </Button>
        </div>
      }
      footer={<ProvenanceNote provenance={prov} result={result} onOpenDataset={ctx.onOpenDataset} />}
    >
      {showTable ? (
        <DataTableView node={{ ...node, component: "DataTable", title: undefined }} ctx={ctx} embedded />
      ) : (
        <ErrorBoundary compact label={t("图表渲染失败")}>
          <Suspense fallback={<div className="h-64 rounded-md bg-raised" />}>
            <EChart
              ref={canvas}
              spec={displaySpec}
              style={style}
              label={node.title ?? displaySpec.title ?? t("图表")}
              onSelectIndex={handleSelectIndex}
              brush={choice.enabled && !ctx.preview}
              onBrush={choice.enabled && !ctx.preview ? handleBrush : undefined}
            />
          </Suspense>
        </ErrorBoundary>
      )}
    </ChartFrame>
  );
}

function BarListView({ node, ctx }: { node: V2Node; ctx: V2RenderContext }) {
  const style = useNumberStyle();
  const dsRef = node.dataset;
  const result = dsRef ? ctx.datasets[dsRef] : undefined;
  const prov = ctx.provenance[node.id];
  const drillActions = useContext(MemberSelection);

  const columns = result?.columns ?? [];
  const measures = columns.filter((c) => columnRole(result ?? {}, c) === "measure");
  const dims = result ? rowDimensionIndices(result) : [];

  const [measure, setMeasure] = useState(node.measure && measures.includes(node.measure) ? node.measure : measures[0] ?? "");
  const [order, setOrder] = useState<"desc" | "asc">(node.order ?? "desc");
  const [limit, setLimit] = useState(node.limit ?? 8);

  const activeMeasure = measures.includes(measure) ? measure : measures[0];
  const measureIdx = activeMeasure ? columns.indexOf(activeMeasure) : -1;

  const ranked = useMemo(() => {
    if (!result || measureIdx < 0 || !dims.length) return [];
    return (result.rows ?? [])
      .flatMap((row, rowIndex) => {
        const num = toNumber(row[measureIdx]);
        if (num === null) return [];
        const label = rowDisplayLabel(row, dims);
        const dimVal = dims.length === 1 ? String(row[dims[0]] ?? "") : label;
        return [{ rowIndex, label, dimVal, value: num, raw: row[measureIdx] }];
      })
      .sort((a, b) => (order === "desc" ? b.value - a.value : a.value - b.value));
  }, [result, measureIdx, dims, order]);

  const visible = ranked.slice(0, limit);
  const maxAbs = Math.max(1e-9, ...visible.map((r) => Math.abs(r.value)));
  const linked = useLinkedDataset(dsRef, node.id);
  const cross = useCrossHighlight();
  const choice = useFigureSelection(
    dsRef && result
      ? {
          run_id: ctx.runId,
          answer_id: ctx.answerId,
          dataset_ref: dsRef,
          component_id: node.id,
          label: node.title ?? t("排名"),
          order: visible.map((r) => r.rowIndex),
          formatItem: (rowIdx) => ranked.find((r) => r.rowIndex === rowIdx)?.label,
        }
      : null,
  );

  if (!result || !activeMeasure || !dims.length) return null;

  return (
    <div className="av-genui-card">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0">
          <h4 className="m-0 truncate text-title text-fg">{node.title ?? t("排名")}</h4>
          <span className="text-caption text-fg-tertiary">{columnLabel(result, activeMeasure)}</span>
        </div>
        <div className="flex items-center gap-1.5">
          {measures.length > 1 ? (
            <Select
              size="sm"
              value={activeMeasure}
              onValueChange={setMeasure}
              options={measures.map((m) => ({ value: m, label: columnLabel(result, m) }))}
            />
          ) : null}
          <Select
            size="sm"
            value={order}
            onValueChange={(v) => setOrder(v === "asc" ? "asc" : "desc")}
            options={[
              { value: "desc", label: t("从高到低") },
              { value: "asc", label: t("从低到高") },
            ]}
          />
          {ranked.length > 5 ? (
            <Select
              size="sm"
              value={String(limit)}
              onValueChange={(v) => setLimit(Number(v))}
              options={[5, 10, 20].map((n) => ({ value: String(n), label: String(n) }))}
            />
          ) : null}
        </div>
      </div>

      <div className="av-genui-barlist" onMouseLeave={linked.clearHover}>
        {visible.map((item, rank) => {
          const picked = choice.indices.includes(item.rowIndex);
          const isCross = cross.matchesEntity(item.dimVal) || cross.matchesEntity(item.label);
          const isLinked = linked.rows.has(item.rowIndex) || linked.members.has(item.dimVal) || isCross;
          const pct = Math.min(100, Math.max(2, (Math.abs(item.value) / maxAbs) * 100));
          return (
            <div
              key={item.rowIndex}
              className="av-genui-barlist__row"
              data-figure-picked={picked ? "true" : undefined}
              data-linked={isLinked ? "true" : undefined}
              data-cross-highlighted={isCross ? "true" : undefined}
              onMouseEnter={() => linked.hoverRow(item.rowIndex, item.dimVal)}
              {...figureTarget(choice, item.rowIndex)}
              onDoubleClick={() => {
                if (dims.length === 1 && columnRole(result, columns[dims[0]]) === "dimension") {
                  drillActions?.select(columns[dims[0]], item.dimVal);
                }
              }}
            >
              <span className="text-caption tabular-nums text-fg-tertiary">{rank + 1}</span>
              <div className="min-w-0">
                <div className="truncate text-body-compact text-fg">{item.label}</div>
                <div className="av-genui-barlist__track">
                  <div className="av-genui-barlist__fill" style={{ width: `${pct.toFixed(1)}%` }} />
                </div>
              </div>
              <strong className="text-num tabular-nums text-fg">
                {cellText(result, activeMeasure, item.raw, false, style)}
              </strong>
            </div>
          );
        })}
      </div>
      <ProvenanceNote provenance={prov} result={result} onOpenDataset={ctx.onOpenDataset} />
    </div>
  );
}

function DataTableView({
  node,
  ctx,
  embedded = false,
}: {
  node: V2Node;
  ctx: V2RenderContext;
  embedded?: boolean;
}) {
  const style = useNumberStyle();
  const dsRef = node.dataset;
  const result = dsRef ? ctx.datasets[dsRef] : undefined;
  const prov = ctx.provenance[node.id];

  const columns = result?.columns ?? [];
  const rows = result?.rows ?? [];

  const [query, setQuery] = useState("");
  const [sortCol, setSortCol] = useState<number | null>(null);
  const [sortDir, setSortDir] = useState<SortDirection | null>(null);
  const [compareOnly, setCompareOnly] = useState(false);

  const dims = result ? rowDimensionIndices(result) : [];
  const linked = useLinkedDataset(dsRef, node.id);
  const cross = useCrossHighlight();

  const visibleIndices = useMemo(() => {
    const q = query.trim().toLocaleLowerCase();
    let idxList = rows.map((_, i) => i);
    if (q) {
      idxList = idxList.filter((i) =>
        rows[i].some((cell) => String(cell ?? "").toLocaleLowerCase().includes(q)),
      );
    }
    if (sortCol !== null && sortDir) {
      const mult = sortDir === "asc" ? 1 : -1;
      idxList = [...idxList].sort((a, b) => {
        const va = rows[a]?.[sortCol];
        const vb = rows[b]?.[sortCol];
        const na = toNumber(va);
        const nb = toNumber(vb);
        if (na !== null && nb !== null) return (na - nb) * mult;
        return String(va ?? "").localeCompare(String(vb ?? "")) * mult;
      });
    }
    return idxList;
  }, [rows, query, sortCol, sortDir]);

  const choice = useFigureSelection(
    dsRef && result
      ? {
          run_id: ctx.runId,
          answer_id: ctx.answerId,
          dataset_ref: dsRef,
          component_id: node.id,
          label: node.title ?? prov?.title ?? t("明细表"),
          order: visibleIndices,
          formatItem: (rowIdx) => (rows[rowIdx] ? rowDisplayLabel(rows[rowIdx], dims.length ? dims : [0]) : undefined),
        }
      : null,
  );

  const tableSel = useTableSelection({
    enabled: choice.enabled && !ctx.preview,
    order: visibleIndices,
    selected: choice.indices,
    whole: choice.whole,
    onCommit: (nextRows) => {
      choice.setIndices(nextRows);
    },
    onClear: choice.clear,
  });

  const scrollRef = useRef<HTMLDivElement>(null);
  const displayedIndices = compareOnly && choice.indices.length > 0
    ? visibleIndices.filter((i) => choice.indices.includes(i))
    : visibleIndices;
  const VIRTUAL_THRESHOLD = 50;
  const useVirtual = displayedIndices.length > VIRTUAL_THRESHOLD;
  const virtualizer = useVirtualizer({
    count: useVirtual ? displayedIndices.length : 0,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => 33,
    overscan: 10,
    enabled: useVirtual,
  });

  if (!result) return null;

  const activeSelection = tableSel.preview ?? choice.indices;
  const selectable = choice.enabled && !ctx.preview;
  const totalCols = columns.length + (selectable ? 2 : 1);

  const toggleSort = (colIdx: number) => {
    if (sortCol !== colIdx) {
      setSortCol(colIdx);
      setSortDir("asc");
    } else if (sortDir === "asc") {
      setSortDir("desc");
    } else {
      setSortDir(null);
      setSortCol(null);
    }
  };

  const renderRow = (rowIdx: number) => {
    const row = rows[rowIdx];
    const picked = choice.whole || activeSelection.includes(rowIdx);
    const dimVal = dims.length === 1 ? String(row[dims[0]] ?? "") : undefined;
    const isCross = dimVal !== undefined && cross.matchesEntity(dimVal);
    const isLinked = linked.rows.has(rowIdx) || (dimVal !== undefined && linked.members.has(dimVal)) || isCross;
    const rowTsv = columns.map((c, j) => cellText(result, c, row[j], false, style)).join("\t");
    return (
      <Tr
        key={rowIdx}
        interactive={choice.enabled}
        selected={picked}
        className="av-genui-row"
        data-table-row-index={rowIdx}
        data-figure-picked={picked ? "true" : undefined}
        data-linked={isLinked ? "true" : undefined}
        data-cross-highlighted={isCross ? "true" : undefined}
        onPointerDown={(e) => tableSel.onRowPointerDown(rowIdx, e)}
        onPointerEnter={(e) => {
          tableSel.onRowPointerEnter(rowIdx, e);
          linked.hoverRow(rowIdx, dimVal);
        }}
        onClick={(e) => {
          if (!selectable) return;
          const target = e.target;
          if (target instanceof Element && target.closest("button,a,input")) return;
          const sel = window.getSelection();
          if (sel && !sel.isCollapsed) return;
          tableSel.choose(rowIdx, e.shiftKey);
        }}
      >
        {selectable ? (
          <Td className="av-genui-row-select-cell" data-row-select-handle>
            <span className="av-genui-row-select-hit" data-row-select-handle>
              <Checkbox
                size="sm"
                checked={picked}
                onCheckedChange={() => tableSel.choose(rowIdx, false)}
              />
            </span>
          </Td>
        ) : null}
        {columns.map((c, j) => {
          const role = columnRole(result, c);
          const numeric = role !== "dimension" && role !== "time";
          return (
            <Td key={c} numeric={numeric} truncate>
              {cellText(result, c, row[j], role === "dimension" || role === "time", style)}
            </Td>
          );
        })}
        <Td className="text-right">
          <CopyButton
            text={rowTsv}
            tooltip={t("复制整行")}
            onClick={(e) => e.stopPropagation()}
          />
        </Td>
      </Tr>
    );
  };

  const virtualItems = useVirtual ? virtualizer.getVirtualItems() : [];
  const virtualPaddingTop = virtualItems.length > 0 ? virtualItems[0].start : 0;
  const virtualPaddingBottom =
    virtualItems.length > 0
      ? Math.max(0, virtualizer.getTotalSize() - virtualItems[virtualItems.length - 1].end)
      : 0;

  const inner = (
    <div className="flex flex-col gap-2" onKeyDown={tableSel.onKeyDown}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          {!embedded && node.title ? <h4 className="m-0 text-title text-fg">{node.title}</h4> : null}
          {choice.indices.length > 0 ? (
            <Badge tone="accent" variant="soft" size="sm" numeric>
              {t("已选 {{count}} 项", { count: choice.indices.length })}
            </Badge>
          ) : null}
        </div>
        <div className="flex items-center gap-1.5">
          {choice.indices.length > 0 ? (
            <>
              <Button size="xs" variant={compareOnly ? "primary" : "secondary"} onClick={() => setCompareOnly((v) => !v)}>
                {compareOnly ? t("显示全部") : t("仅看已选")}
              </Button>
              <Button size="xs" variant="ghost" onClick={choice.clear}>
                {t("清除")}
              </Button>
            </>
          ) : null}
          {rows.length > 5 ? (
            <Input
              size="sm"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={t("筛选行…")}
              wrapperClassName="w-40"
            />
          ) : null}
        </div>
      </div>

      <div
        ref={scrollRef}
        className="av-genui-table-scroll avu-scroll"
        data-embedded={embedded ? "true" : undefined}
        onPointerMove={tableSel.onTablePointerMove}
      >
        <Table density="compact" variant="plain" stickyHeader>
          <THead>
            <Tr>
              {selectable ? (
                <Th width="36px">
                  <Checkbox
                    size="sm"
                    checked={choice.whole || (displayedIndices.length > 0 && displayedIndices.every((i) => activeSelection.includes(i)))}
                    onCheckedChange={(checked) => {
                      if (checked) choice.setIndices(displayedIndices);
                      else choice.clear();
                    }}
                  />
                </Th>
              ) : null}
              {columns.map((c, idx) => {
                const role = columnRole(result, c);
                const numeric = role !== "dimension" && role !== "time";
                return (
                  <Th
                    key={c}
                    numeric={numeric}
                    sortable
                    sort={sortCol === idx ? sortDir : null}
                    onSort={() => toggleSort(idx)}
                  >
                    {columnLabel(result, c)}
                  </Th>
                );
              })}
              <Th width="36px" />
            </Tr>
          </THead>
          <TBody onMouseLeave={linked.clearHover}>
            {useVirtual && virtualItems.length > 0 ? (
              <>
                {virtualPaddingTop > 0 ? (
                  <tr aria-hidden="true">
                    <td colSpan={totalCols} style={{ height: virtualPaddingTop, padding: 0, border: 0 }} />
                  </tr>
                ) : null}
                {virtualItems.map((item) => renderRow(displayedIndices[item.index]))}
                {virtualPaddingBottom > 0 ? (
                  <tr aria-hidden="true">
                    <td colSpan={totalCols} style={{ height: virtualPaddingBottom, padding: 0, border: 0 }} />
                  </tr>
                ) : null}
              </>
            ) : (
              (useVirtual ? displayedIndices.slice(0, VIRTUAL_THRESHOLD) : displayedIndices).map((rowIdx) =>
                renderRow(rowIdx),
              )
            )}
          </TBody>
        </Table>
      </div>
      {!embedded ? <ProvenanceNote provenance={prov} result={result} onOpenDataset={ctx.onOpenDataset} /> : null}
    </div>
  );

  return embedded ? inner : <div className="av-genui-card">{inner}</div>;
}

function CompareMatrixView({ node, ctx }: { node: V2Node; ctx: V2RenderContext }) {
  const style = useNumberStyle();
  const dsRef = node.dataset;
  const result = dsRef ? ctx.datasets[dsRef] : undefined;
  const prov = ctx.provenance[node.id];
  const rows = result?.rows ?? [];
  const columns = result?.columns ?? [];
  const dims = result ? rowDimensionIndices(result) : [];

  const [baseIdx, setBaseIdx] = useState("0");
  const [targetIdx, setTargetIdx] = useState(rows.length > 1 ? "1" : "0");

  if (!result || rows.length < 2 || !dims.length) return null;

  const leftRow = rows[Number(baseIdx)] ?? rows[0];
  const rightRow = rows[Number(targetIdx)] ?? rows[1];
  const leftLabel = rowDisplayLabel(leftRow, dims);
  const rightLabel = rowDisplayLabel(rightRow, dims);
  const rowOpts = rows.map((r, i) => ({ value: String(i), label: rowDisplayLabel(r, dims) }));
  const measures = columns.map((c, i) => ({ c, i })).filter(({ c }) => columnRole(result, c) === "measure");

  return (
    <div className="av-genui-card">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h4 className="m-0 text-title text-fg">{node.title ?? t("行间对比")}</h4>
        <div className="flex items-center gap-2">
          <Select size="sm" value={baseIdx} onValueChange={setBaseIdx} options={rowOpts} />
          <span className="text-caption text-fg-tertiary">vs</span>
          <Select size="sm" value={targetIdx} onValueChange={setTargetIdx} options={rowOpts} />
        </div>
      </div>
      <Table density="compact" variant="plain">
        <THead>
          <Tr>
            <Th>{t("指标")}</Th>
            <Th numeric>{leftLabel}</Th>
            <Th numeric>{rightLabel}</Th>
            <Th numeric title={`${t("差额")} (${leftLabel} − ${rightLabel})`}>
              <span>{t("差额")}</span>
              <span className="ml-1 font-normal text-fg-tertiary">({leftLabel} − {rightLabel})</span>
            </Th>
          </Tr>
        </THead>
        <TBody>
          {measures.map(({ c, i }) => {
            const a = toNumber(leftRow[i]);
            const b = toNumber(rightRow[i]);
            const unit = result.units?.[c];
            const delta = a !== null && b !== null ? a - b : null;
            const deltaTone = delta !== null ? changeTone(delta, result.polarity?.[c]) : "";
            return (
              <Tr key={c}>
                <Td>{columnLabel(result, c)}</Td>
                <Td numeric>{cellText(result, c, leftRow[i], false, style)}</Td>
                <Td numeric>{cellText(result, c, rightRow[i], false, style)}</Td>
                <Td numeric className={deltaTone === "ok" ? "text-ok" : deltaTone === "danger" ? "text-danger" : undefined}>
                  {delta === null ? "—" : formatValue(delta, { ...unit, kind: "delta" }, style)}
                </Td>
              </Tr>
            );
          })}
        </TBody>
      </Table>
      <ProvenanceNote provenance={prov} result={result} onOpenDataset={ctx.onOpenDataset} />
    </div>
  );
}

function AttributionCardView({ node, ctx }: { node: V2Node; ctx: V2RenderContext }) {
  const style = useNumberStyle();
  const dsRef = node.dataset;
  const result = dsRef ? ctx.datasets[dsRef] : undefined;
  const prov = ctx.provenance[node.id];
  const columns = result?.columns ?? [];
  const rows = result?.rows ?? [];
  const dims = result ? rowDimensionIndices(result) : [];
  const deltaCol = columns.find((c) => columnRole(result ?? {}, c) === "change") ??
    columns.find((c) => columnRole(result ?? {}, c) === "measure");

  const linked = useLinkedDataset(dsRef, node.id);
  const choice = useFigureSelection(
    dsRef && result
      ? {
          run_id: ctx.runId,
          answer_id: ctx.answerId,
          dataset_ref: dsRef,
          component_id: node.id,
          label: node.title ?? t("归因拆解"),
          order: rows.map((_, i) => i),
        }
      : null,
  );

  if (!result || !deltaCol) return null;
  const valIdx = columns.indexOf(deltaCol);
  const items = rows
    .map((row, idx) => ({
      idx,
      label: dims.length ? rowDisplayLabel(row, dims) : String(row[0] ?? `#${idx + 1}`),
      value: toNumber(row[valIdx]) ?? 0,
      raw: row[valIdx],
    }))
    .sort((a, b) => Math.abs(b.value) - Math.abs(a.value))
    .slice(0, node.limit ?? 8);
  const maxAbs = Math.max(1e-9, ...items.map((x) => Math.abs(x.value)));

  return (
    <div className="av-genui-card">
      <div className="flex items-center justify-between gap-2">
        <h4 className="m-0 text-title text-fg">{node.title ?? t("归因拆解")}</h4>
        <Badge tone="accent" variant="soft" size="sm">
          {columnLabel(result, deltaCol)}
        </Badge>
      </div>
      <div className="av-genui-barlist" onMouseLeave={linked.clearHover}>
        {items.map((item, rank) => {
          const picked = choice.indices.includes(item.idx);
          const isLinked = linked.rows.has(item.idx) || linked.members.has(item.label);
          const pct = Math.min(100, Math.max(3, (Math.abs(item.value) / maxAbs) * 100));
          return (
            <div
              key={item.idx}
              className="av-genui-barlist__row"
              data-figure-picked={picked ? "true" : undefined}
              data-linked={isLinked ? "true" : undefined}
              onMouseEnter={() => linked.hoverRow(item.idx, item.label)}
              {...figureTarget(choice, item.idx)}
            >
              <span className="text-caption tabular-nums text-fg-tertiary">{rank + 1}</span>
              <div className="min-w-0">
                <div className="truncate text-body-compact text-fg">{item.label}</div>
                <div className="av-genui-barlist__track">
                  <div
                    className="av-genui-barlist__fill"
                    data-tone={item.value >= 0 ? "ok" : "danger"}
                    style={{ width: `${pct.toFixed(1)}%` }}
                  />
                </div>
              </div>
              <strong className="text-num tabular-nums text-fg">
                {cellText(result, deltaCol, item.raw, false, style)}
              </strong>
            </div>
          );
        })}
      </div>
      <ProvenanceNote provenance={prov} result={result} onOpenDataset={ctx.onOpenDataset} />
    </div>
  );
}

function GovernanceImpactCardView({ node, ctx }: { node: V2Node; ctx: V2RenderContext }) {
  const prov = ctx.provenance[node.id];
  const dsRef = node.dataset;
  const result = dsRef ? ctx.datasets[dsRef] : undefined;
  return (
    <div className="av-genui-card">
      <div className="flex items-center justify-between gap-2">
        <h4 className="m-0 text-title text-fg">{node.title ?? t("治理与口径核验")}</h4>
        <Badge tone={prov?.denominator_ok === false || prov?.truncated ? "warn" : "ok"} variant="soft" size="sm" dot>
          {prov?.denominator_ok === false ? t("需核验分母") : prov?.truncated ? t("结果已截断") : t("受治理边界通过")}
        </Badge>
      </div>
      {node.text ? <p className="m-0 text-body-compact text-fg-secondary">{node.text}</p> : null}
      {result?.rows?.length ? (
        <div className="text-caption text-fg-tertiary tabular-nums">
          {t("共 {{count}} 行", { count: result.row_count ?? result.rows.length })}
        </div>
      ) : null}
      <ProvenanceNote provenance={prov} result={result} onOpenDataset={ctx.onOpenDataset} />
    </div>
  );
}

// --- Whitelisted HITL Interactive Controls (14-17) -----------------------------------------------

function ChoicePickerView({ node, ctx }: { node: V2Node; ctx: V2RenderContext }) {
  const path = node.bind_path ?? `/choice/${node.id}`;
  const current = getPathValue(ctx.dataModel, path);
  const options = node.options ?? [];

  if (node.selection_mode === "multiple") {
    const selected = Array.isArray(current) ? current.map(String) : [];
    return (
      <div className="av-genui-card">
        {node.title ? <div className="text-caption-strong text-fg">{node.title}</div> : null}
        <div className="flex flex-wrap gap-2">
          {options.map((opt) => {
            const checked = selected.includes(opt.value);
            return (
              <Checkbox
                key={opt.value}
                size="sm"
                label={opt.label}
                checked={checked}
                onCheckedChange={(v) => {
                  const next = v ? [...selected, opt.value] : selected.filter((x) => x !== opt.value);
                  ctx.setDataValue(path, next);
                }}
              />
            );
          })}
        </div>
      </div>
    );
  }

  return (
    <div className="av-genui-card">
      {node.title ? <div className="text-caption-strong text-fg">{node.title}</div> : null}
      <Select
        size="sm"
        value={typeof current === "string" ? current : options[0]?.value}
        onValueChange={(v) => ctx.setDataValue(path, v)}
        options={options}
        placeholder={node.subtitle ?? t("请选择")}
      />
    </div>
  );
}

function DateRangePickerView({ node, ctx }: { node: V2Node; ctx: V2RenderContext }) {
  const path = node.bind_path ?? `/window/${node.id}`;
  const raw = getPathValue(ctx.dataModel, path) as { from?: string; to?: string; start?: string; end?: string } | undefined;
  const val: DateRangeValue | null =
    raw && (raw.from ?? raw.start) && (raw.to ?? raw.end)
      ? { from: String(raw.from ?? raw.start), to: String(raw.to ?? raw.end) }
      : null;

  return (
    <div className="av-genui-card">
      {node.title ? <div className="text-caption-strong text-fg">{node.title}</div> : null}
      <DateRange
        size="sm"
        value={val}
        onChange={(next) => ctx.setDataValue(path, next ? { start: next.from, end: next.to, from: next.from, to: next.to } : null)}
      />
    </div>
  );
}

function FilterBarV2View({ node, ctx }: { node: V2Node; ctx: V2RenderContext }) {
  const path = node.bind_path ?? `/filter/${node.id}`;
  const current = Array.isArray(getPathValue(ctx.dataModel, path))
    ? (getPathValue(ctx.dataModel, path) as string[])
    : [];
  const options = node.options ?? [];

  return (
    <div className="flex flex-wrap items-center gap-1.5 py-0.5">
      {node.title ? <span className="mr-1 text-caption text-fg-tertiary">{node.title}</span> : null}
      {options.map((opt) => {
        const active = current.includes(opt.value);
        return (
          <Button
            key={opt.value}
            size="xs"
            variant={active ? "primary" : "secondary"}
            onClick={() => {
              const next = active ? current.filter((x) => x !== opt.value) : [...current, opt.value];
              ctx.setDataValue(path, next);
            }}
          >
            {opt.label}
          </Button>
        );
      })}
    </div>
  );
}

function ActionBarView({ node, ctx }: { node: V2Node; ctx: V2RenderContext }) {
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const actions = node.actions ?? [];
  if (!actions.length || ctx.preview) return null;

  const fire = async (act: NonNullable<V2Node["actions"]>[number]) => {
    if (!ctx.onAction) return;
    setBusy(act.name);
    setError(null);
    try {
      await ctx.onAction({
        action: act.name,
        component_id: node.id,
        surface_id: ctx.surfaceId,
        payload: {
          ...(act.dataset ? { dataset_ref: act.dataset } : {}),
          ...(act.payload ?? {}),
          data_model: ctx.dataModel,
        },
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : t("操作失败"));
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2">
        {actions.map((act, i) => (
          <Button
            key={`${act.name}-${i}`}
            size="sm"
            variant={act.variant ?? "secondary"}
            loading={busy === act.name}
            disabled={busy !== null || !ctx.onAction}
            onClick={() => void fire(act)}
          >
            {act.label}
          </Button>
        ))}
      </div>
      {error ? <Notice tone="danger" variant="inline">{error}</Notice> : null}
    </div>
  );
}

// --- Dispatcher for all 17 avelis:ui:v2 components + lookup wrappers -----------------------------

export function renderV2Node(node: V2Node, ctx: V2RenderContext): ReactNode {
  if (ctx.lookupWidgets && Object.hasOwn(ctx.lookupWidgets, node.component)) {
    return ctx.lookupWidgets[node.component];
  }
  switch (node.component) {
    case "Grid":
      return <GridView node={node} ctx={ctx} />;
    case "Section":
      return <SectionView node={node} ctx={ctx} />;
    case "Tabs":
      return <TabsView node={node} ctx={ctx} />;
    case "Summary":
      return <SummaryView node={node} ctx={ctx} />;
    case "Callout":
      return <CalloutView node={node} />;
    case "Steps":
      return <StepsView node={node} />;
    case "KpiStrip":
      return <KpiStripView node={node} ctx={ctx} />;
    case "Chart":
      return <ChartV2View node={node} ctx={ctx} />;
    case "BarList":
      return <BarListView node={node} ctx={ctx} />;
    case "DataTable":
      return <DataTableView node={node} ctx={ctx} />;
    case "CompareMatrix":
      return <CompareMatrixView node={node} ctx={ctx} />;
    case "AttributionCard":
      return <AttributionCardView node={node} ctx={ctx} />;
    case "GovernanceImpactCard":
      return <GovernanceImpactCardView node={node} ctx={ctx} />;
    case "WhatIfSimulator":
      return (
        <WhatIfSimulatorView
          nodeId={node.id}
          title={node.title}
          subtitle={node.subtitle}
          text={node.text}
          datasetRef={node.dataset}
          result={node.dataset ? ctx.datasets[node.dataset] : undefined}
          provenance={ctx.provenance[node.id]}
          controlsSpec={node.whatif_controls}
          metricsSpec={node.whatif_metrics}
          projection={ctx.whatifProjections?.[node.id]}
          runId={ctx.runId}
          answerId={ctx.answerId}
          preview={ctx.preview}
          onOpenDataset={ctx.onOpenDataset}
        />
      );
    case "OperationView":
      return (
        <OperationView
          nodeId={node.id}
          title={node.title}
          subtitle={node.subtitle}
          datasetRef={node.dataset}
          result={node.dataset ? ctx.datasets[node.dataset] : undefined}
          provenance={ctx.provenance[node.id]}
          operation={node.operation}
          allowShare={ctx.operationCapabilities?.[node.id]?.allow_share ?? true}
          defaultMeasure={node.measure}
          defaultDimension={node.dimension}
          runId={ctx.runId}
          answerId={ctx.answerId}
          preview={ctx.preview}
          onOpenDataset={ctx.onOpenDataset}
        />
      );
    case "StatGrid":
      return (
        <StatGridView
          nodeId={node.id}
          title={node.title}
          subtitle={node.subtitle}
          datasetRef={node.dataset}
          result={node.dataset ? ctx.datasets[node.dataset] : undefined}
          provenance={ctx.provenance[node.id]}
          columnsFilter={node.columns_filter}
          rowIndex={node.row_index}
          tone={node.tone}
          streamed={ctx.streamed}
          runId={ctx.runId}
          answerId={ctx.answerId}
          onOpenDataset={ctx.onOpenDataset}
        />
      );
    case "KeyValue":
      return (
        <KeyValueView
          nodeId={node.id}
          title={node.title}
          subtitle={node.subtitle}
          datasetRef={node.dataset}
          result={node.dataset ? ctx.datasets[node.dataset] : undefined}
          provenance={ctx.provenance[node.id]}
          columnsFilter={node.columns_filter}
          rowIndex={node.row_index}
          limit={node.limit}
          runId={ctx.runId}
          answerId={ctx.answerId}
          onOpenDataset={ctx.onOpenDataset}
        />
      );
    case "ProgressList":
      return (
        <ProgressListView
          nodeId={node.id}
          title={node.title}
          subtitle={node.subtitle}
          datasetRef={node.dataset}
          result={node.dataset ? ctx.datasets[node.dataset] : undefined}
          provenance={ctx.provenance[node.id]}
          dimension={node.dimension}
          measure={node.measure}
          targetColumn={node.target_column}
          maxValue={node.max_value}
          limit={node.limit}
          order={node.order}
          runId={ctx.runId}
          answerId={ctx.answerId}
          onOpenDataset={ctx.onOpenDataset}
        />
      );
    case "Timeline":
      return (
        <TimelineView
          nodeId={node.id}
          title={node.title}
          subtitle={node.subtitle}
          datasetRef={node.dataset}
          result={node.dataset ? ctx.datasets[node.dataset] : undefined}
          provenance={ctx.provenance[node.id]}
          timeColumn={node.time_column}
          dimension={node.dimension}
          measure={node.measure}
          limit={node.limit}
          runId={ctx.runId}
          answerId={ctx.answerId}
          onOpenDataset={ctx.onOpenDataset}
        />
      );
    case "FormulaTree":
      return (
        <FormulaTreeView
          nodeId={node.id}
          title={node.title}
          subtitle={node.subtitle}
          datasetRef={node.dataset}
          result={node.dataset ? ctx.datasets[node.dataset] : undefined}
          provenance={ctx.provenance[node.id]}
          formulaNodes={node.formula_nodes}
          projection={ctx.formulaTrees?.[node.id]}
          runId={ctx.runId}
          answerId={ctx.answerId}
          onOpenDataset={ctx.onOpenDataset}
        />
      );
    case "CausalFlow":
      return (
        <CausalFlowView
          nodeId={node.id}
          title={node.title}
          subtitle={node.subtitle}
          datasetRef={node.dataset}
          result={node.dataset ? ctx.datasets[node.dataset] : undefined}
          provenance={ctx.provenance[node.id]}
          dimension={node.dimension}
          measure={node.measure}
          limit={node.limit}
          projection={ctx.causalFlows?.[node.id]}
          runId={ctx.runId}
          answerId={ctx.answerId}
          onOpenDataset={ctx.onOpenDataset}
        />
      );
    case "GovernedDiagram":
      return (
        <GovernedDiagramView
          nodeId={node.id}
          title={node.title}
          subtitle={node.subtitle}
          datasetRef={node.dataset}
          result={node.dataset ? ctx.datasets[node.dataset] : undefined}
          provenance={ctx.provenance[node.id]}
          diagramSpec={node.diagram_spec}
          projection={ctx.diagrams?.[node.id]}
          runId={ctx.runId}
          answerId={ctx.answerId}
          onOpenDataset={ctx.onOpenDataset}
        />
      );
    case "ChoicePicker":
      return <ChoicePickerView node={node} ctx={ctx} />;
    case "DateRangePicker":
      return <DateRangePickerView node={node} ctx={ctx} />;
    case "FilterBar":
      return <FilterBarV2View node={node} ctx={ctx} />;
    case "ActionBar":
      return <ActionBarView node={node} ctx={ctx} />;
    default:
      return null;
  }
}
