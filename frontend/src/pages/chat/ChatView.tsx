// 统一对话主视图（复刻 Picus Chat.tsx，供全屏 ChatPage 与全局侧边抽屉 AskDrawer 共用）：
// - 集成 SelectionProvider（支持图表框选、表格勾选、原因勾选、划词引用、Esc 清空 / Ctrl+Z 撤销）
// - 集成 PinToDashboardScope（不再 key={runId} 整页重挂载！）
// - 欢迎态→对话态 FLIP 平滑过渡（配 prefers-reduced-motion 守卫）
// - 智能吸底跟随（useFollow）+ 悬浮“回到底部”按钮（带未读钴蓝点）
// - 右侧可开关 ContextPanel（默认收起，宽屏有数据集时自动展开，点击 D# 角标自动打开定位）
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode, type RefObject } from "react";
import { Link, useLocation, useSearchParams } from "react-router";

import { isMissingResource } from "../../api/client";
import { errorText, useChangeSets, useDatasources, useExampleQuestions, useMetrics, useMetricVersion } from "../../api/hooks";
import { ErrorBoundary } from "../../components/ErrorBoundary";
import { Icon } from "../../components/Icon";
import { LogoMark } from "../../components/Logo";
import { CrossHighlightProvider, SelectionProvider, useGenUiSelection } from "../../genui";
import { t } from "../../i18n";
import { askDock, useAskDock, type PageSubject } from "../../layout/askDock";
import { clientActionUndoStore, useClientActionUndo } from "../../layout/clientTools";
import type { HostState } from "../../layout/hostContext";
import { UnavailableConversation } from "../../layout/Conversations";
import { useRoles } from "../../layout/Shell";
import { Button, DataState, Notice, Skeleton, StatusDot, Tooltip, cn } from "../../ui";
import { DatasetView, useOpenDataset } from "../analysis/DatasetView";
import { PinToDashboardScope } from "../dashboards/PinToDashboard";
import { downloadApiFile, submitClientActionResult, type ChatRun } from "./chatApi";
import { ChatComposer, type ChatComposerSubmit } from "./ChatComposer";
import { ContextPanel } from "./ContextPanel";
import { ConvertDialog } from "./ConvertDialog";
import { updateDraft } from "./draftStore";
import { useEvidenceHighlight } from "./evidenceHighlight";
import { RunTurnView } from "./RunTurnView";
import { useFollow } from "./stream/follow";
import { useChatRun, useChatSession } from "./useChatSession";
import "./chat.css";

const EASE_SMOOTH = "cubic-bezier(0.2, 0.8, 0.2, 1)";
const reducedMotion = () =>
  typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

export interface ChatHeaderInfo {
  conversationId?: string;
  title: string;
  run?: ChatRun | null;
  busy: boolean;
  isWelcome: boolean;
  contextOpen: boolean;
  onToggleContext: () => void;
  datasetCount: number;
  onOpenConvert: () => void;
  onNew: () => void;
}

export interface ChatViewProps {
  runId?: string;
  variant: "page" | "panel";
  narrow?: boolean;
  onOpenRun: (nextRunId: string | undefined) => void;
  header?: (info: ChatHeaderInfo) => ReactNode;
  subject?: PageSubject | null;
  hostState?: HostState | null;
  onDismissSubject?: () => void;
  initialPrompt?: { seq: number; text: string } | null;
  inputRef?: RefObject<HTMLTextAreaElement | null>;
  onOpenSchedule?: (payload: ChatComposerSubmit) => void;
}

