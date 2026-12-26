// Standalone MCP App React shell reusing Avelis SurfaceV2 & tokens.css with zero external network requests.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { SurfaceV2 } from "../genui/SurfaceV2";
import type { AskResult } from "../pages/ask/presentation";
import { Select } from "../ui";
import {
  applyHostContextToElement,
  createMcpAppBridge,
  extractAvelisPayload,
  type AnalysisPendingPayload,
  type AvelisAppPayload,
  type AvelisViewKind,
  type HostContext,
  type McpAppBridge,
  type McpToolResult,
  type PendingAssumptionItem,
} from "./bridge";
import { LineageExplorer } from "./LineageExplorer";
import "./mcp-app.css";
import { McpNumberStyleContext } from "./offlineHooks";
import { setHostLanguage } from "./offlineI18n";

const VIEW_TITLES: Record<AvelisViewKind, string> = {
  "metric-answer": "受治理指标结果",
  "analysis-surface": "受治理分析画布",
  "lineage-explorer": "受治理血缘浏览器",
};

function detectInitialView(): AvelisViewKind {
  if (typeof document !== "undefined") {
    const meta = document.querySelector('meta[name="avelis-mcp-view"]')?.getAttribute("content");
    if (meta === "metric-answer" || meta === "analysis-surface" || meta === "lineage-explorer") {
      return meta;
    }
  }
  return "metric-answer";
}

function PendingPanel({
  pending,
  runId,
  canRespond,
  busy,
  onSubmitAssumptions,
  onSubmitClarify,
}: {
  pending: AnalysisPendingPayload;
  runId: string;
  canRespond: boolean;
  busy: boolean;
  onSubmitAssumptions: (runId: string, decisions: { item_id: string; decision: "confirmed" | "rejected" }[]) => void;
  onSubmitClarify: (runId: string, answer: string) => void;
}) {
  const [decisions, setDecisions] = useState<Record<string, "confirmed" | "rejected">>({});
  const [clarifyAnswer, setClarifyAnswer] = useState("");

  if (pending.kind === "assumptions") {
    const items = (pending.items ?? []) as PendingAssumptionItem[];
    return (
      <div className="av-mcp-card">
        <div className="av-mcp-card__head">
          <span>待确认事项（{items.length}）</span>
          {pending.how_to_answer ? <span className="av-mcp-muted">{pending.how_to_answer}</span> : null}
        </div>
        <div className="av-mcp-pending-list">
          {items.map((item) => {
            const current = decisions[item.item_id] ?? "confirmed";
            return (
              <div key={item.item_id} className="av-mcp-pending-row">
                <div>
                  <div>{item.text}</div>
                  {item.evidence?.length ? (
                    <div className="av-mcp-muted">依据：{item.evidence.join(" · ")}</div>
                  ) : null}
                </div>
                {canRespond ? (
                  <Select
                    size="sm"
                    value={current}
                    onValueChange={(value) =>
                      setDecisions((prev) => ({
                        ...prev,
                        [item.item_id]: value === "rejected" ? "rejected" : "confirmed",
                      }))
                    }
                    options={[
                      { value: "confirmed", label: "确认" },
                      { value: "rejected", label: "拒绝" },
                    ]}
                  />
                ) : null}
              </div>
            );
          })}
        </div>
        {canRespond && items.length > 0 ? (
          <div>
            <button
              type="button"
              className="av-mcp-btn av-mcp-btn--primary"
              disabled={busy}
              onClick={() =>
                onSubmitAssumptions(
                  runId,
                  items.map((item) => ({
                    item_id: item.item_id,
                    decision: decisions[item.item_id] ?? "confirmed",
                  })),
                )
              }
            >
              {busy ? "提交中…" : "提交确认"}
            </button>
          </div>
        ) : null}
      </div>
    );
  }

  return (
    <div className="av-mcp-card">
      <div className="av-mcp-card__head">
        <span>需要澄清</span>
      </div>
      {pending.question ? <div>{pending.question}</div> : null}
      {canRespond ? (
        <div className="av-mcp-toolbar">
          <input
            className="av-mcp-input"
            value={clarifyAnswer}
            onChange={(e) => setClarifyAnswer(e.target.value)}
            placeholder="输入澄清回答…"
          />
          <button
            type="button"
            className="av-mcp-btn av-mcp-btn--primary"
            disabled={busy || !clarifyAnswer.trim()}
            onClick={() => onSubmitClarify(runId, clarifyAnswer.trim())}
          >
            {busy ? "提交中…" : "提交回答"}
          </button>
        </div>
      ) : null}
    </div>
  );
}

