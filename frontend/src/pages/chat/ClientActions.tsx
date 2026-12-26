import { useCallback, useEffect, useSyncExternalStore } from "react";
import { useLocation, useNavigate } from "react-router";

import { Icon } from "../../components/Icon";
import { t } from "../../i18n";
import {
  clientToolLabel,
  describeClientAction,
  isWhitelistedClientTool,
  requiresConfirmation,
  useAutoSyncClientTools,
  type ClientActionItem,
  type ClientActionStatus,
} from "../../layout/clientTools";
import { executeOnHost } from "./executeOnHost";
import { Badge, Button, Switch, cn } from "../../ui";
import { submitClientActionResult, type ChatRun } from "./chatApi";
import { actionStore } from "./clientActionState";

export function collectClientActions(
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
        status: raw.status === "applied" || raw.status === "undone" || raw.status === "failed" ||
          raw.status === "rejected" ? raw.status : "pending",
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
    status: item.status && item.status !== "pending" ? item.status : terminalStatus.get(item.action_id) ?? "pending",
  }));
}

export function ClientActionCard({
  run,
  action,
  live,
}: {
  run: ChatRun;
  action: ClientActionItem;
  live: boolean;
}) {
  const runId = run.id;
  const navigate = useNavigate();
  const location = useLocation();
  const [autoSync, setAutoSync] = useAutoSyncClientTools();
  const state = useSyncExternalStore(actionStore.subscribe, () => actionStore.get(runId, action));
  const top = useSyncExternalStore(actionStore.subscribe, actionStore.top);
  const busy = !!state?.busy;
  const needsConfirm = requiresConfirmation(action.tool);
  const effectiveStatus = state?.status ?? action.status ?? "pending";
  const detail = describeClientAction(action);

  const runAction = useCallback((confirmed: boolean) => actionStore.perform(runId, action, () =>
    executeOnHost(run, action, {
      navigate: (to) => navigate(to),
      currentPath: location.pathname + location.search,
      confirmed,
    }), submitClientActionResult, t("操作未完成")), [run, runId, action, location.pathname, location.search, navigate]);

  const handleReject = () => actionStore.perform(runId, action,
    () => ({ ok: false, message: t("用户拒绝执行界面动作") }),
    submitClientActionResult, t("操作未完成"), true);

  useEffect(() => {
    if (!needsConfirm && autoSync && live && effectiveStatus === "pending" && !busy) void runAction(false);
  }, [needsConfirm, autoSync, live, effectiveStatus, busy, runAction]);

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
        {state?.feedback && effectiveStatus === "failed" ? (
          <span className="text-caption text-danger">{state.feedback}</span>
        ) : null}
      </div>

      <div className="flex shrink-0 items-center gap-2">
        {state?.retry && (
          <span role="alert" className="inline-flex items-center gap-1 text-caption text-danger">
            {t("回执未保存")}
            <Button size="xs" variant="ghost" onClick={state.retry}>{t("重试保存")}</Button>
          </span>
        )}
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
        ) : effectiveStatus === "applied" && state?.undo && state === top && !state.retry ? (
          <Button size="xs" variant="ghost" disabled={busy} onClick={state.undo}>
            <Icon name="refresh" small />
            {t("撤销")}
          </Button>
        ) : null}
      </div>
    </div>
  );
}
