// AG-UI 风格双向宿主上下文注册表（useSyncExternalStore）：
// 业务页（看板 / 血缘 / 目录 / 变更）通过 useRegisterHostContext 注册当前页面结构化状态与只读/确认回调，
// AskDrawer 顶栏展示“当前页面上下文芯片”并支持一键勾选/取消随提问附带发送。
import { useEffect, useRef, useSyncExternalStore } from "react";

import { t } from "../i18n";
import type { PageSubject } from "./askDock";

export const MAX_HOST_STATE_BYTES = 8192;

export interface DashboardMemberFilterState {
  dimension: string;
  value: string;
  source_card_id?: string;
}

export interface DashboardHostState {
  page: "dashboard";
  dashboard_id: string;
  title?: string;
  version?: number;
  date_from?: string;
  date_to?: string;
  member_filter?: DashboardMemberFilterState;
  card_ids?: string[];
  selected_card_id?: string;
  editing?: boolean;
}

export interface LineageHostState {
  page: "lineage";
  view?: "graph" | "table" | "health";
  selected_asset_id?: string;
  selected_column?: string;
  direction?: "upstream" | "downstream" | "both";
  depth?: number;
  domain_ids?: string[];
  focus_metric_id?: string;
  ends_only?: boolean;
}

export interface CatalogHostState {
  page: "catalog";
  section?: "overview" | "assets" | "health" | "metrics" | "joins" | "queries" | "interchange" | "domains";
  entity_id?: string;
  search?: string;
  status_filter?: string;
  domain_id?: string;
  datasource_id?: string;
  selected_metric_ids?: string[];
  omitted_selection_count?: number;
}

export interface ChangesHostState {
  page: "changes";
  view?: "sets" | "tasks" | "records";
  status_filter?: "open" | "all" | "resolved";
  active_change_set_id?: string;
  active_task_id?: string;
  selected_change_set_ids?: string[];
  omitted_selection_count?: number;
}

export type HostState =
  | DashboardHostState
  | LineageHostState
  | CatalogHostState
  | ChangesHostState;

export interface HostActionHandlers {
  setDashboardFilter?: (args: {
    dashboard_id: string;
    start_date?: string;
    end_date?: string;
    dimension?: string;
    value?: string;
    source_card_id?: string;
    clear?: boolean;
  }) => (() => void) | void;
  focusLineageNode?: (args: {
    asset_id: string;
    column?: string;
    direction?: "upstream" | "downstream" | "both";
    depth?: number;
  }) => (() => void) | void;
  openVersionDiff?: (args: {
    entity_type: "metric" | "asset";
    entity_id: string;
    from_version?: number | string;
    to_version?: number | string;
  }) => (() => void) | void;
  draftDashboardCard?: (args: {
    dashboard_id: string;
    title: string;
    component?: string;
    dataset_ref?: string;
    answer_id?: string;
    chart_kind?: string;
    source?: { type: "answer"; answer_id: string } | { type: "dataset"; run_id: string; dataset_seq: number };
  }) => (() => void) | void;
  stageBatchReview?: (args: {
    target_type: "change_set" | "metric";
    target_ids: string[];
    action: "acknowledge" | "submit_review" | "approve" | "reject";
    note?: string;
  }) => (() => void) | void;
}

export interface RegisteredHostContext {
  id: string;
  subject: PageSubject;
  hostState: HostState;
  label?: string;
  handlers?: HostActionHandlers;
}

export interface HostContextSnapshot {
  active: RegisteredHostContext | null;
  includeInChat: boolean;
}

const FORBIDDEN_KEY_RE =
  /(?:^|_)(?:sql|query_sql|raw_sql|password|passwd|secret|token|api_key|apikey|access_key|private_key|credential|authorization|cookie)(?:$|_)/i;
const RAW_SQL_RE =
  /\b(?:SELECT\s+.+\s+FROM|INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM|DROP\s+TABLE|ALTER\s+TABLE|UNION\s+(?:ALL\s+)?SELECT)\b/is;
const SECRET_VALUE_RE =
  /(?:^|\s)(?:Bearer\s+[A-Za-z0-9._-]{8,}|sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{16,}|pat_[A-Za-z0-9._-]{12,}|-----BEGIN\s+[A-Z ]+KEY-----)/;

