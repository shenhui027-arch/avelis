// AG-UI 风格白名单前端工具执行器与一键撤销栈：
// - 只读工具（navigate_to / set_dashboard_filter / focus_lineage_node / open_version_diff）：
//   默认由用户点击“一键应用”执行；仅当用户主动开启“自动协同定位”时才自动应用，且所有执行均附带一键撤销条。
// - 写操作（draft_dashboard_card / stage_batch_review）：
//   强制 requiresConfirmation=true，永不静默或自动执行，必须经用户显式点击“确认执行”。
import { useSyncExternalStore } from "react";

import { t } from "../i18n";
import type { HostActionHandlers } from "./hostContext";

export type ClientToolName =
  | "navigate_to"
  | "set_dashboard_filter"
  | "focus_lineage_node"
  | "open_version_diff"
  | "draft_dashboard_card"
  | "stage_batch_review";

export type ClientActionStatus = "pending" | "applied" | "rejected" | "undone" | "failed";

export interface ClientActionItem {
  action_id: string;
  tool: ClientToolName;
  args: Record<string, unknown>;
  read_only: boolean;
  requires_confirmation: boolean;
  title: string;
  reason?: string;
  step_seq?: number;
  status?: ClientActionStatus;
}

export interface ClientActionExecutionOutcome {
  ok: boolean;
  message: string;
  undoLabel?: string;
  undo?: () => void;
  metadata?: Record<string, unknown>;
}

export interface ClientActionRuntime {
  navigate: (to: string) => void;
  currentPath: string;
  hostHandlers?: HostActionHandlers;
  /** 写操作必须由用户点击确认按钮后显式传入 confirmed=true。 */
  confirmed?: boolean;
}

export const CLIENT_TOOL_WHITELIST: readonly ClientToolName[] = [
  "navigate_to",
  "set_dashboard_filter",
  "focus_lineage_node",
  "open_version_diff",
  "draft_dashboard_card",
  "stage_batch_review",
] as const;

export const WRITE_CLIENT_TOOLS = new Set<ClientToolName>([
  "draft_dashboard_card",
  "stage_batch_review",
]);

const ALLOWED_ROUTE_PATTERNS: readonly RegExp[] = [
  /^\/$/,
  /^\/analysis(?:\/(?:runs\/[A-Za-z0-9_-]+|tasks|experiences|archived))?$/,
  /^\/chat(?:\/[A-Za-z0-9_-]+)?$/,
  /^\/dashboards(?:\/[A-Za-z0-9_-]+)?$/,
  /^\/catalog(?:\/(?:overview|assets|health|metrics|joins|queries|interchange|domains)(?:\/[A-Za-z0-9_-]+)?)?$/,
  /^\/lineage$/,
  /^\/changes(?:\/[A-Za-z0-9_-]+)?$/,
  /^\/skills(?:\/(?:market|mine|approvals))?$/,
  /^\/settings(?:\/[A-Za-z0-9_-]+)?$/,
];

