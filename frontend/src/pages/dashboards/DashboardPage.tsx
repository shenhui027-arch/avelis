// 看板页（ADR 0025、0026）：卡片摆在 12 栏画布上（react-grid-layout），每张卡片是读者本人按自己权限的一次问数，
// 看不到口径的卡片只留占位。图表填满卡片并随卡片大小自适应，图种切换、导出与放大查看收在卡片标题栏。
// 编辑：拖标题栏移动，拖左右下边缘或下方两角改大小，其余卡片自动让位；点选卡片在右侧面板改标题、呈现方式、图种与
// 时间窗口；可加小节标题、文字与分隔线。数据卡片的口径与查询只能经“固定到看板”产生。容器较窄时按位置排成单列。
import { useQueryClient } from "@tanstack/react-query";
import { Fragment, lazy, Suspense, useEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from "react";
import ReactGridLayout, { useContainerWidth, type Layout } from "react-grid-layout";
import { Link, useLocation, useNavigate, useParams } from "react-router";

import { api, unwrap } from "../../api/client";
import { errorText, useAction, useTimeZone } from "../../api/hooks";
import { KIND_LABEL } from "../../components/charts/ChartPanel";
import type { ChartKind, ChartSpec } from "../../components/charts/chartOption";
import { usePopover } from "../../components/overlay";
import { ConfirmDialog, Crumbs, Dot, Drawer, Empty, Hint, Icon, Pill, Seg, Skeleton, Tile } from "../../components/ui";
import { formatRelative, formatTime } from "../../format";
import { t } from "../../i18n";
import { askDock, usePageSubject } from "../../layout/askDock";
import { useRegisterHostContext } from "../../layout/hostContext";
import { MEDIA } from "../../layout/breakpoints";
import { Button, Popover, Select } from "../../ui";
import { describeCron } from "../analysis/CronPicker";
import { datasetMessages } from "../ask/datasetMessages";
import { columnLabel, columnRole, type AskResult } from "../ask/presentation";
import { CardChangeLinks, EvidenceDrawer, ExploreEvidenceDrawer, type ExploreEvidence, RefreshDrawer, ShareDrawer, VersionsDrawer } from "./DashboardDrawers";
import { useDashboardCardDraft } from "./PinToDashboard";
import { BoardFilters } from "./BoardFilters";
import { LinkTargets } from "./LinkTargets";
import {
  canEdit, HEIGHT_OPTIONS, KIND_OPTIONS, KPI_HEIGHT_OPTIONS, REFRESH_LABEL, ROLE_LABEL, TEXT_HEIGHT_OPTIONS, useCardData, useDashboard, WIDTH_OPTIONS,
  type CardData, type CardFilters, type CardKind, type Dashboard, type DashboardCard,
} from "./dashboardApi";
import { bareBlock, textBlocks, type Block, type Inline } from "./textBlocks";

const DatasetSurface = lazy(() => import("../ask/DatasetSurface"));
type Panel = "share" | "versions" | "refresh" | null;
type Presentation = NonNullable<DashboardCard["presentation"]>;
type CardComponent = Presentation["components"][number];

function cardComponent(card: DashboardCard) {
  return card.presentation?.components[0];
}

const componentNames: Record<CardComponent, string> = {
  chart: "DatasetChart", table: "DatasetTable", kpi: "DatasetKpi", ranking: "DatasetRanking",
  compare: "DatasetCompare", text: "DatasetText",
};

/** An unsaved layout goes through the same catalog as a saved card. */
function draftSurface(id: string, presentation: Presentation) {
  const [part] = presentation.components;
  const kind = presentation.chart_kind ?? presentation.preference?.kind;
  return datasetMessages(`dashboard-${id}`, [{
    component: componentNames[part],
    ...(part === "chart" && typeof kind === "string" ? { kind } : {}),
  }]);
}

export function DashboardPage() {
  const { id } = useParams();
  const [editing, setEditing] = useState(false);
  const query = useDashboard(id, { live: !editing });
  const location = useLocation();
  const navigate = useNavigate();
  const qc = useQueryClient();
  // 刷新时间变了（定时刷新、别人点了立即刷新）：重新取卡片数据。首次加载与切换看板不算
  const refreshedAt = query.data?.refresh?.last_refreshed_at ?? null;
  const seen = useRef<{ id?: string; at?: string | null }>({});
  useEffect(() => {
    if (!query.data) return;
    const prev = seen.current;
    seen.current = { id, at: refreshedAt };
    if (prev.id === id && prev.at !== undefined && prev.at !== refreshedAt) void qc.invalidateQueries({ queryKey: ["dashboard-card", id] });
  }, [id, refreshedAt, query.data, qc]);
  const [panel, setPanel] = useState<Panel>(null);
  const copied = (location.state as { copiedSkipped?: number } | null)?.copiedSkipped;
  useEffect(() => { setEditing(false); setPanel(null); }, [id]);
  useEffect(() => { if (query.data) document.title = `${query.data.title} · ${t("看板")} · Avelis`; }, [query.data]);
  usePageSubject(query.data ? { kind: "dashboard", id: query.data.id, name: query.data.title } : null);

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
      {editing && canEdit(d.role) ? <EditBoard d={d} onDone={() => setEditing(false)} /> : <>
        <BoardHeader d={d} onEdit={() => setEditing(true)} onPanel={setPanel}
          onCopied={(next, skipped) => navigate(`/dashboards/${next}`, { state: { copiedSkipped: skipped } })} />
        <ReadingBoard key={JSON.stringify([d.id, d.current_version, cards.map(c => c.access)])} d={d} cards={cards} />
        {!cards.length && <Empty icon="chart" text={canEdit(d.role) ? t("看板还没有卡片：在问数回答或分析数据集上点“固定到看板”，也可以先加一张文字卡片")
            : t("看板还没有卡片")} action={canEdit(d.role) ? <button type="button" className="av-btn av-btn--secondary av-btn--sm"
              onClick={() => setEditing(true)}><Icon name="edit" small />{t("编辑看板")}</button> : undefined} />}
      </>}
      {panel === "share" ? <ShareDrawer d={d} onClose={() => setPanel(null)} /> : null}
      {panel === "versions" ? <VersionsDrawer d={d} onClose={() => setPanel(null)} /> : null}
      {panel === "refresh" ? <RefreshDrawer d={d} onClose={() => setPanel(null)} /> : null}
    </div>
  );
}