function cleanValue(val: unknown): unknown {
  if (val === undefined || val === null) return undefined;
  if (typeof val === "string") {
    const trimmed = val.trim();
    if (!trimmed || RAW_SQL_RE.test(trimmed) || SECRET_VALUE_RE.test(trimmed)) return undefined;
    return trimmed;
  }
  if (Array.isArray(val)) {
    const next = val.map(cleanValue).filter((item) => item !== undefined);
    return next.length > 0 ? next : undefined;
  }
  if (typeof val === "object") {
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(val as Record<string, unknown>)) {
      if (FORBIDDEN_KEY_RE.test(k)) continue;
      const cleaned = cleanValue(v);
      if (cleaned !== undefined) out[k] = cleaned;
    }
    return Object.keys(out).length > 0 ? out : undefined;
  }
  return val;
}

/** 清理敏感键/原始 SQL 并确保 host_state 序列化不超过 8KB 预算。 */
export function sanitizeHostState(state: HostState | null | undefined): HostState | null {
  if (!state) return null;
  const cleaned = cleanValue(state) as HostState | undefined;
  if (!cleaned || typeof cleaned !== "object" || !("page" in cleaned)) return null;
  const bytes = new TextEncoder();
  const fits = () => bytes.encode(JSON.stringify(cleaned)).length <= MAX_HOST_STATE_BYTES;
  // Trim only this copy. An id must be sent intact or omitted, never shortened.
  if (cleaned.page === "catalog" || cleaned.page === "changes") {
    if (cleaned.page === "catalog" && cleaned.search) {
      cleaned.search = [...cleaned.search].slice(0, 200).join("");
    }
    const ids = cleaned.page === "catalog" ? cleaned.selected_metric_ids : cleaned.selected_change_set_ids;
    const original = state.page === "catalog" ? state.selected_metric_ids :
      state.page === "changes" ? state.selected_change_set_ids : undefined;
    const total = (original?.length ?? 0) + (cleaned.omitted_selection_count ?? 0);
    ids?.splice(50);
    if (total > (ids?.length ?? 0)) cleaned.omitted_selection_count = total - (ids?.length ?? 0);
    while (ids?.length && !fits()) {
      ids.pop();
      cleaned.omitted_selection_count = total - ids.length;
    }
  } else if (cleaned.page === "dashboard") {
    if (!cleaned.dashboard_id) return null;
    if (cleaned.title) cleaned.title = [...cleaned.title].slice(0, 200).join("");
    const filter = cleaned.member_filter;
    if (filter && (!filter.value || !filter.dimension || [...filter.value].length > 200 ||
        [...filter.dimension].length > 128)) delete cleaned.member_filter;
    cleaned.card_ids?.splice(40);
    while (cleaned.card_ids?.length && !fits()) cleaned.card_ids.pop();
  } else {
    cleaned.domain_ids?.splice(32);
    while (cleaned.domain_ids?.length && !fits()) cleaned.domain_ids.pop();
  }
  if (!fits()) return null;
  return cleaned;
}

/** 生成用于 AskDrawer 顶栏展示的可读宿主上下文摘要。 */
export function summarizeHostState(state: HostState | null | undefined): {
  pageLabel: string;
  detail: string;
  chips: string[];
} {
  if (!state) return { pageLabel: "", detail: "", chips: [] };
  switch (state.page) {
    case "dashboard": {
      const chips: string[] = [];
      if (state.date_from && state.date_to) chips.push(`${state.date_from} ~ ${state.date_to}`);
      if (state.member_filter) chips.push(`${state.member_filter.dimension}=${state.member_filter.value}`);
      if (state.card_ids?.length) chips.push(t("{{count}} 张卡片", { count: state.card_ids.length }));
      return {
        pageLabel: t("看板"),
        detail: state.title || state.dashboard_id,
        chips,
      };
    }
    case "lineage": {
      const chips: string[] = [];
      if (state.direction) {
        const dirLabel =
          state.direction === "upstream"
            ? t("上游")
            : state.direction === "downstream"
              ? t("下游")
              : t("双向");
        chips.push(dirLabel);
      }
      if (state.depth) chips.push(t("{{depth}} 层", { depth: state.depth }));
      if (state.selected_column) chips.push(state.selected_column);
      return {
        pageLabel: t("血缘"),
        detail: state.selected_asset_id ? state.selected_asset_id : t("全局血缘画布"),
        chips,
      };
    }
    case "catalog": {
      const chips: string[] = [];
      if (state.section) chips.push(state.section);
      if (state.status_filter) chips.push(state.status_filter);
      if (state.selected_metric_ids?.length) {
        chips.push(t("已选 {{count}} 项", { count: state.selected_metric_ids.length }));
      }
      return {
        pageLabel: t("治理中心"),
        detail: state.entity_id || state.search || state.section || t("目录"),
        chips,
      };
    }
    case "changes": {
      const chips: string[] = [];
      if (state.view) chips.push(state.view);
      if (state.status_filter) chips.push(state.status_filter);
      if (state.selected_change_set_ids?.length) {
        chips.push(t("已选 {{count}} 项", { count: state.selected_change_set_ids.length }));
      }
      return {
        pageLabel: t("变更"),
        detail: state.active_change_set_id || state.active_task_id || t("变更列表"),
        chips,
      };
    }
  }
}

