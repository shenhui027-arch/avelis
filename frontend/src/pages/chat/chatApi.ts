// AI Chat 统一强类型 API 层：对接 Wave 1 后端扩展接口（protocol=v2 SSE、steer、retry、feedback、convert、
// 懒加载 thinking、选区坐标与页面上下文），避免 openapi-fetch 滞后导致的 `as never` 类型逃逸。
import { api, apiFetch, parseApiError, unwrap, type Schemas } from "../../api/client";
import type { Answer } from "../../api/hooks";
import type { PageSubject } from "../../layout/askDock";
import type { ClientActionItem, ClientActionStatus, ClientToolName } from "../../layout/clientTools";
import type { HostState } from "../../layout/hostContext";
import type { ChartSpec } from "../../components/charts/chartOption";
import type { FilterAlignmentNote } from "../../components/FilterAlignmentNote";
import type { AvelisSelectionRef } from "../../genui/selection";
import { toWireSelection } from "../../genui/selection";
import type { ModelChoice } from "../analysis/ModelPicker";
import type { ClarifyItem, ProposalItem } from "../analysis/AnalysisInteractions";
import { t } from "../../i18n";

export interface UsageParts {
  system?: number;
  tools?: number;
  history?: number;
  tool_results?: number;
}

/** 剥离 provider slug 前缀（如 `env-default:deepseek-chat` -> `deepseek-chat`），保留模型自身含冒号的标签（如 `qwen2.5:14b`）。 */
export function formatModelName(
  modelChoice?: { model_id?: string | null } | null,
  modelAdapter?: string | null,
): string | null {
  const chosen = modelChoice?.model_id?.trim();
  if (chosen) return chosen;
  const raw = modelAdapter?.trim();
  if (!raw) return null;
  const idx = raw.indexOf(":");
  if (idx > 0 && idx < raw.length - 1) {
    return raw.slice(idx + 1);
  }
  return raw;
}

export interface RunUsage {
  input_tokens?: number;
  output_tokens?: number;
  context_window?: number | null;
  parts?: UsageParts | null;
}

export interface WireSelection {
  run_id?: string;
  answer_id?: string;
  dataset_ref?: string;
  component_id?: string;
  kind: "rows" | "time_range" | "members" | "cells" | "dataset" | "message";
  rows?: number[];
  dimension?: string;
  members?: string[];
  time_from?: string;
  time_to?: string;
  quote?: string;
  label?: string;
}

export interface RunFigure {
  ref: string;
  title?: string | null;
  chart: ChartSpec;
}

export interface RunMessageItem {
  id: string;
  text: string;
  created_at: string;
  consumed_at?: string | null;
}

export type BaseRunStep = NonNullable<Schemas["AnalysisRunOut"]["steps"]>[number];
export type ChatStep = BaseRunStep & {
  id?: number | string;
};

export type ChatRun = Schemas["AnalysisRunOut"] & {
  conversation_id?: string;
  parent_run_id?: string | null;
  usage?: RunUsage | null;
  feedback_rating?: "up" | "down" | null;
  feedback_note?: string | null;
  feedback_at?: string | null;
  selections?: WireSelection[] | null;
  page_context?: PageSubject | null;
  answer?: Answer | null;
  figures?: RunFigure[] | null;
  messages?: RunMessageItem[] | null;
  model_choice?: ModelChoice | null;
  proposal?: { items: ProposalItem[] } | null;
  pending?: {
    kind?: string;
    question?: string;
    options?: string[];
    dimension?: string;
    items?: ClarifyItem[];
  } | null;
  experience_candidates?: {
    kind: string;
    content: string;
    refs: { object_type: string; object_id: string; version?: number | null }[];
    source: { run_id: string; checkpoint: string; user_text?: string };
  }[] | null;
  filter_alignment?: Parameters<typeof FilterAlignmentNote>[0]["items"];
};

export type ChatConversation = Schemas["AnalysisConversationOut"] & {
  archived_at?: string | null;
};