type Selection = { source_card_id: string; dimension: string; value: string };
type DateRange = { start_date: string; end_date: string };

type MemberBlock = "loading" | { message: string };

function memberBlock(query: ReturnType<typeof useCardData>, selection: Selection): MemberBlock | undefined {
  if (query.isPending || query.isFetching) return "loading";
  const result = query.data;
  const index = result?.columns?.indexOf(selection.dimension) ?? -1;
  if (query.isError || result?.status !== "ok" ||
    (result.rows?.length && (index < 0 || result.selectable_dimension !== selection.dimension))) {
    return { message: t("暂时无法核对所选成员，请检查来源卡片") };
  }
  if (!result.rows?.some(row => row[index] != null && String(row[index]) === selection.value)) {
    return { message: t("{{value}}在当前日期范围内无数据", { value: selection.value }) };
  }
}

function ReadingBoard({ d, cards }: { d: Dashboard; cards: DashboardCard[] }) {
  const [range, setRange] = useState<DateRange | null>(null);
  const [selection, setSelection] = useState<Selection | null>(null);
  const source = cards.find(c => c.id === selection?.source_card_id && c.link_dimension === selection.dimension);
  const targets = cards.filter(c => source?.link_targets?.includes(c.id));
  const dateTargets = cards.filter(c => c.date_linked);
  const clearMember = () => setSelection(null);
  // 只订阅来源卡当前日期的查询。来源卡负责请求，旧日期的回包不会解锁目标卡。
  const watched = source?.date_linked ? source : undefined;
  const current = useCardData(d.id, watched?.id ?? "", d.current_version, false, watched ? range ?? undefined : undefined);
  const draft = useDashboardCardDraft(d);
  const block = watched && selection ? memberBlock(current, selection) : undefined;
  useRegisterHostContext({
    id: `dashboard:${d.id}`,
    label: d.title,
    subject: {
      kind: "dashboard",
      id: d.id,
      name: d.title,
      ...(range ? { from_date: range.start_date, to_date: range.end_date } : {}),
    },
    hostState: {
      page: "dashboard",
      dashboard_id: d.id,
      title: d.title,
      version: d.current_version,
      ...(range ? { date_from: range.start_date, date_to: range.end_date } : {}),
      ...(selection ? { member_filter: selection } : {}),
      card_ids: cards.map((c) => c.id),
      editing: false,
    },
    handlers: {
      ...(canEdit(d.role) ? { draftDashboardCard: draft.open } : {}),
      setDashboardFilter: (args) => {
        if (args.dashboard_id !== d.id) return;
        const prevRange = range;
        const prevSelection = selection;
        if (args.clear) {
          setRange(null);
          setSelection(null);
        } else {
          // Validate all targets before applying any part of a combined filter.
          if (args.start_date && !dateTargets.length) return;
          if (args.dimension && args.value) {
            const matchSource = cards.find(c => (!args.source_card_id || c.id === args.source_card_id)
              && c.link_dimension === args.dimension && c.link_targets?.some(id => cards.some(card => card.id === id)));
            if (!matchSource) return;
            setSelection({ source_card_id: matchSource.id, dimension: args.dimension, value: args.value });
          }
          if (args.start_date && args.end_date) setRange({ start_date: args.start_date, end_date: args.end_date });
        }
        return () => {
          setRange(prevRange);
          setSelection(prevSelection);
        };
      },
    },
  });
  if (!cards.length) return draft.drawer;
  return <>
    {draft.drawer}
    <BoardFilters dateTargets={dateTargets.map(c => c.title)} range={range} onRange={setRange}
      member={source && selection && targets.length ? { ...selection, source: source.title, targets: targets.map(c => c.title) } : null}
      onClearMember={clearMember} onClear={() => { setRange(null); clearMember(); }} />
    <Canvas cards={cards}>{card => {
      const member = targets.includes(card) ? selection : null;
      // 若日期只作用于来源，服务端仍需用对应日期校验选中值，不改目标卡原来的时间窗。
      const dates = card.date_linked || (member && source?.date_linked) ? range : null;
      const filters = dates || member ? { ...dates, ...member } : undefined;
      return <CardView d={d} card={card} filters={filters} block={member ? block : undefined}
        onSelectMember={card.link_targets?.length ? (dimension, value) => {
          if (dimension === card.link_dimension) setSelection({ source_card_id: card.id, dimension, value });
        } : undefined}
        onUnavailable={card === source || member ? clearMember : undefined} />;
    }}</Canvas>
  </>;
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
  const menu = usePopover();
  const choose = (action: () => void) => {
    menu.setOpen(false);
    menu.triggerRef.current?.focus();
    action();
  };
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
    if (r.last_refreshed_at !== waiting) { setWaiting(undefined); return; } // 卡片由 DashboardPage 按刷新时间变化重取
    const poll = window.setInterval(() => void qc.invalidateQueries({ queryKey: ["dashboard", d.id] }), 3000);
    const stop = window.setTimeout(() => { setWaiting(undefined); setSlow(true); }, 120_000);
    return () => { window.clearInterval(poll); window.clearTimeout(stop); };
  }, [waiting, r.last_refreshed_at, d.id, qc]);
  const state = r.status;
  const origin = d.origin_run_id ?? null;
  return (
    <header className="av-dash__hd">
      <div className="av-dash__hd-main">
        <div className="av-pagehd__title">
          <h1>{d.title}</h1>
          {d.description ? <Hint text={d.description} /> : null}
          <span className="av-tag">{ROLE_LABEL[d.role]}</span>
          <span className="av-tag av-mono" title={t("看板内容版本")}>v{d.current_version}</span>
          {d.shared ? <Pill tone="info"><Icon name="share" small />{t("已分享")}</Pill> : null}
          {origin ? <Link to={`/analysis/runs/${origin}`} className="av-dash__origin" title={t("由一次分析生成，点开查看生成过程与依据")}>
            <Pill tone="info"><Icon name="sparkle" small />{t("AI 生成")}</Pill></Link> : null}
        </div>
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
        <Button
          variant="secondary"
          size="sm"
          iconStart={<Icon name="sparkle" small />}
          onClick={() => askDock.open({ subject: { kind: "dashboard", id: d.id, name: d.title } })}
        >
          {t("问 AI")}
        </Button>
        {canEdit(d.role) ? <>
          <button type="button" className="av-btn av-btn--secondary av-btn--sm" disabled={refresh.isPending || waiting !== undefined}
            title={t("在后台按创建人的权限重新查询全部卡片；完成后各读者打开时按自己的权限取到新数据")}
            onClick={() => { setError(null); setSlow(false); refresh.mutate(undefined, {
              onSuccess: () => setWaiting(r.last_refreshed_at ?? null), onError: (e) => setError(errorText(e)) }); }}>
            <Icon name="refresh" small />{waiting !== undefined ? t("刷新中…") : t("立即刷新")}</button>
          <button type="button" className="av-btn av-btn--primary av-btn--sm" onClick={onEdit}><Icon name="edit" small />{t("编辑")}</button>
        </> : null}
        <div ref={menu.ref} className="av-analysis__menu">
          <button type="button" ref={menu.triggerRef} className="av-btn av-btn--secondary av-btn--sm"
            aria-haspopup="menu" aria-expanded={menu.open} onClick={() => menu.setOpen(!menu.open)} onKeyDown={menu.onTriggerKeyDown}>
            <Icon name="more" small />{t("更多操作")}</button>
          {menu.open ? <div ref={menu.menuRef} role="menu" tabIndex={-1} aria-label={t("更多操作")} className="av-menu" onKeyDown={menu.onMenuKeyDown}>
            {owner ? <>
              <button type="button" role="menuitem" className="av-menu__item" onClick={() => choose(() => onPanel("share"))}><Icon name="share" small />{t("分享")}</button>
              <button type="button" role="menuitem" className="av-menu__item" onClick={() => choose(() => onPanel("refresh"))}><Icon name="clock" small />{t("刷新计划")}</button>
            </> : null}
            <button type="button" role="menuitem" className="av-menu__item" onClick={() => choose(() => onPanel("versions"))}><Icon name="archive" small />{t("版本历史")}</button>
            <button type="button" role="menuitem" className="av-menu__item" disabled={copy.isPending}
              title={t("复制为你自己的看板：只复制你能看到的卡片，不复制分享名单与刷新计划")}
              onClick={() => choose(() => { setError(null); copy.mutate(undefined, {
                onSuccess: (out) => onCopied(out.dashboard.id, out.skipped ?? 0), onError: (e) => setError(errorText(e)) }); })}>
              <Icon name="copy" small />{t("复制")}</button>
            {owner ? <button type="button" role="menuitem" className="av-menu__item" onClick={() => choose(() => setDeleting(true))}>
              <Icon name="trash" small />{t("删除")}</button> : null}
          </div> : null}
        </div>
      </div>
      {deleting ? <ConfirmDialog danger title={t("删除看板？")} confirm={t("删除")}
        body={t("确认删除“{{title}}”？分享给他人的访问会一并收回，刷新计划停止。", { title: d.title })}
        onCancel={() => setDeleting(false)}
        onConfirm={async () => { await remove.mutateAsync(undefined); setDeleting(false); navigate("/dashboards"); }} /> : null}
    </header>
  );
}