let snapshot: HostContextSnapshot = {
  active: null,
  includeInChat: true,
};

let activeHandlers: (() => HostActionHandlers | undefined) | undefined;
let activeOwner: object | undefined;
const listeners = new Set<() => void>();

function emit(next: HostContextSnapshot) {
  snapshot = next;
  for (const fn of listeners) fn();
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

function getSnapshot(): HostContextSnapshot {
  return snapshot;
}

export const hostContextRegistry = {
  register(entry: RegisteredHostContext, readHandlers = () => entry.handlers, owner: object = entry) {
    const clean = sanitizeHostState(entry.hostState);
    if (!clean) return;
    activeOwner = owner;
    activeHandlers = readHandlers;
    emit({
      ...snapshot,
      active: {
        id: entry.id,
        subject: entry.subject,
        hostState: clean,
        label: entry.label,
      },
    });
  },

  unregister(id: string, owner?: object) {
    if (snapshot.active?.id !== id || (owner && owner !== activeOwner)) return;
    activeOwner = undefined;
    activeHandlers = undefined;
    emit({ ...snapshot, active: null });
  },

  setIncludeInChat(include: boolean) {
    if (snapshot.includeInChat === include) return;
    emit({ ...snapshot, includeInChat: include });
  },

  toggleIncludeInChat() {
    emit({ ...snapshot, includeInChat: !snapshot.includeInChat });
  },

  getState(): HostContextSnapshot {
    return snapshot;
  },

  // A newly mounted page can have the same id. Its state is independent.
  captureOwner() {
    const owner = activeOwner;
    const id = snapshot.active?.id;
    return () => !!owner && activeOwner === owner && snapshot.active?.id === id;
  },

  getHandlers(): HostActionHandlers | undefined {
    return activeHandlers?.();
  },

  subscribe,
  /** 供单测重置状态。 */
  reset() {
    activeOwner = undefined;
    activeHandlers = undefined;
    emit({ active: null, includeInChat: true });
  },
};

/** A concrete card stays attached only while it belongs to this dashboard. */
export function resolveChatContext(
  snapshot: HostContextSnapshot,
  subject: PageSubject | null,
): { subject: PageSubject | null; hostState: HostState | null } {
  const active = snapshot.active;
  if (!active) return { subject: subject?.kind === "dashboard_card" ? null : subject, hostState: null };
  if (!snapshot.includeInChat) return { subject: null, hostState: null };
  const state = active.hostState;
  if (state.page === "dashboard" && subject?.kind === "dashboard_card" && state.card_ids?.includes(subject.id)) {
    const linked = subject.dateLinked !== false;
    const from = linked ? state.date_from ?? subject.from_date : subject.from_date;
    const to = linked ? state.date_to ?? subject.to_date : subject.to_date;
    return {
      subject: { ...subject, from_date: from, to_date: to },
      hostState: { ...state, selected_card_id: subject.id, date_from: from, date_to: to },
    };
  }
  return { subject: active.subject, hostState: state };
}

export function useHostContext() {
  const snap = useSyncExternalStore(subscribe, getSnapshot, getSnapshot);
  return {
    active: snap.active,
    includeInChat: snap.includeInChat,
    effectiveHostState: snap.includeInChat ? (snap.active?.hostState ?? null) : null,
    effectiveSubject: snap.includeInChat ? (snap.active?.subject ?? null) : null,
    setIncludeInChat: hostContextRegistry.setIncludeInChat,
    toggleIncludeInChat: hostContextRegistry.toggleIncludeInChat,
  };
}

/** 在业务页面声明实时宿主状态与协同处理器，组件卸载时自动注销。 */
export function useRegisterHostContext(registration: RegisteredHostContext | null) {
  const handlersRef = useRef<HostActionHandlers | undefined>(registration?.handlers);
  handlersRef.current = registration?.handlers;

  const id = registration?.id ?? "";
  const fingerprint = registration
    ? JSON.stringify([registration.id, registration.label ?? "", registration.subject, registration.hostState, Object.keys(registration.handlers ?? {})])
    : "";

  useEffect(() => {
    if (!registration) return;
    // Read current callbacks without making missing capabilities look callable.
    hostContextRegistry.register(registration, () => handlersRef.current, handlersRef);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fingerprint]);

  useEffect(() => {
    if (!id) return;
    return () => hostContextRegistry.unregister(id, handlersRef);
  }, [id]);
}