export interface StepThinkingResponse {
  run_id: string;
  step_id: string | number;
  seq: number;
  thinking: string | null;
  restricted: boolean;
}

export interface ConvertRunRequest {
  target: "report" | "dashboard" | "schedule";
  title?: string;
  schedule_cron?: string | null;
}

export interface ConvertRunResponse {
  target: "report" | "dashboard" | "schedule";
  run_id: string;
  title: string;
  export_urls?: Record<string, string>;
  sources?: unknown[];
  task?: Schemas["AnalysisTaskOut"];
}

export interface CreateRunPayload {
  question: string;
  window?: Record<string, unknown>;
  confirmation_mode?: "auto" | "always";
  skills?: string[];
  model?: { provider_id: string; model_id: string };
  reasoning_effort?: string | null;
  selections?: AvelisSelectionRef[];
  context?: PageSubject | null;
  host_state?: HostState | null;
  deliverable?: string;
  dashboard?: Record<string, unknown>;
}

export interface FollowupRunPayload {
  text: string;
  confirmation_mode?: "auto" | "always";
  skills?: string[];
  model?: { provider_id: string; model_id: string };
  reasoning_effort?: string | null;
  selections?: AvelisSelectionRef[];
  context?: PageSubject | null;
  host_state?: HostState | null;
}

export interface ClientActionResultPayload {
  action_id: string;
  tool: ClientToolName;
  status: Exclude<ClientActionStatus, "pending">;
  message?: string;
  metadata?: Record<string, unknown>;
}

export interface ClientActionResultResponse {
  run_id: string;
  action_id: string;
  tool: ClientToolName;
  status: Exclude<ClientActionStatus, "pending">;
  step_seq: number;
  recorded_at: string;
}

export type { ClientActionItem };

async function postJson<T>(path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const res = await apiFetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
    signal,
  });
  const text = await res.text();
  if (!text) return undefined as T;
  return JSON.parse(text) as T;
}

async function getJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  const res = await apiFetch(path, { method: "GET", signal });
  return (await res.json()) as T;
}

function serializeContext(ctx?: PageSubject | null, hostState?: HostState | null): Record<string, unknown> | undefined {
  if (!ctx) return undefined;
  return {
    kind: ctx.kind,
    id: ctx.id,
    name: ctx.name,
    ...(ctx.from_date ? { from_date: ctx.from_date } : {}),
    ...(ctx.to_date ? { to_date: ctx.to_date } : {}),
    ...(hostState ? { host_state: hostState } : {}),
  };
}

export function fetchRun(runId: string, signal?: AbortSignal): Promise<ChatRun> {
  return getJson<ChatRun>(`/api/analysis/runs/${encodeURIComponent(runId)}`, signal);
}

export function createChatRun(payload: CreateRunPayload): Promise<ChatRun> {
  const ctx = serializeContext(payload.context, payload.host_state);
  const body: Record<string, unknown> = {
    question: payload.question,
    ...(payload.window ? { window: payload.window } : {}),
    ...(payload.confirmation_mode ? { confirmation_mode: payload.confirmation_mode } : {}),
    ...(payload.skills?.length ? { skills: payload.skills } : {}),
    ...(payload.model ? { model: payload.model } : {}),
    ...(payload.reasoning_effort !== undefined ? { reasoning_effort: payload.reasoning_effort } : {}),
    ...(payload.selections?.length ? { selections: payload.selections.map(toWireSelection) } : {}),
    ...(ctx ? { context: ctx } : {}),
    ...(payload.deliverable ? { deliverable: payload.deliverable } : {}),
    ...(payload.dashboard ? { dashboard: payload.dashboard } : {}),
  };
  return postJson<ChatRun>("/api/analysis/runs", body);
}

