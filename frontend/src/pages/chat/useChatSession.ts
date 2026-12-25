// 对话会话 Hook（提取自原 1420 行 AnalysisPage，复刻 Picus Chat 状态管理）：
// 统一管理单轮查询、多轮对话列表、SSE 流订阅、发送/追问/插话/停止、失败草稿回填与乐观防闪烁。
import { useCallback, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { api, isMissingResource, unwrap } from "../../api/client";
import { errorText } from "../../api/hooks";
import { t } from "../../i18n";
import { useToast } from "../../ui";
import { stopRunOverlayLocally, useRunStream, useRunStreamState } from "../analysis/runStream";
import {
  createChatRun,
  fetchRun,
  followupChatRun,
  steerChatRun,
  stopChatRun,
  type ChatRun,
} from "./chatApi";
import type { ChatComposerSubmit } from "./ChatComposer";
import { clearDraft, getDraft, restoreSubmittedDraft } from "./draftStore";

const LIVE_STATUSES = new Set(["queued", "running", "waiting"]);
const STREAM_STATUSES = new Set(["queued", "running"]);

export function useChatRun(runId?: string) {
  const qc = useQueryClient();
  const sseState = useRunStreamState(runId);

  const query = useQuery({
    queryKey: ["analysis-run", runId],
    enabled: Boolean(runId),
    retry: (failures, error) => failures < 1 && !isMissingResource(error),
    queryFn: ({ signal }) => fetchRun(runId!, signal),
    refetchInterval: (q) =>
      q.state.data &&
      !isMissingResource(q.state.error) &&
      STREAM_STATUSES.has(q.state.data.status) &&
      sseState !== "connected"
        ? 2000
        : false,
  });

  const active =
    Boolean(runId) &&
    Boolean(query.data) &&
    !isMissingResource(query.error) &&
    STREAM_STATUSES.has(query.data!.status);

  useRunStream(runId, active, qc);

  return { query, sseState };
}

export interface UseChatSessionOptions {
  runId?: string;
  onNavigateRun: (nextRunId: string) => void;
  onClearSelections?: () => void;
}

export function useChatSession({ runId, onNavigateRun, onClearSelections }: UseChatSessionOptions) {
  const qc = useQueryClient();
  const toast = useToast();

  const { query: currentRunQuery } = useChatRun(runId);
  const convId = currentRunQuery.data?.conversation_id;

  const convQuery = useQuery({
    queryKey: ["analysis-conversation", convId],
    enabled: Boolean(convId),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET("/api/analysis/conversations/{conversation_id}", {
          params: { path: { conversation_id: convId! } },
          signal,
        }),
      ),
  });

  const latestRunId = convQuery.data?.latest_run_id ?? runId;
  const { query: latestRunQuery } = useChatRun(latestRunId && latestRunId !== runId ? latestRunId : undefined);
  const latestRun = (latestRunId === runId ? currentRunQuery.data : latestRunQuery.data) ?? currentRunQuery.data;

  const [submitting, setSubmitting] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);
  const opRef = useRef(0);

  const runIds = convQuery.data?.runs.map((r) => r.id) ?? (runId ? [runId] : []);
  const isLive = Boolean(latestRun && LIVE_STATUSES.has(latestRun.status));
  const isRunning = Boolean(latestRun && STREAM_STATUSES.has(latestRun.status));
  const canFollowup = Boolean(latestRun && latestRun.status === "succeeded" && latestRun.deliverable !== "dashboard");

  const invalidateLists = useCallback(() => {
    void qc.invalidateQueries({ queryKey: ["analysis-runs"] });
    void qc.invalidateQueries({ queryKey: ["analysis-conversations"] });
    void qc.invalidateQueries({ queryKey: ["analysis-conversation"] });
  }, [qc]);

  const draftScopeId = convId ?? runId;

  const send = useCallback(
    async (payload: ChatComposerSubmit) => {
      if (submitting) return;
      const op = ++opRef.current;
      const savedDraft = getDraft(draftScopeId);
      setSubmitting(true);
      setSendError(null);
      clearDraft(draftScopeId);
      try {
        let created: ChatRun;
        if (latestRun && canFollowup) {
          created = await followupChatRun(latestRun.id, {
            text: payload.text,
            confirmation_mode: payload.confirmation_mode,
            skills: payload.skills,
            model: payload.model,
            reasoning_effort: payload.reasoning_effort,
            selections: payload.selections,
            context: payload.context,
            host_state: payload.host_state,
          });
        } else {
          created = await createChatRun({
            question: payload.text,
            window: payload.window,
            confirmation_mode: payload.confirmation_mode,
            skills: payload.skills,
            model: payload.model,
            reasoning_effort: payload.reasoning_effort,
            selections: payload.selections,
            context: payload.context,
            host_state: payload.host_state,
          });
        }
        if (opRef.current !== op) return;
        qc.setQueryData<ChatRun>(["analysis-run", created.id], created);
        invalidateLists();
        onClearSelections?.();
        onNavigateRun(created.id);
      } catch (err) {
        if (opRef.current !== op) return;
        restoreSubmittedDraft(draftScopeId, savedDraft);
        setSendError(errorText(err));
      } finally {
        if (opRef.current === op) setSubmitting(false);
      }
    },
    [submitting, draftScopeId, latestRun, canFollowup, qc, invalidateLists, onClearSelections, onNavigateRun],
  );

  const steer = useCallback(
    async (text: string) => {
      if (!latestRun) return;
      try {
        await steerChatRun(latestRun.id, text);
        void qc.invalidateQueries({ queryKey: ["analysis-run", latestRun.id] });
      } catch (err) {
        toast.error(t("追加指令失败"), { description: errorText(err) });
        throw err;
      }
    },
    [latestRun, qc, toast],
  );

  const stop = useCallback(async () => {
    if (!latestRun) return;
    stopRunOverlayLocally(latestRun.id, qc);
    try {
      await stopChatRun(latestRun.id);
      void qc.invalidateQueries({ queryKey: ["analysis-run", latestRun.id] });
      invalidateLists();
    } catch (err) {
      toast.error(t("停止失败"), { description: errorText(err) });
      void qc.invalidateQueries({ queryKey: ["analysis-run", latestRun.id] });
    }
  }, [latestRun, qc, invalidateLists, toast]);

  const continueQuick = useCallback(
    async (text: string) => {
      if (!latestRun || !canFollowup || submitting) return;
      setSubmitting(true);
      setSendError(null);
      try {
        const created = await followupChatRun(latestRun.id, { text });
        qc.setQueryData<ChatRun>(["analysis-run", created.id], created);
        invalidateLists();
        onNavigateRun(created.id);
      } catch (err) {
        setSendError(errorText(err));
      } finally {
        setSubmitting(false);
      }
    },
    [latestRun, canFollowup, submitting, qc, invalidateLists, onNavigateRun],
  );

  const isPlaceholderTitle = (s?: string | null) => {
    const trimmed = s?.trim();
    return !trimmed || trimmed === "分析未完成" || trimmed === "Analysis incomplete";
  };
  const rawConvTitle = convQuery.data?.display_title?.trim();
  const latestReportTitle = (latestRun?.report as { title?: string } | null)?.title?.trim();
  const firstRunQuestion = convQuery.data?.runs?.[0]?.question?.trim() || convQuery.data?.question?.trim();
  const conversationTitle =
    (!isPlaceholderTitle(rawConvTitle) ? rawConvTitle : undefined) ||
    (!isPlaceholderTitle(latestReportTitle) ? latestReportTitle : undefined) ||
    firstRunQuestion ||
    latestRun?.question?.trim() ||
    t("新对话");

  return {
    currentRunQuery,
    convQuery,
    conversationId: convId,
    conversationTitle,
    latestRun,
    latestRunId,
    runIds,
    draftScopeId,
    isLive,
    isRunning,
    canFollowup,
    submitting,
    sendError,
    clearSendError: () => setSendError(null),
    send,
    steer,
    stop,
    continueQuick,
  };
}
