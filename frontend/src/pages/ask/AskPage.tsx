// 历史问数会话兼容页（/ask/:threadId）：主入口已统一至 pages/chat/ChatPage；共享原语已抽离至 AnswerPrimitives.tsx。
import { useQueryClient } from "@tanstack/react-query";
import { Fragment, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { api, ApiError, isMissingResource, unwrap } from "../../api/client";
import { errorText, useAction, useExampleQuestions, useThread, useThreads, useTimeZone, type Answer, type ThreadDetail } from "../../api/hooks";
import { consumeSse } from "../../api/sse";
import { Banner, Empty, Hint, Icon, PageHeader, Pill, QueryState, Status, useMessage } from "../../components/ui";
import { UnavailableConversation } from "../../layout/Conversations";
import { submitOnEnter } from "../../components/shortcuts";
import { formatShortTime } from "../../format";
import { columnLabel, planQueries, type AskIntent, type AskResult } from "./presentation";
import { t } from "../../i18n";
import { ChartPanel } from "../../components/charts/ChartPanel";
import { FilterAlignmentNote } from "../../components/FilterAlignmentNote";
import { Insights, Narrative } from "../../components/AnswerInsights";
import { AnswerEvidenceBadges, AnswerFeedback, GroundingWarning, parseAnswerEvidence, SaveAsVqrButton } from "../../components/AnswerActions";
import { createChatRun } from "../chat/chatApi";
import { pinnableAnswer, PinToDashboardButton, PinToDashboardScope } from "../dashboards/PinToDashboard";
import { AnswerIntentMeta, AnswerReadout, BasisState, Evidence, ResultTable, STEP_LABEL, stepClass } from "./AnswerPrimitives";
import AnswerResultSurface from "./AnswerResultSurface";

type PendingAsk = {
  question: string;
  phase: string | null;
  status: string | null;
  tool: string | null;
  steps: Record<string, unknown>[];
  thinking: string;
  explanation: string;
};

class StreamRejectedError extends Error {}

export function AskPage() {
  const tz = useTimeZone();
  const qc = useQueryClient();
  const { threadId } = useParams();
  const navigate = useNavigate();
  const thread = useThread(threadId);
  const threads = useThreads();
  const [text, setText] = useState("");
  const examples = (useExampleQuestions("ask").data?.questions ?? []).map((q) => q.text);
  const [selected, setSelected] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [compactMsg, setCompactMsg] = useMessage();
  const [showHistory, setShowHistory] = useState(false);
  const [pending, setPending] = useState<PendingAsk | null>(null);
  const streamAbort = useRef<AbortController | null>(null);
  const bottom = useRef<HTMLDivElement>(null);
  const ask = useAction((question: string) => unwrap(api.POST("/api/ask", { body: { question, thread_id: threadId ?? null } })),
    ["thread", "threads"]);
  const compact = useAction(() => unwrap(api.POST("/api/ask/threads/{thread_id}/compact", {
    params: { path: { thread_id: threadId! } },
  })), ["thread", "threads"]);
  const answers = thread.data?.answers ?? [];
  const current = answers.find((a) => a.id === selected) ?? [...answers].reverse().find((a) => a.status !== "clarify") ?? answers[answers.length - 1];
  const isBusy = !!pending || ask.isPending;

  useEffect(() => () => { streamAbort.current?.abort(); }, []);
  useEffect(() => {
    bottom.current?.scrollIntoView({ block: "end" });
  }, [answers.length, isBusy, pending?.steps.length, pending?.thinking.length, pending?.explanation.length]);

  const finishAnswer = (a: Answer) => {
    qc.setQueryData<ThreadDetail>(["thread", a.thread_id], (prev) => {
      if (!prev) return prev;
      const exists = prev.answers.some((item) => item.id === a.id);
      return { ...prev, answers: exists ? prev.answers.map((item) => (item.id === a.id ? a : item)) : [...prev.answers, a] };
    });
    void qc.invalidateQueries({ queryKey: ["thread", a.thread_id] });
    void qc.invalidateQueries({ queryKey: ["threads"] });
    setText("");
    setSelected(a.id);
    if (!threadId && a.thread_id) navigate(`/ask/${a.thread_id}`);
  };

  async function send(question: string) {
    const trimmed = question.trim();
    if (!trimmed || isBusy) return;
    setError(null);
    streamAbort.current?.abort();
    const ctrl = new AbortController();
    streamAbort.current = ctrl;
    setPending({
      question: trimmed,
      phase: "understand",
      status: "running",
      tool: null,
      steps: [],
      thinking: "",
      explanation: "",
    });
    let completed = false;
    let streamOpened = false;
    try {
      const res = await consumeSse<Answer>("/api/ask/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: trimmed, thread_id: threadId ?? null }),
        signal: ctrl.signal,
        onEvent: (ev) => {
          streamOpened = true;
          if (ctrl.signal.aborted) return;
          const payload = (ev.data && typeof ev.data === "object" ? ev.data : {}) as Record<string, unknown>;
          if (ev.event === "status") {
            setPending((prev) => (prev ? {
              ...prev,
              phase: typeof payload.phase === "string" ? payload.phase : prev.phase,
              status: typeof payload.status === "string" ? payload.status : prev.status,
              tool: typeof payload.tool === "string" ? payload.tool : null,
            } : prev));
          } else if (ev.event === "step") {
            const step = payload.step as Record<string, unknown> | undefined;
            if (step) setPending((prev) => (prev ? { ...prev, steps: [...prev.steps, step] } : prev));
          } else if (ev.event === "thinking") {
            const content = typeof payload.content === "string" ? payload.content : undefined;
            const delta = typeof payload.delta === "string" ? payload.delta : "";
            const phase = typeof payload.phase === "string" ? payload.phase : undefined;
            setPending((prev) => (prev ? {
              ...prev,
              phase: phase ?? prev.phase,
              thinking: content !== undefined ? content : `${prev.thinking}${delta}`,
            } : prev));
          } else if (ev.event === "delta") {
            const content = typeof payload.content === "string" ? payload.content : undefined;
            const delta = typeof payload.delta === "string" ? payload.delta : "";
            const phase = typeof payload.phase === "string" ? payload.phase : undefined;
            setPending((prev) => (prev ? {
              ...prev,
              phase: phase ?? prev.phase,
              explanation: content !== undefined ? content : `${prev.explanation}${delta}`,
            } : prev));
          } else if (ev.event === "error") {
            const msg = typeof payload.detail === "string" ? payload.detail
              : typeof payload.message === "string" ? payload.message : t("操作失败");
            throw new StreamRejectedError(msg);
          } else if (ev.event === "done") {
            completed = true;
            setPending(null);
            finishAnswer(ev.data as Answer);
          }
        },
      });
      if (ctrl.signal.aborted) return;
      if (res.mode === "json" && res.data) {
        completed = true;
        setPending(null);
        finishAnswer(res.data);
        return;
      }
      if (!completed) throw new Error("stream_incomplete");
    } catch (e) {
      if (ctrl.signal.aborted) return;
      if (e instanceof StreamRejectedError) {
        setPending(null);
        setError(e.message);
        return;
      }
      if (e instanceof ApiError && ![404, 405, 406, 501].includes(e.status)) {
        setPending(null);
        setError(errorText(e));
        return;
      }
      if (streamOpened) {
        // 流式已开始执行后中途中断，不自动重发避免重复执行与双重扣费
        setPending(null);
        setError(t("流式连接已中断，请刷新查看结果或重试"));
        return;
      }
      // 仅在流式端点不可用（未实际开始执行）时回退到普通 JSON 问数接口
      setPending(null);
      ask.mutate(trimmed, {
        onSuccess: (a) => finishAnswer(a),
        onError: (err) => setError(errorText(err)),
      });
    }
  }
  const pendingQuestion = isBusy ? (pending?.question ?? ask.variables ?? null) : null;
  const model = current?.evidence?.model as { adapter?: string; is_demo?: boolean } | undefined;
  if (isMissingResource(thread.error)) return <UnavailableConversation />;
  if (threadId && !thread.data) return <QueryState query={thread}>{() => null}</QueryState>;

  // 高度与窄屏单列堆叠移入 pages.css，内联间距与列宽统一提取为语义类名
  return (
    <PinToDashboardScope key={threadId}><div className="av-split av-ask-page">
      <div className="av-ask-page__main">
        <PageHeader className="av-ask-page__hd" title={t("问数")} meta={<>
            {model ? (model.is_demo ? <Pill tone="warn" title={t("意图解析使用演示规则")}>{t("演示模型")}</Pill> : <Pill tone="info">{model.adapter}</Pill>) : null}
            <Hint text={t("只按已发布口径回答；口径受影响时拦截，不会悄悄改用其他口径")} /></>}>
          <div className="av-actions">
            {threadId && answers.length >= 2 ? (
              <button
                type="button"
                className="av-btn av-btn--ghost"
                disabled={compact.isPending || isBusy}
                onClick={() => {
                  setCompactMsg(null);
                  compact.mutate(undefined, {
                    onSuccess: (res) => setCompactMsg({
                      ok: true,
                      text: res.compacted
                        ? t("已压缩上下文（{{before}} → {{after}} 条消息）", { before: res.before_messages, after: res.after_messages })
                        : t("当前上下文较短，暂无需压缩"),
                    }),
                    onError: (e) => setCompactMsg({ ok: false, text: errorText(e) }),
                  });
                }}
              >
                <Icon name="fit" small />
                {compact.isPending ? t("压缩中…") : t("压缩上下文")}
              </button>
            ) : null}
            <Link to="/analysis" className="av-btn av-btn--ghost">{t("前往统一分析工作区")}</Link>
            <button type="button" className="av-btn av-btn--ghost" onClick={() => setShowHistory(!showHistory)}><Icon name="audit" />{t("会话")}</button>
            <button type="button" className="av-btn av-btn--secondary" onClick={() => { setSelected(null); navigate("/analysis"); }}><Icon name="plus" />{t("新建会话")}</button>
          </div>
        </PageHeader>
        <Banner message={compactMsg} />
        {showHistory ? (
          <div className="av-ask-page__history">
            {(threads.data ?? []).map((thread) => (
              <Link key={thread.id} to={`/ask/${thread.id}`} className="av-row av-ask-page__thread-row" onClick={() => setShowHistory(false)}>
                <span className="av-row__title">{thread.title}</span><Status value={thread.status} />
                <span className="av-row__meta av-mono">{formatShortTime(thread.updated_at, tz)}</span>
              </Link>
            ))}
          </div>
        ) : null}
        <div className="av-ask-page__scroll">
          <div className="av-thread">
            {thread.data?.compacted_summary || thread.data?.compacted_at ? (
              <details className="av-fold av-ask-compact">
                <summary>
                  <Icon name="fit" small />
                  <span>{t("已压缩早期上下文")}</span>
                  {thread.data.compacted_at ? (
                    <span className="av-caption av-mono av-fold__aside">{formatShortTime(thread.data.compacted_at, tz)}</span>
                  ) : null}
                </summary>
                {thread.data.compacted_summary ? (
                  <pre className="av-ask-compact__summary">{thread.data.compacted_summary}</pre>
                ) : null}
              </details>
            ) : null}
            {!answers.length && !pendingQuestion ? (
              <Empty text={t("选择一个示例，或输入你的问题")} />
            ) : null}
            {answers.map((a) => (
              <Fragment key={a.id}>
                <div className="av-ask">{a.question}</div>
                <AnswerCard a={a} active={a.id === current?.id} onSelect={() => setSelected(a.id)} onPick={send} disabled={isBusy} />
              </Fragment>
            ))}
            {pendingQuestion ? <PendingAnswerCard question={pendingQuestion} pending={pending} /> : null}
            <div ref={bottom} />
          </div>
        </div>
        <div className="av-ask-page__foot">
          {error ? <div className="av-banner av-banner--danger av-ask-page__error" role="alert">{error}</div> : null}
          {!answers.length && !pendingQuestion ? (
            <div className="av-ask-examples" aria-label={t("问题示例")}>
              {examples.map((example) => <button key={example} type="button" className="av-btn av-btn--ghost av-btn--sm"
                onClick={() => { setText(example); document.getElementById("q")?.focus(); }}>{example}</button>)}
            </div>
          ) : null}
          <form className="av-composer" onSubmit={(e) => { e.preventDefault(); void send(text); }}>
            <label htmlFor="q" className="av-sr">{t("问题")}</label>
            <textarea id="q" rows={2} value={text} placeholder={thread.data?.status === "waiting" ? t("回答上面的追问") : t("问一个问题")}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => { if (submitOnEnter(e, "mod-enter")) { e.preventDefault(); void send(text); } }} />
            <div className="av-actions"><span className="av-kbd">Ctrl ↵</span>
              <button className="av-btn av-btn--primary" type="submit" disabled={isBusy || !text.trim()}><Icon name="send" />{t("发送")}</button></div>
          </form>
        </div>
      </div>
      <aside className="av-inspector av-ask-page__inspector" aria-label={t("依据")}>
        {current ? <Evidence a={current} /> : <Empty text={t("回答的依据显示在这里")} />}
      </aside>
    </div></PinToDashboardScope>
  );
}

