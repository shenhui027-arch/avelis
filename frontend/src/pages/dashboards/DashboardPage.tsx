// 看板页（ADR 0025）：12 栏网格；每张卡片是读者本人按自己权限的一次问数，看不到口径的卡片只留占位。
// 编辑：拖动或用“前移/后移”排序、选宽高、改标题与说明、加文字卡片；数据卡片的口径与查询只能经“固定到看板”产生。
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type DragEvent } from "react";
import { useLocation, useNavigate, useParams } from "react-router";

import { api, unwrap } from "../../api/client";
import { errorText, useAction, useTimeZone } from "../../api/hooks";
import { ChartPanel, KpiCards } from "../../components/charts/ChartPanel";
import type { ChartSpec } from "../../components/charts/chartOption";
import { ConfirmDialog, Crumbs, Dot, Empty, Hint, Icon, Pill, Seg, Skeleton, Tile } from "../../components/ui";
import { formatRelative, formatTime } from "../../format";
import { t } from "../../i18n";
import { describeCron } from "../analysis/CronPicker";
import { ResultTable } from "../ask/AskPage";
import type { AskResult } from "../ask/presentation";
import { EvidenceDrawer, RefreshDrawer, ShareDrawer, VersionsDrawer } from "./DashboardDrawers";
import {
  canEdit, HEIGHT_OPTIONS, REFRESH_LABEL, ROLE_LABEL, useCardData, useDashboard, WIDTH_OPTIONS,
  type CardData, type CardHeight, type CardWidth, type Dashboard, type DashboardCard,
} from "./dashboardApi";

type Panel = "share" | "versions" | "refresh" | null;

export function DashboardPage() {
  const { id } = useParams();
  const query = useDashboard(id);
  const location = useLocation();
  const navigate = useNavigate();
  const [editing, setEditing] = useState(false);
  const [panel, setPanel] = useState<Panel>(null);
  const copied = (location.state as { copiedSkipped?: number } | null)?.copiedSkipped;
  useEffect(() => { setEditing(false); setPanel(null); }, [id]);
  useEffect(() => { if (query.data) document.title = `${query.data.title} · ${t("看板")} · Avelis`; }, [query.data]);

  if (query.isPending) return <div className="av-page"><Skeleton rows={4} height={120} /></div>;
  if (query.isError) {
    const missing = (query.error as { status?: number }).status === 404;
    return (
      <div className="av-page">
        <Crumbs back={{ label: t("看板"), to: "/dashboards" }} />
        {missing ? <Empty text={t("看板不存在，或没有分享给你")} icon="chart" />
          : <div className="av-banner av-banner--danger" role="alert">{errorText(query.error)}</div>}
      </div>
    );
  }
  const d = query.data;
  const cards = d.cards ?? [];
  return (
    <div className="av-page av-dash">
      <Crumbs back={{ label: t("看板"), to: "/dashboards" }} items={[d.title]} />
      {copied != null ? <div className="av-banner av-banner--ok" role="status">
        {copied ? t("已复制为你的看板；有 {{count}} 张卡片你无权查看，没有复制", { count: copied }) : t("已复制为你的看板")}</div> : null}
      {editing ? <EditBoard d={d} onDone={() => setEditing(false)} /> : <>
        <BoardHeader d={d} onEdit={() => setEditing(true)} onPanel={setPanel}
          onCopied={(next, skipped) => navigate(`/dashboards/${next}`, { state: { copiedSkipped: skipped } })} />
        {cards.length ? <div className="av-dash-grid">{cards.map((c) => <CardView key={c.id} d={d} card={c} />)}</div>
          : <Empty icon="chart" text={canEdit(d.role) ? t("看板还没有卡片：在问数回答或分析数据集上点“固定到看板”，也可以先加一张文字卡片")
            : t("看板还没有卡片")} action={canEdit(d.role) ? <button type="button" className="av-btn av-btn--secondary av-btn--sm"
              onClick={() => setEditing(true)}><Icon name="edit" small />{t("编辑看板")}</button> : undefined} />}
      </>}
      {panel === "share" ? <ShareDrawer d={d} onClose={() => setPanel(null)} /> : null}
      {panel === "versions" ? <VersionsDrawer d={d} onClose={() => setPanel(null)} /> : null}
      {panel === "refresh" ? <RefreshDrawer d={d} onClose={() => setPanel(null)} /> : null}
    </div>
  );
}

