// 对话顶栏（复刻 Picus TitleBar，彻底修复旧 ask-answer 白色吸顶条遮挡下方内容的缺陷）：
// 固定 56px 高度 + 清晰下边框；左侧会话栏开关/新建/行内重命名/⋯菜单（行内删除二次确认），
// 右侧核验徽章、三合一转化按钮与证据/上下文面板开关。
import { useEffect, useState, type Ref } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { errorText } from "../../api/hooks";
import { Icon } from "../../components/Icon";
import { isImeComposing } from "../../components/shortcuts";
import { t } from "../../i18n";
import { Badge, Button, DropdownMenu, IconButton, Input, cn, useToast } from "../../ui";
import {
  archiveConversationApi,
  compactChatRun,
  deleteConversationApi,
  renameConversationApi,
  restoreConversationApi,
  type ChatRun,
} from "./chatApi";

export interface TitleBarProps {
  conversationId?: string;
  title: string;
  run?: ChatRun | null;
  busy?: boolean;
  isWelcome?: boolean;
  paneShown: boolean;
  paneButtonRef?: Ref<HTMLButtonElement>;
  onOpenPane: () => void;
  onNew: () => void;
  onDeleted: () => void;
  onOpenConvert?: () => void;
  contextOpen: boolean;
  onToggleContext: () => void;
  datasetCount: number;
}

