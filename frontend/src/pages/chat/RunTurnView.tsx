// 单轮对话视图（拆解自原 1420 行 AnalysisPage 的巨型 RunTurn）：
// - 用户消息气泡（上方回显引用来源芯片 + 划词引用 + 技能标签）
// - 助手头部 + ActivityBlock（Picus 单行活动条/折叠过程）+ 实时 ui_preview
// - 统一 EndNote（失败/停止/澄清，支持重试与编辑重发，消除重复代码块）
// - QuestionCard（澄清/确认）、SurfaceV2 / v1 ToolSurface、LookupAnswer、分析报告（双向 D# SourceChip、可勾选归因原因、待查明、结论依据、ReplyActions）
import { createContext, lazy, Suspense, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, useLocation, useNavigate } from "react-router";

import { errorText, useAction, useTimeZone, type Answer } from "../../api/hooks";
import { AnswerEvidenceBadges, AnswerFeedback, GroundingWarning, parseAnswerEvidence, SaveAsVqrButton } from "../../components/AnswerActions";
import { Insights, Narrative } from "../../components/AnswerInsights";
import { ChartPanel } from "../../components/charts/ChartPanel";
import { ErrorBoundary } from "../../components/ErrorBoundary";
import { FilterAlignmentNote } from "../../components/FilterAlignmentNote";
import { Icon } from "../../components/Icon";
import { LogoMark } from "../../components/Logo";
import { usePopover } from "../../components/overlay";
import { copyToClipboard, submitOnEnter } from "../../components/shortcuts";
import { formatSql } from "../../components/ui";
import { downloadText, toCsv } from "../../csv";
import { formatTime } from "../../format";
import {
  A2uiPlaceholder,
  isV2Messages,
  projectPanels,
  SurfaceV2,
  useCrossHighlight,
  useGenUiSelection,
  type PanelStepLike,
  type UiPreviewFrame,
} from "../../genui";
import { t, useLanguage } from "../../i18n";
import {
  clientActionUndoStore,
  clientToolLabel,
  describeClientAction,
  executeClientAction,
  isWhitelistedClientTool,
  requiresConfirmation,
  useAutoSyncClientTools,
  type ClientActionItem,
  type ClientActionStatus,
} from "../../layout/clientTools";
import { hostContextRegistry } from "../../layout/hostContext";
import { localizeNumberText } from "../../numbers";
import { Badge, Button, Checkbox, Disclosure, Notice, Switch, Textarea, Tooltip, cn } from "../../ui";
import { CandidatesPanel, SourcesPanel, type ProposalItem } from "../analysis/AnalysisInteractions";
import { ChartSpecSurface } from "../analysis/ChartSpecSurface";
import { EvidenceLink } from "../analysis/DatasetView";
import { useRunOverlay } from "../analysis/runStream";
import { AnswerBasis, AnswerIntentMeta, AnswerReadout, AnswerValue, BasisState, ResultTable } from "../ask/AnswerPrimitives";
import AnswerResultSurface from "../ask/AnswerResultSurface";
import { MemberDrill } from "../ask/MemberDrill";
import { columnLabel, type AskIntent, type AskResult } from "../ask/presentation";
import { GeneratedDashboardResult, type GeneratedDashboard } from "../dashboards/GenerateDashboard";
import { pinnableAnswer, PinToDashboardButton } from "../dashboards/PinToDashboard";
import { ActivityBlock } from "./ActivityBlock";
import { createChatRun, followupChatRun, formatModelName, submitClientActionResult, type ChatRun, type RunFigure, type WireSelection } from "./chatApi";
import { DatasetSourceChip } from "./DatasetSourceChip";
import { evidenceHighlight } from "./evidenceHighlight";
import { QuestionCard } from "./QuestionCard";
import { QuoteMessage } from "./QuoteMessage";
import { ReplyActions } from "./ReplyActions";

const DatasetSurface = lazy(() => import("../ask/DatasetSurface"));

type Dataset = NonNullable<ChatRun["datasets"]>[number];
type Segment = {
  kind: "text" | "value" | "count" | "label" | "window" | "error";
  text: string;
  ref?: string;
  path?: string;
  label?: string;
  precision?: number | null;
  raw?: string | string[];
  measure?: string;
  unit?: string;
  direction?: string;
  role?: string;
  source?: string;
  explore?: boolean;
  assumption?: boolean;
};
type FieldRecord = { parts?: unknown; text: string; segments?: Segment[]; status?: string };
type Claim = {
  type: string;
  text: string;
  segments?: Segment[];
  refs?: string[];
  premise?: string | null;
  validation?: string | null;
  details?: Record<string, FieldRecord>;
};
type Check = { index: number; status: string; notices?: string[]; missing_refs?: string[] };
type FieldCheck = { field: string; status: string; notices?: string[] };
type CauseView = {
  index: number;
  type?: string;
  label?: string | null;
  entity?: {
    metric_code?: string;
    dimension?: string;
    dimension_label?: string;
    member?: string;
    factor_metric_code?: string;
    evidence_id?: string;
  };
  direction?: string;
  contribution?: { text: string; segments?: Segment[] } | null;
  evidence?: string[];
  status: string;
};

const CAUSE_TYPE: Record<string, string> = {
  member: t("成员"),
  factor: t("因子"),
  calendar: t("日历"),
  governance: t("治理事件"),
};
const CONCLUSION: Record<string, string> = {
  ranked_reasons: t("有排序的原因"),
  offsetting: t("成员变化相互抵消"),
  no_material_change: t("没有实质变化"),
  insufficient_evidence: t("证据不足"),
};
const TYPE_LABEL: Record<string, string> = {
  fact: t("事实"),
  calc: t("计算"),
  inference: t("推断"),
  recommendation: t("建议"),
};
const FIELD_LABEL: Record<string, string> = {
  title: t("标题"),
  summary: t("摘要"),
  unexplained: t("未解释"),
  method: t("分析方法"),
};
const REPORT_STATUS: Record<string, [string, "ok" | "warn" | "danger"]> = {
  all_passed: [t("来源全部通过"), "ok"],
  with_inference: [t("来源通过 · 含推断"), "warn"],
  no_facts: [t("没有可核实的事实"), "warn"],
  failed: [t("有未通过的结论"), "danger"],
};
const SOURCE_LABEL: Record<string, string> = {
  governed: t("口径"),
  explore: t("探索"),
  calc: t("计算"),
  context: t("上下文"),
};
const MEASURE_LABEL: Record<string, string> = {
  level: t("水平值"),
  delta: t("差额"),
  ratio: t("比率"),
  rate_change: t("变化率"),
  share: t("占比"),
  count: t("计数"),
  unknown: t("量纲未知"),
};
const KIND_BADGE: Record<string, [string, "ok" | "warn" | "accent"]> = {
  governed: [t("受治理"), "ok"],
  calc: [t("计算"), "accent"],
  context: [t("上下文"), "accent"],
  explore: [t("探索"), "warn"],
  ungoverned: [t("未治理"), "warn"],
};

interface RunContextValue {
  runId: string;
  turnIndex: number;
  datasetsByRef: Map<string, Dataset>;
  onFocusDataset?: (refId: string) => void;
}

const RunTurnContext = createContext<RunContextValue>({
  runId: "",
  turnIndex: 1,
  datasetsByRef: new Map(),
});

