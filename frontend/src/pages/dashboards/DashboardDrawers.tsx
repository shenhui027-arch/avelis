// 看板的抽屉：分享（创建人）、版本历史（恢复需可编辑）、刷新计划与投递（创建人）、卡片取数依据（读者本人的回答或探索查询）。
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { Link } from "react-router";

import { api, unwrap } from "../../api/client";
import { errorText, useAction, useTimeZone } from "../../api/hooks";
import { Evidence } from "../ask/AnswerPrimitives";
import { CronPicker } from "../analysis/CronPicker";
import { Code, ConfirmDialog, Drawer, Hint, Icon, Pill, QueryState, Select } from "../../components/ui";
import { CARD_STATE } from "../changes/cardState";
import { SearchSelect } from "../../components/controls";
import { formatTime } from "../../format";
import { t } from "../../i18n";
import { canEdit, SHARE_ROLE_LABEL, type Dashboard } from "./dashboardApi";

type Share = { principal_type: "user" | "domain"; principal_id: string; principal_name: string; role: "viewer" | "editor" };

/** 分享给用户或业务域：可查看 / 可编辑；整体保存。业务域成员都按该角色访问。 */
export function ShareDrawer({ d, onClose }: { d: Dashboard; onClose: () => void }) {
  const qc = useQueryClient();
  const [shares, setShares] = useState<Share[]>(() => (d.shares ?? []) as Share[]);
  const [keyword, setKeyword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const candidates = useQuery({
    queryKey: ["dashboard-share-candidates", keyword],
    queryFn: ({ signal }) => unwrap(api.GET("/api/dashboards/share-candidates", { params: { query: { keyword } }, signal })),
    staleTime: 30_000,
  });
  const taken = new Set(shares.map((s) => `${s.principal_type}:${s.principal_id}`));
  const options = (candidates.data ?? []).filter((c) => !taken.has(`${c.principal_type}:${c.principal_id}`)).map((c) => ({
    value: `${c.principal_type}:${c.principal_id}`, label: c.name, hint: c.principal_type === "domain" ? t("业务域") : t("用户"),
  }));
  const save = useAction(() => unwrap(api.PUT("/api/dashboards/{dashboard_id}/shares", {
    params: { path: { dashboard_id: d.id } },
    body: { shares: shares.map(({ principal_type, principal_id, role }) => ({ principal_type, principal_id, role })) },
  })), ["dashboards"]);
  const add = (value: string) => {
    const hit = (candidates.data ?? []).find((c) => `${c.principal_type}:${c.principal_id}` === value);
    if (hit) setShares([...shares, { principal_type: hit.principal_type, principal_id: hit.principal_id, principal_name: hit.name, role: "viewer" }]);
  };
  return (
    <Drawer title={t("分享看板")} width={520} onClose={onClose} footer={<div className="av-actions">
      <button type="button" className="av-btn av-btn--ghost av-btn--sm" onClick={onClose}>{t("取消")}</button>
      <button type="button" className="av-btn av-btn--primary av-btn--sm" disabled={save.isPending} onClick={() => save.mutate(undefined, {
        onSuccess: () => { void qc.invalidateQueries({ queryKey: ["dashboard", d.id] }); onClose(); },
        onError: (e) => setError(errorText(e)) })}>{save.isPending ? t("保存中…") : t("保存")}</button>
    </div>}>
      {error ? <div className="av-banner av-banner--danger" role="alert">{error}</div> : null}
      <p className="av-caption">{t("被分享的人打开看板时按自己的权限取数：看不到的口径只显示占位，不会看到你的数据。可编辑的人能改卡片与排版，分享、刷新计划和删除只有你能做。")}</p>
      <label className="av-field"><span className="av-label">{t("添加用户或业务域")}</span>
        <SearchSelect value="" options={options} loading={candidates.isFetching} onSearch={setKeyword} onChange={add}
          label={t("添加用户或业务域")} placeholder={t("输入账号、姓名或业务域名称")} emptyText={t("没有匹配的用户或业务域")} /></label>
      {shares.length ? <ul className="av-dash-shares">{shares.map((s, i) => (
        <li key={`${s.principal_type}:${s.principal_id}`} className="av-dash-shares__row">
          <Icon name={s.principal_type === "domain" ? "users" : "eye"} small />
          <span className="av-dash-shares__name">{s.principal_name}</span>
          <span className="av-tag">{s.principal_type === "domain" ? t("业务域") : t("用户")}</span>
          <Select label={t("权限")} value={s.role} onChange={(v) => setShares(shares.map((x, j) => (j === i ? { ...x, role: v as Share["role"] } : x)))}>
            <option value="viewer">{SHARE_ROLE_LABEL.viewer}</option>
            <option value="editor">{SHARE_ROLE_LABEL.editor}</option>
          </Select>
          <button type="button" className="av-btn av-btn--ghost av-btn--icon av-btn--sm" title={t("取消分享")} aria-label={t("取消分享")}
            onClick={() => setShares(shares.filter((_, j) => j !== i))}><Icon name="close" small /></button>
        </li>
      ))}</ul> : <p className="av-caption">{t("还没有分享给任何人")}</p>}
    </Drawer>
  );
}

/** 版本历史：每次保存、固定、恢复都会生成新版本；恢复也是生成新版本，不覆盖历史。 */
export function VersionsDrawer({ d, onClose }: { d: Dashboard; onClose: () => void }) {
  const tz = useTimeZone();
  const qc = useQueryClient();
  const [restoring, setRestoring] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const versions = useQuery({
    queryKey: ["dashboard-versions", d.id, d.current_version],
    queryFn: ({ signal }) => unwrap(api.GET("/api/dashboards/{dashboard_id}/versions", { params: { path: { dashboard_id: d.id } }, signal })),
  });
  const restore = useAction((version: number) => unwrap(api.POST("/api/dashboards/{dashboard_id}/versions/{version}/restore", {
    params: { path: { dashboard_id: d.id, version } }, body: { base_version: d.current_version } })), ["dashboards"]);
  return (
    <Drawer title={t("版本历史")} width={520} onClose={onClose}>
      {error ? <div className="av-banner av-banner--danger" role="alert">{error}</div> : null}
      <QueryState query={versions} rows={4} compact isEmpty={(v) => !v.length} emptyText={t("暂无版本")}>
        {(items) => <ol className="av-dash-versions">{items.map((v) => (
          <li key={v.version} className={`av-dash-versions__row${v.version === d.current_version ? " is-current" : ""}`}>
            <span className="av-tag av-mono">v{v.version}</span>
            <span className="av-dash-versions__main">
              <span className="av-dash-versions__title">{v.title}</span>
              <span className="av-caption">
                {t("{{count}} 张卡片", { count: v.card_count })} · {v.created_by.display_name} · {formatTime(v.created_at, tz)}
                {v.restored_from ? t(" · 由 v{{v}} 恢复", { v: v.restored_from }) : ""}
              </span>
            </span>
            {v.version === d.current_version ? <span className="av-caption">{t("当前")}</span>
              : canEdit(d.role) ? <button type="button" className="av-btn av-btn--ghost av-btn--sm" onClick={() => setRestoring(v.version)}>
                {t("恢复")}</button> : null}
          </li>
        ))}</ol>}
      </QueryState>
      {restoring != null ? <ConfirmDialog title={t("恢复到 v{{v}}？", { v: restoring })} confirm={t("恢复")}
        body={t("会以 v{{v}} 的标题、说明和卡片生成一个新版本；当前内容仍保留在历史里。", { v: restoring })}
        onCancel={() => setRestoring(null)}
        onConfirm={async () => {
          try {
            const out = await restore.mutateAsync(restoring);
            qc.setQueryData(["dashboard", d.id], out);
            void qc.invalidateQueries({ queryKey: ["dashboard-card", d.id] });
            setRestoring(null); onClose();
          } catch (e) { setError(errorText(e)); setRestoring(null); }
        }} /> : null}
    </Drawer>
  );
}

/** 刷新计划：按业务时区的 cron 在后台以创建人身份重查全部卡片；结束时可投递“看板刷新完成”到所选通知渠道。 */
export function RefreshDrawer({ d, onClose }: { d: Dashboard; onClose: () => void }) {
  const qc = useQueryClient();
  const [cron, setCron] = useState(d.refresh?.refresh_cron ?? "");
  const [delivery, setDelivery] = useState<string[]>(d.delivery?.webhook_ids ?? []);
  const [error, setError] = useState<string | null>(null);
  const targets = useQuery({
    queryKey: ["delivery-targets", "dashboard.refreshed"],
    queryFn: ({ signal }) => unwrap(api.GET("/api/analysis/delivery-targets", { params: { query: { event: "dashboard.refreshed" } }, signal })),
  });
  const available = new Set((targets.data ?? []).map((x) => x.id));
  const stale = targets.isSuccess ? delivery.filter((id) => !available.has(id)).length : 0;
  const save = useAction(() => unwrap(api.PUT("/api/dashboards/{dashboard_id}/refresh-settings", {
    params: { path: { dashboard_id: d.id } },
    // 渠道列表取到之后才去掉已停用的渠道；仍在加载或加载失败时原样保留，避免只改计划却清空投递
    body: { refresh_cron: cron || null, delivery: { webhook_ids: targets.isSuccess ? delivery.filter((id) => available.has(id)) : delivery } },
  })), ["dashboards"]);
  return (
    <Drawer title={t("刷新计划")} width={520} onClose={onClose} footer={<div className="av-actions">
      <button type="button" className="av-btn av-btn--ghost av-btn--sm" onClick={onClose}>{t("取消")}</button>
      <button type="button" className="av-btn av-btn--primary av-btn--sm" disabled={save.isPending} onClick={() => save.mutate(undefined, {
        onSuccess: (out) => { qc.setQueryData(["dashboard", d.id], out); onClose(); },
        onError: (e) => setError(errorText(e)) })}>{save.isPending ? t("保存中…") : t("保存")}</button>
    </div>}>
      {error ? <div className="av-banner av-banner--danger" role="alert">{error}</div> : null}
      <div className="av-field"><span className="av-label">{t("什么时候刷新")}</span><CronPicker value={cron} onChange={setCron}
        noneHint={t("只在有人点“立即刷新”时刷新。")} /></div>
      <span className="av-caption">{t("刷新在后台以你的身份重查全部卡片，部分失败或失败时给你发站内通知；其他人打开时仍按各自的权限取数，打开着的看板会自动换上新数据。刷新间隔不能短于系统下限（默认 10 分钟）。")}</span>
      <fieldset className="av-field av-schedule__delivery">
        <legend className="av-label">{t("刷新完成后通知到")} <Hint text={t("除了部分失败或失败时给你发站内通知，还可以把“看板刷新完成”推送到团队的通知渠道；只发送刷新状态、卡片数和链接，不含数据")} /></legend>
        <QueryState query={targets} rows={1} compact isEmpty={(x) => !x.length}
          emptyText={t("暂无可选的通知渠道：管理员在“设置 → 通知订阅”里开放并勾选“看板刷新完成”后可选")}>
          {(items) => <div className="av-schedule__targets">{items.map((x) => (
            <label key={x.id} className="av-check">
              <input type="checkbox" checked={delivery.includes(x.id)}
                onChange={(e) => setDelivery(e.target.checked ? [...delivery, x.id] : delivery.filter((id) => id !== x.id))} />
              <span>{x.name}</span>
            </label>
          ))}</div>}
        </QueryState>
        {stale ? <span className="av-caption">{t("有 {{count}} 个已选渠道已被管理员停用或收回，保存时会去掉", { count: stale })}</span> : null}
      </fieldset>
    </Drawer>
  );
}

type CardRef = { dashboardId: string; cardId: string };

/** 反查只接收当前卡片标识。无权读取详情时，保留原错误提示，不展示链接和数量。 */
export function CardChangeLinks({ dashboardId, cardId, fallback }: CardRef & { fallback?: ReactNode }) {
  const changes = useQuery({
    queryKey: ["card-changes", dashboardId, cardId], retry: false, gcTime: 0, staleTime: 0,
    queryFn: ({ signal }) => unwrap(api.GET("/api/dashboards/{dashboard_id}/cards/{card_id}/changes", {
      params: { path: { dashboard_id: dashboardId, card_id: cardId } }, signal,
    })),
  });
  if (changes.isFetching || changes.isError || !changes.data?.length) return <>{fallback}</>;
  const rows = changes.data;
  return <div className="av-actions">
    {rows.map((row) => <span key={row.change_set_id} className="av-actions">
      <Pill tone={CARD_STATE[row.state].tone}>{CARD_STATE[row.state].label}</Pill>
      <Link className="av-btn av-btn--secondary av-btn--sm" to={`/changes/${encodeURIComponent(row.change_set_id)}`}>
        {t("查看相关变更")}{rows.length > 1 ? ` · ${row.change_set_id.slice(0, 8)}` : ""}
      </Link>
    </span>)}
  </div>;
}

/** 卡片的取数依据：读者本人这次取数生成（或短时复用）的问数回答——口径版本、来源、SQL 与步骤。 */
export function EvidenceDrawer({ answerId, title, dashboardId, cardId, onClose }: CardRef & { answerId: string; title: string; onClose: () => void }) {
  const answer = useQuery({
    queryKey: ["answer", answerId],
    queryFn: ({ signal }) => unwrap(api.GET("/api/answers/{answer_id}", { params: { path: { answer_id: answerId } }, signal })),
  });
  return (
    <Drawer title={t("取数依据：{{title}}", { title })} width={640} onClose={onClose}>
      <p className="av-caption">{t("这是你本人按自己的权限做的一次取数，与其他读者互不共用。")}</p>
      <CardChangeLinks dashboardId={dashboardId} cardId={cardId} />
      <QueryState query={answer} rows={4}>{(a) => <Evidence a={a} />}</QueryState>
    </Drawer>
  );
}

export type ExploreEvidence = {
  sql?: string; standard_sql?: string; datasource?: string | null; engine?: string | null; tables?: string[];
  rls_applied?: boolean; masked_columns?: string[]; executed_at?: string | null;
};

/** 探索查询卡片的取数依据：这次以读者本人身份重放的 SQL（已按读者权限加行级过滤）、数据源、用到的表与脱敏列。 */
export function ExploreEvidenceDrawer({ evidence, title, onClose }: { evidence: ExploreEvidence; title: string; onClose: () => void }) {
  const tz = useTimeZone();
  const tables = evidence.tables ?? [];
  const masked = evidence.masked_columns ?? [];
  return (
    <Drawer title={t("取数依据：{{title}}", { title })} width={640} onClose={onClose}>
      <div className="av-banner av-banner--warn" role="note">
        {t("这张卡片来自探索查询，没有经过口径审核；SQL 每次都按你本人的权限重新校验和执行，与其他读者互不共用。")}
      </div>
      <dl className="av-kv">
        <dt>{t("数据源")}</dt><dd>{evidence.datasource ?? "—"}{evidence.engine ? <span className="av-caption"> · {evidence.engine}</span> : null}</dd>
        <dt>{t("用到的表")}</dt><dd>{tables.length ? tables.map((name) => <span key={name} className="av-tag av-mono">{name}</span>) : "—"}</dd>
        <dt>{t("行级权限")}</dt><dd>{evidence.rls_applied ? t("已按你的行级权限过滤") : t("这些表对你没有行级过滤")}</dd>
        <dt>{t("脱敏列")}</dt><dd>{masked.length ? masked.map((name) => <span key={name} className="av-tag av-mono">{name}</span>) : t("无")}</dd>
        {evidence.executed_at ? <><dt>{t("执行时间")}</dt><dd>{formatTime(evidence.executed_at, tz)}</dd></> : null}
      </dl>
      {evidence.sql ? <><p className="av-section-label">{t("实际执行的 SQL")}</p><Code sql={evidence.sql} /></> : null}
      {evidence.standard_sql && evidence.standard_sql !== evidence.sql ? <details className="av-fold">
        <summary>{t("固定在看板上的 SQL（加权限过滤之前）")}</summary>
        <Code sql={evidence.standard_sql} />
      </details> : null}
    </Drawer>
  );
}