export function followupChatRun(runId: string, payload: FollowupRunPayload): Promise<ChatRun> {
  const ctx = serializeContext(payload.context, payload.host_state);
  const body: Record<string, unknown> = {
    text: payload.text,
    ...(payload.confirmation_mode ? { confirmation_mode: payload.confirmation_mode } : {}),
    ...(payload.skills?.length ? { skills: payload.skills } : {}),
    ...(payload.model ? { model: payload.model } : {}),
    ...(payload.reasoning_effort !== undefined ? { reasoning_effort: payload.reasoning_effort } : {}),
    ...(payload.selections?.length ? { selections: payload.selections.map(toWireSelection) } : {}),
    ...(ctx ? { context: ctx } : {}),
  };
  return postJson<ChatRun>(`/api/analysis/runs/${encodeURIComponent(runId)}/followup`, body);
}

export function stopChatRun(runId: string): Promise<ChatRun> {
  return postJson<ChatRun>(`/api/analysis/runs/${encodeURIComponent(runId)}/stop`);
}

export async function steerChatRun(runId: string, text: string): Promise<{ id: string; accepted: boolean }> {
  const res = await apiFetch(`/api/analysis/runs/${encodeURIComponent(runId)}/steer`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text }),
    throwOnError: false,
  });
  if (res.status === 404) {
    return postJson<{ id: string; accepted: boolean }>(
      `/api/analysis/runs/${encodeURIComponent(runId)}/messages`,
      { text },
    );
  }
  if (!res.ok) {
    const body = await res.json().catch(() => undefined);
    throw parseApiError(res.status, body, t("请求失败（{{status}}）", { status: res.status }));
  }
  return (await res.json()) as { id: string; accepted: boolean };
}

export function retryChatRun(runId: string): Promise<ChatRun> {
  return postJson<ChatRun>(`/api/analysis/runs/${encodeURIComponent(runId)}/retry`);
}

export function compactChatRun(runId: string): Promise<{ ok?: boolean }> {
  return postJson<{ ok?: boolean }>(`/api/analysis/runs/${encodeURIComponent(runId)}/compact`);
}

export function fetchStepThinking(
  runId: string,
  stepId: string | number,
  signal?: AbortSignal,
): Promise<StepThinkingResponse> {
  return getJson<StepThinkingResponse>(
    `/api/analysis/runs/${encodeURIComponent(runId)}/steps/${encodeURIComponent(String(stepId))}/thinking`,
    signal,
  );
}

export function submitRunFeedback(
  runId: string,
  rating: "up" | "down" | null,
  note?: string,
): Promise<ChatRun> {
  return postJson<ChatRun>(`/api/analysis/runs/${encodeURIComponent(runId)}/feedback`, {
    rating,
    ...(note !== undefined ? { note } : {}),
  });
}

export function submitClientActionResult(
  runId: string,
  payload: ClientActionResultPayload,
): Promise<ClientActionResultResponse> {
  return postJson<ClientActionResultResponse>(
    `/api/analysis/runs/${encodeURIComponent(runId)}/client-action-result`,
    payload,
  );
}

export function convertChatRun(runId: string, req: ConvertRunRequest): Promise<ConvertRunResponse> {
  return postJson<ConvertRunResponse>(`/api/analysis/runs/${encodeURIComponent(runId)}/convert`, req);
}

export function renameConversationApi(id: string, displayTitle: string) {
  return unwrap(
    api.PATCH("/api/analysis/conversations/{conversation_id}", {
      params: { path: { conversation_id: id } },
      body: { display_title: displayTitle },
    }),
  );
}

export function archiveConversationApi(id: string) {
  return unwrap(
    api.POST("/api/analysis/conversations/{conversation_id}/archive", {
      params: { path: { conversation_id: id } },
    }),
  );
}

export function restoreConversationApi(id: string) {
  return unwrap(
    api.POST("/api/analysis/conversations/{conversation_id}/restore", {
      params: { path: { conversation_id: id } },
    }),
  );
}

export function deleteConversationApi(id: string) {
  return unwrap(
    api.DELETE("/api/analysis/conversations/{conversation_id}", {
      params: { path: { conversation_id: id } },
    }),
  );
}

export async function downloadApiFile(path: string, filename: string): Promise<void> {
  const res = await apiFetch(path);
  const url = URL.createObjectURL(await res.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}
