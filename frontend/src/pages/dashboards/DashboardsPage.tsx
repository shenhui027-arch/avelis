// 看板列表（ADR 0025、0027）：我创建的与分享给我的；AI 按目标生成看板，或新建空看板、在问数回答与分析数据集上“固定到看板”。
import { useState } from "react";
import { Link, useNavigate } from "react-router";

import { api, unwrap } from "../../api/client";
import { errorText, useAction, useTimeZone } from "../../api/hooks";
import { Dot, Drawer, Hint, Icon, PageHeader, Pill, QueryState, Seg, Tile } from "../../components/ui";
import { formatRelative } from "../../format";
import { t } from "../../i18n";
import { describeCron } from "../analysis/CronPicker";
import { REFRESH_LABEL, ROLE_LABEL, useDashboards, type DashboardScope, type DashboardSummary } from "./dashboardApi";
import { GenerateDashboardDrawer } from "./GenerateDashboard";
import { TemplateDashboardDrawer } from "./TemplateDashboard";

export function DashboardsPage() {
  const [scope, setScope] = useState<DashboardScope>("all");
  const [creating, setCreating] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [templating, setTemplating] = useState(false);
  const list = useDashboards(scope);
  return (
    <div className="av-page av-dash-list">
      <PageHeader crumbs={{ back: { label: t("工作台"), to: "/" }, items: [t("看板")] }} title={t("看板")} meta={<><Hint text={t("把常看的图表、关键数字和表格固定在一起，分享给同事或业务域。每个人打开时都按自己的权限重新取数，看不到的口径不会显示数据。")} />
          <Seg<DashboardScope> label={t("看板范围")} value={scope} onChange={setScope} options={[
            { value: "all", label: t("全部") }, { value: "mine", label: t("我创建的") }, { value: "shared", label: t("分享给我的") }]} /></>} as="header">
        <div className="av-actions">
          <button type="button" className="av-btn av-btn--secondary av-btn--sm" onClick={() => setCreating(true)}>
            <Icon name="plus" small />{t("新建看板")}</button>
          <button type="button" className="av-btn av-btn--secondary av-btn--sm" onClick={() => setTemplating(true)}>
            <Icon name="view" small />{t("从模板创建")}</button>
          <button type="button" className="av-btn av-btn--primary av-btn--sm" onClick={() => setGenerating(true)}>
            <Icon name="sparkle" small />{t("AI 生成看板")}</button>
        </div>
      </PageHeader>
      <QueryState query={list} rows={4} isEmpty={(d) => !d.length}
        emptyText={scope === "shared" ? t("还没有人把看板分享给你") : t("还没有看板：写下想看什么让 AI 生成，或在问数回答、分析数据集上点“固定到看板”")}
        emptyAction={scope === "shared" ? undefined : <button type="button" className="av-btn av-btn--primary av-btn--sm" onClick={() => setGenerating(true)}>
          <Icon name="sparkle" small />{t("AI 生成看板")}</button>}>
        {(items) => <div className="av-dash-list__grid">{items.map((d) => <DashboardTile key={d.id} d={d} />)}</div>}
      </QueryState>
      {creating ? <CreateDashboardDrawer onClose={() => setCreating(false)} /> : null}
      {templating ? <TemplateDashboardDrawer onClose={() => setTemplating(false)} /> : null}
      {generating ? <GenerateDashboardDrawer onClose={() => setGenerating(false)} /> : null}
    </div>
  );
}

function DashboardTile({ d }: { d: DashboardSummary }) {
  const tz = useTimeZone();
  const tone = d.refresh_status === "succeeded" ? "ok" : d.refresh_status === "partial" ? "warn" : d.refresh_status === "failed" ? "danger" : "";
  return (
    <Link to={`/dashboards/${d.id}`} className="av-panel av-modbar tone-ask av-dash-tile">
      <span className="av-dash-tile__hd">
        <Tile icon="chart" tone="ask" size="sm" />
        <span className="av-dash-tile__title" title={d.title}>{d.title}</span>
        {d.shared ? <Pill tone="info" title={t("已分享")}><Icon name="share" small />{t("已分享")}</Pill> : null}
      </span>
      {d.description ? <span className="av-dash-tile__desc">{d.description}</span> : <span className="av-dash-tile__desc av-muted">{t("暂无说明")}</span>}
      <span className="av-dash-tile__meta">
        <span className="av-tag">{ROLE_LABEL[d.role]}</span>
        <span>{t("{{count}} 张卡片", { count: d.card_count })}</span>
        <span>{d.owner.display_name}</span>
      </span>
      <span className="av-dash-tile__ft">
        {d.refresh_status ? <span className="av-dash-tile__state"><Dot tone={tone} />{REFRESH_LABEL[d.refresh_status]}
          {d.last_refreshed_at ? ` · ${formatRelative(d.last_refreshed_at, tz)}` : ""}</span>
          : <span className="av-caption">{t("尚未刷新")}</span>}
        <span className="av-caption">{d.refresh_cron ? describeCron(d.refresh_cron) : t("手动刷新")}</span>
      </span>
    </Link>
  );
}

/** 新建空看板，建好后进入看板页；卡片从问数回答或分析数据集“固定”进来。 */
export function CreateDashboardDrawer({ onClose, onCreated }: { onClose: () => void; onCreated?: (id: string) => void }) {
  const navigate = useNavigate();
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [error, setError] = useState<string | null>(null);
  const create = useAction(() => unwrap(api.POST("/api/dashboards", {
    body: { title: title.trim(), description: description.trim() || null } })), ["dashboards"]);
  const submit = () => create.mutate(undefined, {
    onSuccess: (d) => { onClose(); if (onCreated) onCreated(d.id); else navigate(`/dashboards/${d.id}`); },
    onError: (e) => setError(errorText(e)),
  });
  return (
    <Drawer title={t("新建看板")} width={480} onClose={onClose} footer={<div className="av-actions">
      <button type="button" className="av-btn av-btn--ghost av-btn--sm" onClick={onClose}>{t("取消")}</button>
      <button type="button" className="av-btn av-btn--primary av-btn--sm" disabled={!title.trim() || create.isPending} onClick={submit}>
        {create.isPending ? t("创建中…") : t("创建")}</button>
    </div>}>
      {error ? <div className="av-banner av-banner--danger" role="alert">{error}</div> : null}
      <label className="av-field"><span className="av-label">{t("看板名称")}</span>
        <input className="av-input" value={title} maxLength={200} autoFocus onChange={(e) => setTitle(e.target.value)} /></label>
      <label className="av-field"><span className="av-label">{t("说明")}</span>
        <textarea className="av-textarea" rows={3} maxLength={2000} value={description}
          placeholder={t("这张看板给谁看、看什么（可选）")} onChange={(e) => setDescription(e.target.value)} /></label>
    </Drawer>
  );
}