/** 探索查询卡片（ADR 0027）：固定的是一条 SQL，每次以读者本人身份重放；没有口径与时间窗口。 */
const isExplore = (c: DashboardCard) => c.source?.type === "explore";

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


// --- 画布 -------------------------------------------------------------------------------------------

// 12 栏、行高 40px、间距 12px（与后端存的网格单位一致）；容器窄于 720px 时按 (y, x) 顺序排成单列，不能拖动
const COLS = 12;
const ROW = 40;
const GAP = 12;
const STACK_BELOW = 720;
// 每种卡片的最小尺寸（栏 × 行）：数据卡片不小于“矮”档，小节标题与分隔线可以只占一行
const MIN_SIZE: Record<string, [number, number]> = { chart: [3, 3], table: [3, 3], kpi: [2, 4], text: [2, 1] };
// 早先存下的卡片可能低于现在的最小高度（如 3 行的指标卡片），按最小高度显示，保存时随布局写回
const minSize = (card: DashboardCard) => MIN_SIZE[cardComponent(card) ?? "chart"] ?? MIN_SIZE.chart;
const cardHeight = (c: DashboardCard) => Math.max(c.height ?? 6, minSize(c)[1]);
// 单列时数据卡片给定高度（图表按卡片高度伸缩），文字卡片随内容
const stackStyle = (c: DashboardCard): CSSProperties | undefined =>
  ["text", "ranking", "compare"].includes(cardComponent(c) ?? "") ? undefined
    : { height: Math.min(Math.max(c.height ?? 6, 5), 9) * (ROW + GAP) - GAP };
const byPosition = (a: DashboardCard, b: DashboardCard) => (a.y ?? 0) - (b.y ?? 0) || (a.x ?? 0) - (b.x ?? 0);
const bottomOf = (cards: DashboardCard[]) => cards.reduce((m, c) => Math.max(m, (c.y ?? 0) + (c.height ?? 6)), 0);

