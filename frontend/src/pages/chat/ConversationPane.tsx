// 可折叠会话列表栏（复刻 Picus ConversationPane，融合 Avelis 置顶/搜索/8s 撤销归档/删除确认）：
// 按 置顶 / 今天 / 昨天 / 更早 分组，桌面端可平滑折叠为 0px，窄屏自动切为左侧抽屉。
import { useMemo, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router";

import { errorText, useTimeZone } from "../../api/hooks";
import { Icon } from "../../components/Icon";
import { isImeComposing } from "../../components/shortcuts";
import { t } from "../../i18n";
import { useArchivedCount, useConversations } from "../../layout/Conversations";
import {
  Button,
  ConfirmDialog,
  DropdownMenu,
  EmptyState,
  IconButton,
  Input,
  Skeleton,
  StatusDot,
  cn,
  useToast,
} from "../../ui";
import {
  archiveConversationApi,
  deleteConversationApi,
  renameConversationApi,
  restoreConversationApi,
  type ChatConversation,
} from "./chatApi";
import { togglePinnedConversation, usePinnedConversations } from "./draftStore";

type DayGroup = "pinned" | "today" | "yesterday" | "earlier";
const GROUP_ORDER: DayGroup[] = ["pinned", "today", "yesterday", "earlier"];
const LIVE_STATUS = new Set(["queued", "running", "waiting"]);

const isPlaceholderTitle = (s?: string | null) => {
  const trimmed = s?.trim();
  return !trimmed || trimmed === "分析未完成" || trimmed === "Analysis incomplete";
};

const titleOf = (c: ChatConversation) =>
  (!isPlaceholderTitle(c.display_title) ? c.display_title!.trim() : undefined) ||
  (!isPlaceholderTitle(c.title) ? c.title.trim() : undefined) ||
  c.question;

function dayKey(date: Date, tz?: string): string {
  try {
    return new Intl.DateTimeFormat("en-CA", {
      timeZone: tz || undefined,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).format(date);
  } catch {
    return date.toISOString().slice(0, 10);
  }
}

function groupConversations(items: ChatConversation[], pinned: Set<string>, tz?: string) {
  const now = new Date();
  const today = dayKey(now, tz);
  const yesterday = dayKey(new Date(now.getTime() - 86_400_000), tz);

  const buckets = new Map<DayGroup, ChatConversation[]>();
  for (const item of items) {
    let group: DayGroup;
    if (pinned.has(item.id)) {
      group = "pinned";
    } else {
      const d = dayKey(new Date(item.updated_at), tz);
      group = d === today ? "today" : d === yesterday ? "yesterday" : "earlier";
    }
    const list = buckets.get(group);
    if (list) list.push(item);
    else buckets.set(group, [item]);
  }
  return GROUP_ORDER.filter((g) => buckets.has(g)).map((group) => ({
    group,
    items: buckets.get(group) ?? [],
  }));
}

const GROUP_LABEL: Record<DayGroup, string> = {
  pinned: t("置顶"),
  today: t("今天"),
  yesterday: t("昨天"),
  earlier: t("更早"),
};

function statusTone(status: string): "ok" | "accent" | "warn" | "danger" | "neutral" {
  if (status === "succeeded") return "ok";
  if (status === "running" || status === "queued") return "accent";
  if (status === "waiting") return "warn";
  if (status === "failed") return "danger";
  return "neutral";
}

export interface ConversationPaneProps {
  currentRunId?: string;
  onSelectRun: (runId: string) => void;
  onNew: () => void;
  onDeletedCurrent: () => void;
  onClose?: () => void;
  closeLabel?: string;
}

export function ConversationPane({
  currentRunId,
  onSelectRun,
  onNew,
  onDeletedCurrent,
  onClose,
  closeLabel,
}: ConversationPaneProps) {
  const tz = useTimeZone();
  const qc = useQueryClient();
  const toast = useToast();
  const list = useConversations(false);
  const { data: archivedCount = 0 } = useArchivedCount();
  const pinned = usePinnedConversations();

  const [query, setQuery] = useState("");
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameText, setRenameText] = useState("");
  const [deleting, setDeleting] = useState<ChatConversation | null>(null);

  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ["analysis-conversations"] });
    void qc.invalidateQueries({ queryKey: ["analysis-conversation"] });
    void qc.invalidateQueries({ queryKey: ["analysis-runs"] });
  };

  const items = list.data ?? [];
  const groups = useMemo(() => {
    const q = query.trim().toLowerCase();
    const filtered = q
      ? items.filter(
          (c) => titleOf(c).toLowerCase().includes(q) || c.question.toLowerCase().includes(q),
        )
      : items;
    return groupConversations(filtered, pinned, tz);
  }, [items, query, pinned, tz]);

  const isCurrent = (c: ChatConversation) =>
    Boolean(currentRunId && (currentRunId === c.latest_run_id || currentRunId === c.id));

  const handleRenameSubmit = async (c: ChatConversation) => {
    const next = renameText.trim();
    setRenamingId(null);
    if (!next || next === titleOf(c)) return;
    try {
      await renameConversationApi(c.id, next);
      refresh();
    } catch (err) {
      toast.error(t("重命名失败"), { description: errorText(err) });
    }
  };

  const handleArchive = async (c: ChatConversation) => {
    try {
      await archiveConversationApi(c.id);
      refresh();
      if (isCurrent(c)) onDeletedCurrent();
      toast.toast({
        tone: "info",
        title: t("已归档“{{title}}”", { title: titleOf(c) }),
        duration: 8000,
        action: {
          label: t("撤销"),
          onClick: () => {
            void restoreConversationApi(c.id).then(refresh);
          },
        },
      });
    } catch (err) {
      toast.error(t("归档失败"), { description: errorText(err) });
    }
  };

  return (
    <div className="chat-conv-pane flex h-full flex-col bg-sidebar text-fg">
      {/* 顶部操作栏 */}
      <div className="flex h-14 shrink-0 items-center gap-1.5 border-b border-line-subtle px-3">
        <Button size="sm" variant="secondary" className="flex-1 justify-start" onClick={onNew}>
          <Icon name="plus" small />
          <span>{t("新建提问")}</span>
        </Button>
        {onClose ? (
          <IconButton
            size="sm"
            variant="ghost"
            label={closeLabel ?? t("收起会话栏")}
            icon={<Icon name="sidebar" small />}
            onClick={onClose}
          />
        ) : null}
      </div>

      {/* 搜索框 */}
      <div className="shrink-0 px-3 pt-2.5 pb-2">
        <Input
          size="sm"
          value={query}
          placeholder={t("搜索对话…")}
          aria-label={t("搜索对话…")}
          prefix={<Icon name="search" small />}
          suffix={
            query ? (
              <button
                type="button"
                aria-label={t("清除")}
                onClick={() => setQuery("")}
                className="avu-reset cursor-pointer text-fg-tertiary hover:text-fg"
              >
                <Icon name="close" small />
              </button>
            ) : null
          }
          onChange={(e) => setQuery(e.target.value)}
        />
      </div>

      {/* 分组会话列表 */}
      <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-3">
        {list.isPending ? (
          <div className="flex flex-col gap-2 px-1 py-2">
            <Skeleton variant="text" lines={4} />
          </div>
        ) : groups.length === 0 ? (
          <div className="px-2 py-6">
            <EmptyState
              size="sm"
              icon={<Icon name="chat" />}
              title={query ? t("没有匹配的对话") : t("暂无历史对话")}
            />
          </div>
        ) : (
          groups.map(({ group, items: groupItems }) => (
            <div key={group} className="mb-3">
              <div className="px-2 py-1 text-micro text-fg-tertiary">{GROUP_LABEL[group]}</div>
              <div className="flex flex-col gap-0.5">
                {groupItems.map((c) => {
                  const active = isCurrent(c);
                  const live = LIVE_STATUS.has(c.status);
                  const isPinned = pinned.has(c.id);

                  if (renamingId === c.id) {
                    return (
                      <form
                        key={c.id}
                        className="px-1 py-0.5"
                        onSubmit={(e) => {
                          e.preventDefault();
                          void handleRenameSubmit(c);
                        }}
                      >
                        <Input
                          size="sm"
                          autoFocus
                          maxLength={80}
                          value={renameText}
                          aria-label={t("对话名称")}
                          onFocus={(e) => e.currentTarget.select()}
                          onChange={(e) => setRenameText(e.target.value)}
                          onBlur={() => void handleRenameSubmit(c)}
                          onKeyDown={(e) => {
                            if (isImeComposing(e)) return;
                            if (e.key === "Escape") {
                              e.preventDefault();
                              setRenamingId(null);
                            }
                          }}
                        />
                      </form>
                    );
                  }

                  return (
                    <div
                      key={c.id}
                      className={cn(
                        "group flex items-center gap-1 rounded-sm px-2 py-1.5 transition-colors",
                        active
                          ? "bg-accent-subtle text-accent-text"
                          : "text-fg-secondary hover:bg-raised hover:text-fg",
                      )}
                    >
                      <button
                        type="button"
                        aria-current={active ? "page" : undefined}
                        title={titleOf(c)}
                        onClick={() => onSelectRun(c.latest_run_id)}
                        className="avu-reset flex min-w-0 flex-1 cursor-pointer items-center gap-2 text-left"
                      >
                        <StatusDot tone={statusTone(c.status)} size="sm" pulse={live} />
                        <span className={cn("min-w-0 flex-1 truncate text-body-compact", active && "font-medium")}>
                          {titleOf(c)}
                        </span>
                      </button>

                      <DropdownMenu
                        align="end"
                        trigger={
                          <button
                            type="button"
                            aria-label={t("{{title}} 的更多操作", { title: titleOf(c) })}
                            className="avu-reset inline-flex h-6 w-6 shrink-0 cursor-pointer items-center justify-center rounded-xs text-fg-tertiary opacity-0 transition-opacity group-hover:opacity-100 focus-visible:opacity-100 hover:bg-active hover:text-fg"
                          >
                            <Icon name="more" small />
                          </button>
                        }
                        items={[
                          {
                            key: "pin",
                            label: isPinned ? t("取消置顶") : t("置顶对话"),
                            icon: <Icon name="pin" small />,
                            onSelect: () => togglePinnedConversation(c.id),
                          },
                          {
                            key: "rename",
                            label: t("重命名"),
                            icon: <Icon name="edit" small />,
                            onSelect: () => {
                              setRenameText(titleOf(c));
                              setRenamingId(c.id);
                            },
                          },
                          {
                            key: "archive",
                            label: t("归档"),
                            icon: <Icon name="archive" small />,
                            disabled: live,
                            onSelect: () => void handleArchive(c),
                          },
                          "separator",
                          {
                            key: "delete",
                            label: t("删除"),
                            icon: <Icon name="trash" small />,
                            tone: "danger",
                            disabled: live,
                            onSelect: () => setDeleting(c),
                          },
                        ]}
                      />
                    </div>
                  );
                })}
              </div>
            </div>
          ))
        )}
      </div>

      {/* 底部快捷入口 */}
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-1 border-t border-line-subtle px-2.5 py-2 text-caption text-fg-tertiary">
        <Link
          to="/analysis/archived"
          className="inline-flex items-center gap-1 rounded-sm px-1.5 py-1 text-fg-secondary transition-colors hover:bg-raised hover:text-fg"
        >
          <Icon name="archive" small />
          <span>{t("已归档")}</span>
          {archivedCount ? (
            <span className="tabular-nums text-fg-tertiary">({archivedCount})</span>
          ) : null}
        </Link>
        <div className="flex min-w-0 flex-wrap items-center gap-1">
          <Link
            to="/analysis/tasks"
            className="inline-flex items-center gap-1 rounded-sm px-1.5 py-1 text-fg-secondary transition-colors hover:bg-raised hover:text-fg"
          >
            <Icon name="schedule" small />
            <span>{t("定时")}</span>
          </Link>
          <Link
            to="/analysis/experiences"
            className="inline-flex items-center gap-1 rounded-sm px-1.5 py-1 text-fg-secondary transition-colors hover:bg-raised hover:text-fg"
          >
            <Icon name="experience" small />
            <span>{t("经验")}</span>
          </Link>
        </div>
      </div>

      <ConfirmDialog
        open={Boolean(deleting)}
        onOpenChange={(open) => !open && setDeleting(null)}
        title={t("删除这段对话？")}
        tone="danger"
        confirmLabel={t("删除")}
        description={
          deleting
            ? t("“{{title}}”的 {{count}} 轮分析、过程记录和数据集会被永久删除，不能恢复。已保存的个人经验和提交的关联路径不受影响。", {
                title: titleOf(deleting),
                count: deleting.turn_count,
              })
            : undefined
        }
        onConfirm={async () => {
          if (!deleting) return;
          const target = deleting;
          await deleteConversationApi(target.id);
          refresh();
          if (isCurrent(target)) onDeletedCurrent();
          toast.info(t("已删除“{{title}}”", { title: titleOf(target) }));
          setDeleting(null);
        }}
      />
    </div>
  );
}
