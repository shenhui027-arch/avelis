// 分析运行的 SSE 流订阅与状态管理（protocol=v2 + 向后兼容 v1）：
// 按 runId 引用计数去重、rAF 帧合并写入缓存与 live overlay、支持 dataset 实时推送、ui_preview、notice、retry、本地乐观停止与 settle。
import type { QueryClient } from "@tanstack/react-query";
import { useEffect, useSyncExternalStore } from "react";

import { apiFetch, parseApiError } from "../../api/client";
import { t } from "../../i18n";
import { fetchRun, type ChatRun, type ChatStep } from "../chat/chatApi";
import {
  applyStreamEvent,
  createInitialOverlay,
  stopOverlayLocally,
  type LiveRunOverlay,
  type RawStreamEvent,
} from "../chat/stream/reducer";
import { createByteSseParser } from "../chat/stream/sse";

export type RunStreamState = "idle" | "connecting" | "connected" | "fallback";

const TERMINAL_STATUSES = new Set(["succeeded", "failed", "stopped", "clarify", "waiting"]);

type Entry = {
  state: RunStreamState;
  overlay: LiveRunOverlay | null;
  refs: number;
  abort: AbortController | null;
  started: boolean;
  finished: boolean;
  frame: number | null;
  pending: RawStreamEvent[];
  listeners: Set<() => void>;
};

const registry = new Map<string, Entry>();

function getOrCreate(runId: string): Entry {
  let entry = registry.get(runId);
  if (!entry) {
    entry = {
      state: "idle",
      overlay: null,
      refs: 0,
      abort: null,
      started: false,
      finished: false,
      frame: null,
      pending: [],
      listeners: new Set(),
    };
    registry.set(runId, entry);
  }
  return entry;
}

function notify(entry: Entry) {
  for (const fn of entry.listeners) fn();
}

function setEntryState(runId: string, entry: Entry, next: RunStreamState) {
  if (entry.state === next) return;
  entry.state = next;
  notify(entry);
  if (registry.get(runId) !== entry) return;
}

function mergeStep(steps: ChatStep[] | null | undefined, incoming: ChatStep): ChatStep[] {
  const list = [...(steps ?? [])];
  const idx = list.findIndex((s) => s.seq === incoming.seq);
  if (idx >= 0) list[idx] = { ...list[idx], ...incoming };
  else list.push(incoming);
  return list.sort((a, b) => a.seq - b.seq);
}

function invalidateRunRelated(qc: QueryClient, runId: string, includeRun = true) {
  if (includeRun) void qc.invalidateQueries({ queryKey: ["analysis-run", runId] });
  void qc.invalidateQueries({ queryKey: ["analysis-runs"] });
  void qc.invalidateQueries({ queryKey: ["analysis-conversations"] });
  void qc.invalidateQueries({ queryKey: ["analysis-conversation"] });
}