function PendingAnswerCard({ question, pending }: { question: string; pending: PendingAsk | null }) {
  const phase = pending?.phase ?? "understand";
  const phaseLabel = pending?.status === "failover"
    ? t("正在切换备选模型…")
    : phase === "govern"
      ? t("校验口径与权限中…")
      : phase === "explain"
        ? t("生成解读中…")
        : t("理解中");
  return (
    <>
      <div className="av-ask">{question}</div>
      <article className="av-panel av-answer is-streaming" aria-live="polite">
        <div className="av-answer__hd">
          <span className="av-status av-status--info">
            <span className="av-spinner" aria-hidden />
            {phaseLabel}
          </span>
          {pending?.tool ? <span className="av-tag av-mono">{pending.tool}</span> : null}
        </div>
        {pending?.thinking ? (
          <p className="av-thought__text">
            {pending.thinking}
            {!pending.explanation ? <span className="av-caret" aria-hidden /> : null}
          </p>
        ) : null}
        {pending?.explanation ? (
          <div className="av-runlog__said">
            {pending.explanation}
            <span className="av-caret" aria-hidden />
          </div>
        ) : null}
        <div className="av-trace">
          {(pending?.steps ?? []).map((s, i) => (
            <span key={i} className="is-ok">
              {STEP_LABEL[String(s.node)] ?? String(s.node)}
            </span>
          ))}
          {!pending?.steps.some((s) => String(s.node) === phase) ? (
            <span className="is-ok">{STEP_LABEL[phase] ?? phaseLabel}</span>
          ) : null}
        </div>
      </article>
    </>
  );
}

