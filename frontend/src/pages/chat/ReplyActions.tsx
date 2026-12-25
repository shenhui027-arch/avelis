// 回复底部动作栏（复刻 Picus assistant-message-actions + 融合 Avelis 反馈、重试、转化、看板固定）：
// 时间 · 模型调用统计 · 划词引用 · 复制回答 · 重新生成 · 👍👎 反馈 · 转化/导出 · 固定看板。
import { useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { errorText, useTimeZone } from "../../api/hooks";
import { Icon } from "../../components/Icon";
import { formatTime } from "../../format";
import { t } from "../../i18n";
import { Button, CopyButton, IconButton, Input, Popover, Tooltip, cn, useToast } from "../../ui";
import { formatModelName, retryChatRun, submitRunFeedback, type ChatRun } from "./chatApi";
import { ConvertDialog } from "./ConvertDialog";
import { QuoteMessage } from "./QuoteMessage";

function ModelCallsPopover({ run }: { run: ChatRun }) {
  const budget = (run.budget ?? {}) as { limits?: Record<string, number>; used?: Record<string, number> };
  const used = budget.used;
  const modelCalls = used?.model_requests ?? (run.steps ?? []).filter((s) => s.kind === "model").length;
  const toolCalls = used?.tool_calls ?? (run.steps ?? []).filter((s) => s.kind !== "model").length;
  const modelLabel = formatModelName(run.model_choice, run.model_adapter);
  if (!modelCalls && !toolCalls && !modelLabel) return null;

  return (
    <Popover
      side="top"
      align="start"
      padding="sm"
      contentClassName="w-64"
      trigger={
        <Tooltip content={t("查看模型与工具调用明细")}>
          <button
            type="button"
            className="avu-reset inline-flex h-6 cursor-pointer items-center gap-1 rounded-sm px-1.5 font-code text-mono-micro tabular-nums text-fg-tertiary transition-colors hover:bg-raised hover:text-fg"
          >
            <Icon name="chip" small />
            <span>{modelLabel ?? t("模型")}</span>
            {used?.seconds ? <span>· {used.seconds}s</span> : null}
          </button>
        </Tooltip>
      }
    >
      <dl className="m-0 grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1.5 text-caption">
        <dt className="text-fg-tertiary">{t("模型")}</dt>
        <dd className="m-0 truncate font-code text-fg">{modelLabel ?? "—"}</dd>
        <dt className="text-fg-tertiary">{t("模型请求")}</dt>
        <dd className="m-0 font-code tabular-nums text-fg">
          {modelCalls}
          {budget.limits?.model_requests ? ` / ${budget.limits.model_requests}` : ""}
        </dd>
        <dt className="text-fg-tertiary">{t("工具调用")}</dt>
        <dd className="m-0 font-code tabular-nums text-fg">
          {toolCalls}
          {budget.limits?.tool_calls ? ` / ${budget.limits.tool_calls}` : ""}
        </dd>
        {used?.queries !== undefined ? (
          <>
            <dt className="text-fg-tertiary">{t("数据查询")}</dt>
            <dd className="m-0 font-code tabular-nums text-fg">
              {used.queries}
              {budget.limits?.queries ? ` / ${budget.limits.queries}` : ""}
            </dd>
          </>
        ) : null}
        {run.usage?.input_tokens ? (
          <>
            <dt className="text-fg-tertiary">{t("输入 Token")}</dt>
            <dd className="m-0 font-code tabular-nums text-fg">{run.usage.input_tokens.toLocaleString()}</dd>
          </>
        ) : null}
      </dl>
    </Popover>
  );
}

export interface ReplyActionsProps {
  run: ChatRun;
  copyText: string;
  turnIndex?: number;
  canRetry?: boolean;
  onRetried?: (nextRun: ChatRun) => void;
  extra?: ReactNode;
}

export function ReplyActions({
  run,
  copyText,
  turnIndex,
  canRetry = true,
  onRetried,
  extra,
}: ReplyActionsProps) {
  const tz = useTimeZone();
  const qc = useQueryClient();
  const toast = useToast();

  const [retrying, setRetrying] = useState(false);
  const [convertOpen, setConvertOpen] = useState(false);
  const [rating, setRating] = useState<"up" | "down" | null>(run.feedback_rating ?? null);
  const [noteOpen, setNoteOpen] = useState(false);
  const [note, setNote] = useState(run.feedback_note ?? "");
  const [savingFeedback, setSavingFeedback] = useState(false);

  const handleRetry = async () => {
    if (retrying) return;
    setRetrying(true);
    try {
      const next = await retryChatRun(run.id);
      void qc.invalidateQueries({ queryKey: ["analysis-runs"] });
      void qc.invalidateQueries({ queryKey: ["analysis-conversations"] });
      void qc.invalidateQueries({ queryKey: ["analysis-conversation"] });
      onRetried?.(next);
    } catch (err) {
      toast.error(t("重试失败"), { description: errorText(err) });
    } finally {
      setRetrying(false);
    }
  };

  const handleFeedback = async (next: "up" | "down", customNote?: string) => {
    const resolved = rating === next && customNote === undefined ? null : next;
    setSavingFeedback(true);
    try {
      await submitRunFeedback(run.id, resolved, customNote ?? (resolved === "down" ? note : undefined));
      setRating(resolved);
      void qc.invalidateQueries({ queryKey: ["analysis-run", run.id] });
      if (resolved === "down" && customNote === undefined) {
        setNoteOpen(true);
      } else {
        setNoteOpen(false);
        if (resolved) toast.info(t("已记录反馈"));
      }
    } catch (err) {
      toast.error(t("提交反馈失败"), { description: errorText(err) });
    } finally {
      setSavingFeedback(false);
    }
  };

  return (
    <div className="mt-2 flex flex-wrap items-center gap-1 pt-1 text-caption text-fg-tertiary">
      <time dateTime={run.created_at} className="mr-1 tabular-nums">
        {formatTime(run.created_at, tz)}
      </time>

      <ModelCallsPopover run={run} />

      <QuoteMessage runId={run.id} role="assistant" content={copyText} turnIndex={turnIndex} />

      {copyText.trim() ? <CopyButton text={copyText} label={t("复制回答")} /> : null}

      {canRetry ? (
        <IconButton
          size="xs"
          variant="ghost"
          label={t("重新生成")}
          loading={retrying}
          icon={<Icon name="refresh" small />}
          onClick={() => void handleRetry()}
        />
      ) : null}

      <IconButton
        size="xs"
        variant="ghost"
        label={t("转化为报告、看板或定时任务")}
        icon={<Icon name="file" small />}
        onClick={() => setConvertOpen(true)}
      />

      <span className="mx-0.5 h-3.5 w-px bg-line-subtle" aria-hidden="true" />

      <IconButton
        size="xs"
        variant="ghost"
        label={t("有帮助")}
        pressed={rating === "up"}
        disabled={savingFeedback}
        className={cn(rating === "up" && "text-ok")}
        icon={<Icon name="thumbUp" small />}
        onClick={() => void handleFeedback("up")}
      />

      <Popover
        open={noteOpen}
        onOpenChange={setNoteOpen}
        side="top"
        align="start"
        padding="sm"
        contentClassName="w-72"
        trigger={
          <IconButton
            size="xs"
            variant="ghost"
            label={t("待改进")}
            pressed={rating === "down"}
            disabled={savingFeedback}
            className={cn(rating === "down" && "text-danger")}
            icon={<Icon name="thumbDown" small />}
            onClick={() => void handleFeedback("down")}
          />
        }
      >
        <form
          className="flex flex-col gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            void handleFeedback("down", note.trim());
          }}
        >
          <span className="text-caption-strong text-fg">{t("补充反馈（可选）")}</span>
          <Input
            size="sm"
            value={note}
            maxLength={400}
            placeholder={t("哪里不准确或缺少什么？")}
            onChange={(e) => setNote(e.target.value)}
          />
          <div className="flex justify-end gap-1.5">
            <Button size="xs" variant="ghost" onClick={() => setNoteOpen(false)}>
              {t("关闭")}
            </Button>
            <Button size="xs" variant="primary" type="submit" loading={savingFeedback}>
              {t("提交")}
            </Button>
          </div>
        </form>
      </Popover>

      {extra}

      <ConvertDialog open={convertOpen} onOpenChange={setConvertOpen} run={run} />
    </div>
  );
}
