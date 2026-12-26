// “固定到看板”（ADR 0025、0027）：只能固定自己的问数回答、自己分析里的受治理数据集或执行过的探索查询；
// 固定的是查询意图与口径（探索查询固定的是那条 SQL），不是这一刻的数字——之后每位读者打开看板时按自己的权限重新取数。
import { createContext, useContext, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router";

import { api, unwrap } from "../../api/client";
import { errorText, useAction } from "../../api/hooks";
import { Drawer, Hint, Icon, Seg, Select } from "../../components/ui";
import { t } from "../../i18n";
import { KIND_LABEL } from "../../components/charts/ChartPanel";
import type { HostActionHandlers } from "../../layout/hostContext";
import { canEdit, KIND_OPTIONS, useDashboards, type CardKind } from "./dashboardApi";

type Source = { type: "answer"; answer_id: string } | { type: "dataset" | "explore"; run_id: string; dataset_seq: number };
const NEW = "__new__";
type PinRequest = { source: Source; defaultTitle: string; defaultKind?: Exclude<CardKind, "text">; showUiStep?: number };
type PinnedBoard = { id: string; title: string };
const PinContext = createContext<{ open: (request: PinRequest) => void; pinned: Record<string, PinnedBoard> } | null>(null);

function pinKey({ source, showUiStep }: PinRequest) {
  return source.type === "answer" ? `answer/${source.answer_id}` : [source.type, source.run_id, source.dataset_seq, showUiStep].join("/");
}

/** The SDK can replace a widget while a run is updating. Keep its open form and selected source with the page. */
export function PinToDashboardScope({ children }: { children: ReactNode }) {
  const [request, setRequest] = useState<PinRequest | null>(null);
  const [pinned, setPinned] = useState<Record<string, PinnedBoard>>({});
  return <PinContext.Provider value={{ open: setRequest, pinned }}>
    {children}
    {request ? <PinDrawer {...request} defaultKind={request.defaultKind ?? "chart"} onClose={() => setRequest(null)}
      onPinned={board => { setPinned(previous => ({ ...previous, [pinKey(request)]: board })); setRequest(null); }} /> : null}
  </PinContext.Provider>;
}

/** 回答能否固定：已作答、带受治理口径（后端还会校验提问人与来源）。 */
export function pinnableAnswer(a: { status: string; intent?: unknown }): boolean {
  const intent = (a.intent ?? {}) as { metric_codes?: string[]; metric_code?: string | null };
  return a.status === "answered" && (!!intent.metric_code || !!intent.metric_codes?.length);
}

export function PinToDashboardButton(request: PinRequest) {
  const scope = useContext(PinContext);
  if (!scope) return null;
  const pinned = scope.pinned[pinKey(request)];
  return pinned ? <Link to={`/dashboards/${pinned.id}`} className="av-pill av-pill--ok" title={pinned.title} onClick={e => e.stopPropagation()}>
    <Icon name="check" small />{t("已固定，打开看板")}</Link>
    : <button type="button" className="av-btn av-btn--ghost av-btn--sm" onClick={e => { e.stopPropagation(); scope.open(request); }}>
      <Icon name="chart" small />{t("固定到看板")}</button>;
}

type PinKind = Exclude<CardKind, "text"> | "ranking" | "compare";
type Draft = { source: Source; defaultTitle: string; defaultKind: PinKind; chartKind?: string };

export function useDashboardCardDraft(board: PinnedBoard) {
  const [draft, setDraft] = useState<Draft | null>(null);
  const active = useRef<Draft | null>(null);
  const close = () => { active.current = null; setDraft(null); };
  const open: HostActionHandlers["draftDashboardCard"] = args => {
    const kind = args.component;
    if (active.current || args.dashboard_id !== board.id || !args.source ||
        (kind !== "chart" && kind !== "table" && kind !== "kpi" && kind !== "ranking" && kind !== "compare")) return;
    if (args.chart_kind && (kind !== "chart" || !Object.hasOwn(KIND_LABEL, args.chart_kind))) return;
    const next = { source: args.source, defaultTitle: args.title, defaultKind: kind, chartKind: args.chart_kind } satisfies Draft;
    active.current = next;
    setDraft(next);
    return () => {
      if (active.current !== next) throw new Error("Draft closed");
      close();
    };
  };
  return {
    open,
    drawer: draft ? <PinDrawer {...draft} board={board} onClose={close} onPinned={close} /> : null,
  };
}

function PinDrawer({ source, defaultTitle, defaultKind, showUiStep, onClose, onPinned, board, chartKind }: Draft & {
  board?: PinnedBoard; showUiStep?: number; onClose: () => void;
  onPinned: (d: { id: string; title: string }) => void;
}) {
  const boards = useDashboards("all");
  const editable = (boards.data ?? []).filter((b) => canEdit(b.role));
  const [target, setTarget] = useState<string | null>(null);
  const chosen = board?.id ?? target ?? (boards.isSuccess ? editable[0]?.id ?? NEW : null);
  const [newTitle, setNewTitle] = useState("");
  const [title, setTitle] = useState(defaultTitle.slice(0, 200));
  const [kind, setKind] = useState<PinKind>(defaultKind);
  const [mode, setMode] = useState<"fixed" | "rolling">("fixed");
  const explore = source.type === "explore";
  const [error, setError] = useState<string | null>(null);
  const pin = useAction(async () => {
    let id = chosen;
    let name = board?.title ?? editable.find((b) => b.id === id)?.title ?? "";
    if (id === NEW) {
      const created = await unwrap(api.POST("/api/dashboards", { body: { title: newTitle.trim(), description: null } }));
      id = created.id; name = created.title;
    }
    await unwrap(api.POST("/api/dashboards/{dashboard_id}/cards", {
      params: { path: { dashboard_id: id! } },
      body: { source, title: title.trim() || null, window_mode: explore ? "fixed" : mode,
        ...(showUiStep === undefined ? { presentation: { components: [kind], ...(kind === "chart" && chartKind ? { chart_kind: chartKind } : {}) } } : { show_ui_step: showUiStep }) },
    }));
    return { id: id!, title: name };
  }, ["dashboards", "dashboard"]);
  const ready = chosen && (chosen !== NEW || newTitle.trim()) && !pin.isPending;
  return (
    <Drawer title={t("固定到看板")} width={520} onClose={onClose} footer={<div className="av-actions">
      <button type="button" className="av-btn av-btn--ghost av-btn--sm" onClick={onClose}>{t("取消")}</button>
      <button type="button" className="av-btn av-btn--primary av-btn--sm" disabled={!ready}
        onClick={() => pin.mutate(undefined, { onSuccess: onPinned, onError: (e) => setError(errorText(e)) })}>
        {pin.isPending ? t("固定中…") : t("固定")}</button>
    </div>}>
      {error ? <div className="av-banner av-banner--danger" role="alert">{error}</div> : null}
      {explore ? <div className="av-banner av-banner--warn" role="note">{t("探索查询没有经过口径审核。固定的是这条 SQL，不是此刻的数字；每位读者打开看板时按自己的权限重新校验和执行，看不到的表或行不会显示。")}</div>
        : <p className="av-caption">{t("固定的是这次取数的口径、维度、筛选和时间窗口，不是此刻的数字。看板上的卡片每次都按读者自己的权限重新取数。卡片放在看板底部，之后可以在看板上拖动、调整大小。")}</p>}
      {showUiStep !== undefined ? <p className="av-caption">{t("每个组件各占一张卡片。你可以分别编辑、移动，也可以与看板上的其他卡片混排。")}</p> : null}
      <div className="av-field"><span className="av-label">{t("看板", { context: "field" })}</span>
        {board ? <span>{board.title}</span> : chosen === null ? <span className="av-caption">{t("加载中…")}</span>
          : <Select label={t("看板")} value={chosen} onChange={setTarget}>
            {editable.map((b) => <option key={b.id} value={b.id}>{b.title}</option>)}
            <option value={NEW}>{t("新建看板…")}</option>
          </Select>}
      </div>
      {chosen === NEW ? <label className="av-field"><span className="av-label">{t("新看板名称")}</span>
        <input className="av-input" value={newTitle} maxLength={200} autoFocus onChange={(e) => setNewTitle(e.target.value)} /></label> : null}
      <label className="av-field"><span className="av-label">{t("卡片标题")}</span>
        <input className="av-input" value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} /></label>
      {showUiStep === undefined ? <div className="av-field"><span className="av-label">{t("呈现为")}</span>
        <Seg<PinKind> label={t("呈现为")} value={kind} options={board
          ? [...KIND_OPTIONS, { value: "ranking", label: t("排名") }, { value: "compare", label: t("对比") }]
          : KIND_OPTIONS} onChange={setKind} />
        {kind === "chart" && chartKind ? <span className="av-caption">{KIND_LABEL[chartKind as keyof typeof KIND_LABEL]}</span> : null}</div> : null}
      {explore ? null : <div className="av-field"><span className="av-label">{t("时间窗口")} <Hint text={t("随日期滚动：保持区间长度，结束日与今天的间隔不变，对比期同步平移；固定区间：始终查这段时间")} /></span>
        <Seg<"fixed" | "rolling"> label={t("时间窗口")} value={mode} onChange={setMode}
          options={[{ value: "fixed", label: t("固定区间") }, { value: "rolling", label: t("随日期滚动") }]} /></div>}
    </Drawer>
  );
}