function applyBatchToCache(runId: string, entry: Entry, batch: RawStreamEvent[], qc: QueryClient) {
  let overlay = entry.overlay ?? createInitialOverlay(runId);
  let shouldInvalidate = false;
  let donePayload: ChatRun | null = null;

  for (const ev of batch) {
    overlay = applyStreamEvent(overlay, ev);
    if (ev.type === "done") {
      entry.finished = true;
      if ("id" in ev.payload && "status" in ev.payload) {
        donePayload = ev.payload as unknown as ChatRun;
      }
      shouldInvalidate = true;
    } else if (ev.type === "status") {
      const status = typeof ev.payload.status === "string" ? ev.payload.status : undefined;
      if (status && TERMINAL_STATUSES.has(status)) shouldInvalidate = true;
    }
  }

  entry.overlay = overlay;

  if (donePayload) {
    qc.setQueryData<ChatRun>(["analysis-run", runId], donePayload);
  } else {
    qc.setQueryData<ChatRun>(["analysis-run", runId], (prev) => {
      if (!prev) return prev;
      let steps = prev.steps ?? [];
      let datasets = prev.datasets ?? [];
      let status = prev.status;
      let error = prev.error;
      let live = prev.live;

      for (const ev of batch) {
        const p = ev.payload;
        if (ev.type === "step_end" || ev.type === "step") {
          const step = (p.step ?? (typeof p.seq === "number" ? p : null)) as ChatStep | null;
          if (step && typeof step.seq === "number") {
            steps = mergeStep(steps, step);
            if (live && (live.after_seq ?? 0) < step.seq) live = null;
          }
          const ds = p.dataset as NonNullable<ChatRun["datasets"]>[number] | undefined;
          if (ds && typeof ds.ref === "string") {
            datasets = [...datasets.filter((d) => d.ref !== ds.ref), ds].sort((a, b) => a.seq - b.seq);
          }
        } else if (ev.type === "dataset") {
          const ds = (p.dataset ?? (typeof p.ref === "string" ? p : null)) as
            | NonNullable<ChatRun["datasets"]>[number]
            | null;
          if (ds && typeof ds.ref === "string") {
            datasets = [...datasets.filter((d) => d.ref !== ds.ref), ds].sort((a, b) => a.seq - b.seq);
          }
        } else if (ev.type === "step_start" || ev.type === "status") {
          if (typeof p.status === "string") status = p.status;
          const phase = p.phase === "model" || p.phase === "tool" ? p.phase : typeof p.tool === "string" ? "tool" : undefined;
          if (phase) {
            const tool = typeof p.tool === "string" ? p.tool : null;
            const seq = typeof p.after_seq === "number" ? p.after_seq : steps.reduce((m, s) => Math.max(m, s.seq), 0);
            const args = p.args && typeof p.args === "object" ? (p.args as Record<string, unknown>) : undefined;
            const restricted = Boolean(p.restricted);
            const same = live && live.phase === phase && live.after_seq === seq && (live.tool ?? null) === tool;
            live = same
              ? { ...live!, restricted }
              : {
                  phase,
                  after_seq: seq,
                  started_at: new Date().toISOString(),
                  elapsed_ms: 0,
                  tool,
                  args,
                  thinking: "",
                  text: "",
                  restricted,
                };
          }
        } else if (ev.type === "thinking") {
          const content = typeof p.content === "string" ? p.content : undefined;
          const delta = typeof p.delta === "string" ? p.delta : "";
          const seq = typeof p.after_seq === "number" ? p.after_seq : live?.after_seq ?? 0;
          live = {
            phase: live?.phase ?? "model",
            after_seq: seq,
            started_at: live?.started_at ?? new Date().toISOString(),
            elapsed_ms: live?.elapsed_ms ?? 0,
            tool: live?.tool ?? null,
            args: live?.args ?? undefined,
            text: live?.text ?? "",
            thinking: content !== undefined ? content : `${live?.thinking ?? ""}${delta}`,
            restricted: false,
          };
        } else if (ev.type === "text" || ev.type === "delta") {
          const content = typeof p.content === "string" ? p.content : undefined;
          const delta = typeof p.delta === "string" ? p.delta : "";
          const seq = typeof p.after_seq === "number" ? p.after_seq : live?.after_seq ?? 0;
          live = {
            phase: live?.phase ?? "model",
            after_seq: seq,
            started_at: live?.started_at ?? new Date().toISOString(),
            elapsed_ms: live?.elapsed_ms ?? 0,
            tool: live?.tool ?? null,
            args: live?.args ?? undefined,
            thinking: live?.thinking ?? "",
            text: content !== undefined ? content : `${live?.text ?? ""}${delta}`,
            restricted: false,
          };
        } else if (ev.type === "error" && p.code === "analysis_failed") {
          status = "failed";
          if (typeof p.message === "string" && p.message) error = p.message;
        }
      }

      return { ...prev, status, error, steps, datasets, live };
    });
  }

  if (shouldInvalidate) {
    invalidateRunRelated(qc, runId, !donePayload);
    if (entry.finished) setEntryState(runId, entry, "idle");
  }
  notify(entry);
}

function scheduleFlush(runId: string, entry: Entry, qc: QueryClient) {
  if (entry.frame !== null) return;
  entry.frame = requestAnimationFrame(() => {
    entry.frame = null;
    if (entry.pending.length === 0) return;
    const batch = entry.pending;
    entry.pending = [];
    applyBatchToCache(runId, entry, batch, qc);
  });
}

function flushNow(runId: string, entry: Entry, qc: QueryClient) {
  if (entry.frame !== null) {
    cancelAnimationFrame(entry.frame);
    entry.frame = null;
  }
  if (entry.pending.length === 0) return;
  const batch = entry.pending;
  entry.pending = [];
  applyBatchToCache(runId, entry, batch, qc);
}

