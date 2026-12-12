// 变更：收件箱模式 —— 变更列表 | 差异与影响 | 复核处理；“记录”视图按条件检索、导出全部留底的变更（ADR 0008）。
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";

import { ApiError, api, unwrap } from "../../api/client";
import {
  errorText, useAction, useAssetNames, useChangeSet, useChangeSets, useDatasources, useMetrics, useTimeZone, useUsers, type ChangeSet, type Task,
} from "../../api/hooks";
import { Banner, Count, Crumbs, DiffCode, Dot, Drawer, Empty, Hint, KIND_LABEL, PageHeader, Pill, QueryState, Seg, Select, shortName, Status, statusOf, Tabs, useMessage } from "../../components/ui";
import { dayKey, formatClock, formatDate, formatTime } from "../../format";
import { useMe } from "../../layout/Shell";
import { Actor, ChangeRecords, EVENT_LABEL as EVENT } from "./ChangeRecords";
import { ImpactCards } from "./ImpactCards";
import { t } from "../../i18n";

const OBJECT: Record<string, string> = { metric_version: t("指标版本"), asset: t("资产"), join_path: t("关联路径"), answer: t("历史回答") };

/** 没有上一次成功采集：这组事件是对已有对象的首次登记，不是观察到的变化，也不对应 DDL。 */
const isFirstCollection = (c: ChangeSet) => !c.effective_window.after;

function useDatasourceName() {
  const sources = useDatasources();
  return (id: string) => sources.data?.find((d) => d.id === id)?.name ?? t("数据源 {{id}}", { id: id.slice(0, 8) });
}

export function ChangesPage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const view = params.get("view") === "records" ? "records" : "sets";
  const tz = useTimeZone();
  const sets = useChangeSets();
  const [filter, setFilter] = useState<"open" | "all" | "resolved">("all");
  const list = (sets.data ?? []).filter((c) => filter === "all" || c.status === filter);
  const current = id ?? list[0]?.id;
  const byDay = useMemo(() => {
    const groups = new Map<string, ChangeSet[]>();
    for (const c of list) {
      const day = dayKey(c.created_at, tz);
      groups.set(day, [...(groups.get(day) ?? []), c]);
    }
    return [...groups.entries()];
  }, [list, tz]);
  const openCount = (sets.data ?? []).filter((c) => c.status === "open").length;

  return (
    <div className="av-changes">
      <section className="av-pane av-panel av-changes__list" aria-label={t("变更列表")}>
        {/* 去除写死内联样式，统一使用令牌类与一级标题字号 */}
        <div className="av-changes__hd">
          <Crumbs back={{ label: t("工作台"), to: "/" }} items={[view === "records" ? t("变更记录") : t("变更集")]} />
          <div className="av-changes__title">
            <h1>{t("变更")} <Hint text={t("每次采集发现的变化归为一组；只有字段推导变化影响了口径或关联路径时才需要复核")} /></h1>
            <Seg label={t("视图")} value={view} onChange={(v) => setParams(v === "records" ? { view: "records" } : {})}
              options={[{ value: "sets", label: t("变更集") }, { value: "records", label: t("记录") }]} />
          </div>
          <Tabs value={filter} onChange={setFilter} options={[
            { value: "open", label: <>{t("待处理")}{sets.isSuccess ? <> <Count n={openCount} /></> : null}</> },
            { value: "all", label: <>{t("全部")}{sets.isSuccess ? <> <Count n={sets.data.length} /></> : null}</> },
            { value: "resolved", label: t("已处理") },
          ]} />
        </div>
        <div className="av-pane__body">
          {/* 变更集列表接入 QueryState，待处理为空时给出明确提示 */}
          <QueryState query={sets} isEmpty={() => !list.length} emptyText={filter === "open" ? t("没有待处理的变更") : sets.data?.length ? t("没有符合条件的变更") : t("没有变更")} compact>
            {() => byDay.map(([day, items]) => (
              <div key={day}>
                <div className="av-tree__label av-changes__day">{formatDate(items[0].created_at, tz)}</div>
                <div className="av-list">
                  {items.map((c) => <ChangeRow key={c.id} c={c} active={view === "sets" && c.id === current} onClick={() => navigate(`/changes/${c.id}`)} />)}
                </div>
              </div>
            ))}
          </QueryState>
        </div>
      </section>
      {view === "records" ? <ChangeRecords /> : current ? <Detail key={current} id={current} /> : (
        <section className="av-pane av-changes__detail" aria-label={t("变更详情")}>
          <div className="av-pane__body">
            {/* 左栏已展示空态时右栏不再重复渲染相同大号空态，仅保留加载骨架 */}
            {sets.isPending ? <QueryState query={sets} rows={6}>{() => null}</QueryState> : null}
          </div>
        </section>
      )}
    </div>
  );
}