function Segments({ segments, text }: { segments?: Segment[]; text?: string | null }) {
  const { runId, turnIndex, datasetsByRef, onFocusDataset } = useContext(RunTurnContext);
  const cross = useCrossHighlight();
  const language = useLanguage();
  if (!segments?.length) return <>{text}</>;
  return (
    <>
      {segments.map((s, i) => {
        if (s.kind === "text") return <span key={i}>{s.text}</span>;
        if (s.kind === "error") {
          return (
            <span key={i} className="av-num is-error" title={t("来源未通过")}>
              {s.text}
            </span>
          );
        }
        const raw = Array.isArray(s.raw) ? s.raw.join(" ~ ") : s.raw;
        const ds = s.ref ? datasetsByRef.get(s.ref) : undefined;
        const isEntityLabel = s.kind === "label" && Boolean(s.text?.trim());
        const entityMatched = isEntityLabel && cross.matchesEntity(s.text);
        const title = [
          s.label ?? s.path,
          t("原值 {{raw}}", { raw }),
          s.measure ? `${MEASURE_LABEL[s.measure] ?? s.measure}${s.unit ? `（${s.unit}）` : ""}` : "",
          s.precision != null ? t("{{precision}} 位小数", { precision: s.precision }) : "",
          s.direction ? t("方向 {{v1}}", { v1: s.direction === "up" ? t("上升") : t("下降") }) : "",
          s.explore
            ? s.source === "explore" && ds?.sql
              ? t("探索查询（未经口径审核）\nSQL：{{v1}}", { v1: ds.sql })
              : t("来源含探索查询（未经口径审核）")
            : "",
          s.assumption ? t("假设计算") : "",
          s.role === "proposal" ? t("建议目标（非观测值）") : "",
        ]
          .filter(Boolean)
          .join(" · ");
        const cls = [
          "av-num",
          s.kind === "label" ? "" : "font-code tabular-nums",
          s.role === "proposal" ? "is-proposal" : "",
          s.explore ? "is-explore" : "",
          entityMatched ? "rounded-xs bg-accent-subtle px-0.5 text-accent-text" : "",
        ]
          .filter(Boolean)
          .join(" ");
        return (
          <span key={i} className="inline-flex items-baseline gap-0.5">
            <span
              className={cls}
              title={title}
              onMouseEnter={isEntityLabel ? () => cross.setActiveEntity(s.text, s.ref && s.ref !== "window" ? s.ref : null) : undefined}
              onMouseLeave={isEntityLabel ? () => cross.clearHighlight() : undefined}
            >
              {s.kind === "value" ? localizeNumberText(s.text, s.unit, language) : s.text}
            </span>
            {s.ref && s.ref !== "window" ? (
              <span className="ml-0.5 inline-flex align-super">
                <DatasetSourceChip
                  runId={runId}
                  refId={s.ref}
                  dataset={ds}
                  turnIndex={turnIndex}
                  size="sm"
                  onFocusDataset={onFocusDataset}
                />
              </span>
            ) : null}
          </span>
        );
      })}
    </>
  );
}

function SelectionSourcePill({ item }: { item: WireSelection }) {
  const summary = [
    item.dataset_ref,
    item.label,
    item.rows?.length ? t("{{count}} 行", { count: item.rows.length }) : "",
    item.time_from && item.time_to ? `${item.time_from} ~ ${item.time_to}` : "",
    item.members?.length ? item.members.join("/") : "",
    item.quote ? `“${item.quote.slice(0, 48)}”` : "",
  ]
    .filter(Boolean)
    .join(" · ");
  return (
    <Tooltip content={summary}>
      <span className="inline-flex max-w-full items-center gap-1 rounded-sm border border-line-subtle bg-raised px-2 py-0.5 text-caption text-fg-secondary">
        <Icon name="source" small className="shrink-0 text-accent-text" />
        <span className="truncate">{summary}</span>
      </span>
    </Tooltip>
  );
}

function withEvidence(items: ProposalItem[], pending: unknown): ProposalItem[] {
  const list = (pending as { items?: unknown } | null | undefined)?.items;
  if (!Array.isArray(list)) return items;
  const byId = new Map<string, ProposalItem["evidence"]>();
  for (const entry of list) {
    const e = entry as { id?: unknown; evidence?: unknown };
    if (typeof e.id === "string" && Array.isArray(e.evidence)) {
      byId.set(e.id, e.evidence as ProposalItem["evidence"]);
    }
  }
  return items.map((item) => (byId.has(item.id) ? { ...item, evidence: byId.get(item.id) } : item));
}

function toolLayouts(run: ChatRun) {
  const steps = run.steps ?? [];
  const stepBySeq = new Map(steps.map((s) => [s.seq, s]));
  const projected = projectPanels(steps as unknown as PanelStepLike[]);
  return projected.flatMap((panel) => {
    const step = stepBySeq.get(panel.stepSeq);
    if (!step) return [];
    const primaryRef = step.dataset ?? panel.datasets[0];
    const d = primaryRef
      ? run.datasets?.find((dataset) => dataset.ref === primaryRef && !dataset.restricted)
      : undefined;
    const v2 = isV2Messages(panel.messages);
    if (!d && !v2) return [];
    return [{ key: panel.key, panelId: panel.panelId, dataset: d, step, messages: panel.messages, v2 }];
  });
}

type ToolLayout = ReturnType<typeof toolLayouts>[number];

function toolPin(runId: string, layout: ToolLayout) {
  const type = layout.step.output?.pinnable_source;
  if ((type !== "dataset" && type !== "explore") || !layout.dataset) return null;
  return (
    <PinToDashboardButton
      source={{ type, run_id: runId, dataset_seq: layout.dataset.seq }}
      showUiStep={layout.step.seq}
      defaultTitle={layout.dataset.title}
      defaultKind="chart"
    />
  );
}

function toDatasetRecord(run: ChatRun): Record<string, AskResult> {
  const map: Record<string, AskResult> = {};
  for (const d of run.datasets ?? []) {
    if (d.restricted) continue;
    map[d.ref] = { ...d, truncated: d.truncated || d.row_count > d.rows.length } as AskResult;
  }
  if (run.answer?.result) {
    map[`answer:${run.answer.id}`] = run.answer.result as AskResult;
  }
  return map;
}

function ToolSurface({
  run,
  layout,
  datasetMap,
  lookupWidgets,
  fallback,
  onFocusDataset,
}: {
  run: ChatRun;
  layout: ToolLayout;
  datasetMap: Record<string, AskResult>;
  lookupWidgets?: Record<string, ReactNode>;
  fallback?: ReactNode;
  onFocusDataset?: (refId: string) => void;
}) {
  const { dataset: d, step, messages, v2 } = layout;

  if (v2) {
    return (
      <section className="av-tool-surface my-2" aria-label={lookupWidgets ? t("结果") : d?.title ?? t("交互视图")}>
        <ErrorBoundary resetKey={step.seq} fallback={fallback}>
          <SurfaceV2
            messages={messages}
            datasets={datasetMap}
            runId={run.id}
            answerId={typeof d?.answer_id === "string" ? d.answer_id : run.answer?.id}
            surfaceId={layout.panelId ? `analysis-panel-${layout.panelId}` : `analysis-ui-v2-${step.seq}`}
            lookupWidgets={lookupWidgets}
            onOpenDataset={(ref) => {
              evidenceHighlight.focusDataset(run.id, ref);
              onFocusDataset?.(ref);
            }}
            fallback={fallback}
          />
        </ErrorBoundary>
      </section>
    );
  }

  if (!d) return null;
  const result = { ...d, truncated: d.truncated || d.row_count > d.rows.length } as AskResult;
  const fallbackView =
    fallback ?? (
      <ResultTable
        result={result}
        dimensions={d.columns.filter((c) => ["dimension", "time"].includes(d.column_roles?.[c]?.role ?? ""))}
      />
    );
  const [sourceLabel, tone] = KIND_BADGE[d.kind] ?? [d.kind, "accent"];
  const provenance = (
    <div className="flex flex-wrap items-center gap-1.5">
      <Badge tone={tone} size="sm">{sourceLabel}</Badge>
      {step.output?.preview === true ? <Badge tone="warn" size="sm">{t("取值样本")}</Badge> : null}
      <DatasetSourceChip runId={run.id} refId={d.ref} dataset={d} onFocusDataset={onFocusDataset} />
      {result.truncated ? <span className="text-caption text-fg-tertiary">{t("已显示的行")} · {d.rows.length}</span> : null}
    </div>
  );
  const widgets = lookupWidgets && { ...lookupWidgets, LookupMeta: <>{provenance}{lookupWidgets.LookupMeta}</> };
  const drill =
    d.kind === "governed" && typeof d.answer_id === "string" && !d.inputs?.length && !step.output?.preview
      ? { answer_id: d.answer_id, run_id: run.id, step_seq: step.seq }
      : undefined;

  return (
    <section className="av-tool-surface rounded-lg border border-line-subtle bg-surface p-3.5" aria-label={lookupWidgets ? t("结果") : d.title}>
      <MemberDrill source={drill} result={result}>
        {lookupWidgets ? null : (
          <header className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <h3 className="m-0 text-title text-fg">{d.title}</h3>
            <div className="flex items-center gap-2">
              {provenance}
              {toolPin(run.id, layout)}
            </div>
          </header>
        )}
        <ErrorBoundary resetKey={step.seq} fallback={fallbackView}>
          <Suspense fallback={lookupWidgets ? null : fallbackView}>
            <DatasetSurface
              result={result}
              title={d.title}
              surfaceId={`analysis-ui-${step.seq}`}
              messages={messages}
              widgets={widgets}
              requiredComponent={lookupWidgets ? "LookupActions" : undefined}
              fallback={fallbackView}
            />
          </Suspense>
        </ErrorBoundary>
      </MemberDrill>
    </section>
  );
}