const STATE_TONE = { succeeded: "ok", partial: "warn", failed: "danger" } as const;

function BoardHeader({ d, onEdit, onPanel, onCopied }: {
  d: Dashboard; onEdit: () => void; onPanel: (p: Panel) => void; onCopied: (id: string, skipped: number) => void;
}) {
  const tz = useTimeZone();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);
  // 手动刷新在后台作业里以创建人身份执行；完成后最后刷新时间会变，届时重新取各卡片数据。
  // 每 3 秒查一次看板，最多等 2 分钟；超时只停止等待，刷新仍在后台进行。
  const [waiting, setWaiting] = useState<string | null | undefined>(undefined);
  const [slow, setSlow] = useState(false);
  const owner = d.role === "owner";
  const r = d.refresh ?? {};
  const refresh = useAction(() => unwrap(api.POST("/api/dashboards/{dashboard_id}/refresh", {
    params: { path: { dashboard_id: d.id } } })));
  const copy = useAction(() => unwrap(api.POST("/api/dashboards/{dashboard_id}/copy", {
    params: { path: { dashboard_id: d.id } } })), ["dashboards"]);
  const remove = useAction(() => unwrap(api.DELETE("/api/dashboards/{dashboard_id}", {
    params: { path: { dashboard_id: d.id } } })), ["dashboards"]);
  useEffect(() => {
    if (waiting === undefined) return;
    if (r.last_refreshed_at !== waiting) {
      setWaiting(undefined);
      void qc.invalidateQueries({ queryKey: ["dashboard-card", d.id] });
      return;
    }
    const poll = window.setInterval(() => void qc.invalidateQueries({ queryKey: ["dashboard", d.id] }), 3000);
    const stop = window.setTimeout(() => { setWaiting(undefined); setSlow(true); }, 120_000);
    return () => { window.clearInterval(poll); window.clearTimeout(stop); };
  }, [waiting, r.last_refreshed_at, d.id, qc]);
  const state = r.status;
  return (
    <header className="av-dash__hd">
      <div className="av-dash__hd-main">
        <div className="av-pagehd__title">
          <h1>{d.title}</h1>
          <span className="av-tag">{ROLE_LABEL[d.role]}</span>
          <span className="av-tag av-mono" title={t("看板内容版本")}>v{d.current_version}</span>
          {d.shared ? <Pill tone="info"><Icon name="share" small />{t("已分享")}</Pill> : null}
        </div>
        {d.description ? <p className="av-dash__desc">{d.description}</p> : null}
        <p className="av-caption av-dash__status">
          {waiting !== undefined ? <><Dot tone="info" />{t("正在刷新…")}</>
            : state ? <><Dot tone={STATE_TONE[state]} />{REFRESH_LABEL[state]}
              {r.last_refreshed_at ? <span title={formatTime(r.last_refreshed_at, tz)}> · {formatRelative(r.last_refreshed_at, tz)}</span> : null}</>
              : t("尚未刷新")}
          <span> · {r.refresh_cron ? describeCron(r.refresh_cron) : t("手动刷新")}</span>
          {r.next_refresh_at ? <span>{t(" · 下次 {{v1}}", { v1: formatTime(r.next_refresh_at, tz) })}</span> : null}
          <span> · {t("创建人 {{name}}", { name: d.owner.display_name })}</span>
        </p>
        {r.paused_reason ? <p className="av-caption av-claim__bad">{t("刷新计划已暂停：")}{r.paused_reason}</p> : null}
        {error ? <div className="av-banner av-banner--danger" role="alert">{error}</div> : null}
        {slow ? <div className="av-banner av-banner--info" role="status">{t("刷新仍在后台进行，完成后重新打开看板即可看到新数据")}</div> : null}
      </div>
      <div className="av-actions av-dash__actions">
        {canEdit(d.role) ? <>
          <button type="button" className="av-btn av-btn--secondary av-btn--sm" disabled={refresh.isPending || waiting !== undefined}
            title={t("在后台按创建人的权限重新查询全部卡片；完成后各读者打开时按自己的权限取到新数据")}
            onClick={() => { setError(null); setSlow(false); refresh.mutate(undefined, {
              onSuccess: () => setWaiting(r.last_refreshed_at ?? null), onError: (e) => setError(errorText(e)) }); }}>
            <Icon name="refresh" small />{waiting !== undefined ? t("刷新中…") : t("立即刷新")}</button>
          <button type="button" className="av-btn av-btn--secondary av-btn--sm" onClick={onEdit}><Icon name="edit" small />{t("编辑")}</button>
        </> : null}
        {owner ? <>
          <button type="button" className="av-btn av-btn--ghost av-btn--sm" onClick={() => onPanel("share")}><Icon name="share" small />{t("分享")}</button>
          <button type="button" className="av-btn av-btn--ghost av-btn--sm" onClick={() => onPanel("refresh")}><Icon name="clock" small />{t("刷新计划")}</button>
        </> : null}
        <button type="button" className="av-btn av-btn--ghost av-btn--sm" onClick={() => onPanel("versions")}><Icon name="archive" small />{t("版本历史")}</button>
        <button type="button" className="av-btn av-btn--ghost av-btn--sm" disabled={copy.isPending}
          title={t("复制为你自己的看板：只复制你能看到的卡片，不复制分享名单与刷新计划")}
          onClick={() => { setError(null); copy.mutate(undefined, {
            onSuccess: (out) => onCopied(out.dashboard.id, out.skipped ?? 0), onError: (e) => setError(errorText(e)) }); }}>
          <Icon name="copy" small />{t("复制")}</button>
        {owner ? <button type="button" className="av-btn av-btn--ghost av-btn--sm" onClick={() => setDeleting(true)}>
          <Icon name="trash" small />{t("删除")}</button> : null}
      </div>
      {deleting ? <ConfirmDialog danger title={t("删除看板？")} confirm={t("删除")}
        body={t("确认删除“{{title}}”？分享给他人的访问会一并收回，刷新计划停止。", { title: d.title })}
        onCancel={() => setDeleting(false)}
        onConfirm={async () => { await remove.mutateAsync(undefined); setDeleting(false); navigate("/dashboards"); }} /> : null}
    </header>
  );
}