function ChangeRow({ c, active, onClick }: { c: ChangeSet; active: boolean; onClick: () => void }) {
  const tz = useTimeZone();
  const datasourceName = useDatasourceName();
  const summary = c.summary as Record<string, number>;
  const kinds = Object.entries(summary).filter(([k]) => k.startsWith("event:")).map(([k, v]) => `${EVENT[k.slice(6)] ?? k.slice(6)} ${v}`);
  const impacts = summary.impacts ?? 0;
  const lead = isFirstCollection(c) ? t("首次采集") : impacts ? t("{{count}} 项影响", { count: impacts }) : t("无影响口径");
  return (
    // 补齐当前选中无障碍属性与状态圆点读屏/悬浮说明
    <button type="button" className={`av-row av-changes__row${active ? " is-active" : ""}`} aria-current={active ? "true" : undefined} onClick={onClick}>
      <Dot tone={c.status === "resolved" ? (impacts ? "ok" : "") : impacts ? "danger" : "warn"} label={statusOf(c.status)[1]} />
      <span className="av-row__main">
        <span className="av-row__title">{datasourceName(c.datasource_id)}</span>
        <span className="av-row__meta">{[lead, ...kinds.slice(0, 2)].join(" · ")}</span>
      </span>
      <span className="av-row__meta av-mono">{formatClock(c.created_at, tz)}</span>
    </button>
  );
}