function figureInLayout(figure: RunFigure, layouts: ToolLayout[]) {
  return layouts.find(({ dataset, step }) => {
    if (!dataset || dataset.ref !== figure.ref || !Array.isArray(step.args?.components)) return false;
    const kpi = figure.chart.kind === "kpi";
    if (!step.args.components.includes(kpi ? "kpi" : "chart")) return false;
    const selected = dataset.charts?.find((chart) =>
      kpi ? chart.kind === "kpi" : step.args?.chart_kind ? chart.kind === step.args.chart_kind : chart.kind !== "kpi",
    );
    return (
      selected &&
      JSON.stringify({ ...selected, title: undefined, reason: undefined }) ===
        JSON.stringify({ ...figure.chart, title: undefined, reason: undefined })
    );
  });
}

/** 报告插图：保留 A2UI analysis catalog 渲染与表格切换，同时支持双向 D# SourceChip 与证据栏链接。 */
function FiguresSection({
  run,
  figures,
  layouts,
  datasetsByRef,
  onFocusDataset,
}: {
  run: ChatRun;
  figures: RunFigure[];
  layouts: ToolLayout[];
  datasetsByRef: Map<string, Dataset>;
  onFocusDataset?: (refId: string) => void;
}) {
  const items = figures.map((f) => {
    const ds = datasetsByRef.get(f.ref);
    const layout = figureInLayout(f, layouts);
    const title = f.chart.title ?? f.title;
    if (layout) {
      return title && title !== layout.dataset?.title ? (
        <p className="m-0 flex items-center gap-1.5 text-caption text-fg-tertiary" key={f.ref}>
          <span>{title}</span>
          <DatasetSourceChip runId={run.id} refId={f.ref} dataset={ds} onFocusDataset={onFocusDataset} />
        </p>
      ) : null;
    }

    return (
      <figure
        key={f.ref}
        className="av-figure m-0 rounded-lg border border-line-subtle bg-surface p-3.5"
      >
        {!f.chart.title && f.title ? <h3 className="m-0 mb-2 truncate text-title text-fg">{f.title}</h3> : null}
        <ChartSpecSurface charts={[f.chart]} title={title ?? f.ref} surfaceId={`figure-${run.id}-${f.ref}`} />
        <figcaption className="mt-2 flex items-center gap-2 text-caption text-fg-tertiary">
          <EvidenceLink runId={run.id} refId={f.ref} />
          <DatasetSourceChip runId={run.id} refId={f.ref} dataset={ds} onFocusDataset={onFocusDataset} />
          <span className="ml-auto text-micro text-fg-tertiary">{t("拖拽框选区间引用")}</span>
        </figcaption>
      </figure>
    );
  });

  if (!items.some(Boolean)) return null;
  return (
    <section className="av-figures flex flex-col gap-3" aria-label={t("图表")}>
      {items}
    </section>
  );
}

/** 可勾选归因原因排序：勾选一个或多个原因后点击“深挖所选”自动写入 SelectionContext 并聚焦输入框。 */
function CausesSection({
  runId,
  causes,
  conclusion,
  checks,
  notices,
  datasetsByRef,
  onFocusDataset,
  onFocusComposer,
}: {
  runId: string;
  causes?: CauseView[];
  conclusion?: string;
  checks?: Map<number, Check>;
  notices?: string[];
  datasetsByRef: Map<string, Dataset>;
  onFocusDataset?: (refId: string) => void;
  onFocusComposer?: () => void;
}) {
  const selection = useGenUiSelection();
  const cross = useCrossHighlight();
  const [picked, setPicked] = useState<Set<number>>(() => new Set());

  if (!conclusion && !causes?.length && !notices?.length) return null;

  const toggleCause = (idx: number) => {
    setPicked((prev) => {
      const next = new Set(prev);
      if (next.has(idx)) next.delete(idx);
      else next.add(idx);
      return next;
    });
  };

  const digSelected = () => {
    if (!causes?.length || !picked.size) return;
    for (const c of causes) {
      if (!picked.has(c.index)) continue;
      const e = c.entity ?? {};
      const entity = e.member
        ? `${e.dimension_label ?? e.dimension ?? ""} · ${c.label ?? e.member}`
        : c.label ?? e.factor_metric_code ?? e.evidence_id ?? (c.type === "calendar" ? t("日历因素") : t("未标注实体"));
      selection.addSelection({
        id: `cause:${runId}:${c.index}`,
        run_id: runId,
        dataset_ref: c.evidence?.[0],
        kind: "cause",
        label: entity,
        detail: c.contribution?.text ?? (CAUSE_TYPE[c.type ?? ""] ?? c.type),
      });
    }
    setPicked(new Set());
    onFocusComposer?.();
  };

  return (
    <section className="flex flex-col gap-2" aria-label={t("原因排序")}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <h2 className="m-0 text-title text-fg">{t("原因排序")}</h2>
          {conclusion && conclusion !== "ranked_reasons" ? (
            <Badge tone="warn" size="sm">{CONCLUSION[conclusion] ?? conclusion}</Badge>
          ) : null}
        </div>
        {selection.enabled && picked.size > 0 ? (
          <Button size="xs" variant="secondary" onClick={digSelected}>
            <Icon name="target" small />
            {t("深挖所选 ({{count}})", { count: picked.size })}
          </Button>
        ) : null}
      </div>

      {notices?.length ? (
        <Notice tone="warn">{t("结论类型没有通过核验：")}{notices.join(t("；"))}</Notice>
      ) : null}

      {causes?.length ? (
        <ol className="m-0 flex list-none flex-col divide-y divide-line-subtle rounded-lg border border-line-subtle bg-surface p-0">
          {causes.map((c, n) => {
            const e = c.entity ?? {};
            const entity = e.member
              ? `${e.dimension_label ?? e.dimension ?? ""} · ${c.label ?? e.member}`
              : c.label ?? e.factor_metric_code ?? e.evidence_id ?? (c.type === "calendar" ? t("日历因素") : t("未标注实体"));
            const isPicked = picked.has(c.index);
            const matchKey = e.member ?? c.label ?? e.factor_metric_code ?? null;
            const crossMatched = Boolean(matchKey && cross.matchesEntity(matchKey));
            return (
              <li
                key={c.index}
                onMouseEnter={matchKey ? () => cross.setActiveEntity(matchKey, c.evidence?.[0] ?? null) : undefined}
                onMouseLeave={matchKey ? () => cross.clearHighlight() : undefined}
                className={cn(
                  "flex flex-wrap items-center gap-2.5 px-3 py-2.5 transition-colors",
                  isPicked && "bg-accent-subtle/50",
                  !isPicked && crossMatched && "bg-accent-subtle/35",
                  c.status === "unverified" && "bg-danger-subtle/30",
                )}
              >
                {selection.enabled ? (
                  <Checkbox
                    size="sm"
                    checked={isPicked}
                    aria-label={t("选择原因：{{entity}}", { entity })}
                    onCheckedChange={() => toggleCause(c.index)}
                  />
                ) : null}
                <span
                  className={cn(
                    "inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full font-code text-mono-micro tabular-nums",
                    n === 0 ? "bg-accent-solid text-on-accent" : "bg-raised text-fg-secondary",
                  )}
                >
                  {n + 1}
                </span>
                <div className="flex min-w-0 flex-1 flex-col">
                  <span className="truncate text-body-compact-strong text-fg">{entity}</span>
                  <span className="text-caption text-fg-tertiary">
                    {CAUSE_TYPE[c.type ?? ""] ?? c.type ?? t("原因")}
                    {n === 0 ? t(" · 首要原因") : ""}
                  </span>
                  {c.status === "unverified"
                    ? (checks?.get(c.index)?.notices ?? []).map((p, j) => (
                        <span key={j} className="text-caption text-danger">{p}</span>
                      ))
                    : null}
                </div>
                <span
                  className={cn(
                    "font-code text-num tabular-nums",
                    c.direction === "up" ? "text-ok" : c.direction === "down" ? "text-danger" : "text-fg-secondary",
                  )}
                >
                  {c.direction === "up" ? "↑" : c.direction === "down" ? "↓" : ""}
                </span>
                <span className="font-code text-num tabular-nums text-fg">
                  {c.contribution ? <Segments segments={c.contribution.segments} text={c.contribution.text} /> : null}
                </span>
                <span className="flex shrink-0 flex-wrap items-center gap-1">
                  {(c.evidence ?? []).map((ref) => (
                    <DatasetSourceChip
                      key={ref}
                      runId={runId}
                      refId={ref}
                      dataset={datasetsByRef.get(ref)}
                      onFocusDataset={onFocusDataset}
                    />
                  ))}
                </span>
              </li>
            );
          })}
        </ol>
      ) : (
        <p className="m-0 text-caption text-fg-tertiary">
          {conclusion === "no_material_change"
            ? t("两期相比没有实质变化，不给出原因")
            : t("证据不足，不给出原因排序")}
        </p>
      )}
    </section>
  );
}

