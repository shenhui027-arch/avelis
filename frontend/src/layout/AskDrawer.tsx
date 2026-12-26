// 全局非模态 AI 助手侧边抽屉（复刻 Picus AssistantDrawer + DockPanel，Ctrl/⌘+I 切换）：
// - 无遮罩、无焦点陷阱；>=1280px 作为应用第 3 列挤占宽度，<1280px 浮层停靠右缘
// - 打开后常驻挂载（Shell.tsx 按 dock.mounted 保持渲染），关闭或切页不中断流式、不丢草稿
// - 复用 <ChatView variant="panel" />，支持当前页面 PageSubject 芯片、历史快切、新建与“展开为页面”
import { useEffect, useRef } from "react";
import { useLocation, useNavigate } from "react-router";

import { Icon } from "../components/Icon";
import { isImeComposing } from "../components/shortcuts";
import { t } from "../i18n";
import { Badge, Checkbox, DropdownMenu, IconButton, StatusDot, Tooltip, cn } from "../ui";
import { ChatView, type ChatHeaderInfo } from "../pages/chat/ChatView";
import { askDock, useAskDock } from "./askDock";
import { useConversations } from "./Conversations";
import { resolveChatContext, summarizeHostState, useHostContext, type HostState } from "./hostContext";

function onChatRoute(pathname: string): boolean {
  return (
    pathname === "/chat" ||
    pathname.startsWith("/chat/") ||
    pathname === "/analysis" ||
    pathname.startsWith("/analysis/runs/")
  );
}

function DockHistoryMenu({
  currentRunId,
  onSelect,
}: {
  currentRunId?: string;
  onSelect: (runId: string) => void;
}) {
  const list = useConversations(false);
  const items = (list.data ?? []).slice(0, 12);

  return (
    <DropdownMenu
      align="end"
      trigger={
        <IconButton
          size="sm"
          variant="ghost"
          label={t("最近对话")}
          icon={<Icon name="history" small />}
        />
      }
      items={
        items.length === 0
          ? [{ key: "empty", label: t("暂无历史对话"), disabled: true, onSelect: () => undefined }]
          : items.map((c) => {
              const title = c.display_title || c.title || c.question;
              const active = currentRunId === c.latest_run_id;
              return {
                key: c.id,
                label: title.length > 36 ? `${title.slice(0, 36)}…` : title,
                icon: (
                  <StatusDot
                    size="sm"
                    tone={
                      c.status === "succeeded"
                        ? "ok"
                        : c.status === "failed"
                          ? "danger"
                          : c.status === "running" || c.status === "queued"
                            ? "accent"
                            : "neutral"
                    }
                  />
                ),
                disabled: active,
                onSelect: () => onSelect(c.latest_run_id),
              };
            })
      }
    />
  );
}

function DockHeader({
  info,
  currentRunId,
  onSelectRun,
  onClose,
}: {
  info: ChatHeaderInfo;
  currentRunId?: string;
  onSelectRun: (runId: string | undefined) => void;
  onClose: () => void;
}) {
  const navigate = useNavigate();

  return (
    <header className="flex h-14 shrink-0 items-center gap-1 border-b border-line bg-surface pr-2 pl-4">
      <Icon name="sparkle" small className="mr-1 shrink-0 text-accent-text" />
      <Tooltip content={info.title}>
        <h2 className="m-0 min-w-0 flex-1 truncate pr-1 text-title text-fg">{info.title}</h2>
      </Tooltip>

      {info.run ? (
        <IconButton
          size="sm"
          variant={info.contextOpen ? "subtle" : "ghost"}
          label={t("证据与上下文")}
          icon={<Icon name="inspector" small />}
          onClick={info.onToggleContext}
        />
      ) : null}

      <DockHistoryMenu currentRunId={currentRunId} onSelect={(id) => onSelectRun(id)} />

      <IconButton
        size="sm"
        variant="ghost"
        label={t("新建提问")}
        icon={<Icon name="edit" small />}
        onClick={() => onSelectRun(undefined)}
      />

      <IconButton
        size="sm"
        variant="ghost"
        label={t("展开为整页")}
        disabled={info.busy}
        icon={<Icon name="expand" small />}
        onClick={() => {
          onClose();
          navigate(currentRunId ? `/analysis/runs/${currentRunId}` : "/analysis");
        }}
      />

      <IconButton
        size="sm"
        variant="ghost"
        label={t("关闭")}
        icon={<Icon name="close" small />}
        onClick={onClose}
      />
    </header>
  );
}