export function TitleBar({
  conversationId,
  title,
  run,
  busy = false,
  isWelcome = false,
  paneShown,
  paneButtonRef,
  onOpenPane,
  onNew,
  onDeleted,
  onOpenConvert,
  contextOpen,
  onToggleContext,
  datasetCount,
}: TitleBarProps) {
  const qc = useQueryClient();
  const toast = useToast();

  const [editing, setEditing] = useState(false);
  const [editText, setEditText] = useState("");
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [pending, setPending] = useState(false);

  useEffect(() => {
    setEditing(false);
    setConfirmDelete(false);
  }, [conversationId, run?.id]);

  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ["analysis-conversations"] });
    void qc.invalidateQueries({ queryKey: ["analysis-conversation"] });
    void qc.invalidateQueries({ queryKey: ["analysis-runs"] });
  };

  const saveRename = async () => {
    if (!conversationId) return;
    const next = editText.trim();
    if (!next || next === title) {
      setEditing(false);
      return;
    }
    setPending(true);
    try {
      await renameConversationApi(conversationId, next);
      refresh();
      setEditing(false);
    } catch (err) {
      toast.error(t("重命名失败"), { description: errorText(err) });
    } finally {
      setPending(false);
    }
  };

  const handleCompact = async () => {
    if (!run || busy) return;
    try {
      await compactChatRun(run.id);
      toast.success(t("已提交上下文压缩"));
      void qc.invalidateQueries({ queryKey: ["analysis-run", run.id] });
    } catch (err) {
      toast.error(t("压缩上下文失败"), { description: errorText(err) });
    }
  };

  const handleArchive = async () => {
    if (!conversationId) return;
    try {
      await archiveConversationApi(conversationId);
      refresh();
      onDeleted();
      toast.toast({
        tone: "info",
        title: t("已归档“{{title}}”", { title }),
        duration: 8000,
        action: {
          label: t("撤销"),
          onClick: () => {
            void restoreConversationApi(conversationId).then(refresh);
          },
        },
      });
    } catch (err) {
      toast.error(t("归档失败"), { description: errorText(err) });
    }
  };

  const handleDelete = async () => {
    if (!conversationId) return;
    setPending(true);
    try {
      await deleteConversationApi(conversationId);
      refresh();
      setConfirmDelete(false);
      onDeleted();
      toast.info(t("已删除“{{title}}”", { title }));
    } catch (err) {
      toast.error(t("删除失败"), { description: errorText(err) });
    } finally {
      setPending(false);
    }
  };

  const statusBadge = (() => {
    if (!run) return null;
    if (run.status === "running" || run.status === "queued") {
      return <Badge tone="accent" dot size="sm">{t("分析中")}</Badge>;
    }
    if (run.status === "waiting") {
      return <Badge tone="warn" dot size="sm">{t("待确认")}</Badge>;
    }
    if (run.status === "failed") {
      return <Badge tone="danger" dot size="sm">{t("失败")}</Badge>;
    }
    if (run.status === "stopped") {
      return <Badge tone="neutral" dot size="sm">{t("已停止")}</Badge>;
    }
    if (run.status === "succeeded") {
      return run.verified ? (
        <Badge tone="ok" icon={<Icon name="verified" small />} size="sm">
          {t("核验通过")}
        </Badge>
      ) : (
        <Badge tone="warn" icon={<Icon name="alert" small />} size="sm">
          {t("有未核实")}
        </Badge>
      );
    }
    return null;
  })();

  const canConvert = Boolean(
    run &&
      run.status === "succeeded" &&
      (run.report as { kind?: string } | null)?.kind !== "lookup" &&
      (run.report as { kind?: string } | null)?.kind !== "chart" &&
      run.deliverable !== "dashboard" &&
      onOpenConvert,
  );

  return (
    <header
      className={cn(
        "flex h-14 shrink-0 items-center gap-1.5 border-b bg-base px-2.5 transition-colors tablet:gap-2 tablet:px-4",
        isWelcome ? "border-transparent" : "border-line",
      )}
    >
      {!paneShown ? (
        <div
          className={cn(
            "flex shrink-0 items-center gap-1",
            !isWelcome && "mr-0.5 border-r border-line-subtle pr-2",
          )}
        >
          <Button
            size="sm"
            variant="secondary"
            ref={paneButtonRef}
            aria-label={t("会话列表")}
            title={t("会话列表")}
            onClick={onOpenPane}
          >
            <Icon name="history" small />
            <span className="hidden tablet:inline">{t("会话列表")}</span>
          </Button>
          {!isWelcome ? (
            <IconButton
              size="sm"
              variant="ghost"
              label={t("新建提问")}
              icon={<Icon name="plus" small />}
              onClick={onNew}
            />
          ) : null}
        </div>
      ) : null}

      {editing ? (
        <form
          className="flex min-w-0 flex-1 items-center gap-1.5"
          onSubmit={(e) => {
            e.preventDefault();
            void saveRename();
          }}
        >
          <Input
            size="sm"
            autoFocus
            maxLength={100}
            value={editText}
            aria-label={t("对话名称")}
            wrapperClassName="max-w-md flex-1"
            onChange={(e) => setEditText(e.target.value)}
            onKeyDown={(e) => {
              if (isImeComposing(e)) return;
              if (e.key === "Escape") setEditing(false);
            }}
          />
          <IconButton
            size="sm"
            variant="ghost"
            type="submit"
            disabled={pending}
            label={t("保存")}
            className="text-ok"
            icon={<Icon name="check" small />}
          />
          <IconButton
            size="sm"
            variant="ghost"
            label={t("取消")}
            icon={<Icon name="close" small />}
            onClick={() => setEditing(false)}
          />
        </form>
      ) : confirmDelete ? (
        <div role="group" aria-label={t("确认删除")} className="flex min-w-0 flex-1 flex-wrap items-center gap-2 text-body-compact text-fg-secondary">
          <span>{t("确定永久删除这段对话及全部数据集？")}</span>
          <Button size="xs" variant="danger" loading={pending} onClick={() => void handleDelete()}>
            {t("确认删除")}
          </Button>
          <Button size="xs" variant="secondary" autoFocus onClick={() => setConfirmDelete(false)}>
            {t("取消")}
          </Button>
        </div>
      ) : (
        <>
          <div className="flex min-w-0 flex-1 items-center gap-1">
            {(() => {
              // 当非欢迎态且当前运行没有独立报告标题（如取数/运行中）时，顶栏承担全页唯一 H1；
              // 有报告标题时由 RunTurnView 承担唯一 H1，避免重复 heading strict-mode 冲突。
              const hasReportHeading = Boolean(
                run &&
                (run.status === "succeeded" || run.status === "stopped") &&
                (run.report as { kind?: string; title?: string } | null)?.title &&
                (run.report as { kind?: string } | null)?.kind !== "lookup" &&
                (run.report as { kind?: string } | null)?.kind !== "chart" &&
                run.deliverable !== "dashboard",
              );
              const useH1 = !isWelcome && !hasReportHeading;
              return useH1 ? (
                <h1 className="m-0 min-w-0 truncate text-heading text-fg" title={title}>
                  {title}
                </h1>
              ) : (
                <span
                  className={cn(
                    "min-w-0 truncate text-heading text-fg",
                    isWelcome && "av-sr",
                  )}
                  title={title}
                >
                  {title}
                </span>
              );
            })()}

            {conversationId ? (
              <DropdownMenu
                align="start"
                trigger={
                  <IconButton
                    size="sm"
                    variant="ghost"
                    label={t("对话操作")}
                    icon={<Icon name="more" small />}
                  />
                }
                items={[
                  {
                    key: "rename",
                    label: t("重命名"),
                    icon: <Icon name="edit" small />,
                    onSelect: () => {
                      setEditText(title);
                      setEditing(true);
                    },
                  },
                  ...(canConvert
                    ? [
                        {
                          key: "convert",
                          label: t("转化 / 导出"),
                          icon: <Icon name="file" small />,
                          onSelect: () => onOpenConvert?.(),
                        },
                      ]
                    : []),
                  ...(run
                    ? [
                        {
                          key: "compact",
                          label: t("压缩上下文"),
                          icon: <Icon name="fit" small />,
                          disabled: busy,
                          onSelect: () => void handleCompact(),
                        },
                      ]
                    : []),
                  {
                    key: "archive",
                    label: t("归档"),
                    icon: <Icon name="archive" small />,
                    disabled: busy,
                    onSelect: () => void handleArchive(),
                  },
                  "separator",
                  {
                    key: "delete",
                    label: t("删除"),
                    icon: <Icon name="trash" small />,
                    tone: "danger",
                    disabled: busy,
                    onSelect: () => setConfirmDelete(true),
                  },
                ]}
              />
            ) : null}
          </div>

          <div className="ml-auto flex shrink-0 items-center gap-1.5 tablet:gap-2">
            {statusBadge ? <span className="hidden min-[640px]:inline-flex">{statusBadge}</span> : null}

            {canConvert ? (
              <Button size="sm" variant="secondary" className="hidden tablet:inline-flex" onClick={onOpenConvert}>
                <Icon name="file" small />
                <span>{t("转化 / 导出")}</span>
              </Button>
            ) : null}

            {run ? (
              <Button
                size="sm"
                variant={contextOpen ? "subtle" : "ghost"}
                aria-expanded={contextOpen}
                onClick={onToggleContext}
                className="shrink-0"
              >
                <Icon name="inspector" small />
                <span>{t("证据")}</span>
                {datasetCount > 0 ? (
                  <span className="rounded-full bg-accent-subtle px-1.5 font-code text-mono-micro tabular-nums text-accent-text">
                    {datasetCount}
                  </span>
                ) : null}
              </Button>
            ) : null}
          </div>
        </>
      )}
    </header>
  );
}