const DEGENERATE_NEXT_STEP = /^(?:全部|all|none|无|暂无|n\/a|na|-|—|\.+)$/i;

/** 待查明下一步卡片：支持“继续分析”一键发送，也支持“填入输入框”编辑后再发。 */
function NextStepsCard({
  text,
  unverified,
  onSend,
  onPrefill,
}: {
  text?: string;
  unverified: number;
  onSend?: (prompt: string) => void;
  onPrefill?: (prompt: string) => void;
}) {
  const items = (text ?? "")
    .split(/[；;]\s*/)
    .map((s) => s.trim().replace(/[。.]$/, "").trim())
    .filter((s) => Boolean(s) && s.length >= 2 && !DEGENERATE_NEXT_STEP.test(s));
  if (unverified) {
    items.push(t("有 {{count}} 条事实或计算未通过来源校验，需要重新核对", { count: unverified }));
  }
  if (!items.length) return null;

  return (
    <section className="rounded-lg border border-warn/40 bg-warn-subtle/40 p-3.5" aria-label={t("待查明")}>
      <div className="mb-2 flex items-center gap-1.5 text-body-compact-strong text-fg">
        <Icon name="search" small className="text-warn" />
        <span>{t("待查明 · 可继续分析")}</span>
      </div>
      <ul className="m-0 flex list-none flex-col gap-2 p-0">
        {items.map((item) => {
          const prompt = t("继续分析：{{item}}", { item });
          return (
            <li key={item} className="flex flex-wrap items-center justify-between gap-2 text-body-compact text-fg">
              <span className="min-w-0 flex-1">{item}</span>
              <div className="flex shrink-0 items-center gap-1.5">
                {onPrefill ? (
                  <Button size="xs" variant="ghost" onClick={() => onPrefill(prompt)}>
                    <Icon name="edit" small />
                    {t("编辑")}
                  </Button>
                ) : null}
                <Button size="xs" variant="secondary" disabled={!onSend} onClick={() => onSend?.(prompt)}>
                  {t("继续分析")}
                </Button>
              </div>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

/** 失败 / 停止 / 澄清统一收口块（合并原 AnalysisPage 重复的两段重试与编辑重发逻辑）。 */
function EndNoteBlock({
  run,
  onNavigateRun,
}: {
  run: ChatRun;
  onNavigateRun: (nextRunId: string) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(run.question);
  const [err, setErr] = useState<string | null>(null);

  const resendWithQuestion = (questionText: string) => {
    const mc = run.model_choice;
    const common = {
      confirmation_mode: (run.confirmation_mode as "auto" | "always" | undefined) ?? "auto",
      skills: run.skills ?? undefined,
      ...(mc ? { model: { provider_id: mc.provider_id, model_id: mc.model_id } } : {}),
      ...(run.reasoning_effort ?? mc?.reasoning_effort
        ? { reasoning_effort: run.reasoning_effort ?? mc?.reasoning_effort }
        : {}),
    };
    if (run.deliverable === "dashboard") {
      return createChatRun({
        question: questionText,
        deliverable: "dashboard",
        dashboard: (run.deliverable_options as Record<string, unknown> | undefined) ?? undefined,
        ...common,
      });
    }
    if (run.parent_run_id) {
      return followupChatRun(run.parent_run_id, { text: questionText, ...common });
    }
    return createChatRun({
      question: questionText,
      window:
        run.window && Object.keys(run.window).length
          ? (run.window as Record<string, unknown>)
          : undefined,
      ...common,
    });
  };

  const retrySame = useAction(() => resendWithQuestion(run.question), [
    "analysis-runs",
    "analysis-conversations",
    "analysis-conversation",
  ]);

  const resendEdited = useAction(resendWithQuestion, [
    "analysis-runs",
    "analysis-conversations",
    "analysis-conversation",
  ]);

  const report = (run.report ?? {}) as { summary?: string };
  if (run.status !== "failed" && run.status !== "stopped" && run.status !== "clarify") return null;

  const isFailed = run.status === "failed";
  const isClarify = run.status === "clarify";
  const busy = retrySame.isPending || resendEdited.isPending;

  return (
    <div className="flex flex-col gap-2">
      <Notice
        tone={isFailed ? "danger" : "info"}
        actions={
          !isClarify ? (
            <div className="flex items-center gap-1.5">
              <Button
                size="xs"
                variant="primary"
                loading={retrySame.isPending}
                disabled={busy}
                onClick={() => {
                  setErr(null);
                  retrySame.mutate(undefined, {
                    onSuccess: (next) => onNavigateRun(next.id),
                    onError: (e) => setErr(errorText(e)),
                  });
                }}
              >
                <Icon name="refresh" small />
                {t("重试")}
              </Button>
              <Button
                size="xs"
                variant="secondary"
                disabled={busy}
                onClick={() => {
                  setDraft(run.question);
                  setEditing((v) => !v);
                }}
              >
                <Icon name="edit" small />
                {t("编辑重发")}
              </Button>
            </div>
          ) : undefined
        }
      >
        {isFailed
          ? `${t("分析失败：")}${run.error || t("未知错误")}`
          : isClarify
            ? `${t("需要澄清：")}${report.summary ?? ""}`
            : t("已停止，下面是停止前已经得到的部分结果")}
      </Notice>

      {err ? <Notice tone="danger">{err}</Notice> : null}

      {editing ? (
        <form
          className="flex flex-col gap-2 rounded-lg border border-line bg-surface p-3"
          onSubmit={(e) => {
            e.preventDefault();
            const q = draft.trim();
            if (!q || busy) return;
            setErr(null);
            resendEdited.mutate(q, {
              onSuccess: (next) => {
                setEditing(false);
                onNavigateRun(next.id);
              },
              onError: (e) => setErr(errorText(e)),
            });
          }}
        >
          <Textarea
            id={`retry-${run.id}`}
            rows={2}
            maxLength={2000}
            value={draft}
            autoFocus
            aria-label={t("修改问题")}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (submitOnEnter(e, "enter")) {
                e.preventDefault();
                e.currentTarget.form?.requestSubmit();
              }
            }}
          />
          <div className="flex justify-end gap-2">
            <Button size="xs" variant="ghost" disabled={busy} onClick={() => setEditing(false)}>
              {t("取消")}
            </Button>
            <Button size="xs" variant="primary" type="submit" loading={resendEdited.isPending} disabled={!draft.trim()}>
              <Icon name="send" small />
              {t("重发")}
            </Button>
          </div>
        </form>
      ) : null}
    </div>
  );
}

function deepenQuestion(a: Answer, result: AskResult, dimensions: string[]): string {
  const head = (a.message ?? "").split("：")[0].trim();
  const dims = dimensions.length
    ? t("，按 {{dims}}", { dims: dimensions.map((c) => columnLabel(result, c)).join("、") })
    : "";
  return head ? `${a.question}（${head}${dims}）` : a.question;
}

function LookupAnswerSection({
  a,
  run,
  layout,
  datasetMap,
  onContinue,
  onNavigateRun,
  onFocusDataset,
}: {
  a: Answer;
  run: ChatRun;
  layout?: ToolLayout;
  datasetMap: Record<string, AskResult>;
  onContinue?: (text: string) => void;
  onNavigateRun: (nextRunId: string) => void;
  onFocusDataset?: (refId: string) => void;
}) {
  const result = (a.result ?? {}) as AskResult;
  const intent = (a.intent ?? {}) as AskIntent;
  const single = result.rows?.length === 1 && result.columns?.length === 1;
  const [copiedSql, setCopiedSql] = useState(false);
  const [deepenError, setDeepenError] = useState<string | null>(null);
  const copyTimer = useRef<number | null>(null);
  useEffect(() => () => { if (copyTimer.current !== null) window.clearTimeout(copyTimer.current); }, []);
  const { open: exportOpen, setOpen: setExportOpen, ref: exportRef, triggerRef: exportTriggerRef, menuRef: exportMenuRef, onTriggerKeyDown: onExportTriggerKeyDown, onMenuKeyDown: onExportMenuKeyDown } = usePopover();

  const deepen = useAction(() => {
    const question = deepenQuestion(a, result, intent.group_by ?? []);
    const mc = run.model_choice;
    return createChatRun({
      question,
      window:
        run.window && Object.keys(run.window).length ? (run.window as Record<string, unknown>) : undefined,
      confirmation_mode: (run.confirmation_mode as "auto" | "always" | undefined) ?? "auto",
      skills: run.skills ?? undefined,
      ...(mc ? { model: { provider_id: mc.provider_id, model_id: mc.model_id }, reasoning_effort: mc.reasoning_effort } : {}),
    });
  }, ["analysis-runs"]);

  const exportCsv = () => {
    const cols = result.columns?.length ? result.columns : ["question", "message"];
    const rows = result.rows?.length ? result.rows : [[a.question, a.message]];
    downloadText(toCsv([cols, ...rows]), "text/csv;charset=utf-8", `lookup-${a.id}.csv`);
  };

  const exportMd = () => {
    const cols = result.columns ?? [];
    const rows = result.rows ?? [];
    const parts = [`# ${a.question}`, "", a.message || ""];
    if (a.explanation) parts.push("", a.explanation);
    if (cols.length && rows.length) {
      parts.push(
        "",
        `| ${cols.map((c) => String(c).replace(/\|/g, "\\|")).join(" | ")} |`,
        `| ${cols.map(() => "---").join(" | ")} |`,
        ...rows.map((r) => `| ${r.map((v) => String(v ?? "").replace(/\|/g, "\\|")).join(" | ")} |`),
      );
    }
    if (a.sql) parts.push("", "```sql", formatSql(a.sql), "```");
    downloadText(parts.join("\n"), "text/markdown;charset=utf-8", `lookup-${a.id}.md`);
  };

  const exportJson = () => {
    downloadText(
      JSON.stringify(
        { id: a.id, question: a.question, message: a.message, explanation: a.explanation, sql: a.sql, result: a.result },
        null,
        2,
      ),
      "application/json;charset=utf-8",
      `lookup-${a.id}.json`,
    );
  };

  const copySql = async () => {
    if (!a.sql) return;
    if (await copyToClipboard(formatSql(a.sql))) {
      setCopiedSql(true);
      if (copyTimer.current !== null) window.clearTimeout(copyTimer.current);
      copyTimer.current = window.setTimeout(() => setCopiedSql(false), 1800);
    }
  };

  const { vqrRefs, grounding } = parseAnswerEvidence(a);
  const showModelNarrative = Boolean(a.explanation && a.explanation_source === "model");
  const narrative = showModelNarrative ? (
    <Narrative text={a.explanation!} onPick={(text) => onContinue?.(text)} disabled={!onContinue} grounding={grounding} />
  ) : grounding?.ok === false ? (
    <GroundingWarning grounding={grounding} />
  ) : null;

  const insights = !single && result.insights?.length ? <Insights result={result} /> : null;
  const table = <ResultTable result={result} dimensions={intent.group_by ?? []} />;
  const chart = result.rows?.length ? (
    <ChartPanel charts={result.charts ?? []} title={a.message ?? a.question}>
      {table}
    </ChartPanel>
  ) : null;

  const actions = (
    <div className="av-actions av-lookup__actions flex flex-wrap items-center gap-2">
      {a.sql ? (
        <Button size="xs" variant="secondary" onClick={() => void copySql()}>
          <Icon name={copiedSql ? "check" : "copy"} small />
          {copiedSql ? t("已复制") : t("复制 SQL")}
        </Button>
      ) : null}
      <span className="av-analysis__menu" ref={exportRef}>
        <Button
          ref={exportTriggerRef}
          size="xs"
          variant="secondary"
          aria-haspopup="menu"
          aria-expanded={exportOpen}
          onClick={() => setExportOpen(!exportOpen)}
          onKeyDown={onExportTriggerKeyDown}
        >
          <Icon name="download" small />
          {t("导出")}
          <Icon name="chevron" small />
        </Button>
        {exportOpen ? (
          <div ref={exportMenuRef} className="av-menu" role="menu" tabIndex={-1} onKeyDown={onExportMenuKeyDown}>
            <button type="button" role="menuitem" className="av-menu__item" onClick={() => { setExportOpen(false); exportCsv(); }}>CSV</button>
            <button type="button" role="menuitem" className="av-menu__item" onClick={() => { setExportOpen(false); exportMd(); }}>Markdown</button>
            <button type="button" role="menuitem" className="av-menu__item" onClick={() => { setExportOpen(false); exportJson(); }}>JSON</button>
          </div>
        ) : null}
      </span>
      {a.status === "answered" ? (
        <Button
          size="xs"
          variant="primary"
          loading={deepen.isPending}
          onClick={() => {
            setDeepenError(null);
            deepen.mutate(undefined, {
              onSuccess: (next) => onNavigateRun(next.id),
              onError: (e) => setDeepenError(errorText(e)),
            });
          }}
        >
          <Icon name="analysis" small />
          {t("深入分析")}
        </Button>
      ) : null}
    </div>
  );

  const fallback = (
    <div className="flex flex-col gap-3">
      <AnswerReadout a={a} />
      <AnswerIntentMeta a={a} />
      {actions}
      {insights}
      {narrative}
      {!single ? <div className="chat-figure-wide">{chart}</div> : null}
    </div>
  );

  const notices = (
    <>
      {a.recheck_status === "needs_recheck" ? (
        <Notice tone="warn">{t("所用口径因上游变化待复核，下面的数值按当时的口径计算")}</Notice>
      ) : null}
      {deepenError ? <Notice tone="danger">{deepenError}</Notice> : null}
      {a.cache_hit || vqrRefs.length ? (
        <div className="flex flex-wrap items-center gap-1.5">
          <AnswerEvidenceBadges a={a} />
        </div>
      ) : null}
    </>
  );

  const feedback = (pin: ReactNode) => (
    <div className="flex flex-wrap items-center gap-2">
      <AnswerFeedback answer={a} />
      <SaveAsVqrButton answer={a} runId={run.id} />
      {pin}
    </div>
  );

  const original = (
    <div className="flex flex-col gap-3">
      {notices}
      <AnswerResultSurface a={a} actions={actions} narrative={narrative} fallback={fallback} />
      {feedback(
        layout
          ? toolPin(run.id, layout)
          : pinnableAnswer(a) ? (
              <PinToDashboardButton
                source={{ type: "answer", answer_id: a.id }}
                defaultTitle={a.question}
                defaultKind={result.rows?.length === 1 ? "kpi" : "chart"}
              />
            ) : null,
      )}
    </div>
  );

  if (layout) {
    const selected = layout.step.args?.components;
    const hasDataView = Array.isArray(selected) && selected.some((name) => ["table", "chart", "kpi"].includes(name));
    const showTotal = !hasDataView && !result.truncated && result.insights?.[0]?.kind === "total";
    return (
      <ToolSurface
        run={run}
        layout={layout}
        datasetMap={datasetMap}
        fallback={original}
        onFocusDataset={onFocusDataset}
        lookupWidgets={{
          LookupMeta: (
            <>
              {notices}
              <AnswerIntentMeta a={a} />
              {showTotal ? <AnswerValue a={a} /> : null}
            </>
          ),
          LookupNarrative: showModelNarrative ? (
            <Narrative compact text={a.explanation!} onPick={(text) => onContinue?.(text)} disabled={!onContinue} grounding={grounding} />
          ) : (
            narrative
          ),
          LookupEvidence: <AnswerBasis a={a} />,
          LookupActions: (
            <>
              {actions}
              {feedback(toolPin(run.id, layout))}
            </>
          ),
        }}
      />
    );
  }

  return <section aria-label={t("结果")}>{original}</section>;
}

function collectClientActions(
  run: ChatRun,
  liveActions?: ReadonlyArray<{
    action_id: string;
    tool: string;
    args: Record<string, unknown>;
    read_only: boolean;
    requires_confirmation: boolean;
    title: string;
    reason?: string;
    step_seq?: number;
    status?: ClientActionStatus;
  }>,
): ClientActionItem[] {
  const byId = new Map<string, ClientActionItem>();
  const terminalStatus = new Map<string, ClientActionStatus>();

  for (const step of run.steps ?? []) {
    if (step.tool === "client_action_result" && step.output && typeof step.output === "object") {
      const aid = typeof step.output.action_id === "string" ? step.output.action_id : "";
      const st = step.output.status;
      if (aid && (st === "applied" || st === "rejected" || st === "undone" || st === "failed")) {
        terminalStatus.set(aid, st);
      }
      continue;
    }
    if (step.tool === "propose_ui_action" && step.status === "ok" && step.output && typeof step.output === "object") {
      const raw = step.output.client_action as Record<string, unknown> | undefined;
      if (!raw || typeof raw !== "object") continue;
      const aid = typeof raw.action_id === "string" ? raw.action_id : "";
      const tool = typeof raw.tool === "string" ? raw.tool : "";
      if (!aid || !isWhitelistedClientTool(tool)) continue;
      byId.set(aid, {
        action_id: aid,
        tool,
        args: raw.args && typeof raw.args === "object" ? (raw.args as Record<string, unknown>) : {},
        read_only: !requiresConfirmation(tool),
        requires_confirmation: requiresConfirmation(tool),
        title: typeof raw.title === "string" ? raw.title : clientToolLabel(tool),
        reason: typeof raw.reason === "string" ? raw.reason : undefined,
        step_seq: step.seq,
        status: "pending",
      });
    }
  }

  for (const item of liveActions ?? []) {
    if (!item.action_id || !isWhitelistedClientTool(item.tool)) continue;
    if (!byId.has(item.action_id)) {
      byId.set(item.action_id, {
        action_id: item.action_id,
        tool: item.tool,
        args: item.args,
        read_only: !requiresConfirmation(item.tool),
        requires_confirmation: requiresConfirmation(item.tool),
        title: item.title || clientToolLabel(item.tool),
        reason: item.reason,
        step_seq: item.step_seq,
        status: item.status ?? "pending",
      });
    }
  }

  return [...byId.values()].map((item) => ({
    ...item,
    status: terminalStatus.get(item.action_id) ?? item.status ?? "pending",
  }));
}

function ClientActionCard({
  runId,
  action,
  live,
}: {
  runId: string;
  action: ClientActionItem;
  live: boolean;
}) {
  const navigate = useNavigate();
  const location = useLocation();
  const [autoSync, setAutoSync] = useAutoSyncClientTools();
  const [localStatus, setLocalStatus] = useState<ClientActionStatus>(action.status ?? "pending");
  const [feedback, setFeedback] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const undoFnRef = useRef<(() => void) | null>(null);
  const autoAppliedRef = useRef(false);

  const needsConfirm = requiresConfirmation(action.tool);
  const effectiveStatus = action.status && action.status !== "pending" ? action.status : localStatus;
  const detail = describeClientAction(action);

  const runAction = useCallback(
    async (confirmed: boolean) => {
      if (busy) return;
      setBusy(true);
      setFeedback(null);
      const outcome = executeClientAction(action, {
        navigate: (to) => navigate(to),
        currentPath: `${location.pathname}${location.search}`,
        hostHandlers: hostContextRegistry.getHandlers(),
        confirmed,
      });
      const nextStatus: Exclude<ClientActionStatus, "pending"> = outcome.ok ? "applied" : "failed";
      setLocalStatus(nextStatus);
      setFeedback(outcome.message);
      if (outcome.ok && outcome.undo) {
        undoFnRef.current = outcome.undo;
        clientActionUndoStore.set({
          actionId: action.action_id,
          runId,
          tool: action.tool,
          label: outcome.undoLabel || t("撤销"),
          message: outcome.message,
          undo: outcome.undo,
        });
      }
      try {
        await submitClientActionResult(runId, {
          action_id: action.action_id,
          tool: action.tool,
          status: nextStatus,
          message: outcome.message,
          metadata: outcome.metadata,
        });
      } catch {
        // 界面动作已执行，回执异常不阻断交互
      } finally {
        setBusy(false);
      }
    },
    [action, busy, location.pathname, location.search, navigate, runId],
  );

  const handleReject = async () => {
    if (busy) return;
    setBusy(true);
    setLocalStatus("rejected");
    setFeedback(t("已拒绝执行"));
    try {
      await submitClientActionResult(runId, {
        action_id: action.action_id,
        tool: action.tool,
        status: "rejected",
        message: t("用户拒绝执行界面动作"),
      });
    } catch {
      // ignore receipt failure
    } finally {
      setBusy(false);
    }
  };

  const handleUndo = async () => {
    if (!undoFnRef.current || busy) return;
    setBusy(true);
    undoFnRef.current();
    undoFnRef.current = null;
    clientActionUndoStore.dismiss(action.action_id);
    setLocalStatus("undone");
    setFeedback(t("已撤销"));
    try {
      await submitClientActionResult(runId, {
        action_id: action.action_id,
        tool: action.tool,
        status: "undone",
        message: t("用户撤销界面动作"),
      });
    } catch {
      // ignore receipt failure
    } finally {
      setBusy(false);
    }
  };

  // 仅当用户主动打开“自动协同定位”且该动作属于只读白名单工具且处于实时流中时，自动应用一次；写操作永不自动执行
  useEffect(() => {
    if (needsConfirm || !autoSync || !live || effectiveStatus !== "pending" || autoAppliedRef.current) return;
    autoAppliedRef.current = true;
    void runAction(false);
  }, [needsConfirm, autoSync, live, effectiveStatus, runAction]);

  return (
    <div
      data-testid={`client-action-card-${action.action_id}`}
      data-client-tool={action.tool}
      data-action-status={effectiveStatus}
      className={cn(
        "flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2 bg-surface",
        needsConfirm ? "border-line" : "border-line-subtle",
      )}
      aria-label={action.title || clientToolLabel(action.tool)}
    >
      <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-2 gap-y-0.5">
        {needsConfirm ? (
          <Badge tone="warn" variant="soft" size="sm">
            {t("需人工确认")}
          </Badge>
        ) : (
          <Icon name="arrow" small className="shrink-0 text-accent-text" />
        )}
        <span className="truncate text-body-compact-strong text-fg">
          {action.title || clientToolLabel(action.tool)}
        </span>
        {action.reason || detail ? (
          <span className="truncate text-caption text-fg-tertiary">{action.reason || detail}</span>
        ) : null}
        {effectiveStatus !== "pending" ? (
          <Badge
            tone={
              effectiveStatus === "applied"
                ? "ok"
                : effectiveStatus === "failed"
                  ? "danger"
                  : "neutral"
            }
            variant="soft"
            size="sm"
          >
            {effectiveStatus === "applied"
              ? t("已应用")
              : effectiveStatus === "rejected"
                ? t("已拒绝")
                : effectiveStatus === "undone"
                  ? t("已撤销")
                  : t("执行失败")}
          </Badge>
        ) : null}
        {feedback && effectiveStatus === "failed" ? (
          <span className="text-caption text-danger">{feedback}</span>
        ) : null}
      </div>

      <div className="flex shrink-0 items-center gap-2">
        {!needsConfirm ? (
          <label className="inline-flex cursor-pointer items-center gap-1.5 text-caption text-fg-tertiary">
            <Switch
              size="sm"
              checked={autoSync}
              aria-label={t("自动协同定位")}
              onCheckedChange={setAutoSync}
            />
            <span>{t("自动协同定位")}</span>
          </label>
        ) : null}
        {effectiveStatus === "pending" ? (
          needsConfirm ? (
            <>
              <Button size="xs" variant="primary" loading={busy} onClick={() => void runAction(true)}>
                <Icon name="check" small />
                {t("确认执行")}
              </Button>
              <Button size="xs" variant="ghost" disabled={busy} onClick={() => void handleReject()}>
                {t("拒绝")}
              </Button>
            </>
          ) : (
            <Button size="xs" variant="secondary" loading={busy} onClick={() => void runAction(false)}>
              {t("一键应用")}
            </Button>
          )
        ) : effectiveStatus === "applied" && undoFnRef.current ? (
          <Button size="xs" variant="ghost" disabled={busy} onClick={() => void handleUndo()}>
            <Icon name="refresh" small />
            {t("撤销")}
          </Button>
        ) : null}
      </div>
    </div>
  );
}

export interface RunTurnViewProps {
  run: ChatRun;
  turnIndex: number;
  totalTurns: number;
  /** 整页模式最新轮使用 <h1> 保证全页唯一主标题；抽屉与历史轮使用 <h2>。 */
  asPrimaryHeading?: boolean;
  onContinue?: (text: string) => void;
  onPrefillPrompt?: (text: string) => void;
  onNavigateRun: (nextRunId: string) => void;
  onFocusDataset?: (refId: string) => void;
  onFocusComposer?: () => void;
}

export function RunTurnView({
  run,
  turnIndex,
  totalTurns,
  asPrimaryHeading = false,
  onContinue,
  onPrefillPrompt,
  onNavigateRun,
  onFocusDataset,
  onFocusComposer,
}: RunTurnViewProps) {
  const tz = useTimeZone();
  const overlay = useRunOverlay(run.status === "running" || run.status === "queued" ? run.id : undefined);

  const datasetsByRef = useMemo(() => {
    const map = new Map<string, Dataset>();
    for (const d of run.datasets ?? []) map.set(d.ref, d);
    return map;
  }, [run.datasets]);

  const datasetMap = useMemo(() => toDatasetRecord(run), [run]);
  const layouts = useMemo(() => toolLayouts(run), [run]);
  const clientActions = useMemo(
    () => collectClientActions(run, overlay?.clientActions),
    [run, overlay?.clientActions],
  );

  const report = (run.report ?? {}) as {
    kind?: string;
    title?: string;
    summary?: string;
    claims?: Claim[];
    unexplained?: string;
    method?: string;
    notes?: string[];
    fields?: Record<string, FieldRecord>;
    conclusion?: string;
    causes?: CauseView[];
    sources?: Parameters<typeof SourcesPanel>[0]["items"];
    experience_versions?: { id: string; version: number }[];
    skill_versions?: Parameters<typeof SourcesPanel>[0]["skills"];
  };
  const answer = run.answer;
  const lookup = report.kind === "lookup";
  const chartEdit = report.kind === "chart";
  const dashboardRun = run.deliverable === "dashboard";
  const lookupLayout = lookup && answer ? layouts.findLast((item) => item.dataset?.answer_id === answer.id) : undefined;

  const verification = (run.verification ?? {}) as {
    ok?: boolean;
    status?: string;
    unverified?: number;
    claims?: Check[];
    fields?: FieldCheck[];
    causes?: Check[];
    conclusion?: { notices?: string[] };
    sources?: {
      direct?: Record<string, number>;
      with_explore?: number;
      assumption?: number;
      failed?: number;
    };
  };
  const reportStatus = verification.status ? REPORT_STATUS[verification.status] : undefined;
  const sources = verification.sources ?? {};
  const composition = [
    ...Object.entries(sources.direct ?? {})
      .filter(([, n]) => n > 0)
      .map(([k, n]) => `${SOURCE_LABEL[k] ?? k} ${n}`),
    ...([
      ["with_explore", t("含探索来源")],
      ["assumption", t("假设")],
      ["failed", t("渲染失败")],
    ] as const)
      .filter(([k]) => sources[k])
      .map(([k, label]) => `${label} ${sources[k]}`),
  ].join(" · ");

  const badFields = (verification.fields ?? []).filter((f) => f.status === "unverified");
  const checks = new Map((verification.claims ?? []).map((c) => [c.index, c]));
  const causeChecks = new Map((verification.causes ?? []).map((c) => [c.index, c]));

  const running = run.status === "queued" || run.status === "running";
  const live = running || run.status === "waiting";
  const done = run.status === "succeeded";
  const stopped = run.status === "stopped";

  const copyText = lookup && answer
    ? [answer.message, answer.explanation].filter(Boolean).join("\n\n")
    : [report.title, report.summary].filter(Boolean).join("\n\n");

  const resolvedAssumption = (run.steps ?? []).find((s) => s.tool === "assumptions");
  const resolvedSummary = resolvedAssumption
    ? t("已确认分析依据并继续分析")
    : null;

  return (
    <RunTurnContext.Provider value={{ runId: run.id, turnIndex, datasetsByRef, onFocusDataset }}>
      <article data-chat-turn={run.id} className="flex flex-col gap-5 pb-6">
        {/* 1. 用户气泡（右对齐 + 引用来源回显 + 技能标签 + 引用按钮） */}
        <div className="flex flex-col items-end gap-1.5">
          {run.selections?.length ? (
            <div className="flex max-w-[85%] flex-wrap justify-end gap-1">
              {run.selections.map((sel, i) => (
                <SelectionSourcePill key={`${sel.kind}-${sel.dataset_ref ?? i}-${i}`} item={sel} />
              ))}
            </div>
          ) : null}

          <div
            data-message-body
            className="max-w-[85%] rounded-xl rounded-br-xs border border-line-subtle bg-raised px-4 py-2.5 text-reading text-fg whitespace-pre-wrap break-words"
          >
            {run.question}
          </div>

          <div className="flex flex-wrap items-center justify-end gap-1.5 text-caption text-fg-tertiary">
            {run.skills?.map((sk) => (
              <Badge key={sk} tone="neutral" size="sm" icon={<Icon name="skill" small />}>
                {sk}
              </Badge>
            ))}
            {run.trigger === "mcp" ? (
              <Badge tone="neutral" size="sm">{t("来自 MCP")}</Badge>
            ) : null}
            {totalTurns > 1 ? <span className="tabular-nums">{t("第 {{turn}} 轮", { turn: turnIndex })}</span> : null}
            <QuoteMessage runId={run.id} role="user" content={run.question} turnIndex={turnIndex} />
            <time dateTime={run.created_at} className="tabular-nums">{formatTime(run.created_at, tz)}</time>
          </div>
        </div>

        {/* 2. 助手回复主体（左对齐，无气泡框，744px 黄金阅读流） */}
        <div className="flex min-w-0 flex-col gap-3.5">
          <div className="flex items-center gap-2 text-caption text-fg-secondary">
            <LogoMark size={18} />
            <strong className="text-body-compact-strong text-fg">Avelis</strong>
            {(() => {
              const modelLabel = formatModelName(run.model_choice, run.model_adapter);
              return modelLabel ? (
                <span className="truncate font-code text-mono-micro text-fg-tertiary">
                  {modelLabel}
                </span>
              ) : null;
            })()}
            {lookup && answer ? <BasisState a={answer} /> : null}
            {dashboardRun ? (
              <Badge tone="accent" size="sm" icon={<Icon name="sparkle" small />}>
                {t("生成看板")}
              </Badge>
            ) : null}
          </div>

          {/* 思考与工具调用折叠流 */}
          <ActivityBlock
            run={run}
            live={live}
            turnIndex={turnIndex}
            onFocusDataset={onFocusDataset}
            footer={
              report.method ? (
                <p className="m-0 text-caption text-fg-secondary">
                  <Segments segments={report.fields?.method?.segments} text={report.method} />
                </p>
              ) : undefined
            }
          />

          {/* 流式 UI 预览帧（SurfaceV2 渐进式预览 + 宽容器突破至 1040px，复刻 Picus） */}
          {running && overlay?.uiPreview ? (
            <div className="chat-figure-wide">
              <SurfaceV2
                previewFrame={overlay.uiPreview as UiPreviewFrame}
                datasets={datasetMap}
                runId={run.id}
                surfaceId={`preview-${run.id}`}
                onOpenDataset={(ref) => {
                  evidenceHighlight.focusDataset(run.id, ref);
                  onFocusDataset?.(ref);
                }}
                streamed
              />
            </div>
          ) : running && (overlay?.activeTool === "show_ui" || run.live?.tool === "show_ui") ? (
            <div className="chat-figure-wide">
              <A2uiPlaceholder
                shape={
                  typeof (overlay?.activeArgs?.chart_kind ?? run.live?.args?.chart_kind) === "string"
                    ? "Chart"
                    : ""
                }
              />
            </div>
          ) : null}

          {/* 失败 / 停止 / 澄清收口 */}
          <EndNoteBlock run={run} onNavigateRun={onNavigateRun} />

          {/* 人机确认 / 澄清卡片 */}
          <QuestionCard
            runId={run.id}
            status={run.status}
            pending={run.pending}
            proposalItems={withEvidence(run.proposal?.items ?? [], run.pending)}
            resolvedSummary={resolvedSummary}
          />

          {/* 维度对齐提示 */}
          {done ? <FilterAlignmentNote items={run.filter_alignment ?? undefined} /> : null}

          {/* 非深度报告形态（流式进行中 / 取数 / 改图 / 看板）直接展示 show_ui 交互视图 */}
          {(!done && !stopped) || lookup || chartEdit || dashboardRun
            ? layouts
                .filter((item) => !lookupLayout || item.dataset?.answer_id !== answer?.id)
                .map((item) => (
                  <div key={item.key} className="chat-figure-wide">
                    <ToolSurface
                      run={run}
                      layout={item}
                      datasetMap={datasetMap}
                      onFocusDataset={onFocusDataset}
                    />
                  </div>
                ))
            : null}

          {/* 取数型单轮回答 */}
          {done && lookup && answer ? (
            <div data-message-body className="flex flex-col gap-3">
              <LookupAnswerSection
                a={answer}
                run={run}
                layout={lookupLayout}
                datasetMap={datasetMap}
                onContinue={onContinue}
                onNavigateRun={onNavigateRun}
                onFocusDataset={onFocusDataset}
              />
              <SourcesPanel skills={report.skill_versions} />
            </div>
          ) : null}

          {/* 对话改图 */}
          {done && chartEdit ? (
            <div data-message-body className="flex flex-col gap-3">
              {report.summary ? (
                verification.ok === false ? (
                  <Notice tone="info">{report.summary}</Notice>
                ) : (
                  <p className="m-0 text-reading text-fg">{report.summary}</p>
                )
              ) : null}
              <FiguresSection
                run={run}
                layouts={layouts}
                figures={run.figures ?? []}
                datasetsByRef={datasetsByRef}
                onFocusDataset={onFocusDataset}
              />
            </div>
          ) : null}

          {/* 看板生成结果 */}
          {done && dashboardRun && run.dashboard ? (
            <GeneratedDashboardResult result={run.dashboard as GeneratedDashboard} />
          ) : null}

          {/* 多步深度分析报告（复刻 Picus 无框自然阅读流：标题+正文直铺画布 → 统一 880px 交互画布 → 轻量依据与后续动作） */}
          {(done || stopped) && !lookup && !chartEdit && !dashboardRun ? (() => {
            const budgetFallbackWithUi =
              layouts.length > 0 &&
              verification.status === "no_facts" &&
              !(report.claims?.length) &&
              !(report.causes?.length);
            return (
            <div data-message-body className="flex flex-col gap-4">
              {!budgetFallbackWithUi && (report.title || report.summary) ? (
                <section className="flex flex-col gap-2" aria-label={t("摘要")}>
                  {report.title ? (
                    <div className="flex flex-wrap items-center gap-2">
                      {asPrimaryHeading ? (
                        <h1 className="m-0 text-title-md font-semibold tracking-tight text-fg">
                          <Segments segments={report.fields?.title?.segments} text={report.title} />
                        </h1>
                      ) : (
                        <h2 className="m-0 text-title-md font-semibold tracking-tight text-fg">
                          <Segments segments={report.fields?.title?.segments} text={report.title} />
                        </h2>
                      )}
                      {reportStatus ? (
                        <Badge tone={reportStatus[1]} variant="soft" size="sm" icon={<Icon name={reportStatus[1] === "ok" ? "verified" : "alert"} small />}>
                          {reportStatus[0]}
                        </Badge>
                      ) : null}
                    </div>
                  ) : null}

                  {report.summary ? (
                    <p className="m-0 text-reading text-fg-secondary">
                      <Segments segments={report.fields?.summary?.segments} text={report.summary} />
                    </p>
                  ) : null}

                  {(!report.title && reportStatus) || composition ? (
                    <div className="flex flex-wrap items-center gap-2">
                      {!report.title && reportStatus ? (
                        <Badge tone={reportStatus[1]} variant="soft" size="sm" icon={<Icon name={reportStatus[1] === "ok" ? "verified" : "alert"} small />}>
                          {reportStatus[0]}
                        </Badge>
                      ) : null}
                      {composition ? (
                        <span className="text-caption text-fg-tertiary">
                          {t("数字来源")} {composition}
                        </span>
                      ) : null}
                    </div>
                  ) : null}
                </section>
              ) : null}

              {/* show_ui 受治理交互画布（紧随正文之后，与 880px 对话框安全区左右严格齐平） */}
              {layouts
                .filter((item) => !lookupLayout || item.dataset?.answer_id !== answer?.id)
                .map((item) => (
                  <div key={item.key} className="chat-figure-wide">
                    <ToolSurface
                      run={run}
                      layout={item}
                      datasetMap={datasetMap}
                      onFocusDataset={onFocusDataset}
                    />
                  </div>
                ))}

              {budgetFallbackWithUi && report.summary ? (
                <Notice tone="info" variant="inline">
                  {report.summary}
                </Notice>
              ) : null}

              {verification.ok === false && verification.unverified ? (
                <Notice tone="danger">
                  {t("有 {{count}} 条事实或计算未通过来源校验，已在“结论依据”里标出", { count: verification.unverified })}
                </Notice>
              ) : null}

              {badFields.map((f) => (
                <Disclosure
                  key={f.field}
                  variant="plain"
                  size="sm"
                  title={t("“{{field}}”里有内容没能核实来源（例如直接写了数字），这部分不算核验通过", {
                    field: FIELD_LABEL[f.field] ?? f.field,
                  })}
                >
                  <ul className="m-0 list-disc pl-5 text-caption text-fg-secondary">
                    {(f.notices ?? []).map((p, i) => (
                      <li key={i}>{p}</li>
                    ))}
                  </ul>
                </Disclosure>
              ))}

              <FiguresSection
                run={run}
                layouts={layouts}
                figures={run.figures ?? []}
                datasetsByRef={datasetsByRef}
                onFocusDataset={onFocusDataset}
              />

              <CausesSection
                runId={run.id}
                causes={report.causes}
                conclusion={report.conclusion}
                checks={causeChecks}
                notices={verification.ok === false ? verification.conclusion?.notices : undefined}
                datasetsByRef={datasetsByRef}
                onFocusDataset={onFocusDataset}
                onFocusComposer={onFocusComposer}
              />

              <NextStepsCard
                text={report.unexplained}
                unverified={verification.ok === false ? verification.unverified ?? 0 : 0}
                onSend={onContinue}
                onPrefill={onPrefillPrompt}
              />

              {(report.claims?.length ?? 0) > 0 ? (
                <Disclosure
                  variant="plain"
                  defaultOpen={Boolean(verification.ok === false && verification.unverified)}
                  title={t("结论依据")}
                  summary={<Badge tone="neutral" variant="soft" size="sm">{report.claims?.length ?? 0}</Badge>}
                >
                  <ol className="m-0 flex list-none flex-col divide-y divide-line-subtle p-0">
                    {(report.claims ?? []).map((c, i) => {
                      const check = checks.get(i);
                      const strict = c.type === "fact" || c.type === "calc";
                      const bad = strict && check?.status === "unverified";
                      return (
                        <li
                          key={i}
                          className={cn(
                            "flex flex-wrap items-start gap-2.5 py-2 first:pt-0 last:pb-0 text-body-compact",
                            bad && "text-danger",
                          )}
                        >
                          <Badge tone={bad ? "danger" : strict ? "accent" : "neutral"} size="sm">
                            {TYPE_LABEL[c.type] ?? c.type}
                          </Badge>
                          <div className="flex min-w-0 flex-1 flex-col gap-0.5 text-fg">
                            <span><Segments segments={c.segments} text={c.text} /></span>
                            {c.premise ? (
                              <span className="text-caption text-fg-tertiary">
                                {t("前提：")}
                                <Segments segments={c.details?.premise?.segments} text={c.premise} />
                              </span>
                            ) : null}
                            {c.validation ? (
                              <span className="text-caption text-fg-tertiary">
                                {t("验证方式：")}
                                <Segments segments={c.details?.validation?.segments} text={c.validation} />
                              </span>
                            ) : null}
                            {bad
                              ? (check?.notices ?? []).map((p, j) => (
                                  <span key={j} className="text-caption text-danger">{p}</span>
                                ))
                              : null}
                          </div>
                          <span className="flex shrink-0 flex-wrap items-center gap-1">
                            {(c.refs ?? []).map((ref) => (
                              <DatasetSourceChip
                                key={ref}
                                runId={run.id}
                                refId={ref}
                                dataset={datasetsByRef.get(ref)}
                                onFocusDataset={onFocusDataset}
                              />
                            ))}
                          </span>
                        </li>
                      );
                    })}
                  </ol>
                  {report.notes?.length ? (
                    <p className="mt-2 mb-0 text-caption text-fg-tertiary">{report.notes.join(t("；"))}</p>
                  ) : null}
                </Disclosure>
              ) : null}

              <SourcesPanel
                items={report.sources}
                experiences={report.experience_versions}
                skills={report.skill_versions}
              />
            </div>
            );
          })() : null}

          {/* 关联路径提示与告警 */}
          {run.join_candidates?.length || run.checkpoint_warnings?.length ? (
            <div className="flex flex-col gap-1.5">
              {run.join_candidates?.length ? (
                <p className="m-0 flex items-center gap-1.5 text-caption text-fg-secondary">
                  <Icon name="link" small />
                  <span>
                    {t("你确认的 {{count}} 条关联已提交为关联路径，负责人审核通过后所有分析都能用。", {
                      count: run.join_candidates.length,
                    })}
                  </span>
                  <Link to="/catalog/joins" className="text-accent-text hover:underline">{t("查看")}</Link>
                </p>
              ) : null}
              {run.checkpoint_warnings?.map((w) => (
                <Notice key={w} tone="warn" variant="inline">{w}</Notice>
              ))}
            </div>
          ) : null}

          {/* 经验沉淀候选 */}
          {!running && run.status !== "waiting" ? (
            <CandidatesPanel candidates={run.experience_candidates ?? undefined} />
          ) : null}

          {/* AG-UI 白名单前端协同动作（紧随回答与画布底部的轻量单行条，写操作强制人工确认） */}
          {clientActions.length > 0 ? (
            <div className="flex flex-col gap-1.5" aria-label={t("界面协同动作")}>
              {clientActions.map((act) => (
                <ClientActionCard key={act.action_id} runId={run.id} action={act} live={running} />
              ))}
            </div>
          ) : null}

          {/* 回复底部动作栏 */}
          {!running && run.status !== "waiting" ? (
            <ReplyActions
              run={run}
              copyText={copyText}
              turnIndex={turnIndex}
              canRetry={!dashboardRun}
              onRetried={(next) => onNavigateRun(next.id)}
            />
          ) : null}
        </div>
      </article>
    </RunTurnContext.Provider>
  );
}