function Canvas({ cards, editing = false, onLayout, children }: {
  cards: DashboardCard[]; editing?: boolean; onLayout?: (layout: Layout) => void; children: (card: DashboardCard) => ReactNode;
}) {
  const { width, containerRef, mounted } = useContainerWidth({ measureBeforeMount: true });
  const layout = useMemo(() => cards.map((c) => {
    const [minW, minH] = minSize(c);
    return { i: c.id, x: c.x ?? 0, y: c.y ?? 0, w: c.width ?? 6, h: cardHeight(c), minW, minH };
  }), [cards]);
  const stacked = width < STACK_BELOW;
  // 编辑时画出 12 栏参考线，拖动与缩放时看得清卡片落在哪几栏
  const guides = editing && !stacked
    ? { "--dash-col": `${(width - GAP * (COLS - 1)) / COLS}px`, "--dash-gap": `${GAP}px` } as CSSProperties : undefined;
  return (
    <div ref={containerRef} className={`av-dash-canvas${editing ? " is-editing" : ""}`} style={guides}>
      {!mounted ? null : stacked ? <>
        {editing ? <p className="av-caption">{t("窗口较窄，卡片按位置排成一列；加宽窗口后可以拖动和调整大小")}</p> : null}
        <div className="av-dash-stack">{[...cards].sort(byPosition).map((c) => (
          <div key={c.id} className="av-dash-stack__item" style={stackStyle(c)}>{children(c)}</div>
        ))}</div>
      </> : <ReactGridLayout width={width} layout={layout} onLayoutChange={onLayout}
        gridConfig={{ cols: COLS, rowHeight: ROW, margin: [GAP, GAP], containerPadding: [0, 0] }}
        dragConfig={{ enabled: editing, handle: ".av-dash-card__hd", cancel: "button, input, textarea, a", threshold: 4 }}
        resizeConfig={{ enabled: editing, handles: ["s", "e", "w", "se", "sw"] }}>
        {cards.map((c) => <div key={c.id}>{children(c)}</div>)}
      </ReactGridLayout>}
    </div>
  );
}

function CardView({ d, card, editing = false, selected = false, onSelect, filters, block, onSelectMember, onUnavailable }: {
  block?: MemberBlock;
  d: Dashboard; card: DashboardCard; editing?: boolean; selected?: boolean; onSelect?: () => void;
  filters?: CardFilters; onSelectMember?: (dimension: string, value: string) => void; onUnavailable?: () => void;
}) {
  const forbidden = card.access === "forbidden";
  const { search } = useLocation();
  const targeted = !editing && new URLSearchParams(search).get("card") === card.id;
  const region = useRef<HTMLElement>(null);
  useEffect(() => {
    if (!targeted) return;
    region.current?.focus({ preventScroll: true });
    region.current?.scrollIntoView({ block: "center" });
  }, [targeted, card.id]);
  const component = cardComponent(card);
  const isText = component === "text";
  const explore = isExplore(card);
  const data = useCardData(d.id, card.id, d.current_version, !isText && !forbidden && !block, filters);
  const [evidence, setEvidence] = useState(false);
  const out = forbidden || block || data.isError || data.isFetching ? undefined : data.data;
  const resolved = out?.status === "ok" ? out.window as { start?: string; end?: string } | undefined : undefined;
  const linked = !!card.date_linked && !explore;
  // 联动来源的筛选日期可能只用于校验成员，不能拿它覆盖非联动目标的窗口。
  const from = resolved?.start ?? (linked ? filters?.start_date ?? undefined : undefined);
  const to = resolved?.end ?? (linked ? filters?.end_date ?? undefined : undefined);
  useEffect(() => {
    if (!editing) askDock.refreshCardWindow(card.id, card.title, from, to, linked);
  }, [card.id, card.title, editing, from, to, linked]);
  useEffect(() => {
    if (forbidden || out?.status === "forbidden" || (data.isError && [403, 404].includes((data.error as { status?: number }).status ?? 0))) {
      onUnavailable?.();
    }
  }, [forbidden, out?.status, data.isError, data.error, onUnavailable]);
  const state = (d.refresh?.cards?.[card.id] ?? null) as { status?: string } | null;
  // 标题栏里的工具位：图表卡片把图种切换与导出放进来（编辑时不放，标题栏用来拖动）
  const [slot, setSlot] = useState<HTMLElement | null>(null);
  const [expanded, setExpanded] = useState(false);
  const bare = isText ? bareBlock(card.text ?? "") : null;
  const cls = ["av-dash-card", isText && "av-dash-card--text", bare && "av-dash-card--bare", editing && "av-dash-card--edit",
    selected && "is-selected"].filter(Boolean).join(" ");
  const settings = editing ? <button type="button" className="av-btn av-btn--ghost av-btn--icon av-btn--sm" title={t("卡片设置")}
    aria-label={t("卡片设置")} aria-pressed={selected} onClick={(e) => { e.stopPropagation(); onSelect?.(); }}><Icon name="edit" small /></button> : null;
  // 版面元素（标题、带说明的小节标题、分隔线）：不画卡片框，内容本身就是标题栏（编辑时可拖动）
  const renderSurface = (toolbar?: HTMLElement | null) => <Suspense fallback={<Skeleton rows={1} height={24} />}>
    <DatasetSurface surfaceId={`dashboard-${card.id}`} messages={(editing ? card.a2ui : out?.a2ui ?? card.a2ui) ?? []}
      title={card.title} result={(out ?? {}) as unknown as AskResult}
      fill={component === "chart"} toolbar={component === "chart" ? toolbar : undefined}
      ranking={card.presentation?.ranking} compare={card.presentation?.compare} editing={editing} standalone={!!component}
      dimensions={(card.intent as { group_by?: string[] } | null)?.group_by}
      onSelectMember={out?.selectable_dimension === card.link_dimension ? onSelectMember : undefined}
      fallback={null} widgets={isText ? { DatasetText: <DashboardText text={card.text ?? ""} bare={bare} editing={editing} /> } : undefined} />
  </Suspense>;
  if (bare && !forbidden) return (
    <section className={cls} aria-label={card.title} onClick={onSelect}>
      <header className="av-dash-card__hd">
        {editing ? <span className="av-dash-card__grip" aria-hidden>⋮⋮</span> : null}
        {renderSurface()}
        {settings ? <span className="av-dash-card__tools">{settings}</span> : null}
      </header>
    </section>
  );
  return (
    <section ref={region} tabIndex={targeted ? -1 : undefined} className={cls} aria-label={card.title} onClick={onSelect}>
      <header className="av-dash-card__hd">
        {editing ? <span className="av-dash-card__grip" aria-hidden>⋮⋮</span> : null}
        <span className="av-dash-card__name"><h2 className="av-dash-card__title" title={card.title}>{card.title}</h2>
          {card.note ? <Hint text={card.note} /> : null}</span>
        <span className="av-dash-card__tools">
          {!editing && !isText ? <span ref={setSlot} className="av-dash-card__slot" /> : null}
          {out?.version_changed ? <Pill tone="warn" title={versionNote(out)}>{t("口径已更新")}</Pill> : null}
          {card.window?.mode === "rolling" && !explore ? <span className="av-tag" title={t("保持区间长度，随日期向后平移")}>{t("滚动")}</span> : null}
          {explore ? <span className="av-tag" title={t("未经口径审核的探索查询：按你本人的权限重新校验与执行")}>{t("探索查询")}</span> : null}
          {state?.status === "error" ? <Pill tone="danger" title={t("最近一次计划刷新时这张卡片查询失败")}>{t("刷新失败")}</Pill> : null}
          {settings ?? <>
            {!isText ? <button type="button" className="av-btn av-btn--ghost av-btn--icon av-btn--sm"
              title={t("问 AI")} aria-label={t("问 AI")}
              onClick={() => askDock.open({
                subject: {
                  kind: "dashboard_card",
                  id: card.id,
                  name: card.title,
                  from_date: from,
                  to_date: to,
                  dateLinked: linked,
                },
              })}><Icon name="sparkle" small /></button> : null}
            {out?.status === "ok" && out.rows?.length ? <button type="button" className="av-btn av-btn--ghost av-btn--icon av-btn--sm"
              title={t("放大查看")} aria-label={t("放大查看")} onClick={() => setExpanded(true)}><Icon name="expand" small /></button> : null}
            {out?.answer_id || out?.explore ? <button type="button" className="av-btn av-btn--ghost av-btn--icon av-btn--sm" title={t("查看取数依据")}
              aria-label={t("查看取数依据")} onClick={() => setEvidence(true)}><Icon name="info" small /></button> : null}
          </>}
        </span>
      </header>
      <div className="av-dash-card__bd av-dash-widget">
        {forbidden || out?.status === "forbidden" ? <div className="av-dash-card__lock">
            <CardChangeLinks dashboardId={d.id} cardId={card.id}
              fallback={<><Tile icon="lock" tone="neutral" /><span>{t("你没有这张卡片所用口径的查看权限")}</span></>} /></div>
          : isText ? renderSurface()
          : block && block !== "loading" ? <p role="status" className="av-caption av-dash-card__empty">{block.message}</p>
          : block || data.isPending || data.isFetching ? <Skeleton rows={3} height={24} />
          : data.isError || out?.status === "error" ? <div className="av-dash-card__err">
            <span className="av-banner av-banner--danger" role="alert">{data.isError ? errorText(data.error) : out?.message || t("取数失败")}</span>
            {!explore ? <CardChangeLinks dashboardId={d.id} cardId={card.id} /> : null}
            <button type="button" className="av-btn av-btn--secondary av-btn--sm" onClick={() => void data.refetch()}><Icon name="refresh" small />{t("重试")}</button>
          </div>
          : !out?.rows?.length ? <p className="av-caption av-dash-card__empty">{filters ? t("没有符合筛选条件的数据") : t("这段时间没有数据")}</p>
          : renderSurface(editing ? null : slot)}
      </div>
      {out?.status === "ok" ? <footer className="av-dash-card__ft av-caption">
        {windowText(out.window)}
        {out.row_count && component !== "kpi" ? <span>{t("{{count}} 行", { count: out.row_count })}{out.truncated ? t("（已截断）") : ""}</span> : null}
      </footer> : null}
      {evidence && out?.answer_id ? <EvidenceDrawer dashboardId={d.id} cardId={card.id} answerId={out.answer_id} title={card.title} onClose={() => setEvidence(false)} />
        : evidence && out?.explore ? <ExploreEvidenceDrawer evidence={out.explore as ExploreEvidence} title={card.title} onClose={() => setEvidence(false)} /> : null}
      {expanded && out?.status === "ok" ? <Drawer title={card.title} width={1120} onClose={() => setExpanded(false)}>
        <div className="av-dash-expand">
          {card.note ? <p className="av-dash-card__note">{card.note}</p> : null}
          <div className="av-dash-expand__body av-dash-widget">{renderSurface()}</div>
          <p className="av-caption">{windowText(out.window)}</p>
        </div>
      </Drawer> : null}
    </section>
  );
}

