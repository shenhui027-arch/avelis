import { useSyncExternalStore } from "react";
import { Icon } from "../components/Icon";
import { t } from "../i18n";
import { actionStore } from "../pages/chat/clientActionState";
import { Button } from "../ui";

export function ClientActionUndoBar({ outsideChat = false }: { outsideChat?: boolean }) {
  const entry = useSyncExternalStore(actionStore.subscribe, actionStore.top);
  const unsaved = useSyncExternalStore(actionStore.subscribe, actionStore.retryable);
  if (outsideChat && unsaved?.retry) {
    return (
      <div role="alert" className="av-action-notice flex shrink-0 items-center justify-between gap-2 bg-surface px-3 py-2 text-caption">
        <span>{t("回执未保存")}</span>
        <Button size="xs" variant="secondary" onClick={unsaved.retry}>{t("重试保存")}</Button>
      </div>
    );
  }
  if (!entry?.undo || entry.busy || entry.retry) return null;

  return (
    <div
      data-testid="client-action-undo-bar"
      role="status"
      className="av-action-notice mb-2 flex items-center justify-between gap-2 rounded-lg border border-accent/40 bg-accent-subtle/50 px-3 py-1.5 text-caption"
    >
      <span className="min-w-0 truncate text-fg">{entry.feedback}</span>
      <div className="flex shrink-0 items-center gap-1">
        <Button size="xs" variant="secondary" onClick={entry.undo}>
          <Icon name="refresh" small />
          {entry.undoLabel || t("撤销")}
        </Button>
        <button
          type="button"
          aria-label={t("关闭")}
          onClick={() => actionStore.dismiss(entry.key)}
          className="avu-reset inline-flex h-6 w-6 cursor-pointer items-center justify-center rounded-sm text-fg-tertiary hover:bg-raised hover:text-fg"
        >
          <Icon name="close" small />
        </button>
      </div>
    </div>
  );
}
