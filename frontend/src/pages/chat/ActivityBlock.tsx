// 思考与工具调用折叠流（复刻 Picus ActivityBlock）：
// - 进行中：单行活动条（转圈 + 当前工具/思考 + 调用数 + 失败红点 + 计时），折叠态下方只展示思考尾巴与最近 2 个调用，不铺满屏幕；
// - 完成后：默认折成一行（“已处理 · 用时 Ns · M 次调用 · D1–Dn” + 失败红点），记忆全局展开偏好与单条状态；
// - 思考块：实时流式可见；已落库思考默认折叠，点开时按 stepId 懒加载 GET /api/analysis/runs/{id}/steps/{step_id}/thinking。
import { useQuery } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";

import { Icon } from "../../components/Icon";
import { TextShimmer } from "../../components/TextShimmer";
import { t } from "../../i18n";
import { Badge, Button, Spinner, Tooltip, cn } from "../../ui";
import { useRunOverlay } from "../analysis/runStream";
import { fetchStepThinking, type ChatRun, type ChatStep } from "./chatApi";
import { getFoldChoice, setFoldChoice, useActivityOpenPref } from "./draftStore";
import { StepRow, TOOL_DISPLAY_NAME, describeStep } from "./StepRow";

function formatElapsed(ms: number, tenths = false): string {
  const sec = ms / 1000;
  if (sec < 10 && tenths) return `${sec.toFixed(1)}s`;
  const total = Math.max(1, Math.round(sec));
  if (total < 60) return `${total}s`;
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${m}m ${s}s`;
}

function tailOf(text: string, size = 140): string {
  const flat = text.trim();
  if (flat.length <= size) return flat;
  const tail = flat.slice(-size);
  const start = tail.search(/[\n。！？.!?]\s*\S/);
  return `…${start >= 0 && start < size / 2 ? tail.slice(start + 1).trimStart() : tail}`;
}

function useTicking(active: boolean) {
  const [, setTick] = useState(0);
  useEffect(() => {
    if (!active) return;
    const id = window.setInterval(() => setTick((n) => n + 1), 1000);
    return () => window.clearInterval(id);
  }, [active]);
}

function StoredThought({ runId, stepId, inlineText }: { runId: string; stepId: string | number; inlineText?: string }) {
  const hasInline = Boolean(inlineText && inlineText.trim());
  const query = useQuery({
    queryKey: ["step-thinking", runId, String(stepId)],
    enabled: !hasInline,
    staleTime: Infinity,
    retry: false,
    queryFn: ({ signal }) => fetchStepThinking(runId, stepId, signal),
  });

  if (hasInline) {
    return <>{inlineText!.trim()}</>;
  }
  if (query.isPending) {
    return <span className="text-fg-tertiary">{t("加载思考过程…")}</span>;
  }
  if (query.isError) {
    return (
      <span className="inline-flex items-center gap-2 text-danger">
        <span>{t("加载思考过程失败")}</span>
        <Button size="xs" variant="secondary" onClick={() => void query.refetch()}>
          {t("重试")}
        </Button>
      </span>
    );
  }
  if (query.data.restricted) {
    return <span className="text-fg-tertiary">{t("思考内容涉及受限数据，已隐藏")}</span>;
  }
  if (!query.data.thinking?.trim()) {
    return <span className="text-fg-tertiary">{t("未保存思考过程")}</span>;
  }
  return <>{query.data.thinking.trim()}</>;
}

function ThoughtBlock({
  runId,
  stepId,
  inlineText,
  streaming,
  durationMs,
}: {
  runId: string;
  stepId?: string | number;
  inlineText?: string;
  streaming?: boolean;
  durationMs?: number | null;
}) {
  const [open, setOpen] = useState(Boolean(streaming));
  const [openedOnce, setOpenedOnce] = useState(open);
  if (open && !openedOnce) setOpenedOnce(true);
  const boxRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (open && streaming && boxRef.current) {
      boxRef.current.scrollTop = boxRef.current.scrollHeight;
    }
  }, [open, streaming, inlineText]);

  const label = streaming
    ? t("正在思考")
    : durationMs
      ? t("已思考 {{duration}}", { duration: formatElapsed(durationMs, true) })
      : t("查看思考过程");

  return (
    <div className="flex flex-col gap-1">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className="avu-reset inline-flex w-fit cursor-pointer items-center gap-1.5 rounded-sm px-1.5 py-0.5 text-caption text-fg-tertiary transition-colors hover:bg-raised hover:text-fg-secondary"
      >
        <Icon name="chevronRight" small className={cn("transition-transform", open && "rotate-90")} />
        <Icon name="brain" small />
        <span>{label}</span>
      </button>
      {open ? (
        <div
          ref={boxRef}
          className="ml-3 max-h-64 overflow-y-auto whitespace-pre-wrap break-words border-l-2 border-line pl-3 text-caption text-fg-secondary"
        >
          {streaming ? (
            inlineText?.trim() || t("思考中…")
          ) : stepId !== undefined && openedOnce ? (
            <StoredThought runId={runId} stepId={stepId} inlineText={inlineText} />
          ) : (
            inlineText?.trim()
          )}
        </div>
      ) : null}
    </div>
  );
}

export interface ActivityBlockProps {
  run: ChatRun;
  live?: boolean;
  turnIndex?: number;
  footer?: ReactNode;
  onFocusDataset?: (refId: string) => void;
}

export function ActivityBlock({ run, live = false, turnIndex, footer, onFocusDataset }: ActivityBlockProps) {
  const overlay = useRunOverlay(live ? run.id : undefined);
  const [openPref, setOpenPref] = useActivityOpenPref();
  const foldKey = `activity:${run.id}`;
  const [ownOpen, setOwnOpen] = useState<boolean | undefined>(() => getFoldChoice(foldKey));
  const open = ownOpen ?? openPref;
  const bodyId = useId();

  const running = live && (run.status === "running" || run.status === "queued");
  const waiting = live && run.status === "waiting";
  useTicking(running);

  const steps: ChatStep[] = run.steps ?? [];
  const datasets = run.datasets ?? [];
  const pendingMessages = (run.messages ?? []).filter((m) => !m.consumed_at);

  const visibleSteps = steps;
  const toolCalls = visibleSteps.filter((s) => s.kind !== "model" && s.tool !== "message");
  const failedCount = toolCalls.filter((s) => s.status !== "ok" && s.status !== "skipped").length;

  const startRef = useRef<number | null>(null);
  if (running && startRef.current === null) {
    startRef.current = overlay?.startedAt ?? (run.created_at ? Date.parse(run.created_at) : Date.now());
  }
  const serverMs = steps.reduce((sum, s) => sum + Number(s.duration_ms ?? 0), 0);
  const liveMs = running && startRef.current ? Math.max(serverMs, Date.now() - startRef.current) : serverMs;

  const activeTool = overlay?.activeTool ?? (run.live?.phase === "tool" ? run.live.tool : null);
  const liveThinking =
    overlay?.thoughts.at(-1)?.text ?? (run.live?.phase === "model" ? run.live.thinking ?? "" : "");
  const thinkingTail = running && !open && liveThinking ? tailOf(liveThinking) : "";
  const recentCalls = running && !open ? toolCalls.slice(-2) : [];

  const datasetRange =
    datasets.length > 1
      ? `${datasets[0].ref}–${datasets[datasets.length - 1].ref}`
      : datasets.length === 1
        ? datasets[0].ref
        : "";

  const toggleOpen = () => {
    const next = !open;
    setOwnOpen(next);
    setFoldChoice(foldKey, next);
  };

  if (!visibleSteps.length && !live && !pendingMessages.length) return null;

  let leadText: string;
  if (running) {
    if (run.status === "queued") leadText = t("排队等待执行");
    else if (activeTool) leadText = t("正在执行 {{tool}}", { tool: TOOL_DISPLAY_NAME[activeTool] ?? activeTool });
    else if (overlay?.uiPreview) leadText = t("正在生成交互视图");
    else leadText = t("正在分析推理");
  } else if (waiting) {
    leadText = t("等待你确认");
  } else if (run.status === "failed") {
    leadText = t("处理失败");
  } else if (run.status === "stopped") {
    leadText = t("已停止");
  } else {
    leadText = liveMs > 0 ? t("已处理 · 用时 {{duration}}", { duration: formatElapsed(liveMs) }) : t("已处理");
  }

  return (
    <section className="chat-activity flex flex-col gap-1" aria-label={t("思考与过程")}>
      <div className="group/fold flex min-h-7 items-center gap-1">
        <button
          type="button"
          aria-expanded={open}
          aria-controls={bodyId}
          onClick={toggleOpen}
          className="avu-reset -ml-1.5 flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5 rounded-sm px-1.5 py-1 text-left text-body-compact text-fg-secondary transition-colors hover:bg-raised hover:text-fg"
        >
          <Icon
            name="chevronRight"
            small
            className={cn("shrink-0 text-fg-tertiary transition-transform", open && "rotate-90")}
          />
          {running ? <Spinner size="xs" label={null} /> : null}
          <TextShimmer active={running} className={cn(run.status === "failed" && "text-danger")}>
            {leadText}
          </TextShimmer>
          {toolCalls.length > 0 ? (
            <span className="shrink-0 text-caption tabular-nums text-fg-tertiary">
              · {t("{{count}} 次调用", { count: toolCalls.length })}
            </span>
          ) : null}
          {failedCount > 0 ? (
            <span className="inline-flex shrink-0 items-center gap-1 text-caption tabular-nums text-danger">
              <span aria-hidden="true">·</span>
              <span className="h-1.5 w-1.5 rounded-full bg-danger" aria-hidden="true" />
              {t("{{count}} 次失败", { count: failedCount })}
            </span>
          ) : null}
          {datasetRange ? (
            <span className="shrink-0 font-code text-mono-micro text-fg-tertiary">· {datasetRange}</span>
          ) : null}
          {running && liveMs > 0 ? (
            <span className="shrink-0 font-code text-mono-micro tabular-nums text-fg-tertiary">
              · {formatElapsed(liveMs)}
            </span>
          ) : null}
        </button>

        <Tooltip content={openPref ? t("默认收起思考过程") : t("默认展开思考过程")}>
          <button
            type="button"
            aria-label={openPref ? t("默认收起思考过程") : t("默认展开思考过程")}
            aria-pressed={openPref}
            onClick={() => setOpenPref(!openPref)}
            className={cn(
              "avu-reset inline-flex h-6 w-6 shrink-0 cursor-pointer items-center justify-center rounded-sm text-fg-tertiary opacity-0 transition-opacity group-hover/fold:opacity-100 focus-visible:opacity-100 hover:bg-raised hover:text-fg",
              openPref && "opacity-100 text-accent-text",
            )}
          >
            <Icon name="pin" small />
          </button>
        </Tooltip>
      </div>

      {/* 折叠态下的轻量实时预览：思考尾巴 + 最近 2 个工具调用（不铺满整屏） */}
      {!open && running ? (
        <div className="ml-4 flex flex-col gap-1 border-l border-line-subtle pl-3">
          {thinkingTail ? (
            <p className="m-0 truncate text-caption text-fg-tertiary">{thinkingTail}</p>
          ) : null}
          {recentCalls.map((s) => {
            const d = describeStep(s);
            const bad = s.status !== "ok" && s.status !== "skipped";
            return (
              <div key={s.seq} className="flex items-center gap-1.5 text-caption text-fg-tertiary">
                <Icon
                  name={bad ? "error" : "success"}
                  small
                  className={bad ? "text-danger" : "text-ok"}
                />
                <span className="shrink-0 text-fg-secondary">{d.title}</span>
                {d.detail ? <span className="min-w-0 truncate">{d.detail}</span> : null}
              </div>
            );
          })}
        </div>
      ) : null}

      {/* 运行中待生效插话提示 */}
      {pendingMessages.length > 0 ? (
        <div className="ml-4 flex flex-col gap-1">
          {pendingMessages.map((m) => (
            <div key={m.id} className="flex items-center gap-2 rounded-md border border-line-subtle bg-raised px-2.5 py-1.5 text-caption">
              <Badge tone="warn" size="sm">{t("待生效")}</Badge>
              <span className="min-w-0 flex-1 truncate text-fg">{m.text}</span>
            </div>
          ))}
        </div>
      ) : null}

      {/* 服务端提示（如重试/接近预算） */}
      {overlay?.notices.map((n, i) => (
        <p key={i} className="m-0 ml-4 text-caption text-fg-tertiary">
          {n.message}
        </p>
      ))}

      {/* 展开态：完整时间线（仅展开时挂载，保持长会话轻快） */}
      <div id={bodyId} className="chat-fold" data-open={open}>
        <div>
          {open ? (
            <div className="mt-1 ml-2 flex flex-col gap-1.5 border-l border-line-subtle pl-3 pb-1">
              {visibleSteps.map((s) => {
                if (s.tool === "message") {
                  const txt = describeStep(s).userText;
                  return (
                    <div key={s.seq} className="flex items-center gap-2 rounded-md bg-accent-subtle/60 px-2.5 py-1.5 text-caption">
                      <Badge tone="accent" size="sm">{t("已生效")}</Badge>
                      <span className="text-fg">{txt}</span>
                    </div>
                  );
                }
                if (s.kind === "model") {
                  const o = (s.output ?? {}) as Record<string, unknown>;
                  const inlineThinking = typeof o.thinking === "string" ? o.thinking : "";
                  const hasStored = Boolean(s.id ?? s.seq);
                  const modelText = typeof o.text === "string" ? o.text : "";
                  if (!inlineThinking && !modelText && !hasStored) return null;
                  return (
                    <div key={s.seq} className="flex flex-col gap-1">
                      <ThoughtBlock
                        runId={run.id}
                        stepId={s.id ?? s.seq}
                        inlineText={inlineThinking}
                        durationMs={typeof s.duration_ms === "number" ? s.duration_ms : null}
                      />
                      {modelText ? <p className="m-0 ml-4 text-caption text-fg-secondary">{modelText}</p> : null}
                    </div>
                  );
                }
                return (
                  <StepRow
                    key={s.seq}
                    step={s}
                    runId={run.id}
                    datasets={datasets}
                    turnIndex={turnIndex}
                    onFocusDataset={onFocusDataset}
                  />
                );
              })}

              {running && liveThinking ? (
                <ThoughtBlock runId={run.id} inlineText={liveThinking} streaming />
              ) : null}

              {running && activeTool ? (
                <StepRow
                  step={{
                    seq: (steps.at(-1)?.seq ?? 0) + 1,
                    kind: "tool",
                    tool: activeTool,
                    status: "running",
                    args: overlay?.activeArgs ?? run.live?.args ?? {},
                    output: {},
                  }}
                  runId={run.id}
                  datasets={datasets}
                  running
                />
              ) : null}

              {footer && !live ? <div className="mt-1 border-t border-line-subtle pt-2">{footer}</div> : null}
            </div>
          ) : null}
        </div>
      </div>
    </section>
  );
}
