// “固定到看板”（ADR 0025）：只能固定自己的问数回答或自己分析里的受治理数据集；固定的是查询意图与口径，
// 不是这一刻的数字——之后每位读者打开看板时按自己的权限重新取数。
import { useState } from "react";
import { Link } from "react-router";

import { api, unwrap } from "../../api/client";
import { errorText, useAction } from "../../api/hooks";
import { Drawer, Hint, Icon, Seg, Select } from "../../components/ui";
import { t } from "../../i18n";
import { canEdit, KIND_OPTIONS, useDashboards, WIDTH_OPTIONS, type CardKind, type CardWidth } from "./dashboardApi";

type Source = { type: "answer"; answer_id: string } | { type: "dataset"; run_id: string; dataset_seq: number };
const NEW = "__new__";

/** 回答能否固定：已作答、带受治理口径（后端还会校验提问人与来源）。 */
export function pinnableAnswer(a: { status: string; intent?: unknown }): boolean {
  const intent = (a.intent ?? {}) as { metric_codes?: string[]; metric_code?: string | null };
  return a.status === "answered" && (!!intent.metric_code || !!intent.metric_codes?.length);
}

export function PinToDashboardButton({ source, defaultTitle, defaultKind = "chart" }: {
  source: Source; defaultTitle: string; defaultKind?: Exclude<CardKind, "text">;
}) {
  const [open, setOpen] = useState(false);
  const [pinned, setPinned] = useState<{ id: string; title: string } | null>(null);
  return (
    <>
      {pinned ? <Link to={`/dashboards/${pinned.id}`} className="av-pill av-pill--ok" title={pinned.title} onClick={(e) => e.stopPropagation()}>
        <Icon name="check" small />{t("已固定，打开看板")}</Link>
        : <button type="button" className="av-btn av-btn--ghost av-btn--sm" onClick={(e) => { e.stopPropagation(); setOpen(true); }}>
          <Icon name="chart" small />{t("固定到看板")}</button>}
      {open ? <PinDrawer source={source} defaultTitle={defaultTitle} defaultKind={defaultKind}
        onClose={() => setOpen(false)} onPinned={(d) => { setPinned(d); setOpen(false); }} /> : null}
    </>
  );
}

function PinDrawer({ source, defaultTitle, defaultKind, onClose, onPinned }: {
  source: Source; defaultTitle: string; defaultKind: Exclude<CardKind, "text">; onClose: () => void;
  onPinned: (d: { id: string; title: string }) => void;
}) {
  const boards = useDashboards("all");
  const editable = (boards.data ?? []).filter((b) => canEdit(b.role));
  const [target, setTarget] = useState<string | null>(null);
  const chosen = target ?? (boards.isSuccess ? editable[0]?.id ?? NEW : null);
  const [newTitle, setNewTitle] = useState("");
  const [title, setTitle] = useState(defaultTitle.slice(0, 200));
  const [kind, setKind] = useState<Exclude<CardKind, "text">>(defaultKind);
  const [width, setWidth] = useState<CardWidth>(6);
  const [mode, setMode] = useState<"fixed" | "rolling">("fixed");
  const [error, setError] = useState<string | null>(null);
  const pin = useAction(async () => {
    let id = chosen;
    let name = editable.find((b) => b.id === id)?.title ?? "";
    if (id === NEW) {
      const created = await unwrap(api.POST("/api/dashboards", { body: { title: newTitle.trim(), description: null } }));
      id = created.id; name = created.title;
    }
    await unwrap(api.POST("/api/dashboards/{dashboard_id}/cards", {
      params: { path: { dashboard_id: id! } },
      body: { source, kind, title: title.trim() || null, window_mode: mode, width, height: kind === "kpi" ? 1 : 2 },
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
      <p className="av-caption">{t("固定的是这次取数的口径、维度、筛选和时间窗口，不是此刻的数字。看板上的卡片每次都按读者自己的权限重新取数。")}</p>
      <div className="av-field"><span className="av-label">{t("看板")}</span>
        {chosen === null ? <span className="av-caption">{t("加载中…")}</span>
          : <Select label={t("看板")} value={chosen} onChange={setTarget}>
            {editable.map((b) => <option key={b.id} value={b.id}>{b.title}</option>)}
            <option value={NEW}>{t("新建看板…")}</option>
          </Select>}
      </div>
      {chosen === NEW ? <label className="av-field"><span className="av-label">{t("新看板名称")}</span>
        <input className="av-input" value={newTitle} maxLength={200} autoFocus onChange={(e) => setNewTitle(e.target.value)} /></label> : null}
      <label className="av-field"><span className="av-label">{t("卡片标题")}</span>
        <input className="av-input" value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} /></label>
      <div className="av-field"><span className="av-label">{t("呈现为")}</span>
        <Seg<Exclude<CardKind, "text">> label={t("呈现为")} value={kind} options={KIND_OPTIONS} onChange={setKind} /></div>
      <div className="av-field"><span className="av-label">{t("宽度")}</span>
        <Seg<`${CardWidth}`> label={t("宽度")} value={`${width}` as `${CardWidth}`} options={WIDTH_OPTIONS} onChange={(v) => setWidth(Number(v) as CardWidth)} /></div>
      <div className="av-field"><span className="av-label">{t("时间窗口")} <Hint text={t("随日期滚动：保持区间长度，结束日与今天的间隔不变，对比期同步平移；固定区间：始终查这段时间")} /></span>
        <Seg<"fixed" | "rolling"> label={t("时间窗口")} value={mode} onChange={setMode}
          options={[{ value: "fixed", label: t("固定区间") }, { value: "rolling", label: t("随日期滚动") }]} /></div>
    </Drawer>
  );
}