function Detail({ id }: { id: string }) {
  const tz = useTimeZone();
  const cs = useChangeSet(id);
  const metrics = useMetrics();
  // 只取这组变化影响到的资产（显示名称），不整表加载；超过 200 个时分批取
  const assetNames = useAssetNames((cs.data?.impacts ?? []).filter((i) => i.object_type === "asset").map((i) => i.object_id));
  const datasourceName = useDatasourceName();
  const [expanded, setExpanded] = useState(false);
  // 复核面板不常驻：只有这组变化带复核任务时才给入口，点开后以抽屉显示
  const [reviewing, setReviewing] = useState<string | null>(null);
  const assetName = (id: string) => shortName(assetNames.get(id)) || id.slice(0, 8);
  const metricName = (versionId: string) => {
    for (const m of metrics.data ?? []) {
      const v = m.versions.find((x) => x.id === versionId);
      if (v) return { name: `${m.name} V${v.version_no}`, id: m.id, status: v.status };
    }
    return null;
  };

  useEffect(() => {
    if (cs.data) document.title = `${datasourceName(cs.data.datasource_id)} · ${t("变更")} · Avelis`;
  }, [cs.data, datasourceName]);

  return (
    <section className="av-pane av-changes__detail" aria-label={t("变更详情")}>
      <div className="av-pane__body">
        {cs.error instanceof ApiError && cs.error.status === 404 ? (
          <Empty icon="change" text={t("此变更集已不可用，请选择其他变更集。")}
            action={<Link className="av-btn av-btn--secondary" to="/changes">{t("返回变更列表")}</Link>} />
        ) : <QueryState query={cs} rows={6}>
          {(c) => {
            const first = isFirstCollection(c);
            const events = c.events ?? [];
            const defs = events.filter((e) => e.kind === "definition_changed");
            const firstDef = defs[0];
            const direct = events.filter((e) => !["derivation_changed", "upstream_broken", "identity_link_changed"].includes(e.kind));
            const derived = events.filter((e) => e.kind === "derivation_changed" || e.kind === "upstream_broken");
            // 身份映射变化（外部表与他库真实表的对应关系）单独成组，不能从列表中漏掉
            const identity = events.filter((e) => e.kind === "identity_link_changed");
            const task = (c.tasks ?? []).find((item) => item.status === "open") ?? (c.tasks ?? [])[0];
            const selected = c.tasks?.find((item) => item.id === reviewing);
            const rows = [...direct, ...identity, ...derived];
            // 首次采集的登记清单通常很长且不需要处理，默认收起
            const shown = first && !expanded ? [] : rows;

            return (
              <>
                <div className="av-page">
                  <div className="av-changes__detail-hd">
                    <span className="av-caption av-mono">{t("变更集 {{id}} · 批次 {{run}}", { id: c.id.slice(0, 8), run: c.run_id.slice(0, 8) })}</span>
                    <PageHeader title={datasourceName(c.datasource_id)} meta={<>{first ? <Pill>{t("首次采集")}</Pill>
                        : (c.impacts ?? []).some((i) => i.object_type === "metric_version") ? <Pill tone="danger">{t("影响口径")}</Pill> : <Pill>{t("不影响口径")}</Pill>}
                      <Status value={c.status} /></>}>
                      <div className="av-actions">
                        {task ? <button type="button" className={`av-btn av-btn--sm ${task.status === "open" ? "av-btn--primary" : "av-btn--secondary"}`} onClick={() => setReviewing(task.id)}>
                          {task.status === "open" ? t("处理复核") : t("复核结论")}</button> : null}
                        <Link className="av-btn av-btn--secondary av-btn--sm" to={`/settings/datasources/${c.datasource_id}`}>{t("打开数据源")}</Link>
                        {firstDef?.asset_id ? <><Link className="av-btn av-btn--secondary av-btn--sm" to={`/catalog/assets/${firstDef.asset_id}`}>{t("资产")}</Link>
                          <Link className="av-btn av-btn--secondary av-btn--sm" to={`/lineage?asset=${firstDef.asset_id}`}>{t("血缘")}</Link></> : null}
                      </div>
                    </PageHeader>
                    {first ? (
                      <span className="av-changes__first-note">
                        {t("首次采集：登记数据源里已有的 {{count}} 个对象，不是新发生的变化，也不对应 DDL 操作", { count: events.filter((e) => e.kind === "added").length })}
                      </span>
                    ) : null}
                    <div className="av-changes__meta">
                      <span>{t("发现")} <span className="av-mono av-changes__meta-val">{formatTime(c.created_at, tz)}</span></span>
                      {first ? null : <>
                        <span>{t("生效于")} <span className="av-mono av-changes__meta-val">{formatTime(String(c.effective_window.after ?? ""), tz)} – {formatClock(String(c.effective_window.before), tz)}</span> <Hint text={String(c.effective_window.note ?? "")} /></span>
                        <span>{t("结构")} <span className="av-changes__meta-val">{events.some((e) => e.kind.startsWith("column_")) ? t("有变化") : t("无变化")}</span></span>
                      </>}
                    </div>
                  </div>

                  {defs.map((d) => (
                    <section key={d.id} className="av-panel">
                      <div className="av-panel__hd">
                        <h2 className="av-panel__title">
                          {t("定义对比")}
                          {d.asset ? <> · <span className="av-mono">{d.asset_id ? <Link to={`/catalog/assets/${d.asset_id}`}>{shortName(d.asset)}</Link> : shortName(d.asset)}</span></> : null}
                        </h2>
                        <span className="av-caption">{t("左：变化前 · 右：变化后")}</span>
                      </div>
                      <div className="av-panel__bd"><DiffCode before={String(d.before.canonical_sql ?? "")} after={String(d.after.canonical_sql ?? "")} /></div>
                    </section>
                  ))}

                  <section className="av-panel">
                    <div className="av-panel__hd">
                      <h2 className="av-panel__title">{first ? t("首次采集清单") : t("变化")} <Count n={events.length} /></h2>
                      {first ? <button type="button" className="av-btn av-btn--ghost av-btn--sm" aria-expanded={expanded} onClick={() => setExpanded((v) => !v)}>{expanded ? t("收起") : t("展开")}</button> : null}
                    </div>
                    {shown.length ? (
                      <table className="av-table av-changes__table">
                        <thead><tr><th>{t("对象")}</th><th>{t("变化")}</th><th>{t("详情")}</th>{first ? null : <th>{t("数据库用户")}</th>}</tr></thead>
                        <tbody>{shown.map((e) => (
                          <tr key={e.id}>
                            <td className="av-mono">{e.asset_id ? <Link to={`/catalog/assets/${e.asset_id}`}>{shortName(e.asset)}</Link> : shortName(e.asset)}{e.column ? `.${e.column}` : ""}</td>
                            <td><Status value={e.kind === "upstream_broken" ? "broken" : e.kind.includes("derivation") ? "affected" : "open"} label={first && e.kind === "added" ? t("登记") : EVENT[e.kind] ?? e.kind} /></td>
                            <td className="av-caption av-changes__cell-wrap" data-tip={e.kind === "definition_changed" ? t("定义校验码 {{v1}} → {{v2}}", { v1: String(e.before.hash ?? "").slice(0, 8), v2: String(e.after.hash ?? "").slice(0, 8) }) : undefined}>{eventDetail(e)}</td>
                            {first ? null : <td><Actor e={e} /></td>}
                          </tr>))}</tbody>
                      </table>
                    ) : null}
                  </section>

                  <section className="av-panel">
                    <div className="av-panel__hd"><h2 className="av-panel__title">{t("影响范围")} <Count n={c.impacts?.length ?? 0} /></h2></div>
                    {c.impacts?.length ? <table className="av-table av-changes__table">
                      <thead><tr><th>{t("对象")}</th><th>{t("原因")}</th><th>{t("状态")}</th><th className="end" /></tr></thead>
                      <tbody>{(c.impacts ?? []).map((i) => {
                        const m = i.object_type === "metric_version" ? metricName(i.object_id) : null;
                        return (
                          <tr key={i.id}>
                            <td>{m ? m.name : <span className="av-mono">{i.object_type === "asset" ? <><Link to={`/catalog/assets/${i.object_id}`}>{assetName(i.object_id)}</Link>{assetFromPath(i.path)}</> : OBJECT[i.object_type] ?? i.object_type}</span>}</td>
                            <td className="av-caption av-changes__cell-wrap">{i.reason}</td>
                            <td>{m ? <Status value={m.status} /> : <Status value={i.level === "affected" ? "affected" : "unknown"} label={i.level === "affected" ? t("受影响") : t("可能受影响")} />}</td>
                            <td className="end">{m ? <Link className="av-btn av-btn--secondary av-btn--sm" to={`/catalog/metrics/${m.id}`}>{t("查看")}</Link> : null}</td>
                          </tr>);
                      })}</tbody>
                    </table> : <Empty compact text={t("没有影响口径、关联路径或历史回答")} />}
                  </section>
                  {c.cards ? <ImpactCards cards={c.cards} onReview={setReviewing} /> : null}
                </div>
                {selected ? (
                  <Drawer title={t("复核")} width={400} onClose={() => setReviewing(null)}>
                    <ReviewPanel key={selected.id} task={selected} />
                  </Drawer>
                ) : null}
              </>
            );
          }}
        </QueryState>}
      </div>
    </section>
  );
}