export function App() {
  const initialView = useMemo(() => detectInitialView(), []);
  const rootRef = useRef<HTMLDivElement>(null);
  const bridgeRef = useRef<McpAppBridge | null>(null);

  const [payload, setPayload] = useState<AvelisAppPayload | null>(null);
  const [lastArgs, setLastArgs] = useState<Record<string, unknown>>({});
  const [hostContext, setHostContext] = useState<HostContext>({});
  const [canCallTools, setCanCallTools] = useState(false);
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [showReport, setShowReport] = useState(false);

  const applyHost = useCallback((ctx: HostContext) => {
    setHostContext(ctx);
    if (typeof document !== "undefined") {
      applyHostContextToElement(document.documentElement, ctx);
    }
    if (ctx.locale) {
      setHostLanguage(ctx.locale);
    }
  }, []);

  const handleIncomingResult = useCallback(
    (result: McpToolResult) => {
      setErrorMsg(null);
      if (result.isError) {
        const text = result.content?.find((c) => c.type === "text")?.text;
        setErrorMsg(text || "工具调用返回错误");
        return;
      }
      setPayload(extractAvelisPayload(result, initialView));
    },
    [initialView],
  );

  useEffect(() => {
    const bridge = createMcpAppBridge();
    bridgeRef.current = bridge;

    const unsubInput = bridge.onToolInput((args) => {
      setLastArgs(args);
      setErrorMsg(null);
    });
    const unsubResult = bridge.onToolResult(handleIncomingResult);
    const unsubCancel = bridge.onToolCancelled((reason) => {
      setBusy(false);
      setErrorMsg(reason || "工具执行已取消");
    });
    const unsubCtx = bridge.onHostContextChanged(applyHost);

    void bridge
      .connect()
      .then(({ hostContext: initialCtx }) => {
        applyHost(initialCtx);
        setCanCallTools(bridge.canCallServerTools());
      })
      .catch(() => {
        // Standalone preview without host parent still renders safely with default theme.
      });

    return () => {
      unsubInput();
      unsubResult();
      unsubCancel();
      unsubCtx();
      bridge.destroy();
      bridgeRef.current = null;
    };
  }, [applyHost, handleIncomingResult]);

  useEffect(() => {
    const el = rootRef.current;
    const bridge = bridgeRef.current;
    if (!el || !bridge || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => {
      const rect = el.getBoundingClientRect();
      if (rect.height > 0) {
        bridge.reportSize(rect.height, rect.width);
      }
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, [payload, showReport, errorMsg]);

  const invokeServerTool = useCallback(
    async (name: string, args: Record<string, unknown>) => {
      const bridge = bridgeRef.current;
      if (!bridge || !canCallTools) return;
      setBusy(true);
      setErrorMsg(null);
      try {
        const res = await bridge.callTool(name, args);
        setLastArgs(args);
        handleIncomingResult(res);
      } catch (err) {
        setErrorMsg(err instanceof Error ? err.message : "调用失败");
      } finally {
        setBusy(false);
      }
    },
    [canCallTools, handleIncomingResult],
  );

  const activeView: AvelisViewKind = payload?.view ?? initialView;
  const meta = payload?.meta ?? {};
  const numberStyle: "cn" | "intl" = meta.number_style === "intl" ? "intl" : "cn";
  const datasets = (payload?.datasets ?? {}) as Record<string, AskResult>;
  const runId = typeof meta.run_id === "string" ? meta.run_id : undefined;
  const answerId = typeof meta.answer_id === "string" ? meta.answer_id : undefined;
  const warnings = Array.isArray(meta.warnings) ? (meta.warnings as string[]) : [];

  const handleSurfaceAction = useCallback(
    async (req: { action: string; payload: Record<string, unknown> }) => {
      if (!canCallTools) return;
      if (req.action === "apply_filter" && activeView === "metric-answer" && Object.keys(lastArgs).length > 0) {
        await invokeServerTool("ask_metric", { ...lastArgs, ...req.payload });
      } else if (req.action === "rerun_window" && activeView === "metric-answer" && Object.keys(lastArgs).length > 0) {
        await invokeServerTool("ask_metric", { ...lastArgs, ...req.payload });
      }
    },
    [activeView, canCallTools, invokeServerTool, lastArgs],
  );

  return (
    <McpNumberStyleContext.Provider value={numberStyle}>
      <div
        ref={rootRef}
        className="av-mcp-shell"
        data-avelis-mcp-app={activeView}
        data-theme={hostContext.theme ?? "dark"}
      >
        <header className="av-mcp-header">
          <div className="av-mcp-header__title">
            <span>Avelis</span>
            <span className="av-mcp-pill av-mcp-pill--accent">{VIEW_TITLES[activeView]}</span>
          </div>
          <div className="av-mcp-header__meta">
            {typeof meta.status === "string" ? (
              <span className="av-mcp-pill">状态：{meta.status}</span>
            ) : null}
            {activeView === "analysis-surface" && payload?.report_markdown ? (
              <button
                type="button"
                className="av-mcp-btn"
                onClick={() => setShowReport((v) => !v)}
              >
                {showReport ? "查看画布" : "查看报告文本"}
              </button>
            ) : null}
            {canCallTools && activeView === "analysis-surface" && runId ? (
              <button
                type="button"
                className="av-mcp-btn"
                disabled={busy}
                onClick={() => void invokeServerTool("get_analysis", { run_id: runId })}
              >
                {busy ? "刷新中…" : "刷新状态"}
              </button>
            ) : null}
            {canCallTools && activeView === "metric-answer" && Object.keys(lastArgs).length > 0 ? (
              <button
                type="button"
                className="av-mcp-btn"
                disabled={busy}
                onClick={() => void invokeServerTool("ask_metric", lastArgs)}
              >
                {busy ? "查询中…" : "重新查询"}
              </button>
            ) : null}
          </div>
        </header>

        {errorMsg ? (
          <div className="av-mcp-card" role="alert">
            <span className="av-mcp-pill av-mcp-pill--warn">提示</span>
            <div>{errorMsg}</div>
          </div>
        ) : null}

        {warnings.length > 0 ? (
          <div className="av-mcp-card">
            <div className="av-mcp-card__head">治理提示</div>
            {warnings.map((w, idx) => (
              <div key={idx} className="av-mcp-muted">
                {w}
              </div>
            ))}
          </div>
        ) : null}

        {!payload ? (
          <div className="av-mcp-empty">正在等待宿主发送受治理工具结果…</div>
        ) : activeView === "lineage-explorer" && payload.lineage ? (
          <LineageExplorer
            key={payload.lineage.root_asset_id}
            lineage={payload.lineage}
            canExpand={canCallTools}
            busy={busy}
            onExpandNode={(assetId, dir, depth) =>
              void invokeServerTool("lineage_neighbors", { asset_id: assetId, direction: dir, depth })
            }
          />
        ) : showReport && payload.report_markdown ? (
          <div className="av-mcp-card">
            <div className="av-mcp-card__head">受治理分析报告</div>
            <pre className="av-mcp-report">{payload.report_markdown}</pre>
          </div>
        ) : (
          <>
            <SurfaceV2
              messages={payload.surface}
              datasets={datasets}
              runId={runId}
              answerId={answerId}
              surfaceId={`mcp-${activeView}`}
              onAction={canCallTools ? handleSurfaceAction : undefined}
              fallback={<div className="av-mcp-empty">暂无可渲染的受治理视图组件。</div>}
            />
            {activeView === "analysis-surface" && payload.pending && runId ? (
              <PendingPanel
                pending={payload.pending}
                runId={runId}
                canRespond={canCallTools}
                busy={busy}
                onSubmitAssumptions={(id, decisions) =>
                  void invokeServerTool("answer_analysis", { run_id: id, decisions })
                }
                onSubmitClarify={(id, answer) =>
                  void invokeServerTool("answer_analysis", { run_id: id, answer })
                }
              />
            ) : null}
          </>
        )}
      </div>
    </McpNumberStyleContext.Provider>
  );
}

export default App;