function HostContextBar({ cardName, resolved }: { cardName?: string; resolved: HostState | null }) {
  const host = useHostContext();
  if (!host.active) return null;
  const state = resolved ?? host.active.hostState;
  const summary = summarizeHostState(state);
  const omitted = "omitted_selection_count" in state ? state.omitted_selection_count : 0;
  const label = cardName || host.active.label || summary.detail;

  return (
    <div
      data-testid="host-context-bar"
      className="flex shrink-0 flex-wrap items-center gap-x-2 gap-y-1 border-b border-line-subtle bg-raised/60 px-3 py-1.5 text-caption"
    >
      <label className="flex min-w-0 flex-1 cursor-pointer items-center gap-2">
        <Checkbox
          size="sm"
          checked={host.includeInChat}
          aria-label={t("附带当前页面上下文")}
          onCheckedChange={(checked) => host.setIncludeInChat(Boolean(checked))}
        />
        <span
          className={cn(
            "inline-flex min-w-0 flex-1 items-center gap-1.5 truncate",
            !host.includeInChat && "opacity-60 line-through",
          )}
        >
          <Badge tone={host.includeInChat ? "accent" : "neutral"} size="sm">
            {summary.pageLabel}
          </Badge>
          <Tooltip content={label}>
            <span className="min-w-0 truncate font-medium text-fg">{label}</span>
          </Tooltip>
        </span>
      </label>
      <span className="shrink-0 text-micro text-fg-tertiary">
        {host.includeInChat ? t("已附带") : t("未附带")}
      </span>
      {host.includeInChat && summary.chips.length > 0 && (
        <div className="flex w-full min-w-0 flex-wrap gap-1">
          {summary.chips.slice(0, 2).map((chip, index) => (
            <span
              key={index}
              title={chip}
              className="max-w-full truncate rounded-xs bg-surface px-1.5 py-0.5 text-caption tabular-nums text-fg-secondary"
            >
              {chip}
            </span>
          ))}
        </div>
      )}
      {host.includeInChat && !!omitted && (
        <span role="status" className="w-full text-caption text-fg-secondary">
          {t("本次提问省略了 {{count}} 个选中项，页面选择保持不变", { count: omitted })}
        </span>
      )}
    </div>
  );
}

export interface AskDrawerProps {
  open?: boolean;
  onClose: () => void;
}

export function AskDrawer({ open = true, onClose }: AskDrawerProps) {
  const { pathname } = useLocation();
  const dock = useAskDock();
  const host = useHostContext();
  const context = resolveChatContext(host, dock.subject);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const asideRef = useRef<HTMLElement>(null);
  const onChat = onChatRoute(pathname);

  // 在主对话页时自动收起抽屉，避免同一对话出现两份
  useEffect(() => {
    if (onChat && open) {
      askDock.close();
      document.querySelector<HTMLTextAreaElement>("main textarea")?.focus();
    }
  }, [onChat, open]);

  // 打开抽屉时把焦点放到输入框
  useEffect(() => {
    if (!open || onChat) return;
    const timer = window.setTimeout(() => {
      inputRef.current?.focus({ preventScroll: true });
    }, 60);
    return () => window.clearTimeout(timer);
  }, [open, onChat]);

  const effectiveOpen = open && !onChat;
  const prevEffectiveRef = useRef<boolean | null>(null);

  // 抽屉开关过渡期间打标 dockTransitioning（260ms），结束后清除并派发 avelis:layout-settled，
  // 供 EChart.tsx 在过渡期间暂缓逐帧 resize，落定瞬间一次性平滑重绘。
  useEffect(() => {
    const prev = prevEffectiveRef.current;
    prevEffectiveRef.current = effectiveOpen;
    if (prev === null && !effectiveOpen) return;
    if (prev === effectiveOpen) return;

    const reduced =
      typeof window !== "undefined" &&
      window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    if (reduced) {
      delete document.documentElement.dataset.dockTransitioning;
      window.dispatchEvent(new Event("avelis:layout-settled"));
      return;
    }

    document.documentElement.dataset.dockTransitioning = "true";
    const timer = window.setTimeout(() => {
      delete document.documentElement.dataset.dockTransitioning;
      window.dispatchEvent(new Event("avelis:layout-settled"));
    }, 260);
    return () => {
      window.clearTimeout(timer);
      delete document.documentElement.dataset.dockTransitioning;
    };
  }, [effectiveOpen]);

  return (
    <aside
      ref={asideRef}
      role="complementary"
      aria-label={t("问 Avelis")}
      aria-hidden={!effectiveOpen}
      inert={!effectiveOpen ? true : undefined}
      data-state={effectiveOpen ? "open" : "closed"}
      onKeyDown={(e) => {
        if (e.key !== "Escape" || e.defaultPrevented || isImeComposing(e)) return;
        e.preventDefault();
        onClose();
      }}
      className="chat-ask-dock"
    >
      <div className="chat-ask-dock__inner">
        <ChatView
          runId={dock.runId}
          variant="panel"
          onOpenRun={(id) => dock.setRunId(id)}
          subject={context.subject}
          hostState={context.hostState}
          onDismissSubject={host.active ? () => host.setIncludeInChat(false) : dock.dismissSubject}
          initialPrompt={dock.prompt}
          inputRef={inputRef}
          header={(info) => (
            <>
              <DockHeader
                info={info}
                currentRunId={dock.runId}
                onSelectRun={(id) => dock.setRunId(id)}
                onClose={onClose}
              />
              <HostContextBar resolved={context.hostState} cardName={context.subject?.kind === "dashboard_card" ? context.subject.name : undefined} />
            </>
          )}
        />
      </div>
    </aside>
  );
}