function TurnLoader({
  id,
  turnIndex,
  totalTurns,
  isPage,
  isPrimaryHeadingTurn,
  onContinue,
  onPrefillPrompt,
  onNavigateRun,
  onFocusDataset,
  onFocusComposer,
}: {
  id: string;
  turnIndex: number;
  totalTurns: number;
  isPage: boolean;
  isPrimaryHeadingTurn: boolean;
  onContinue?: (text: string) => void;
  onPrefillPrompt?: (text: string) => void;
  onNavigateRun: (nextRunId: string) => void;
  onFocusDataset?: (refId: string) => void;
  onFocusComposer?: () => void;
}) {
  const { query } = useChatRun(id);
  return (
    <DataState
      status={query.isPending ? "loading" : query.isError ? "error" : "ready"}
      error={query.error ? errorText(query.error) : undefined}
      onRetry={() => void query.refetch()}
      skeleton={<Skeleton variant="text" lines={4} />}
    >
      {query.data ? (
        <RunTurnView
          run={query.data}
          turnIndex={turnIndex}
          totalTurns={totalTurns}
          asPrimaryHeading={isPage && isPrimaryHeadingTurn}
          onContinue={onContinue}
          onPrefillPrompt={onPrefillPrompt}
          onNavigateRun={onNavigateRun}
          onFocusDataset={onFocusDataset}
          onFocusComposer={onFocusComposer}
        />
      ) : null}
    </DataState>
  );
}

interface BoundaryStats {
  publishedMetrics: number;
  datasourceCount: number;
  blockedCount: number;
  ready: boolean;
}

function GovernedBoundaryBar({ stats, variant }: { stats: BoundaryStats; variant: "page" | "panel" }) {
  if (!stats.ready) return null;
  const hasBlocked = stats.blockedCount > 0;
  return (
    <nav
      aria-label={t("受治理数据边界")}
      className={cn(
        "flex flex-wrap items-center gap-x-2.5 gap-y-1 text-caption text-fg-secondary",
        variant === "panel" && "text-micro",
      )}
    >
      <StatusDot tone={hasBlocked ? "warn" : "ok"} size="sm" />
      <Link
        to="/catalog/metrics"
        className="inline-flex items-center gap-1 tabular-nums text-fg-secondary no-underline transition-colors hover:text-accent-text"
      >
        <span>{t("已发布 {{count}} 个口径", { count: stats.publishedMetrics })}</span>
      </Link>
      <span className="text-fg-disabled" aria-hidden="true">·</span>
      <Link
        to="/settings/datasources"
        className="inline-flex items-center gap-1 tabular-nums text-fg-secondary no-underline transition-colors hover:text-accent-text"
      >
        <span>{t("{{count}} 个数据源", { count: stats.datasourceCount })}</span>
      </Link>
      <span className="text-fg-disabled" aria-hidden="true">·</span>
      <Link
        to="/changes"
        className={cn(
          "inline-flex items-center gap-1 tabular-nums no-underline transition-colors",
          hasBlocked ? "font-medium text-warn hover:underline" : "text-fg-secondary hover:text-accent-text",
        )}
      >
        <span>{t("{{count}} 个受影响拦截", { count: stats.blockedCount })}</span>
      </Link>
    </nav>
  );
}

interface ExamplePrompt {
  display: string;
  prompt: string;
}

function WelcomeHeader({
  variant,
  boundary,
}: {
  variant: "page" | "panel";
  boundary: BoundaryStats;
}) {
  const HeadingTag = variant === "page" ? "h1" : "h2";

  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-center gap-3">
        <LogoMark size={variant === "panel" ? 24 : 30} />
        <HeadingTag className={cn("m-0 text-fg", variant === "panel" ? "text-title-md" : "text-title-lg")}>
          {t("想知道什么？")}
        </HeadingTag>
      </div>
      <GovernedBoundaryBar stats={boundary} variant={variant} />
    </div>
  );
}

function WelcomeExamples({
  variant,
  examples,
  onPick,
}: {
  variant: "page" | "panel";
  examples: ExamplePrompt[];
  onPick: (q: string) => void;
}) {
  if (!examples.length) return null;
  const gridCols =
    variant === "panel" || examples.length <= 1
      ? "grid-cols-1"
      : examples.length === 3
        ? "grid-cols-1 tablet:grid-cols-3"
        : "grid-cols-1 tablet:grid-cols-2";

  return (
    <div
      className={cn("grid w-full gap-2", gridCols)}
      role="group"
      aria-label={t("问题示例")}
    >
      {examples.map(({ display, prompt }) => (
        <Tooltip key={prompt} content={display}>
          <button
            type="button"
            title={display}
            onClick={() => onPick(prompt)}
            className="avu-reset group flex min-w-0 cursor-pointer items-start gap-2.5 rounded-lg border border-line-subtle bg-raised/45 px-3.5 py-2.5 text-left text-body-compact text-fg-secondary transition-colors hover:border-line hover:bg-raised hover:text-fg"
          >
            <Icon name="sparkle" small className="mt-0.5 shrink-0 text-fg-tertiary group-hover:text-accent-text" />
            <span className="line-clamp-2 min-w-0 flex-1">{display}</span>
            <Icon
              name="arrow"
              small
              className="mt-0.5 shrink-0 text-accent-text opacity-0 transition-opacity group-hover:opacity-100"
            />
          </button>
        </Tooltip>
      ))}
    </div>
  );
}