function assetFromPath(path: unknown[]): string {
  const last = path[path.length - 1] as { column?: string } | undefined;
  return last?.column ? `.${last.column}` : "";
}

function eventDetail(e: { kind: string; before: Record<string, unknown>; after: Record<string, unknown>; column?: string | null }): string {
  switch (e.kind) {
    case "column_type_changed": return `${String(e.before.data_type)} → ${String(e.after.data_type)}`;
    case "added": return KIND_LABEL[String(e.after.kind)] ?? String(e.after.kind ?? "");
    case "deleted": return KIND_LABEL[String(e.before.kind)] ?? String(e.before.kind ?? "");
    case "column_added": return String(e.after.data_type ?? "");
    case "column_removed": return String(e.before.data_type ?? "");
    case "column_comment_changed": case "comment_changed": return `${String(e.before.comment ?? t("（无）"))} → ${String(e.after.comment ?? t("（无）"))}`;
    case "renamed": case "rename_candidate": return `${String(e.before.name)} → ${String(e.after.name)}${e.after.basis ? `（${String(e.after.basis)}）` : ""}`;
    case "derivation_changed": case "upstream_broken": return String(e.after.reason ?? t("上游字段、表达式或条件变化"));
    case "definition_changed": return t("定义校验码已变化");
    case "identity_link_changed": return `${String(e.before.status ?? "—")} → ${String(e.after.status)}${e.after.reason ? `：${String(e.after.reason)}` : ""}`;
    default: return "";
  }
}

