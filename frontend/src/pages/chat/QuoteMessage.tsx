// 划词引用 / 整条消息引用（复刻 Picus QuoteMessage）：
// 校验用户划词是否完整落在该消息正文内，通过后写入统一 SelectionContext，供 Composer 顶部芯片引用。
import type { MouseEvent } from "react";

import { Icon } from "../../components/Icon";
import { useGenUiSelection } from "../../genui/selection";
import { t } from "../../i18n";
import { IconButton, useToast } from "../../ui";

export interface QuoteMessageProps {
  runId: string;
  role: "user" | "assistant";
  content: string;
  turnIndex?: number;
}

export function QuoteMessage({ runId, role, content, turnIndex }: QuoteMessageProps) {
  const selection = useGenUiSelection();
  const toast = useToast();
  if (!selection.enabled || !content.trim()) return null;

  const handleClick = (e: MouseEvent<HTMLButtonElement>) => {
    const winSel = window.getSelection();
    let quote: string | undefined;

    if (winSel && !winSel.isCollapsed) {
      const root = e.currentTarget.closest("[data-chat-turn]");
      const range = winSel.getRangeAt(0);
      const bodies = root?.querySelectorAll("[data-message-body]");
      const raw = winSel.toString().trim();
      const insideBody = Boolean(
        bodies && Array.from(bodies).some((body) => body.contains(range.commonAncestorContainer)),
      );
      if (!insideBody || !raw) {
        toast.warn(t("请在同一条回答正文内选择需要引用的片段"));
        return;
      }
      quote = raw.slice(0, 300);
      winSel.removeAllRanges();
    }

    const prefix = turnIndex && turnIndex > 1 ? `#${turnIndex} ` : "";
    const label = `${prefix}${role === "user" ? t("引用提问") : t("引用回答")}`;
    const detail = quote ?? content.trim().slice(0, 120);

    selection.addSelection({
      id: `msg:${runId}:${role}:${quote ? quote.slice(0, 32) : "full"}`,
      run_id: runId,
      kind: "message",
      quote: quote ?? content.trim().slice(0, 300),
      label,
      detail,
    });
  };

  return (
    <IconButton
      size="xs"
      variant="ghost"
      label={t("引用到追问")}
      icon={<Icon name="source" small />}
      onMouseDown={(e) => e.preventDefault()}
      onClick={handleClick}
    />
  );
}