function Inlines({ parts }: { parts: Inline[] }) {
  return <>{parts.map((p, i) => p.strong ? <strong key={i}>{p.text}</strong> : <Fragment key={i}>{p.text}</Fragment>)}</>;
}

function TextHeading({ block }: { block: Extract<Block, { type: "heading" }> }) {
  const Tag = block.level === 1 ? "h2" : block.level === 2 ? "h3" : "h4";
  return <Tag className={`av-dash-heading av-dash-heading--${block.level}`}><Inlines parts={block.content} /></Tag>;
}

/** 文字卡片：轻量格式（标题、列表、加粗、分隔线），由 React 渲染，不解释 HTML。 */
function DashboardText({ text, bare, editing }: { text: string; bare: ReturnType<typeof bareBlock>; editing: boolean }) {
  const blocks = useMemo(() => textBlocks(text), [text]);
  if (!text) return <p className="av-dash-card__text">{editing ? t("在卡片设置里填写文字内容") : ""}</p>;
  if (bare?.type === "divider") return <hr className="av-dash-rule" />;
  if (bare?.type === "section") return <div className="av-dash-section"><TextHeading block={bare.heading} />
    <Hint text={bare.note.map(part => part.text).join("")} /></div>;
  if (bare) return <TextHeading block={bare} />;
  return (
    <div className="av-dash-text">{blocks.map((b, i) => b.type === "heading" ? <TextHeading key={i} block={b} />
      : b.type === "divider" ? <hr key={i} className="av-dash-rule" />
      : b.type === "list" ? <ul key={i}>{b.items.map((item, j) => <li key={j}><Inlines parts={item} /></li>)}</ul>
      : <p key={i}><Inlines parts={b.content} /></p>)}</div>
  );
}

/**
 * 在看板上改图种：只保留原偏好里的度量与标题，标注、排序、前 N 等修饰按新图种不一定适用，一并去掉；
 * 选“按数据自动选择”时清空偏好。
 */