function ReviewPanel({ task }: { task: Task }) {
  const tz = useTimeZone();
  const me = useMe();
  const users = useUsers();
  const metrics = useMetrics();
  const [resolution, setResolution] = useState<"restored" | "new_version" | "retired">("restored");
  const [linked, setLinked] = useState("");
  const [note, setNote] = useState("");
  const [message, setMessage] = useMessage();
  const resolve = useAction(() => unwrap(api.POST("/api/review-tasks/{task_id}/resolve", {
    params: { path: { task_id: task.id } }, body: { resolution, note, linked_metric_version_id: linked || null } })),
  ["change-sets", "change-set", "metrics", "metric-version", "tasks", "dashboard", "dashboard-card", "card-changes"]);
  const assignee = users.data?.find((u) => u.id === task.assignee_id);
  const resolver = users.data?.find((u) => u.id === task.resolved_by);
  const mine = me.data?.id === task.assignee_id || me.data?.roles.includes("admin");
  const published = (metrics.data ?? []).flatMap((m) => m.versions.filter((v) => v.status === "published" && v.id !== task.target.id)
    .map((v) => ({ id: v.id, label: `${m.name} V${v.version_no}` })));
  const options = [
    { id: "restored" as const, title: t("恢复原定义"), meta: t("数据库已改回原定义并重新采集；校验码一致后恢复发布") },
    { id: "new_version" as const, title: t("发布新口径"), meta: t("改用另一个已发布的指标版本；原版本失效并保留") },
    { id: "retired" as const, title: t("停用指标"), meta: t("不提供替代口径") },
  ];
  return (
    <>
      <div className="av-inspector__hd">
        <div className="av-changes__review-top">
          <span className="av-section-label">{t("复核")} {task.id.slice(0, 8)}</span><Status value={task.status} />
        </div>
        <span className="av-changes__review-target">{String(task.target.metric_name ?? "")} V{String(task.target.version_no ?? "")} <Status value={String(task.target.status ?? "")} /></span>
        <span className="av-changes__review-owner">
          <span className="av-avatar av-changes__review-avatar">{assignee?.display_name.slice(0, 1)}</span>{assignee?.display_name} {t("· 指标负责人")}</span>
      </div>
      <div className="av-pane__body">
        <div className="av-inspector__bd av-changes__review-bd">
          {task.status === "open" ? (
            <>
              <fieldset className="av-changes__review-options">
                <legend className="av-sr">{t("处理结论")}</legend>
                {options.map((o) => (
                  <label key={o.id} className="av-option">
                    <input type="radio" name="resolution" checked={resolution === o.id} onChange={() => setResolution(o.id)} disabled={!mine} />
                    <span><span className="av-option__title">{o.title}</span><br /><span className="av-option__meta">{o.meta}</span></span>
                  </label>
                ))}
              </fieldset>
              {resolution === "new_version" ? (
                <label className="av-field"><span className="av-label">{t("承接的口径")}</span>
                  <Select label={t("承接的口径")} value={linked} onChange={setLinked}>
                    <option value="">{t("选择已发布的指标版本")}</option>
                    {published.map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}
                  </Select></label>
              ) : null}
              <label className="av-field"><span className="av-label">{t("理由（必填）")}</span>
                <textarea className="av-textarea" rows={3} value={note} disabled={!mine} onChange={(e) => setNote(e.target.value)} /></label>
              <Banner message={message} />
              <div className="av-actions">
                {!mine ? <span className="av-status av-status--warn">{t("只有负责人可以处理")}</span> : null}
                <button type="button" className="av-btn av-btn--primary av-btn--lg" disabled={!mine || !note || resolve.isPending}
                  onClick={() => resolve.mutate(undefined, { onSuccess: () => setMessage({ ok: true, text: t("已提交结论") }), onError: (e) => setMessage({ ok: false, text: errorText(e) }) })}>{t("提交结论")}</button>
              </div>
            </>
          ) : (
            <dl className="av-kv">
              <dt>{t("结论")}</dt><dd>{options.find((o) => o.id === task.resolution)?.title ?? task.resolution}</dd>
              <dt>{t("处理人")}</dt><dd>{resolver?.display_name}</dd>
              <dt>{t("时间")}</dt><dd className="av-mono">{formatTime(task.resolved_at, tz)}</dd>
              <dt>{t("理由")}</dt><dd>{task.note}</dd>
            </dl>
          )}
          <div className="av-changes__divider" />
          <ol className="av-steps">
            {task.resolved_at ? <li className="av-step is-ok"><span className="av-step__dot" /><span className="av-step__body"><span className="av-step__title">{t("{{name}} 提交结论", { name: resolver?.display_name })}</span><span className="av-step__meta">{formatTime(task.resolved_at, tz)}</span></span></li> : null}
            <li className="av-step is-blocked"><span className="av-step__dot" /><span className="av-step__body"><span className="av-step__title">{t("系统拦截问数，生成复核")}</span><span className="av-step__meta">{formatTime(task.created_at, tz)} · {task.status === "open" ? task.note : ""}</span></span></li>
          </ol>
        </div>
      </div>
    </>
  );
}