function WelcomeHero({
  variant,
  examples,
  boundary,
  onPick,
}: {
  variant: "page" | "panel";
  examples: ExamplePrompt[];
  boundary: BoundaryStats;
  onPick: (q: string) => void;
}) {
  return (
    <div className="flex flex-col items-start gap-4">
      <WelcomeHeader variant={variant} boundary={boundary} />
      <WelcomeExamples variant={variant} examples={examples} onPick={onPick} />
    </div>
  );
}

function ClientActionUndoBar() {
  const entry = useClientActionUndo();
  if (!entry) return null;

  const handleUndo = () => {
    entry.undo();
    clientActionUndoStore.dismiss(entry.actionId);
    void submitClientActionResult(entry.runId, {
      action_id: entry.actionId,
      tool: entry.tool,
      status: "undone",
      message: entry.label,
    }).catch(() => undefined);
  };

  return (
    <div
      data-testid="client-action-undo-bar"
      role="status"
      className="mb-2 flex items-center justify-between gap-2 rounded-lg border border-accent/40 bg-accent-subtle/50 px-3 py-1.5 text-caption"
    >
      <span className="min-w-0 truncate text-fg">{entry.message}</span>
      <div className="flex shrink-0 items-center gap-1">
        <Button size="xs" variant="secondary" onClick={handleUndo}>
          <Icon name="refresh" small />
          {entry.label}
        </Button>
        <button
          type="button"
          aria-label={t("关闭")}
          onClick={() => clientActionUndoStore.dismiss(entry.actionId)}
          className="avu-reset inline-flex h-6 w-6 cursor-pointer items-center justify-center rounded-sm text-fg-tertiary hover:bg-raised hover:text-fg"
        >
          <Icon name="close" small />
        </button>
      </div>
    </div>
  );
}