const SAFE_QUERY_PART_RE = /^[A-Za-z0-9._~:@!$&'()*+,;=-]+$/;
const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
const DATASET_REF_RE = /^D[1-9]\d*$/;

export function isWhitelistedClientTool(tool: string): tool is ClientToolName {
  return (CLIENT_TOOL_WHITELIST as readonly string[]).includes(tool);
}

/** 强制由白名单决定是否需要人工确认（不信任服务端/流内任何篡改的 requires_confirmation=false）。 */
export function requiresConfirmation(tool: string): boolean {
  if (!isWhitelistedClientTool(tool)) return true;
  return WRITE_CLIENT_TOOLS.has(tool);
}

export function isReadOnlyClientTool(tool: string): boolean {
  return isWhitelistedClientTool(tool) && !WRITE_CLIENT_TOOLS.has(tool);
}

/** 严格校验站内白名单路由，拒绝外部链接、协议注入、路径穿越与控制字符。 */
export function isAllowedAppRoute(path: string): boolean {
  if (typeof path !== "string") return false;
  const raw = path.trim();
  if (!raw || raw.length > 512 || !raw.startsWith("/") || raw.startsWith("//")) return false;
  if (/[\r\n\t\0\\]/.test(raw)) return false;
  const hashIdx = raw.indexOf("#");
  const withoutHash = hashIdx >= 0 ? raw.slice(0, hashIdx) : raw;
  const qIdx = withoutHash.indexOf("?");
  const pathname = qIdx >= 0 ? withoutHash.slice(0, qIdx) : withoutHash;
  const query = qIdx >= 0 ? withoutHash.slice(qIdx + 1) : "";
  if (pathname.split("/").includes("..")) return false;
  if (!ALLOWED_ROUTE_PATTERNS.some((re) => re.test(pathname))) return false;
  if (query) {
    for (const pair of query.split("&")) {
      const eq = pair.indexOf("=");
      const k = eq >= 0 ? pair.slice(0, eq) : pair;
      const v = eq >= 0 ? pair.slice(eq + 1) : "";
      if (!k || !SAFE_QUERY_PART_RE.test(k)) return false;
      if (v && !SAFE_QUERY_PART_RE.test(v)) return false;
    }
  }
  return true;
}

export function clientToolLabel(tool: ClientToolName): string {
  switch (tool) {
    case "navigate_to":
      return t("站内跳转");
    case "set_dashboard_filter":
      return t("同步看板筛选");
    case "focus_lineage_node":
      return t("定位血缘节点");
    case "open_version_diff":
      return t("打开版本对比");
    case "draft_dashboard_card":
      return t("起草看板卡片");
    case "stage_batch_review":
      return t("预选批量复核");
  }
}

export function describeClientAction(action: ClientActionItem): string {
  const args = action.args ?? {};
  switch (action.tool) {
    case "navigate_to":
      return String(args.path ?? "");
    case "set_dashboard_filter": {
      if (args.clear) return t("清除当前看板筛选");
      const parts: string[] = [];
      if (args.start_date && args.end_date) parts.push(`${args.start_date} ~ ${args.end_date}`);
      if (args.dimension && args.value) parts.push(`${args.dimension} = ${args.value}`);
      return parts.join(" · ");
    }
    case "focus_lineage_node": {
      const parts = [String(args.asset_id ?? "")];
      if (args.column) parts.push(String(args.column));
      if (args.depth) parts.push(t("{{depth}} 层", { depth: Number(args.depth) }));
      return parts.filter(Boolean).join(" · ");
    }
    case "open_version_diff": {
      const target = `${args.entity_type === "metric" ? t("指标") : t("资产")} ${String(args.entity_id ?? "")}`;
      if (args.from_version != null && args.to_version != null) {
        return `${target} (v${args.from_version} → v${args.to_version})`;
      }
      return target;
    }
    case "draft_dashboard_card": {
      const source = args.dataset_ref ? String(args.dataset_ref) : String(args.answer_id ?? "");
      return [String(args.title ?? ""), source].filter(Boolean).join(" · ");
    }
    case "stage_batch_review": {
      const count = Array.isArray(args.target_ids) ? args.target_ids.length : 0;
      return t("{{count}} 项 · {{action}}", { count, action: String(args.action ?? "") });
    }
  }
}

export function executeClientAction(
  action: ClientActionItem,
  runtime: ClientActionRuntime,
): ClientActionExecutionOutcome {
  if (!isWhitelistedClientTool(action.tool)) {
    return { ok: false, message: t("不在白名单内的前端工具已拦截") };
  }

  // 写操作强制人工确认守卫：绝不静默执行
  if (requiresConfirmation(action.tool) && !runtime.confirmed) {
    return { ok: false, message: t("该操作需要人工确认后方可执行") };
  }

  const args = action.args ?? {};
  const prevPath = runtime.currentPath;

  switch (action.tool) {
    case "navigate_to": {
      const path = typeof args.path === "string" ? args.path.trim() : "";
      if (!isAllowedAppRoute(path)) {
        return { ok: false, message: t("目标路径不在站内白名单范围内") };
      }
      runtime.navigate(path);
      return {
        ok: true,
        message: t("已跳转至 {{path}}", { path }),
        undoLabel: t("返回上一页"),
        undo: () => runtime.navigate(prevPath),
        metadata: { from_path: prevPath, to_path: path },
      };
    }

    case "set_dashboard_filter": {
      const dashboardId = typeof args.dashboard_id === "string" ? args.dashboard_id.trim() : "";
      if (!dashboardId) return { ok: false, message: t("缺少目标看板标识") };
      const startDate = typeof args.start_date === "string" ? args.start_date : undefined;
      const endDate = typeof args.end_date === "string" ? args.end_date : undefined;
      if ((startDate && !ISO_DATE_RE.test(startDate)) || (endDate && !ISO_DATE_RE.test(endDate))) {
        return { ok: false, message: t("日期格式无效") };
      }
      if (startDate && endDate && startDate > endDate) {
        return { ok: false, message: t("开始日期不能晚于结束日期") };
      }
      const payload = {
        dashboard_id: dashboardId,
        start_date: startDate,
        end_date: endDate,
        dimension: typeof args.dimension === "string" ? args.dimension : undefined,
        value: typeof args.value === "string" ? args.value : undefined,
        source_card_id: typeof args.source_card_id === "string" ? args.source_card_id : undefined,
        clear: Boolean(args.clear),
      };
      if (runtime.hostHandlers?.setDashboardFilter && prevPath.startsWith(`/dashboards/${dashboardId}`)) {
        const undoFn = runtime.hostHandlers.setDashboardFilter(payload);
        return {
          ok: true,
          message: payload.clear ? t("已清除看板筛选") : t("已应用看板筛选"),
          undoLabel: t("恢复原筛选"),
          undo: typeof undoFn === "function" ? undoFn : undefined,
          metadata: { dashboard_id: dashboardId, in_place: true },
        };
      }
      const targetPath = `/dashboards/${encodeURIComponent(dashboardId)}`;
      if (!isAllowedAppRoute(targetPath)) return { ok: false, message: t("目标看板路径无效") };
      runtime.navigate(targetPath);
      return {
        ok: true,
        message: t("已定位至看板 {{id}}", { id: dashboardId }),
        undoLabel: t("返回上一页"),
        undo: () => runtime.navigate(prevPath),
        metadata: { dashboard_id: dashboardId, in_place: false },
      };
    }

    case "focus_lineage_node": {
      const assetId = typeof args.asset_id === "string" ? args.asset_id.trim() : "";
      if (!assetId) return { ok: false, message: t("缺少血缘节点标识") };
      const column = typeof args.column === "string" ? args.column : undefined;
      const direction =
        args.direction === "upstream" || args.direction === "downstream" || args.direction === "both"
          ? args.direction
          : undefined;
      const depth = typeof args.depth === "number" && args.depth >= 1 && args.depth <= 10 ? args.depth : undefined;

      if (runtime.hostHandlers?.focusLineageNode && prevPath.startsWith("/lineage")) {
        const undoFn = runtime.hostHandlers.focusLineageNode({ asset_id: assetId, column, direction, depth });
        return {
          ok: true,
          message: t("已聚焦血缘节点 {{id}}", { id: assetId }),
          undoLabel: t("恢复原视图"),
          undo: typeof undoFn === "function" ? undoFn : undefined,
          metadata: { asset_id: assetId, in_place: true },
        };
      }
      const targetPath = `/lineage?asset=${encodeURIComponent(assetId)}`;
      if (!isAllowedAppRoute(targetPath)) return { ok: false, message: t("目标血缘路径无效") };
      runtime.navigate(targetPath);
      return {
        ok: true,
        message: t("已打开血缘节点 {{id}}", { id: assetId }),
        undoLabel: t("返回上一页"),
        undo: () => runtime.navigate(prevPath),
        metadata: { asset_id: assetId, in_place: false },
      };
    }

    case "open_version_diff": {
      const entityType = args.entity_type === "metric" || args.entity_type === "asset" ? args.entity_type : null;
      const entityId = typeof args.entity_id === "string" ? args.entity_id.trim() : "";
      if (!entityType || !entityId) return { ok: false, message: t("缺少版本对比目标") };

      if (runtime.hostHandlers?.openVersionDiff) {
        const undoFn = runtime.hostHandlers.openVersionDiff({
          entity_type: entityType,
          entity_id: entityId,
          from_version: args.from_version as number | string | undefined,
          to_version: args.to_version as number | string | undefined,
        });
        return {
          ok: true,
          message: t("已打开版本对比"),
          undoLabel: t("返回"),
          undo: typeof undoFn === "function" ? undoFn : () => runtime.navigate(prevPath),
          metadata: { entity_type: entityType, entity_id: entityId, in_place: true },
        };
      }
      const section = entityType === "metric" ? "metrics" : "assets";
      const qs = new URLSearchParams({ diff: "1" });
      if (args.from_version != null) qs.set("from", String(args.from_version));
      if (args.to_version != null) qs.set("to", String(args.to_version));
      const targetPath = `/catalog/${section}/${encodeURIComponent(entityId)}?${qs.toString()}`;
      if (!isAllowedAppRoute(targetPath)) return { ok: false, message: t("版本对比路径无效") };
      runtime.navigate(targetPath);
      return {
        ok: true,
        message: t("已打开版本对比视图"),
        undoLabel: t("返回上一页"),
        undo: () => runtime.navigate(prevPath),
        metadata: { entity_type: entityType, entity_id: entityId, to_path: targetPath },
      };
    }

    case "draft_dashboard_card": {
      const dashboardId = typeof args.dashboard_id === "string" ? args.dashboard_id.trim() : "";
      const title = typeof args.title === "string" ? args.title.trim() : "";
      const datasetRef = typeof args.dataset_ref === "string" ? args.dataset_ref.trim() : undefined;
      const answerId = typeof args.answer_id === "string" ? args.answer_id.trim() : undefined;
      if (!dashboardId || !title || (!datasetRef && !answerId)) {
        return { ok: false, message: t("起草卡片参数不完整") };
      }
      if (datasetRef && !DATASET_REF_RE.test(datasetRef)) {
        return { ok: false, message: t("数据集引用编号无效") };
      }
      if (runtime.hostHandlers?.draftDashboardCard && prevPath.startsWith(`/dashboards/${dashboardId}`)) {
        const undoFn = runtime.hostHandlers.draftDashboardCard({
          dashboard_id: dashboardId,
          title,
          component: typeof args.component === "string" ? args.component : "chart",
          dataset_ref: datasetRef,
          answer_id: answerId,
          chart_kind: typeof args.chart_kind === "string" ? args.chart_kind : undefined,
        });
        return {
          ok: true,
          message: t("已进入看板卡片草稿：{{title}}", { title }),
          undoLabel: t("撤销草稿"),
          undo: typeof undoFn === "function" ? undoFn : undefined,
          metadata: { dashboard_id: dashboardId, title, dataset_ref: datasetRef, answer_id: answerId },
        };
      }
      const targetPath = `/dashboards/${encodeURIComponent(dashboardId)}`;
      if (!isAllowedAppRoute(targetPath)) return { ok: false, message: t("目标看板路径无效") };
      runtime.navigate(targetPath);
      return {
        ok: true,
        message: t("已打开看板以起草卡片：{{title}}", { title }),
        undoLabel: t("返回上一页"),
        undo: () => runtime.navigate(prevPath),
        metadata: { dashboard_id: dashboardId, title, dataset_ref: datasetRef, answer_id: answerId },
      };
    }

    case "stage_batch_review": {
      const targetType = args.target_type === "change_set" || args.target_type === "metric" ? args.target_type : null;
      const targetIds = Array.isArray(args.target_ids)
        ? args.target_ids.filter((v): v is string => typeof v === "string" && v.trim().length > 0)
        : [];
      const reviewAction =
        args.action === "acknowledge" ||
        args.action === "submit_review" ||
        args.action === "approve" ||
        args.action === "reject"
          ? args.action
          : null;
      if (!targetType || !targetIds.length || !reviewAction) {
        return { ok: false, message: t("批量复核参数无效") };
      }
      if (runtime.hostHandlers?.stageBatchReview) {
        const undoFn = runtime.hostHandlers.stageBatchReview({
          target_type: targetType,
          target_ids: targetIds,
          action: reviewAction,
          note: typeof args.note === "string" ? args.note : undefined,
        });
        return {
          ok: true,
          message: t("已预选 {{count}} 项待复核对象", { count: targetIds.length }),
          undoLabel: t("取消预选"),
          undo: typeof undoFn === "function" ? undoFn : undefined,
          metadata: { target_type: targetType, count: targetIds.length, action: reviewAction },
        };
      }
      const targetPath = targetType === "change_set" ? "/changes" : "/catalog/metrics";
      runtime.navigate(targetPath);
      return {
        ok: true,
        message: t("已打开批量复核列表（{{count}} 项）", { count: targetIds.length }),
        undoLabel: t("返回上一页"),
        undo: () => runtime.navigate(prevPath),
        metadata: { target_type: targetType, count: targetIds.length, action: reviewAction },
      };
    }
  }
}

/* -------------------------------------------------------------------------- */
/*  可选“自动协同定位”开关（默认关闭，仅对只读工具生效，写操作永远需要人工确认）  */
/* -------------------------------------------------------------------------- */

const AUTO_SYNC_KEY = "avelis.chat.autoSyncHost";
let autoSyncValue: boolean = (() => {
  try {
    return typeof localStorage !== "undefined" && localStorage.getItem(AUTO_SYNC_KEY) === "1";
  } catch {
    return false;
  }
})();
const autoSyncListeners = new Set<() => void>();

export function setAutoSyncClientTools(enabled: boolean) {
  if (autoSyncValue === enabled) return;
  autoSyncValue = enabled;
  try {
    localStorage.setItem(AUTO_SYNC_KEY, enabled ? "1" : "0");
  } catch {
    // 忽略受限存储
  }
  for (const fn of autoSyncListeners) fn();
}

export function getAutoSyncClientTools(): boolean {
  return autoSyncValue;
}

export function useAutoSyncClientTools(): [boolean, (enabled: boolean) => void] {
  const value = useSyncExternalStore(
    (cb) => {
      autoSyncListeners.add(cb);
      return () => {
        autoSyncListeners.delete(cb);
      };
    },
    () => autoSyncValue,
    () => false,
  );
  return [value, setAutoSyncClientTools];
}

/* -------------------------------------------------------------------------- */
/*  一键撤销条状态（记录最近一次已应用的前端协同动作）                            */
/* -------------------------------------------------------------------------- */

export interface ClientActionUndoEntry {
  actionId: string;
  runId: string;
  tool: ClientToolName;
  label: string;
  message: string;
  undo: () => void;
}

let currentUndo: ClientActionUndoEntry | null = null;
const undoListeners = new Set<() => void>();

function emitUndo(next: ClientActionUndoEntry | null) {
  currentUndo = next;
  for (const fn of undoListeners) fn();
}

export const clientActionUndoStore = {
  set(entry: ClientActionUndoEntry | null) {
    emitUndo(entry);
  },
  dismiss(actionId?: string) {
    if (!currentUndo) return;
    if (actionId && currentUndo.actionId !== actionId) return;
    emitUndo(null);
  },
  get(): ClientActionUndoEntry | null {
    return currentUndo;
  },
};

export function useClientActionUndo(): ClientActionUndoEntry | null {
  return useSyncExternalStore(
    (cb) => {
      undoListeners.add(cb);
      return () => {
        undoListeners.delete(cb);
      };
    },
    () => currentUndo,
    () => null,
  );
}