function windowText(w: unknown): string {
  const win = (w ?? {}) as { start?: string; end?: string; compare_start?: string; compare_end?: string };
  if (!win.start) return "";
  const main = `${win.start} ~ ${win.end ?? ""}`;
  return win.compare_start ? t("{{main}}，对比 {{start}} ~ {{end}}", { main, start: win.compare_start, end: win.compare_end ?? "" }) : main;
}

function versionNote(data: CardData): string {
  return Object.entries(data.metric_versions ?? {}).map(([code, v]) => {
    const pair = v as { pinned_no?: number | null; current_no?: number | null };
    const label = (no?: number | null) => (no == null ? "—" : `v${no}`);
    return t("{{code}}：固定时 {{pinned}}，当前 {{current}}", { code, pinned: label(pair.pinned_no), current: label(pair.current_no) });
  }).join("；");
}

function CardView({ d, card }: { d: Dashboard; card: DashboardCard }) {
  const forbidden = card.access === "forbidden";
  const isText = card.kind === "text";
  const data = useCardData(d.id, card.id, d.current_version, !isText && !forbidden);
  const [evidence, setEvidence] = useState(false);
  const out = data.data;
  const state = (d.refresh?.cards?.[card.id] ?? null) as { status?: string } | null;
  return (
    <section className={`av-dash-card w-${card.width ?? 6} h-${card.height ?? 2}${isText ? " av-dash-card--text" : ""}`} aria-label={card.title}>
      <header className="av-dash-card__hd">
        <h2 className="av-dash-card__title" title={card.title}>{card.title}</h2>
        <span className="av-dash-card__tools">
          {out?.version_changed ? <Pill tone="warn" title={versionNote(out)}>{t("口径已更新")}</Pill> : null}
          {card.window?.mode === "rolling" ? <span className="av-tag" title={t("保持区间长度，随日期向后平移")}>{t("滚动")}</span> : null}
          {state?.status === "error" ? <Pill tone="danger" title={t("最近一次计划刷新时这张卡片查询失败")}>{t("刷新失败")}</Pill> : null}
          {out?.answer_id ? <button type="button" className="av-btn av-btn--ghost av-btn--icon av-btn--sm" title={t("查看取数依据")}
            aria-label={t("查看取数依据")} onClick={() => setEvidence(true)}><Icon name="info" small /></button> : null}
        </span>
      </header>
      {card.note ? <p className="av-dash-card__note">{card.note}</p> : null}
      <div className="av-dash-card__bd">
        {isText ? <p className="av-dash-card__text">{card.text}</p>
          : forbidden || out?.status === "forbidden" ? <div className="av-dash-card__lock">
            <Tile icon="lock" tone="neutral" /><span>{t("你没有这张卡片所用口径的查看权限")}</span></div>
          : data.isPending ? <Skeleton rows={(card.height ?? 2) + 1} height={28} />
          : data.isError || out?.status === "error" ? <div className="av-dash-card__err">
            <span className="av-banner av-banner--danger" role="alert">{data.isError ? errorText(data.error) : out?.message ?? out?.error_code ?? t("取数失败")}</span>
            <button type="button" className="av-btn av-btn--secondary av-btn--sm" onClick={() => void data.refetch()}><Icon name="refresh" small />{t("重试")}</button>
          </div>
          : out ? <CardBody card={card} data={out} /> : null}
      </div>
      {out?.status === "ok" ? <footer className="av-dash-card__ft av-caption">
        {windowText(out.window)}
        {out.row_count ? <span>{t("{{count}} 行", { count: out.row_count })}{out.truncated ? t("（已截断）") : ""}</span> : null}
      </footer> : null}
      {evidence && out?.answer_id ? <EvidenceDrawer answerId={out.answer_id} title={card.title} onClose={() => setEvidence(false)} /> : null}
    </section>
  );
}