function AnswerCard({ a, active, onSelect, onPick, disabled }: {
  a: Answer; active: boolean; onSelect: () => void; onPick: (q: string) => void; disabled: boolean;
}) {
  const result = a.result as AskResult;
  const intent = a.intent as AskIntent;
  const queries = planQueries(a);
  const clarification = a.evidence?.clarification as { question?: string; options?: string[] } | undefined;
  const blocked = a.status === "blocked" || a.status === "denied" || a.status === "error";
  const steps = (a.steps ?? []).filter((s) => s.node !== "clarify");
  const single = result?.rows?.length === 1 && result.columns?.length === 1;
  const partiallyCompleted = !a.executed_at && queries.some((q) => q.status === "answered");
  const { grounding } = parseAnswerEvidence(a);
  const showModelNarrative = !!(a.explanation && a.explanation_source === "model");
  const narrative = showModelNarrative ? <Narrative text={a.explanation!} onPick={onPick} disabled={disabled} grounding={grounding} />
    : grounding?.ok === false ? <GroundingWarning grounding={grounding} /> : null;
  const actions = <div className="av-actions av-answer__actions">
    {a.status === "answered" && result?.rows?.length ? <DeepenButton a={a} result={result} dimensions={intent?.group_by ?? []} /> : null}
    <AnswerFeedback answer={a} />
    <SaveAsVqrButton answer={a} />
    {pinnableAnswer(a) ? <PinToDashboardButton source={{ type: "answer", answer_id: a.id }} defaultTitle={a.question}
      defaultKind={result?.rows?.length === 1 ? "kpi" : "chart"} /> : null}
  </div>;
  const fallback = <>
    {a.status === "clarify" ? <span className="av-answer__text">{clarification?.question ?? a.message}</span> : <AnswerReadout a={a} />}
    <AnswerIntentMeta a={a} />
    {result?.insights?.length && !single ? <Insights result={result} /> : null}
    {narrative}
    {result?.rows && !single && result.rows.length ? (
      <ChartPanel charts={result.charts ?? []} title={a.message ?? a.question}>
        <ResultTable result={result} dimensions={intent?.group_by ?? []} />
      </ChartPanel>
    ) : null}
    {a.status === "clarify" && clarification?.options?.length ? (
      <div className="av-answer__options">
        {clarification.options.map((o) => (
          <button key={o} type="button" className="av-btn av-btn--secondary av-btn--sm" disabled={disabled}
            onClick={(e) => { e.stopPropagation(); onPick(o); }}>{o}</button>
        ))}
      </div>
    ) : null}
    {a.status === "blocked" && a.error_code === "metric_affected" ? (
      <div className="av-row av-answer__blocked">
        <span className="av-row__meta">{partiallyCompleted ? t("部分子查询已完成，后续查询已拦截") : t("后端已拦截，未执行查询")}</span>
        <span className="av-row__end"><Link className="av-btn av-btn--secondary av-btn--sm" to="/changes">{t("查看变更")}</Link></span>
      </div>
    ) : null}
    {actions}
  </>;
  return (
    <article className={`av-panel av-answer${blocked ? " is-blocked" : ""}${active ? " is-active" : ""}`} onClick={onSelect}>
      <div className="av-answer__hd">
        <Status value={a.status} />
        <AnswerEvidenceBadges a={a} />
        <BasisState a={a} />
        <span className="av-caption av-mono av-answer__duration">{a.duration_ms ? `${(a.duration_ms / 1000).toFixed(2)} s` : ""}</span>
      </div>
      <FilterAlignmentNote items={a.filter_alignment} />
      <AnswerResultSurface a={a} fallback={fallback} actions={actions} narrative={narrative} />
      <div className="av-answer__ft">
        <div className="av-trace">
          {steps.map((s, i) => (
            <span key={i} className={stepClass(s, a)}>
              {STEP_LABEL[String(s.node)] ?? String(s.node)}{s.node === "understand" && Array.isArray(s.tool_calls) && s.tool_calls.length ? t(" · {{count}} 次工具调用", { count: s.tool_calls.length }) : ""}
            </span>
          ))}
          {a.sql ? <span className={a.status === "error" && a.executed_at ? "is-blocked" : a.executed_at ? "is-ok" : ""}>{t("只读执行")}</span> : null}
        </div>
      </div>
    </article>
  );
}

/** 深入分析：把同一个问题交给分析智能体，产出带归因与依据的报告。 */
function DeepenButton({ a, result, dimensions }: { a: Answer; result: AskResult; dimensions: string[] }) {
  const navigate = useNavigate();
  // 追问（如“按地区呢？”）只有一句片段：带上这条回答已解析出的期间、筛选、口径与维度，分析智能体才有完整的问题
  const head = (a.message ?? "").split("：")[0].trim();
  const dims = dimensions.length ? t("，按 {{dims}}", { dims: dimensions.map((c) => columnLabel(result, c)).join("、") }) : "";
  const question = head ? `${a.question}（${head}${dims}）` : a.question;
  const start = useAction(() => createChatRun({ question, confirmation_mode: "auto" }), ["analysis-runs"]);
  return (
    <button type="button" className="av-btn av-btn--primary av-btn--sm" disabled={start.isPending}
      onClick={(e) => { e.stopPropagation(); start.mutate(undefined, { onSuccess: (r) => navigate(`/analysis/runs/${r.id}`) }); }}>
      <Icon name="analysis" small />{start.isPending ? t("正在开始…") : t("深入分析")}</button>
  );
}