async function runSseLoop(runId: string, entry: Entry, qc: QueryClient, ctrl: AbortController) {
  const cached = qc.getQueryData<ChatRun>(["analysis-run", runId]);
  const afterSeq = (cached?.steps ?? []).reduce((max, s) => Math.max(max, Number(s.seq) || 0), 0);
  const url = `/api/analysis/runs/${encodeURIComponent(runId)}/stream?after_seq=${afterSeq}&protocol=v2`;

  try {
    const response = await apiFetch(url, {
      method: "GET",
      headers: { Accept: "text/event-stream, application/json" },
      signal: ctrl.signal,
      throwOnError: false,
    });
    if (ctrl.signal.aborted) return;

    if (!response.ok) {
      const body = await response.json().catch(() => undefined);
      throw parseApiError(response.status, body, t("请求失败（{{status}}）", { status: response.status }));
    }

    const ct = response.headers.get("content-type")?.toLowerCase() ?? "";
    if (ct.includes("application/json")) {
      const data = (await response.json()) as ChatRun;
      entry.finished = true;
      entry.overlay = null;
      qc.setQueryData<ChatRun>(["analysis-run", runId], data);
      invalidateRunRelated(qc, runId, false);
      setEntryState(runId, entry, "idle");
      return;
    }

    if (!response.body) {
      setEntryState(runId, entry, "fallback");
      return;
    }

    if (!entry.overlay) entry.overlay = createInitialOverlay(runId);
    setEntryState(runId, entry, "connected");

    const parser = createByteSseParser(({ event, data }) => {
      if (ctrl.signal.aborted) return;
      let payload: Record<string, unknown> = {};
      try {
        const parsed = JSON.parse(data);
        if (parsed && typeof parsed === "object") payload = parsed as Record<string, unknown>;
      } catch {
        payload = { message: data };
      }
      if (event === "error" && payload.code !== "analysis_failed") {
        setEntryState(runId, entry, "fallback");
        ctrl.abort();
        return;
      }
      entry.pending.push({ type: event, payload, now: Date.now() });
      if (event === "done" || event === "start") {
        flushNow(runId, entry, qc);
      } else {
        scheduleFlush(runId, entry, qc);
      }
    });

    const reader = response.body.getReader();
    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        if (value) parser.push(value);
      }
      parser.flush();
      flushNow(runId, entry, qc);
    } finally {
      reader.releaseLock();
    }

    if (!entry.finished && !ctrl.signal.aborted) {
      // 流结束但服务端尚未落盘终态：做有界 settle 校验再切换回退
      const settled = await settleRun(runId, qc, ctrl.signal);
      if (!settled && !ctrl.signal.aborted) {
        setEntryState(runId, entry, "fallback");
      }
    }
  } catch {
    if (!entry.finished && !ctrl.signal.aborted) {
      setEntryState(runId, entry, "fallback");
    }
  }
}

/** 流意外断开或停止后，短窗口内拉取服务端权威副本替换本地流状态，避免闪烁。 */
export async function settleRun(
  runId: string,
  qc: QueryClient,
  signal?: AbortSignal,
  attempts = 4,
): Promise<boolean> {
  for (let i = 0; i < attempts; i += 1) {
    if (signal?.aborted) return false;
    try {
      const fresh = await fetchRun(runId, signal);
      qc.setQueryData<ChatRun>(["analysis-run", runId], fresh);
      if (TERMINAL_STATUSES.has(fresh.status)) {
        invalidateRunRelated(qc, runId);
        return true;
      }
    } catch {
      return false;
    }
    await new Promise((r) => window.setTimeout(r, 400 * (i + 1)));
  }
  return false;
}

/** 点“停止”后立即在本地冻结进度与计时器，不必等下一次轮询。 */
export function stopRunOverlayLocally(runId: string, qc: QueryClient) {
  const entry = registry.get(runId);
  if (entry?.overlay) {
    entry.overlay = stopOverlayLocally(entry.overlay);
    notify(entry);
  }
  qc.setQueryData<ChatRun>(["analysis-run", runId], (prev) =>
    prev && (prev.status === "running" || prev.status === "queued")
      ? { ...prev, status: "stopped", live: null }
      : prev,
  );
}

function startStream(runId: string, entry: Entry, qc: QueryClient) {
  if (entry.started || entry.finished) return;
  entry.started = true;
  const ctrl = new AbortController();
  entry.abort = ctrl;
  setEntryState(runId, entry, "connecting");
  void runSseLoop(runId, entry, qc, ctrl);
}

export function useRunStreamState(runId?: string): RunStreamState {
  return useSyncExternalStore(
    (onStoreChange) => {
      if (!runId) return () => {};
      const entry = getOrCreate(runId);
      entry.listeners.add(onStoreChange);
      return () => {
        entry.listeners.delete(onStoreChange);
        if (entry.refs === 0 && entry.listeners.size === 0) registry.delete(runId);
      };
    },
    () => (runId ? (registry.get(runId)?.state ?? "idle") : "idle"),
    () => "idle",
  );
}

export function useRunOverlay(runId?: string): LiveRunOverlay | null {
  return useSyncExternalStore(
    (onStoreChange) => {
      if (!runId) return () => {};
      const entry = getOrCreate(runId);
      entry.listeners.add(onStoreChange);
      return () => {
        entry.listeners.delete(onStoreChange);
        if (entry.refs === 0 && entry.listeners.size === 0) registry.delete(runId);
      };
    },
    () => (runId ? (registry.get(runId)?.overlay ?? null) : null),
    () => null,
  );
}

export function useRunStream(runId: string | undefined, enabled: boolean, qc: QueryClient) {
  useEffect(() => {
    if (!runId || !enabled) return;
    const entry = getOrCreate(runId);
    entry.refs += 1;
    startStream(runId, entry, qc);
    return () => {
      entry.refs = Math.max(0, entry.refs - 1);
      if (entry.refs === 0) {
        if (entry.frame !== null) {
          cancelAnimationFrame(entry.frame);
          entry.frame = null;
        }
        entry.pending = [];
        entry.abort?.abort();
        entry.abort = null;
        entry.started = false;
        entry.finished = false;
        setEntryState(runId, entry, "idle");
        if (entry.listeners.size === 0) registry.delete(runId);
      }
    };
  }, [runId, enabled, qc]);
}