function CardBody({ card, data }: { card: DashboardCard; data: CardData }) {
  const result = {
    columns: data.columns, rows: data.rows, row_count: data.row_count, truncated: data.truncated, units: data.units,
    polarity: data.polarity, column_roles: data.column_roles, charts: data.charts,
  } as unknown as AskResult;
  const charts = (data.charts ?? []) as unknown as ChartSpec[];
  const dimensions = ((card.intent ?? {}) as { group_by?: string[] }).group_by ?? [];
  if (!data.rows?.length) return <p className="av-caption av-dash-card__empty">{t("这段时间没有数据")}</p>;
  const table = <ResultTable result={result} dimensions={dimensions} />;
  if (card.kind === "table") return table;
  if (card.kind === "kpi") {
    const kpi = charts.find((c) => c.kind === "kpi");
    if (kpi) return <KpiCards kpis={kpi.kpis} />;
  }
  return charts.length ? <ChartPanel charts={charts} title={card.title}>{table}</ChartPanel> : table;
}

// --- 编辑 -------------------------------------------------------------------------------------------

type Draft = { title: string; description: string; cards: DashboardCard[] };

function newTextCard(): DashboardCard {
  const id = `text-${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
  return { id, kind: "text", title: t("说明"), text: "", width: 12, height: 1, access: "ok", metric_codes: [], pinned_versions: {} } as DashboardCard;
}

function EditBoard({ d, onDone }: { d: Dashboard; onDone: () => void }) {
  const qc = useQueryClient();
  const [draft, setDraft] = useState<Draft>(() => ({
    title: d.title, description: d.description ?? "", cards: d.cards ?? [],
  }));
  const [error, setError] = useState<string | null>(null);
  const [conflict, setConflict] = useState(false);
  const [dragging, setDragging] = useState<number | null>(null);
  const existing = new Set((d.cards ?? []).map((c) => c.id));
  const save = useAction(() => unwrap(api.PUT("/api/dashboards/{dashboard_id}", {
    params: { path: { dashboard_id: d.id } },
    body: {
      base_version: d.current_version, title: draft.title.trim(), description: draft.description.trim() || null,
      // 看不到的卡片只带编号（原样保留，只改位置）；新卡片只能是文字卡片
      cards: draft.cards.map((c) => c.access === "forbidden" ? { id: c.id } : {
        id: c.id, title: c.title, note: c.note || null, width: (c.width ?? 6) as CardWidth, height: (c.height ?? 2) as CardHeight,
        ...(c.kind === "text" ? { text: c.text ?? "" } : { window_mode: c.window?.mode ?? "fixed" }),
        ...(existing.has(c.id) ? {} : { kind: "text" as const }),
      }),
    },
  })), ["dashboards"]);
  const update = (i: number, patch: Partial<DashboardCard>) =>
    setDraft((s) => ({ ...s, cards: s.cards.map((c, j) => (j === i ? { ...c, ...patch } as DashboardCard : c)) }));
  const move = (from: number, to: number) => setDraft((s) => {
    if (to < 0 || to >= s.cards.length || from === to) return s;
    const cards = [...s.cards];
    const [item] = cards.splice(from, 1);
    cards.splice(to, 0, item);
    return { ...s, cards };
  });
  const drop = (e: DragEvent, to: number) => { e.preventDefault(); if (dragging !== null) move(dragging, to); setDragging(null); };
  const submit = () => {
    setError(null); setConflict(false);
    save.mutate(undefined, {
      onSuccess: (out) => { qc.setQueryData(["dashboard", d.id], out); onDone(); },
      onError: (e) => { setError(errorText(e)); setConflict((e as { status?: number }).status === 409); },
    });
  };
  return (
    <>
      <header className="av-dash__hd av-dash__hd--edit">
        <div className="av-dash__hd-main">
          <label className="av-field"><span className="av-label">{t("看板名称")}</span>
            <input className="av-input" value={draft.title} maxLength={200} onChange={(e) => setDraft({ ...draft, title: e.target.value })} /></label>
          <label className="av-field"><span className="av-label">{t("说明")}</span>
            <textarea className="av-textarea" rows={2} maxLength={2000} value={draft.description}
              onChange={(e) => setDraft({ ...draft, description: e.target.value })} /></label>
          {error ? <div className="av-banner av-banner--danger av-dash__conflict" role="alert">{error}
            {conflict ? <button type="button" className="av-btn av-btn--secondary av-btn--sm" onClick={() => {
              void qc.invalidateQueries({ queryKey: ["dashboard", d.id] }); onDone(); }}>{t("放弃修改并重新载入")}</button> : null}</div> : null}
        </div>
        <div className="av-actions av-dash__actions">
          <button type="button" className="av-btn av-btn--secondary av-btn--sm" disabled={draft.cards.length >= 30}
            onClick={() => setDraft((s) => ({ ...s, cards: [...s.cards, newTextCard()] }))}><Icon name="plus" small />{t("添加文字卡片")}</button>
          <button type="button" className="av-btn av-btn--ghost av-btn--sm" onClick={onDone}>{t("取消")}</button>
          <button type="button" className="av-btn av-btn--primary av-btn--sm" disabled={!draft.title.trim() || save.isPending} onClick={submit}>
            {save.isPending ? t("保存中…") : t("保存")}</button>
        </div>
      </header>
      <p className="av-caption">{t("拖动卡片或用箭头调整顺序；数据卡片的口径、维度与筛选来自固定时的问数，这里只能改呈现。保存后生成新版本，可在版本历史里恢复。")}</p>
      {draft.cards.length ? <div className="av-dash-grid av-dash-grid--edit">{draft.cards.map((c, i) => (
        <section key={c.id} className={`av-dash-card av-dash-card--edit w-${c.width ?? 6} h-${c.height ?? 2}${dragging === i ? " is-dragging" : ""}`}
          draggable onDragStart={() => setDragging(i)} onDragEnd={() => setDragging(null)}
          onDragOver={(e) => e.preventDefault()} onDrop={(e) => drop(e, i)} aria-label={c.title}>
          <header className="av-dash-card__hd">
            <span className="av-dash-card__grip" aria-hidden>⋮⋮</span>
            {c.access === "forbidden" ? <h2 className="av-dash-card__title">{c.title}</h2>
              : <input className="av-input av-dash-card__title-input" value={c.title} maxLength={200} aria-label={t("卡片标题")}
                onChange={(e) => update(i, { title: e.target.value })} />}
            <span className="av-dash-card__tools">
              <button type="button" className="av-btn av-btn--ghost av-btn--icon av-btn--sm" disabled={i === 0}
                title={t("前移")} aria-label={t("前移")} onClick={() => move(i, i - 1)}><Icon name="back" small /></button>
              <button type="button" className="av-btn av-btn--ghost av-btn--icon av-btn--sm av-dash-card__fwd" disabled={i === draft.cards.length - 1}
                title={t("后移")} aria-label={t("后移")} onClick={() => move(i, i + 1)}><Icon name="back" small /></button>
              <button type="button" className="av-btn av-btn--ghost av-btn--icon av-btn--sm" title={t("移除卡片")} aria-label={t("移除卡片")}
                onClick={() => setDraft((s) => ({ ...s, cards: s.cards.filter((_, j) => j !== i) }))}><Icon name="trash" small /></button>
            </span>
          </header>
          {c.access === "forbidden" ? <p className="av-caption">{t("你看不到这张卡片的口径，只能调整位置或移除")}</p> : <div className="av-dash-card__form">
            <div className="av-dash-card__row">
              <Seg<`${CardWidth}`> label={t("宽度")} value={`${c.width ?? 6}` as `${CardWidth}`} options={WIDTH_OPTIONS}
                onChange={(v) => update(i, { width: Number(v) as CardWidth })} />
              <Seg<`${CardHeight}`> label={t("高度")} value={`${c.height ?? 2}` as `${CardHeight}`} options={HEIGHT_OPTIONS}
                onChange={(v) => update(i, { height: Number(v) as CardHeight })} />
              {c.kind !== "text" ? <Seg<"fixed" | "rolling"> label={t("时间窗口")} value={c.window?.mode ?? "fixed"}
                options={[{ value: "fixed", label: t("固定区间") }, { value: "rolling", label: t("随日期滚动") }]}
                onChange={(v) => update(i, { window: { ...(c.window ?? {}), mode: v } })} /> : null}
            </div>
            {c.kind === "text" ? <textarea className="av-textarea" rows={3} maxLength={4000} value={c.text ?? ""} aria-label={t("文字内容")}
              placeholder={t("写给读者的说明，例如这张看板怎么看")} onChange={(e) => update(i, { text: e.target.value })} />
              : <input className="av-input" value={c.note ?? ""} maxLength={1000} aria-label={t("卡片说明")} placeholder={t("卡片说明（可选）")}
                onChange={(e) => update(i, { note: e.target.value })} />}
          </div>}
        </section>
      ))}</div> : <Empty icon="chart" text={t("没有卡片：可以添加文字卡片，或从问数回答、分析数据集固定进来")} />}
      <p className="av-caption av-dash__hint"><Hint text={t("最多 30 张卡片")} />{t("{{count}} / 30 张卡片", { count: draft.cards.length })}</p>
    </>
  );
}