function withKind(presentation: Presentation, kind: string): Presentation {
  const prev = presentation.preference ?? {};
  return { ...presentation, chart_kind: kind || null, preference: kind ? {
    kind, ...(prev.measures != null ? { measures: prev.measures } : {}), ...(prev.title != null ? { title: prev.title } : {}),
  } : null };
}

// --- 编辑 -------------------------------------------------------------------------------------------

// base：开始编辑时的版本号。编辑期间看板被他人保存、页面重新取数后，保存仍按它提交，由后端报版本冲突而不是覆盖
type Draft = { base: number; title: string; description: string; cards: DashboardCard[] };
type DataKind = Exclude<CardKind, "text">;

type Block_ = "heading" | "text" | "divider";
// 版面组件都是文字卡片：小节标题与分隔线只占一行整宽，文字说明半宽三行
const NEW_TEXT: Record<Block_, () => { title: string; text: string; width: number; height: number }> = {
  heading: () => ({ title: t("小节标题"), text: `## ${t("小节标题")}`, width: COLS, height: 1 }),
  text: () => ({ title: t("说明"), text: "", width: COLS / 2, height: 3 }),
  divider: () => ({ title: t("分隔线"), text: "---", width: COLS, height: 1 }),
};

function newTextCard(y: number, variant: Block_ = "text"): DashboardCard {
  const id = `text-${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
  const presentation: Presentation = { components: ["text"] };
  return {
    id, presentation, a2ui: draftSurface(id, presentation), x: 0, y,
    ...NEW_TEXT[variant](), access: "ok", metric_codes: [], pinned_versions: {},
  };
}

function EditBoard({ d, onDone }: { d: Dashboard; onDone: () => void }) {
  const qc = useQueryClient();
  const [mobile, setMobile] = useState(() => window.matchMedia(MEDIA.mobile).matches);
  useEffect(() => {
    const query = window.matchMedia(MEDIA.mobile);
    const changed = () => setMobile(query.matches);
    query.addEventListener("change", changed);
    return () => query.removeEventListener("change", changed);
  }, []);
  const [draft, setDraft] = useState<Draft>(() => ({
    base: d.current_version, title: d.title, description: d.description ?? "", cards: d.cards ?? [],
  }));
  // Keep a draft's layout, but immediately apply the latest reader access to its contents.
  const cards = useMemo(() => {
    const published = new Map(d.cards?.map(card => [card.id, card]));
    return draft.cards.flatMap(card => {
      const current = published.get(card.id);
      if (!current) return cardComponent(card) === "text" ? [card] : [];
      if (card.access === current.access) return [card];
      return [{ ...current, x: card.x, y: card.y, width: card.width, height: card.height }];
    });
  }, [draft.cards, d.cards]);
  const [selected, setSelected] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [conflict, setConflict] = useState(false);
  const save = useAction(() => unwrap(api.PUT("/api/dashboards/{dashboard_id}", {
    params: { path: { dashboard_id: d.id } },
    body: {
      base_version: draft.base, title: draft.title.trim(), description: draft.description.trim() || null,
      // 看不到口径的卡片只带编号与位置；新卡片只能是文字卡片（编号由前端生成）
      cards: cards.map((c) => {
        const layout = { x: c.x ?? 0, y: c.y ?? 0, width: c.width ?? 6, height: c.height ?? 6 };
        if (c.access === "forbidden") return { id: c.id, ...layout };
        const targets = c.link_targets?.filter(id => cardComponent(c) !== "kpi"
          && cards.some(t => t.id === id && t.access !== "forbidden"));
        return {
          id: c.id, presentation: c.presentation, title: c.title, note: c.note || null, ...layout,
          ...(c.date_linked != null ? { date_linked: c.date_linked } : {}),
          ...(targets ? { link_dimension: targets.length ? c.link_dimension : null, link_targets: targets } : {}),
          ...(cardComponent(c) === "text" ? { text: c.text ?? "" } : { window_mode: c.window?.mode ?? "fixed" }),
        };
      }),
    },
  })), ["dashboards"]);
  const update = (id: string, patch: Partial<DashboardCard>) => {
    const changes = patch.presentation ? { ...patch, a2ui: draftSurface(id, patch.presentation) } : patch;
    const editable = cards.find(card => card.id === id);
    if (!editable) return;
    setDraft((s) => ({ ...s, cards: s.cards.map(c => c.id === id ? { ...editable, ...changes } : c) }));
  };
  const remove = (id: string) => { setDraft((s) => ({ ...s, cards: s.cards.filter((c) => c.id !== id) })); setSelected(null); };
  const addText = (variant: Block_) => {
    const card = newTextCard(bottomOf(draft.cards), variant);
    setDraft((s) => ({ ...s, cards: [...s.cards, card] }));
    setSelected(card.id);
  };
  // 拖动、改大小或压紧之后，把网格给出的位置写回草稿；没有变化时保持原对象，避免重复渲染
  const onLayout = (layout: Layout) => setDraft((s) => {
    const at = new Map(layout.map((l) => [l.i, l]));
    let changed = false;
    const cards = s.cards.map((c) => {
      const l = at.get(c.id);
      if (!l || (l.x === c.x && l.y === c.y && l.w === c.width && l.h === c.height)) return c;
      changed = true;
      return { ...c, x: l.x, y: l.y, width: l.w, height: l.h } as DashboardCard;
    });
    return changed ? { ...s, cards } : s;
  });
  const submit = () => {
    setError(null); setConflict(false);
    save.mutate(undefined, {
      onSuccess: (out) => { qc.setQueryData(["dashboard", d.id], out); onDone(); },
      onError: (e) => { setError(errorText(e)); setConflict((e as { status?: number }).status === 409); },
    });
  };
  const current = cards.find((c) => c.id === selected) ?? null;
  const settings = <CardSettings d={d} cards={cards} card={current} inDrawer={mobile} onChange={patch => current && update(current.id, patch)}
    onRemove={() => current && remove(current.id)} />;
  return (
    <>
      <header className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-line-subtle bg-surface px-3 py-2">
        <div className="flex min-w-0 flex-1 items-center gap-2">
          <input
            className="h-8 min-w-[180px] max-w-sm flex-1 rounded-md border border-line-input bg-field px-2.5 text-body-strong text-fg focus:border-accent focus:outline-none focus:ring-2 focus:ring-focus/30"
            value={draft.title}
            maxLength={200}
            aria-label={t("看板名称")}
            placeholder={t("看板名称")}
            onChange={(e) => setDraft({ ...draft, title: e.target.value })}
          />
          <Popover
            align="start"
            padding="md"
            trigger={
              <Button variant="ghost" size="sm" iconStart={<Icon name="text" small />}>
                {t("说明")}
              </Button>
            }
          >
            <div className="flex w-80 flex-col gap-2">
              <span className="text-caption-strong text-fg-secondary">{t("看板说明")}</span>
              <textarea
                className="av-textarea"
                rows={3}
                maxLength={2000}
                value={draft.description}
                placeholder={t("这张看板给谁看、看什么（可选）")}
                onChange={(e) => setDraft({ ...draft, description: e.target.value })}
              />
            </div>
          </Popover>
          <Hint text={t("拖动卡片标题栏移动位置，拖动左右下边缘或下方两角调整大小，其他卡片会自动让位；点选卡片后在右侧修改。数据卡片的口径、维度与筛选来自固定时的问数。保存后生成新版本，可在版本历史里恢复。")} />
        </div>
        <div className="av-actions av-dash__actions">
          <div className="av-dash-add" role="group" aria-label={t("添加组件")}>
            <span className="av-dash-add__label"><Icon name="plus" small />{t("添加")}</span>
            {([["heading", t("标题")], ["text", t("文字")], ["divider", t("分隔线")]] as const).map(([variant, label]) =>
              <button key={variant} type="button" className="av-btn av-btn--ghost av-btn--sm" disabled={draft.cards.length >= 30}
                onClick={() => addText(variant)}><Icon name={variant} small />{label}</button>)}
          </div>
          <button type="button" className="av-btn av-btn--ghost av-btn--sm" onClick={onDone}>{t("取消")}</button>
          <button type="button" className="av-btn av-btn--primary av-btn--sm" disabled={!draft.title.trim() || save.isPending} onClick={submit}>
            {save.isPending ? t("保存中…") : t("保存")}</button>
        </div>
      </header>
      {error ? <div className="av-banner av-banner--danger av-dash__conflict mb-2" role="alert">{error}
        {conflict ? <button type="button" className="av-btn av-btn--secondary av-btn--sm" onClick={() => {
          void qc.invalidateQueries({ queryKey: ["dashboard", d.id] }); onDone(); }}>{t("放弃修改并重新载入")}</button> : null}</div> : null}
      <div className="av-dash-edit">
        <div className="av-dash-edit__canvas">
          {cards.length ? <Canvas cards={cards} editing onLayout={onLayout}>
            {(c) => <CardView d={d} card={c} editing selected={c.id === selected} onSelect={() => setSelected(c.id)} />}
          </Canvas> : <Empty icon="chart" text={t("没有卡片：可以添加文字卡片，或从问数回答、分析数据集固定进来")} />}
          <p className="av-caption av-dash__hint"><Hint text={t("最多 30 张卡片")} />{t("{{count}} / 30 张卡片", { count: cards.length })}</p>
        </div>
        {mobile ? current ? <Drawer title={t("卡片设置")} onClose={() => setSelected(null)}>{settings}</Drawer> : null : settings}
      </div>
    </>
  );
}

function CardSettings({ d, cards, card, onChange, onRemove, inDrawer }: {
  cards: DashboardCard[];
  d: Dashboard; card: DashboardCard | null; onChange: (patch: Partial<DashboardCard>) => void; onRemove: () => void; inDrawer: boolean;
}) {
  if (!card) return (
    <aside className="av-panel av-dash-panel" aria-label={t("卡片设置")}>
      <h2 className="av-dash-panel__title">{t("卡片设置")}</h2>
      <p className="av-caption">{t("点选画布上的卡片，在这里修改标题、呈现方式和时间窗口。")}</p>
    </aside>
  );
  const forbidden = card.access === "forbidden";
  const component = cardComponent(card);
  const standard = KIND_OPTIONS.find(o => o.value === component);
  const kindLabel = component === "text" ? t("文字卡片") : component === "ranking" ? t("排名")
    : component === "compare" ? t("行间对比") : standard?.label;
  // 改宽度时把卡片收回画布内，保证 x + 宽度 ≤ 12
  const resize = (width: number) => onChange({ width, x: Math.min(card.x ?? 0, COLS - width) });
  return (
    <aside className="av-panel av-dash-panel" aria-label={t("卡片设置")}>
      {inDrawer ? null : <div className="av-dash-panel__hd">
        <h2 className="av-dash-panel__title">{t("卡片设置")}</h2>
        {kindLabel ? <span className="av-tag">{kindLabel}</span> : null}
      </div>}
      {forbidden ? <p className="av-caption">{t("你看不到这张卡片的口径，只能调整位置、大小或移除")}</p> : <>
        <label className="av-field"><span className="av-label">{t("卡片标题")}</span>
          <input className="av-input" value={card.title} maxLength={200} onChange={(e) => onChange({ title: e.target.value })} /></label>
        {component === "text" ? <label className="av-field"><span className="av-label">{t("文字内容")} <Hint text={t("支持 # 标题、- 列表、**加粗** 与 --- 分隔线；只写一行标题（可在下面跟一段说明）或一条分隔线时，作为不带边框的小节标题或分隔线显示")} /></span>
          <textarea className="av-textarea" rows={6} maxLength={4000} value={card.text ?? ""}
            placeholder={t("写给读者的说明，例如这张看板怎么看")} onChange={(e) => onChange({ text: e.target.value })} /></label> : <>
          {standard ? <div className="av-field"><span className="av-label">{t("呈现为")}</span>
            <Seg<DataKind> label={t("呈现为")} value={standard.value} options={KIND_OPTIONS}
              onChange={kind => onChange({ presentation: { components: [kind] } })} /></div> : null}
          {card.presentation?.components.includes("chart") ? <ChartKindField d={d} card={card} onChange={onChange} /> : null}
          {component === "ranking" || component === "compare" ? <ExplorerSettings d={d} card={card}
            component={component} onChange={presentation => onChange({ presentation })} /> : null}
          {isExplore(card) ? <p className="av-caption">{t("探索查询卡片固定的是一条 SQL，没有时间窗口；每次按读者本人的权限重新执行。")}</p>
            : <div className="av-field"><span className="av-label">{t("时间窗口")} <Hint text={t("随日期滚动：保持区间长度，结束日与今天的间隔不变，对比期同步平移；固定区间：始终查这段时间")} /></span>
            <Seg<"fixed" | "rolling"> label={t("时间窗口")} value={card.window?.mode ?? "fixed"}
              options={[{ value: "fixed", label: t("固定区间") }, { value: "rolling", label: t("随日期滚动") }]}
              onChange={(mode) => onChange({ window: { ...(card.window ?? {}), mode } })} /></div>}
          <LinkTargets card={card} cards={cards} onChange={onChange} />
          <label className="av-field"><span className="av-label">{t("卡片说明")}</span>
            <input className="av-input" value={card.note ?? ""} maxLength={1000} placeholder={t("可选")}
              onChange={(e) => onChange({ note: e.target.value })} /></label>
        </>}
      </>}
      <div className="av-field"><span className="av-label">{t("宽度")}</span>
        <Seg<string> label={t("宽度")} value={`${card.width ?? 6}`} options={WIDTH_OPTIONS} onChange={(v) => resize(Number(v))} /></div>
      <div className="av-field"><span className="av-label">{t("高度")}</span>
        <Seg<string> label={t("高度")} value={`${cardHeight(card)}`} options={component === "text" ? TEXT_HEIGHT_OPTIONS : component === "kpi" ? KPI_HEIGHT_OPTIONS : HEIGHT_OPTIONS} onChange={(v) => onChange({ height: Number(v) })} /></div>
      <button type="button" className="av-btn av-btn--ghost av-btn--sm av-dash-panel__remove" onClick={onRemove}>
        <Icon name="trash" small />{t("移除卡片")}</button>
    </aside>
  );
}

function ExplorerSettings({ d, card, component, onChange }: {
  d: Dashboard; card: DashboardCard; component: "ranking" | "compare"; onChange: (presentation: Presentation) => void;
}) {
  const data = useCardData(d.id, card.id, d.current_version, true);
  const result = data.data as AskResult | undefined;
  const layout = card.presentation;
  if (!layout || data.isError || data.data?.status !== "ok" || !result) return null;
  const measures = (result.columns ?? []).filter(column => columnRole(result, column) === "measure");
  const ranking = layout.ranking ?? {};
  const compare = layout.compare ?? {};
  const measure = component === "ranking" ? ranking.measure : compare.measure;
  return <>
    {component === "compare" ? <div className="av-field"><span className="av-label">{t("默认对比行")}</span>
      <Seg<"first_two" | "highest_lowest"> label={t("默认对比行")} value={compare.order ?? "first_two"}
        options={[{ value: "first_two", label: t("前两行") }, { value: "highest_lowest", label: t("最高与最低") }]}
        onChange={order => onChange({ ...layout, compare: { ...compare, order } })} /></div> : null}
    {measures.length > 0 && (component === "ranking" || compare.order === "highest_lowest") ? <div className="av-field">
      <span className="av-label">{t("指标")}</span>
      <Select
        fullWidth
        aria-label={t("指标")}
        value={measure && measures.includes(measure) ? measure : measures[0]}
        onValueChange={(m) => onChange(component === "ranking" ? { ...layout, ranking: { ...ranking, measure: m } }
          : { ...layout, compare: { ...compare, measure: m } })}
        options={measures.map((column) => ({ value: column, label: columnLabel(result, column) }))}
      />
    </div> : null}
    {component === "ranking" ? <>
      <div className="av-field"><span className="av-label">{t("排序")}</span>
        <Seg<"asc" | "desc"> label={t("排序")} value={ranking.order ?? "desc"}
          options={[{ value: "desc", label: t("从高到低") }, { value: "asc", label: t("从低到高") }]}
          onChange={order => onChange({ ...layout, ranking: { ...ranking, order } })} /></div>
      <div className="av-field"><span className="av-label">{t("显示条数")}</span>
        <Seg<string> label={t("显示条数")} value={String(ranking.limit ?? 5)}
          options={["5", "10", "20"].map(value => ({ value, label: value }))}
          onChange={value => onChange({ ...layout, ranking: { ...ranking, limit: Number(value) as 5 | 10 | 20 } })} /></div>
    </> : null}
  </>;
}

const AUTO_CHART_KIND = "__auto__";

/** 图表卡片的图种：候选来自这张卡片最近一次取数（与画布上同一份缓存），保存后作为卡片的图表偏好。 */
function ChartKindField({ d, card, onChange }: {
  d: Dashboard; card: DashboardCard; onChange: (patch: Partial<DashboardCard>) => void;
}) {
  const data = useCardData(d.id, card.id, d.current_version, true);
  const kinds: ChartKind[] = ((data.data?.charts ?? []) as unknown as ChartSpec[]).map((c) => c.kind).filter((k) => k !== "kpi");
  const presentation = card.presentation;
  if (!presentation) return null;
  const current = (presentation.chart_kind ?? presentation.preference?.kind ?? "") as ChartKind | "";
  if (!kinds.length && !current) return null;
  const chartOptions = [
    { value: AUTO_CHART_KIND, label: t("按数据自动选择") },
    ...kinds.map((k) => ({ value: k, label: KIND_LABEL[k] })),
    ...(current && !kinds.includes(current as ChartKind) ? [{ value: current, label: KIND_LABEL[current as ChartKind] ?? current }] : []),
  ];
  return (
    <div className="av-field"><span className="av-label">{t("图种")} <Hint text={t("候选按这张卡片的数据给出；所选图种不适用于之后的数据时按数据自动选择")} /></span>
      <Select
        fullWidth
        aria-label={t("图种")}
        value={current || AUTO_CHART_KIND}
        onValueChange={(kind) => onChange({ presentation: withKind(presentation, kind === AUTO_CHART_KIND ? "" : kind) })}
        options={chartOptions}
      /></div>
  );
}
