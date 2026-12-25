// 纯函数流式事件归约器（移植自 Picus live.ts，兼容 Avelis protocol=v2 与 v1 事件）：
// 零 React/DOM 依赖，可直接单测。支持 start/step_start/step_end/thinking/text/dataset/ui_preview/notice/retry/done。
export interface StreamThought {
  id: string;
  afterSteps: number;
  text: string;
  startedAt: number;
  endedAt: number | null;
  stepId?: number | string;
}

export interface StreamNotice {
  code?: string;
  message: string;
}

export interface StreamStepLike {
  id?: number | string;
  seq: number;
  kind: string;
  tool?: string | null;
  status: string;
  args?: Record<string, unknown> | null;
  output?: Record<string, unknown> | null;
  dataset?: string | null;
  reason?: string | null;
  duration_ms?: number | null;
  [key: string]: unknown;
}

export interface StreamDatasetLike {
  ref: string;
  seq: number;
  [key: string]: unknown;
}

export interface StreamClientActionLike {
  action_id: string;
  tool: string;
  args: Record<string, unknown>;
  read_only: boolean;
  requires_confirmation: boolean;
  title: string;
  reason?: string;
  step_seq?: number;
  status?: "pending" | "applied" | "rejected" | "undone" | "failed";
}

export interface LiveRunOverlay {
  runId: string;
  status: string;
  phase: "model" | "tool" | null;
  activeTool: string | null;
  activeArgs: Record<string, unknown> | null;
  afterSeq: number;
  restricted: boolean;
  steps: StreamStepLike[];
  datasets: StreamDatasetLike[];
  thoughts: StreamThought[];
  liveText: string;
  uiPreview: unknown | null;
  clientActions: StreamClientActionLike[];
  notices: StreamNotice[];
  startedAt: number;
  finished: boolean;
  error?: string;
}

export interface RawStreamEvent {
  type: string;
  payload: Record<string, unknown>;
  now?: number;
}

export function createInitialOverlay(runId: string, now = Date.now()): LiveRunOverlay {
  return {
    runId,
    status: "running",
    phase: null,
    activeTool: null,
    activeArgs: null,
    afterSeq: 0,
    restricted: false,
    steps: [],
    datasets: [],
    thoughts: [],
    liveText: "",
    uiPreview: null,
    clientActions: [],
    notices: [],
    startedAt: now,
    finished: false,
  };
}

function upsertStep(steps: StreamStepLike[], incoming: StreamStepLike): StreamStepLike[] {
  const idx = steps.findIndex((s) => s.seq === incoming.seq);
  const next = idx >= 0 ? steps.map((s, i) => (i === idx ? { ...s, ...incoming } : s)) : [...steps, incoming];
  return next.sort((a, b) => a.seq - b.seq);
}

function upsertDataset(datasets: StreamDatasetLike[], incoming: StreamDatasetLike): StreamDatasetLike[] {
  const filtered = datasets.filter((d) => d.ref !== incoming.ref);
  return [...filtered, incoming].sort((a, b) => a.seq - b.seq);
}

function closeOpenThought(thoughts: StreamThought[], now: number): StreamThought[] {
  const last = thoughts[thoughts.length - 1];
  if (!last || last.endedAt !== null) return thoughts;
  return [...thoughts.slice(0, -1), { ...last, endedAt: now }];
}

function appendThought(
  thoughts: StreamThought[],
  stepCount: number,
  chunk: string,
  replace: boolean,
  now: number,
): StreamThought[] {
  const last = thoughts[thoughts.length - 1];
  if (last && last.endedAt === null) {
    const text = replace ? chunk : last.text + chunk;
    return [...thoughts.slice(0, -1), { ...last, text }];
  }
  return [
    ...thoughts,
    {
      id: `live-thought-${thoughts.length}-${now}`,
      afterSteps: stepCount,
      text: chunk,
      startedAt: now,
      endedAt: null,
    },
  ];
}

