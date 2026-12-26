// 看板列表（ADR 0025、0027）：我创建的与分享给我的；AI 按目标生成看板，或新建空看板、在问数回答与分析数据集上“固定到看板”。
import { useState } from "react";
import { Link, useNavigate } from "react-router";

import { api, unwrap } from "../../api/client";
import { errorText, useAction, useTimeZone } from "../../api/hooks";
import { Drawer, Hint, Icon, PageHeader, QueryState, Seg } from "../../components/ui";
import { formatRelative } from "../../format";
import { t } from "../../i18n";
import { Badge, DropdownMenu, EmptyState, IconButton, StatusDot } from "../../ui";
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
  const isEmptyList = list.isSuccess && !list.data.length;
  const hideHeaderGenerate = isEmptyList && scope !== "shared";
  const creationOptions = [
    { key: "template", label: t("从模板创建"), icon: <Icon name="view" small />, onSelect: () => setTemplating(true) },
    ...(!hideHeaderGenerate ? [
      { key: "generate", label: t("AI 生成看板"), icon: <Icon name="sparkle" small />, onSelect: () => setGenerating(true) },
    ] : []),
  ];
  return (
    <div className="av-page av-dash-list">
      <PageHeader crumbs={{ back: { label: t("工作台"), to: "/" }, items: [t("看板")] }} title={t("看板")} meta={<><Hint text={t("把常看的图表、关键数字和表格固定在一起，分享给同事或业务域。每个人打开时都按自己的权限重新取数，看不到的口径不会显示数据。")} />
          <Seg<DashboardScope> label={t("看板范围")} value={scope} onChange={setScope} options={[
            { value: "all", label: t("全部") }, { value: "mine", label: t("我创建的") }, { value: "shared", label: t("分享给我的") }]} /></>} as="header">
        <div className="av-actions">
          <div className="hidden gap-2 tablet:flex">
            {creationOptions.map(({ key, label, icon, onSelect }) => (
              <button key={key} type="button" className="av-btn av-btn--secondary av-btn--sm" onClick={onSelect}>
                {icon}{label}
              </button>
            ))}
          </div>
          <button type="button" className="av-btn av-btn--primary av-btn--sm" onClick={() => setCreating(true)}>
            <Icon name="plus" small />{t("新建看板")}</button>
          <div className="tablet:hidden">
            <DropdownMenu
              trigger={<IconButton label={t("更多操作")} variant="secondary" size="sm" icon={<Icon name="more" />} />}
              items={creationOptions}
            />
          </div>
        </div>
      </PageHeader>
      <QueryState query={list} rows={4}>
        {(items) => !items.length ? (
          <EmptyState
            bordered
            icon={<Icon name="dashboard" />}
            title={scope === "shared" ? t("还没有人把看板分享给你") : t("还没有看板")}
            description={scope === "shared"
              ? undefined
              : <span className="text-balance">{t("写下想看什么让 AI 生成，或在问数回答、分析数据集上点“固定到看板”")}</span>}
            actions={scope === "shared" ? undefined : (
              <button type="button" className="av-btn av-btn--primary av-btn--sm" onClick={() => setGenerating(true)}>
                <Icon name="sparkle" small />{t("AI 生成看板")}
              </button>
            )}
          />
        ) : (
          <div className="av-dash-list__grid">{items.map((d) => <DashboardTile key={d.id} d={d} />)}</div>
        )}
      </QueryState>
      {creating ? <CreateDashboardDrawer onClose={() => setCreating(false)} /> : null}
      {templating ? <TemplateDashboardDrawer onClose={() => setTemplating(false)} /> : null}
      {generating ? <GenerateDashboardDrawer onClose={() => setGenerating(false)} /> : null}
    </div>
  );
}

function DashboardTile({ d }: { d: DashboardSummary }) {
  const tz = useTimeZone();
  const tone = d.refresh_status === "succeeded" ? "ok" : d.refresh_status === "partial" ? "warn" : d.refresh_status === "failed" ? "danger" : "neutral";
  return (
    <Link
      to={`/dashboards/${d.id}`}
      className="flex h-full min-w-0 flex-col justify-between gap-3 rounded-lg border border-line-subtle bg-surface p-4 text-fg no-underline transition-colors hover:border-line-strong focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus"
    >
      <div className="flex flex-col gap-2">
        <div className="flex items-center gap-2">
          <span className="inline-flex size-7 shrink-0 items-center justify-center rounded-md bg-raised text-fg-secondary">
            <Icon name="dashboard" small />
          </span>
          <span className="min-w-0 flex-1 truncate text-title text-fg" title={d.title}>{d.title}</span>
          {d.shared ? <Badge tone="accent" variant="soft" size="sm">{t("已分享")}</Badge> : null}
        </div>
        {d.description ? (
          <span className="line-clamp-2 text-body-compact text-fg-secondary">{d.description}</span>
        ) : null}
      </div>
      <div className="flex flex-col gap-2">
        <div className="flex flex-wrap items-center gap-1.5 text-caption text-fg-tertiary">
          <Badge tone="neutral" variant="outline" size="sm">{ROLE_LABEL[d.role]}</Badge>
          <span>{t("{{count}} 张卡片", { count: d.card_count })}</span>
          <span>·</span>
          <span>{d.owner.display_name}</span>
        </div>
        <div className="flex items-center justify-between gap-2 border-t border-line-subtle pt-2 text-caption text-fg-tertiary">
          {d.refresh_status ? (
            <span className="inline-flex items-center gap-1.5 text-fg-secondary">
              <StatusDot tone={tone} size="sm" />
              {REFRESH_LABEL[d.refresh_status]}
              {d.last_refreshed_at ? ` · ${formatRelative(d.last_refreshed_at, tz)}` : ""}
            </span>
          ) : <span>{t("尚未刷新")}</span>}
          <span>{d.refresh_cron ? describeCron(d.refresh_cron) : t("手动刷新")}</span>
        </div>
      </div>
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