function ChatViewInner({
  runId,
  variant,
  narrow = false,
  onOpenRun,
  header,
  subject: externalSubject = null,
  hostState = null,
  onDismissSubject,
  initialPrompt,
  inputRef: givenInputRef,
  onOpenSchedule,
}: ChatViewProps) {
  const selection = useGenUiSelection();
  const dock = useAskDock();
  const roles = useRoles();
  const datasetRoute = useOpenDataset();
  const { flash } = useEvidenceHighlight();
  const { hash } = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();

  // 支持从目录页带 ?metric_id=&version_id= 跳入，转为 SubjectChip；欢迎态加载受治理边界指标
  const metricIdParam = variant === "page" ? searchParams.get("metric_id") ?? "" : "";
  const versionIdParam = variant === "page" ? searchParams.get("version_id") ?? "" : "";
  const metrics = useMetrics(Boolean(metricIdParam) || !runId);
  const datasources = useDatasources();
  const changeSets = useChangeSets();
  const metricVer = useMetricVersion(versionIdParam || undefined);
  const presetMetric = metricIdParam ? (metrics.data ?? []).find((m) => m.id === metricIdParam) : undefined;
  const presetVersion = presetMetric
    ? (presetMetric.versions.find((v) => v.id === versionIdParam) ?? presetMetric.versions[0])
    : undefined;
  const presetVerNo = metricVer.data?.version_no ?? presetVersion?.version_no;
  const metricSubject: PageSubject | null = presetMetric
    ? {
        kind: "metric",
        id: presetMetric.id,
        name: `${presetMetric.name} (${presetMetric.code}${presetVerNo ? ` V${presetVerNo}` : ""})`,
      }
    : null;

  const effectiveSubject = externalSubject ?? metricSubject;
  const handleDismissSubject = () => {
    if (externalSubject) onDismissSubject?.();
    else if (metricIdParam) {
      setSearchParams((prev) => {
        const next = new URLSearchParams(prev);
        next.delete("metric_id");
        next.delete("version_id");
        return next;
      }, { replace: true });
    }
  };

  const session = useChatSession({
    runId,
    onNavigateRun: (nextId) => onOpenRun(nextId),
    onClearSelections: selection.clearSelections,
  });

  const handleSend = useCallback(
    async (payload: ChatComposerSubmit) => {
      if (presetMetric && !runId) {
        const trimmed = payload.text.trim();
        const needsPrefix = !trimmed.includes(presetMetric.name) && !trimmed.includes(presetMetric.code);
        const scoped = needsPrefix
          ? `${presetMetric.name}（${presetMetric.code}${presetVerNo ? ` V${presetVerNo}` : ""}）：${trimmed}`
          : trimmed;
        await session.send({ ...payload, text: scoped });
        return;
      }
      await session.send(payload);
    },
    [presetMetric, presetVerNo, runId, session],
  );

  const ownInputRef = useRef<HTMLTextAreaElement>(null);
  const inputRef = givenInputRef ?? ownInputRef;
  const scrollRef = useRef<HTMLDivElement>(null);
  const contentRef = useRef<HTMLDivElement>(null);
  const composerBoxRef = useRef<HTMLDivElement>(null);
  const workspaceRef = useRef<HTMLDivElement>(null);

  const [compactWidth, setCompactWidth] = useState(false);
  const [contextOpen, setContextOpen] = useState(false);
  const [userToggledContext, setUserToggledContext] = useState(false);
  const [convertOpen, setConvertOpen] = useState(false);
  const [panelDatasetRef, setPanelDatasetRef] = useState<string | null>(null);

  const isWelcome = !runId && !session.submitting;
  const centered = variant === "page" && isWelcome;
  const datasetCount = session.latestRun?.datasets?.length ?? 0;

  // 监测主区宽度，决定右侧 ContextPanel 嵌入还是抽屉弹出；切入窄屏时自动收起，防止模态抽屉遮住正文
  useLayoutEffect(() => {
    const el = workspaceRef.current;
    if (!el || variant === "panel" || narrow || typeof ResizeObserver === "undefined") return;
    const measure = () => setCompactWidth(el.clientWidth < 900);
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [variant, narrow]);

  // 视口变窄（例如桌面 1440px 缩至 390px）时关闭右侧面板，避免 Radix modal Drawer 自动弹起遮住正文
  useEffect(() => {
    if (narrow || compactWidth) {
      setContextOpen(false);
    }
  }, [narrow, compactWidth]);

  // 切换对话时重置用户显式折叠标记；有数据集且宽屏时默认自动展开
  useEffect(() => {
    setUserToggledContext(false);
    setPanelDatasetRef(null);
  }, [session.conversationId]);

  useEffect(() => {
    if (userToggledContext) return;
    if (variant === "page" && !narrow && !compactWidth && datasetCount > 0) {
      setContextOpen(true);
    } else if (datasetCount === 0) {
      setContextOpen(false);
    }
  }, [variant, narrow, compactWidth, datasetCount, userToggledContext]);

  // 点击任意 D# 角标或 #dataset- hash 链接自动打开右侧证据栏
  useEffect(() => {
    if (flash && session.runIds.includes(flash.runId)) {
      setContextOpen(true);
    }
  }, [flash, session.runIds]);

  useEffect(() => {
    if (hash.startsWith("#dataset-")) {
      setContextOpen(true);
    }
  }, [hash]);

  // 消费来自 askDock 的待附带选区（例如从看板卡片/目录页附带过来）
  useEffect(() => {
    if (variant !== "panel" || dock.pendingSelections.length === 0) return;
    const incoming = askDock.consumePendingSelections();
    for (const item of incoming) {
      selection.addSelection(item);
    }
  }, [variant, dock.pendingSelections.length, selection]);

  // 应用外部预填文案（如抽屉 prefillPrompt）
  const appliedPromptSeq = useRef(0);
  useEffect(() => {
    if (!initialPrompt || initialPrompt.seq === appliedPromptSeq.current) return;
    appliedPromptSeq.current = initialPrompt.seq;
    updateDraft(session.draftScopeId, (cur) => ({ ...cur, text: initialPrompt.text }));
    askDock.consumePrompt(initialPrompt.seq);
    requestAnimationFrame(() => {
      const el = inputRef.current;
      if (!el) return;
      el.focus({ preventScroll: true });
      el.setSelectionRange(el.value.length, el.value.length);
    });
  }, [initialPrompt, session.draftScopeId, inputRef]);

  // 欢迎态 ↔ 对话态 FLIP 滑移动画（严格遵循 prefers-reduced-motion）
  const prevPlaceRef = useRef<{ centered: boolean; top: number } | null>(null);
  useLayoutEffect(() => {
    const el = composerBoxRef.current;
    const prev = prevPlaceRef.current;
    if (!el || (!centered && !prev?.centered)) {
      prevPlaceRef.current = null;
      return;
    }
    const top = el.getBoundingClientRect().top;
    prevPlaceRef.current = { centered, top };
    if (prev && prev.centered !== centered && Math.abs(prev.top - top) > 4 && !reducedMotion()) {
      el.animate([{ transform: `translateY(${prev.top - top}px)` }, { transform: "none" }], {
        duration: 300,
        easing: EASE_SMOOTH,
      });
    }
  }, [centered]);

  // 切换对话时正文柔和入场
  const revealedRunRef = useRef<string | undefined>(undefined);
  useLayoutEffect(() => {
    if (!runId || revealedRunRef.current === runId) return;
    const first = revealedRunRef.current === undefined;
    revealedRunRef.current = runId;
    if (first || reducedMotion()) return;
    contentRef.current?.animate(
      [{ opacity: 0, transform: "translateY(6px)" }, { opacity: 1, transform: "none" }],
      { duration: 200, easing: EASE_SMOOTH },
    );
  }, [runId]);

  const follow = useFollow(scrollRef, contentRef, session.isRunning, session.runIds.length > 0);
  useEffect(() => {
    if (session.latestRun) follow.settle();
  }, [session.latestRun?.id, session.latestRun?.status, follow.settle]);

  // 受治理边界条统计（已发布口径、数据源、受影响拦截变更集）
  const boundaryStats: BoundaryStats = {
    publishedMetrics: (metrics.data ?? []).filter((m) => m.versions.some((v) => v.status === "published")).length,
    datasourceCount: (datasources.data ?? []).length,
    blockedCount: (changeSets.data ?? []).filter(
      (c) => c.status === "open" && Number((c.summary as Record<string, number> | undefined)?.impacts ?? 0) > 0,
    ).length,
    ready: metrics.isSuccess || datasources.isSuccess,
  };

  // 角色化建议问题，并将匹配到已发布口径编码的裸英文词友好显示为中文/可读口径名
  const askExamples = useExampleQuestions("ask").data?.questions ?? [];
  const analysisExamples = useExampleQuestions("analysis").data?.questions ?? [];
  const metricExamples = presetMetric?.ai_context?.examples ?? [];
  const roleHint = roles.has("steward") || roles.has("admin") ? analysisExamples : askExamples;
  const rawExamples = metricExamples.length
    ? metricExamples.slice(0, 4)
    : [...new Set([...roleHint.slice(0, 2), ...analysisExamples.slice(0, 2), ...askExamples.slice(0, 2)].map((q) => q.text))].slice(0, 4);

  const metricNameByCode = new Map(
    (metrics.data ?? []).filter((m) => m.code && m.name && m.code !== m.name).map((m) => [m.code, m.name]),
  );
  const examples: ExamplePrompt[] = rawExamples.map((prompt) => {
    let display = prompt;
    for (const [code, name] of metricNameByCode) {
      if (display.includes(code) && !display.includes(name)) {
        display = display.replaceAll(code, name);
      }
    }
    if (/[\u4e00-\u9fff]/.test(display)) {
      display = display.replace(/\?/g, "？");
    }
    return { display, prompt };
  });

  const prefillText = useCallback(
    (q: string) => {
      updateDraft(session.draftScopeId, (cur) => ({ ...cur, text: q }));
      requestAnimationFrame(() => inputRef.current?.focus({ preventScroll: true }));
    },
    [session.draftScopeId, inputRef],
  );

  const focusComposer = useCallback(() => {
    requestAnimationFrame(() => inputRef.current?.focus({ preventScroll: true }));
  }, [inputRef]);

  const handleToggleContext = () => {
    setUserToggledContext(true);
    setContextOpen((v) => !v);
  };

  const handleFocusDataset = useCallback(() => {
    setContextOpen(true);
  }, []);

  const activeDatasetRef = variant === "page" ? datasetRoute.ref : panelDatasetRef;
  const openFullDataset = (refId: string) => {
    if (variant === "page") datasetRoute.open(refId);
    else setPanelDatasetRef(refId);
  };
  const closeFullDataset = () => {
    if (variant === "page") datasetRoute.close();
    else setPanelDatasetRef(null);
  };

  if (runId && isMissingResource(session.currentRunQuery.error)) {
    return (
      <div className="chat-root" data-variant={variant}>
        {header?.({
          conversationId: undefined,
          title: t("问数与分析"),
          run: null,
          busy: false,
          isWelcome: false,
          contextOpen: false,
          onToggleContext: () => undefined,
          datasetCount: 0,
          onOpenConvert: () => undefined,
          onNew: () => onOpenRun(undefined),
        })}
        <div className="flex flex-1 items-center justify-center p-6">
          <UnavailableConversation />
        </div>
      </div>
    );
  }

  return (
    <div ref={workspaceRef} className="flex h-full min-w-0 flex-1 overflow-hidden">
      <div className="chat-root min-w-0 flex-1" data-variant={variant}>
        {header?.({
          conversationId: session.conversationId,
          title: session.conversationTitle,
          run: session.latestRun,
          busy: session.isLive,
          isWelcome,
          contextOpen,
          onToggleContext: handleToggleContext,
          datasetCount,
          onOpenConvert: () => setConvertOpen(true),
          onNew: () => onOpenRun(undefined),
        })}

        {activeDatasetRef && runId ? (
          <div className="min-h-0 flex-1 overflow-y-auto px-6 py-4">
            <DatasetView
              key={activeDatasetRef}
              runId={runId}
              refId={activeDatasetRef}
              onClose={closeFullDataset}
              onOpen={openFullDataset}
              canRerun={Boolean(session.latestRun && !session.isLive)}
              onDownload={(seq, ref) =>
                downloadApiFile(
                  `/api/analysis/runs/${encodeURIComponent(runId)}/datasets/${seq}/csv`,
                  `analysis-${runId}-${ref}.csv`,
                )
              }
            />
          </div>
        ) : centered ? (
          <div className="flex min-h-0 flex-1 flex-col items-center justify-center overflow-y-auto py-8">
            <div className="chat-welcome-measure flex flex-col gap-5">
              <WelcomeHeader variant={variant} boundary={boundaryStats} />
              {session.sendError ? (
                <Notice tone="danger" onDismiss={session.clearSendError}>{session.sendError}</Notice>
              ) : null}
              <div ref={composerBoxRef}>
                <ClientActionUndoBar />
                <ChatComposer
                  draftId={session.draftScopeId}
                  variant={variant}
                  run={null}
                  busy={false}
                  submitting={session.submitting}
                  subject={effectiveSubject}
                  hostState={hostState}
                  onDismissSubject={handleDismissSubject}
                  inputRef={inputRef}
                  onSend={handleSend}
                  onOpenSchedule={onOpenSchedule}
                  hideDisclaimer
                />
              </div>
              <WelcomeExamples variant={variant} examples={examples} onPick={prefillText} />
              <p className="m-0 text-center text-caption text-fg-tertiary">
                {t("结论基于受治理口径与可追溯数据集生成，关键决策请核验引用来源。")}
              </p>
            </div>
          </div>
        ) : (
          <>
            <div className="relative min-h-0 flex-1">
              <div
                ref={scrollRef}
                onScroll={follow.onScroll}
                data-at-bottom={follow.atBottom || undefined}
                className="chat-scroll"
              >
                <div
                  ref={contentRef}
                  onPointerDownCapture={follow.interact}
                  onKeyDownCapture={follow.interact}
                  className="chat-measure flex min-h-full flex-col gap-2 py-5"
                >
                  {isWelcome ? (
                    <WelcomeHero variant={variant} examples={examples} boundary={boundaryStats} onPick={prefillText} />
                  ) : (
                    session.runIds.map((tid, idx) => (
                      <TurnLoader
                        key={tid}
                        id={tid}
                        turnIndex={idx + 1}
                        totalTurns={session.runIds.length}
                        isPage={variant === "page"}
                        isPrimaryHeadingTurn={idx === session.runIds.length - 1}
                        onContinue={session.canFollowup && !session.submitting ? (txt) => void session.continueQuick(txt) : undefined}
                        onPrefillPrompt={prefillText}
                        onNavigateRun={(nextId) => onOpenRun(nextId)}
                        onFocusDataset={handleFocusDataset}
                        onFocusComposer={focusComposer}
                      />
                    ))
                  )}
                  {session.sendError ? (
                    <Notice tone="danger" onDismiss={session.clearSendError}>{session.sendError}</Notice>
                  ) : null}
                </div>
              </div>

              {/* 悬浮“回到底部”按钮（带未读钴蓝点） */}
              <Tooltip content={t("回到底部")} disabled={follow.atBottom}>
                <button
                  type="button"
                  aria-label={t("回到底部")}
                  tabIndex={follow.atBottom ? -1 : 0}
                  aria-hidden={follow.atBottom}
                  onClick={() => follow.toBottom()}
                  className={cn(
                    "avu-reset absolute bottom-3 left-1/2 z-10 grid h-8 w-8 -translate-x-1/2 cursor-pointer place-items-center rounded-full border border-line-strong bg-overlay text-fg-secondary shadow-float transition-all hover:text-fg",
                    follow.atBottom ? "pointer-events-none translate-y-2 opacity-0" : "opacity-100",
                  )}
                >
                  <Icon name="arrowDown" small />
                  {follow.unread ? (
                    <span className="absolute -top-0.5 -right-0.5 h-2.5 w-2.5 rounded-full border-2 border-canvas bg-accent" />
                  ) : null}
                </button>
              </Tooltip>
            </div>

            <div className="chat-compose-dock">
              <div className="chat-compose-dock__scroll">
                <div ref={composerBoxRef} className="chat-measure pt-2 pb-3">
                  <ClientActionUndoBar />
                  <ChatComposer
                    draftId={session.draftScopeId}
                    variant={variant}
                    run={session.latestRun}
                    busy={session.isLive}
                    submitting={session.submitting}
                    subject={effectiveSubject}
                    hostState={hostState}
                    onDismissSubject={handleDismissSubject}
                    inputRef={inputRef}
                    onSend={handleSend}
                    onSteer={session.isRunning ? session.steer : undefined}
                    onStop={session.isLive ? session.stop : undefined}
                    onOpenSchedule={!session.latestRun ? onOpenSchedule : undefined}
                    hideDisclaimer={variant === "panel"}
                  />
                </div>
              </div>
            </div>
          </>
        )}
      </div>

      {/* 右侧可开关上下文与证据面板 */}
      <ErrorBoundary compact resetKey={session.latestRunId} label={t("证据面板渲染异常")}>
        <ContextPanel
          open={contextOpen && Boolean(session.latestRun)}
          onClose={() => {
            setUserToggledContext(true);
            setContextOpen(false);
          }}
          asDrawer={variant === "panel" || narrow || compactWidth}
          run={session.latestRun}
          live={session.isLive}
          onOpenFullDataset={openFullDataset}
        />
      </ErrorBoundary>

      {session.latestRun ? (
        <ConvertDialog open={convertOpen} onOpenChange={setConvertOpen} run={session.latestRun} />
      ) : null}
    </div>
  );
}

export function ChatView(props: ChatViewProps) {
  return (
    <PinToDashboardScope>
      <SelectionProvider enableShortcuts>
        <CrossHighlightProvider>
          <ChatViewInner {...props} />
        </CrossHighlightProvider>
      </SelectionProvider>
    </PinToDashboardScope>
  );
}