function dropRetryNotice(notices: StreamNotice[]): StreamNotice[] {
  return notices.some((n) => n.code === "retry") ? notices.filter((n) => n.code !== "retry") : notices;
}

export function applyStreamEvent(current: LiveRunOverlay, ev: RawStreamEvent): LiveRunOverlay {
  const now = ev.now ?? Date.now();
  const p = ev.payload;

  switch (ev.type) {
    case "start": {
      const status = typeof p.status === "string" ? p.status : "running";
      return {
        ...current,
        status,
        startedAt: current.startedAt || now,
        notices: dropRetryNotice(current.notices),
      };
    }

    case "step_start": {
      const tool = typeof p.tool === "string" ? p.tool : null;
      const phase = p.phase === "tool" || tool ? "tool" : "model";
      const args = p.args && typeof p.args === "object" ? (p.args as Record<string, unknown>) : null;
      const seq = typeof p.after_seq === "number" ? p.after_seq : current.afterSeq;
      const stepObj = p.step && typeof p.step === "object" ? (p.step as StreamStepLike) : null;
      const steps = stepObj && typeof stepObj.seq === "number" ? upsertStep(current.steps, stepObj) : current.steps;
      return {
        ...current,
        phase,
        activeTool: tool ?? (stepObj?.tool ?? null),
        activeArgs: args ?? (stepObj?.args ?? null),
        afterSeq: seq,
        restricted: Boolean(p.restricted),
        steps,
        thoughts: phase === "tool" ? closeOpenThought(current.thoughts, now) : current.thoughts,
        notices: dropRetryNotice(current.notices),
      };
    }

    case "step_end":
    case "step": {
      const step = (p.step ?? (typeof p.seq === "number" ? p : null)) as StreamStepLike | null;
      if (!step || typeof step.seq !== "number") return current;
      const dataset = p.dataset && typeof p.dataset === "object" ? (p.dataset as StreamDatasetLike) : null;
      const steps = upsertStep(current.steps, step);
      const datasets =
        dataset && typeof dataset.ref === "string" ? upsertDataset(current.datasets, dataset) : current.datasets;
      const clearPreview = step.tool === "show_ui";
      return {
        ...current,
        steps,
        datasets,
        afterSeq: Math.max(current.afterSeq, step.seq),
        phase: current.afterSeq < step.seq ? null : current.phase,
        activeTool: current.afterSeq < step.seq ? null : current.activeTool,
        activeArgs: current.afterSeq < step.seq ? null : current.activeArgs,
        thoughts: closeOpenThought(current.thoughts, now),
        uiPreview: clearPreview ? null : current.uiPreview,
      };
    }

    case "dataset": {
      const dataset = (p.dataset ?? (typeof p.ref === "string" ? p : null)) as StreamDatasetLike | null;
      if (!dataset || typeof dataset.ref !== "string") return current;
      return {
        ...current,
        datasets: upsertDataset(current.datasets, dataset),
      };
    }

    case "thinking": {
      const content = typeof p.content === "string" ? p.content : undefined;
      const delta = typeof p.delta === "string" ? p.delta : "";
      const chunk = content !== undefined ? content : delta;
      if (!chunk && content === undefined) return current;
      const seq = typeof p.after_seq === "number" ? p.after_seq : current.afterSeq;
      return {
        ...current,
        phase: "model",
        afterSeq: seq,
        restricted: false,
        thoughts: appendThought(current.thoughts, current.steps.length, chunk, content !== undefined, now),
      };
    }

    case "text":
    case "delta": {
      const content = typeof p.content === "string" ? p.content : undefined;
      const delta = typeof p.delta === "string" ? p.delta : "";
      const nextText = content !== undefined ? content : current.liveText + delta;
      return {
        ...current,
        phase: "model",
        restricted: false,
        liveText: nextText,
        thoughts: closeOpenThought(current.thoughts, now),
        notices: dropRetryNotice(current.notices),
      };
    }

    case "ui_preview": {
      const preview = p.preview ?? p.surface ?? p;
      return {
        ...current,
        uiPreview: preview,
        thoughts: closeOpenThought(current.thoughts, now),
        notices: dropRetryNotice(current.notices),
      };
    }

    case "client_action": {
      const actionId = typeof p.action_id === "string" ? p.action_id : "";
      const tool = typeof p.tool === "string" ? p.tool : "";
      if (!actionId || !tool) return current;
      const item: StreamClientActionLike = {
        action_id: actionId,
        tool,
        args: p.args && typeof p.args === "object" ? (p.args as Record<string, unknown>) : {},
        read_only: Boolean(p.read_only),
        requires_confirmation: Boolean(p.requires_confirmation),
        title: typeof p.title === "string" ? p.title : tool,
        reason: typeof p.reason === "string" ? p.reason : undefined,
        step_seq: typeof p.step_seq === "number" ? p.step_seq : undefined,
        status:
          p.status === "applied" || p.status === "rejected" || p.status === "undone" || p.status === "failed"
            ? p.status
            : "pending",
      };
      const exists = current.clientActions.some((a) => a.action_id === actionId);
      return {
        ...current,
        clientActions: exists
          ? current.clientActions.map((a) => (a.action_id === actionId ? { ...a, ...item } : a))
          : [...current.clientActions, item],
      };
    }

    case "notice": {
      const message = typeof p.message === "string" ? p.message : "";
      if (!message) return current;
      const code = typeof p.code === "string" ? p.code : undefined;
      return {
        ...current,
        notices: [...current.notices, { code, message }],
      };
    }

    case "retry": {
      const message = typeof p.message === "string" ? p.message : "正在重试模型调用…";
      const kept = dropRetryNotice(current.notices);
      return {
        ...current,
        notices: [...kept, { code: "retry", message }],
        uiPreview: null,
        thoughts: closeOpenThought(current.thoughts, now),
      };
    }

    case "status": {
      const status = typeof p.status === "string" ? p.status : current.status;
      const phase = p.phase === "model" || p.phase === "tool" ? p.phase : current.phase;
      const tool = typeof p.tool === "string" ? p.tool : phase === "tool" ? current.activeTool : null;
      const args = p.args && typeof p.args === "object" ? (p.args as Record<string, unknown>) : current.activeArgs;
      const seq = typeof p.after_seq === "number" ? p.after_seq : current.afterSeq;
      return {
        ...current,
        status,
        phase,
        activeTool: tool,
        activeArgs: args,
        afterSeq: seq,
        restricted: Boolean(p.restricted),
      };
    }

    case "error": {
      const message = typeof p.message === "string" ? p.message : "";
      const code = typeof p.code === "string" ? p.code : "";
      return {
        ...current,
        status: code === "analysis_failed" ? "failed" : current.status,
        error: message || current.error,
        thoughts: closeOpenThought(current.thoughts, now),
      };
    }

    case "done": {
      const status = typeof p.status === "string" ? p.status : "succeeded";
      return {
        ...current,
        status,
        phase: null,
        activeTool: null,
        activeArgs: null,
        uiPreview: null,
        finished: true,
        thoughts: closeOpenThought(current.thoughts, now),
      };
    }

    default:
      return current;
  }
}

/** 点击停止按钮时立即本地收口，转圈与计时器立刻停住，等待服务端终态落盘。 */
export function stopOverlayLocally(current: LiveRunOverlay, now = Date.now()): LiveRunOverlay {
  if (current.finished || (current.status !== "running" && current.status !== "queued")) return current;
  return {
    ...current,
    status: "stopped",
    phase: null,
    activeTool: null,
    activeArgs: null,
    uiPreview: null,
    thoughts: closeOpenThought(current.thoughts, now),
  };
}
