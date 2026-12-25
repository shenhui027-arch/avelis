// 变更记录（留底，ADR 0008）：按数据源、对象、类型、时间、数据库用户筛选；导出 CSV / JSON（带哈希）；管理员核验哈希链。
import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router";

import { api, apiFetch, unwrap, type Schemas } from "../../api/client";
import { errorText, useDatasources, useTimeZone } from "../../api/hooks";
import { Banner, Count, DateInput, Hint, Icon, PageHeader, Pager, Pill, QueryState, Select, shortName, Status, Tile, type KitTone, useMessage } from "../../components/ui";
import { formatTime } from "../../format";
import { useMe, useRoles } from "../../layout/Shell";
import { Badge } from "../../ui";
import { useHistoryStatus } from "../catalog/governanceApi";
import { recordQuery, type RecordFilters } from "./recordFilters";
import { AssetPicker } from "../../components/AssetPicker";
import { t } from "../../i18n";

type Record = Schemas["ChangeRecordOut"];
type Verify = Schemas["HistoryVerifyOut"];

export const EVENT_LABEL: { [kind: string]: string } = {
  definition_changed: t("定义变化"), derivation_changed: t("字段推导变化"), upstream_broken: t("上游缺失"), column_added: t("新增列"),
  column_removed: t("删除列"), column_type_changed: t("类型变化"), column_rename_candidate: t("改名候选"), added: t("新增对象"),
  deleted: t("删除对象"), renamed: t("改名"), rename_candidate: t("改名候选"), grain_changed: t("粒度变化"),
  identity_link_changed: t("同一张表匹配变化"), external_ref_changed: t("外部地址变化"), comment_changed: t("注释变化"),
  column_comment_changed: t("列注释变化"), server_identity_changed: t("实例变化"),
};

const ATTRIBUTION: { [status: string]: [("ok" | "warn" | "danger" | "info" | ""), string] } = {
  matched: ["ok", ""], ambiguous: ["warn", t("多人，不确定")], unmatched: ["warn", t("未知")],
  unavailable: ["danger", t("未知 · 审计不可读")], unsupported: ["", t("未知 · 未接入审计")], not_applicable: ["", "—"],
};

const CAUSE: { [cause: string]: string } = { no_permission: t("未知 · 无权读审计"), not_enabled: t("未知 · 未开启审计") };

/** 变更事件的数据库用户：只有匹配上唯一用户时显示用户名，其余如实写“未知”并给出原因。 */
export function Actor({ e }: { e: { actor_db_user?: string | null; attribution_status?: string | null; attribution?: { [k: string]: unknown } } }) {
  const status = e.attribution_status ?? "unsupported";
  const reason = String(e.attribution?.reason ?? "");
  // 无需归因的事件不画状态圆点和占位符，若有原因说明仅渲染提示图标
  if (status === "not_applicable") return reason ? <Hint text={reason} /> : null;
  if (status === "matched") {
    return <span className="av-mono" title={reason}>{e.actor_db_user}</span>;
  }
  const cause = String(e.attribution?.cause ?? "");
  const [tone, base] = ATTRIBUTION[status] ?? ["", status];
  const label = status === "unavailable" && cause in CAUSE ? CAUSE[cause] : base;
  return (
    <span style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
      <span className={`av-status${tone ? ` av-status--${tone}` : ""}`}>{label}</span>{reason ? <Hint text={reason} /> : null}
    </span>
  );
}

const PAGE = 50;
const FILTER_KEYS: (keyof RecordFilters)[] = [
  "datasource_id", "asset_id", "column", "kind", "actor", "attribution_status", "since", "until",
];

export function ChangeRecords() {
  const tz = useTimeZone();
  const me = useMe();
  const sources = useDatasources();
  // 筛选条件双向同步到 URL 查询参数，保留 view=records 以便刷新或分享
  const [params, setParams] = useSearchParams();
  const latestParamsRef = useRef(params);
  latestParamsRef.current = params;
  const filters: RecordFilters = {
    datasource_id: params.get("datasource_id") ?? "",
    asset_id: params.get("asset_id") ?? "",
    column: params.get("column") ?? "",
    kind: params.get("kind") ?? "",
    actor: params.get("actor") ?? "",
    attribution_status: params.get("attribution_status") ?? "",
    since: params.get("since") ?? "",
    until: params.get("until") ?? "",
  };
  const [offset, setOffset] = useState(0);
  const [message, setMessage] = useMessage();
  const set = (k: keyof typeof filters) => (v: string) => {
    const next = new URLSearchParams(latestParamsRef.current);
    next.set("view", "records");
    if (v) next.set(k, v); else next.delete(k);
    if (k === "datasource_id") next.delete("asset_id");
    latestParamsRef.current = next;
    setParams(next, { replace: true });
    setOffset(0);
  };
  const hasFilters = FILTER_KEYS.some((k) => Boolean(filters[k]));
  const resetFilters = () => {
    const next = new URLSearchParams(latestParamsRef.current);
    for (const k of FILTER_KEYS) next.delete(k);
    next.set("view", "records");
    latestParamsRef.current = next;
    setParams(next, { replace: true });
    setOffset(0);
  };
  const { query, invalid } = recordQuery(filters, tz);
  const records = useQuery({
    queryKey: ["change-events", query, offset],
    placeholderData: (prev) => prev,
    queryFn: ({ signal }: { signal: AbortSignal }) => unwrap(api.GET("/api/change-events", { params: { query: { ...query, limit: PAGE, offset } }, signal })),
  });
  // 条目减少导致当前页越界为空时退回有效末页，避免范围倒挂或卡在空页
  useEffect(() => {
    if (!records.isSuccess || records.isPlaceholderData || offset === 0) return;
    if (!records.data.items.length || offset >= records.data.total) {
      const lastPage = records.data.total > 0 ? Math.floor((records.data.total - 1) / PAGE) * PAGE : 0;
      setOffset(lastPage);
    }
  }, [records.isSuccess, records.isPlaceholderData, records.data, offset]);
  const isAdmin = !!me.data?.roles.includes("admin");
  const roles = useRoles();
  const canSeeStatus = isAdmin || roles.has("steward");
  const historyStatus = useHistoryStatus(canSeeStatus);
  const [verify, setVerify] = useState<Verify | null>(null);
  const [busy, setBusy] = useState(false);

  const applyRecent7Days = () => {
    const d = new Date(Date.now() - 7 * 86_400_000);
    const iso = `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, "0")}-${String(d.getUTCDate()).padStart(2, "0")}`;
    set("since")(iso);
  };

  const download = async (format: "csv" | "json") => {
    setBusy(true);
    try {
      const q = new URLSearchParams({ ...query, format } as { [k: string]: string });
      const resp = await apiFetch(`/api/change-events/export?${q}`);
      const url = URL.createObjectURL(await resp.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = /filename="([^"]+)"/.exec(resp.headers.get("Content-Disposition") ?? "")?.[1] ?? `change-events.${format}`;
      link.click();
      URL.revokeObjectURL(url);
      setMessage({ ok: true, text: t("已导出 {{v1}} 条 · SHA-256 {{v2}}…", { v1: resp.headers.get("X-Avelis-Export-Rows"), v2: resp.headers.get("X-Avelis-Export-Sha256")?.slice(0, 16) }) });
    } catch (e) {
      setMessage({ ok: false, text: errorText(e) });
    } finally {
      setBusy(false);
    }
  };
  const runVerify = async () => {
    setBusy(true);
    try {
      setVerify(await unwrap(api.GET("/api/history/verify")));
    } catch (e) {
      setMessage({ ok: false, text: errorText(e) });
    } finally {
      setBusy(false);
    }
  };

  const data = records.data;
  return (
    <section className="av-pane" aria-label={t("变更记录")} style={{ gridColumn: "2 / -1" }}>
      <div className="av-pane__body">
        <div className="av-page">
          <PageHeader crumbs={{ back: { label: t("变更集"), to: "/changes" }, items: [t("变更记录")] }} title={<>{t("变更记录")} <Hint text={t("数据库结构与定义的每一次变化都留底：只追加、哈希链防篡改，默认保留 3 年。数据库用户来自数据库自己的 DDL 审计，匹配不上时如实写“未知”")} />
            {historyStatus.data ? (
              <Badge tone="ok" variant="soft">
                {t("哈希链")} · {historyStatus.data.chained_rows}
              </Badge>
            ) : null}
          </>}>
            <div className="av-actions">
              <button type="button" className="av-btn av-btn--secondary av-btn--sm" disabled={busy} onClick={() => download("csv")}><Icon name="download" />CSV</button>
              <button type="button" className="av-btn av-btn--secondary av-btn--sm" disabled={busy} onClick={() => download("json")}><Icon name="download" />JSON</button>
              {isAdmin ? <button type="button" className="av-btn av-btn--secondary av-btn--sm" disabled={busy} onClick={runVerify}>{t("核验")}</button> : null}
            </div>
          </PageHeader>
          <Banner message={message} />
          {invalid.length ? <Banner message={{ ok: false, text: t("所选日期在业务时区 {{tz}} 中不存在（整天被跳过），该日期条件未生效，请换一天", { tz }) }} /> : null}
          {verify ? <VerifyResult v={verify} tz={tz} /> : null}

          <div className="mb-2 flex flex-wrap items-center gap-1.5">
            <button type="button" className="av-btn av-btn--secondary av-btn--sm" onClick={applyRecent7Days}>{t("近 7 天")}</button>
            <button type="button" className="av-btn av-btn--secondary av-btn--sm" onClick={() => set("attribution_status")("ambiguous,unmatched,unavailable,unsupported")}>{t("归因未知")}</button>
            <button type="button" className="av-btn av-btn--secondary av-btn--sm" onClick={() => set("kind")("definition_changed,column_type_changed,column_removed")}>{t("结构变更")}</button>
          </div>
          <div className="av-filters" style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(150px, 1fr))", gap: 8 }}>
            <Select label={t("数据源")} value={filters.datasource_id} onChange={set("datasource_id")}>
              <option value="">{t("全部数据源")}</option>
              {(sources.data ?? []).map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
            </Select>
            <AssetPicker label={t("资产")} value={filters.asset_id} onChange={set("asset_id")} datasourceId={filters.datasource_id}
              clearLabel={t("全部资产")} short={shortName} />
            <input className="av-input" aria-label={t("字段")} placeholder={t("字段")} value={filters.column} onChange={(e) => set("column")(e.target.value.trim())} />
            <Select label={t("变更类型")} value={filters.kind} onChange={set("kind")}>
              <option value="">{t("全部类型")}</option>
              {Object.entries(EVENT_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </Select>
            <Select label={t("数据库用户")} value={filters.actor} onChange={set("actor")}>
              <option value="">{t("全部用户")}</option>
              {(data?.actors ?? []).map((a) => <option key={a} value={a}>{a}</option>)}
            </Select>
            <Select label={t("归因")} value={filters.attribution_status} onChange={set("attribution_status")}>
              <option value="">{t("全部归因")}</option>
              <option value="matched">{t("已确认用户")}</option>
              <option value="ambiguous,unmatched,unavailable,unsupported">{t("未知或不确定")}</option>
            </Select>
            <DateInput label={t("起始日期（业务时区）")} placeholder={t("起始日期")} value={filters.since} invalid={invalid.includes("since")} title={invalid.includes("since") ? t("{{tz}} 中没有这一天", { tz }) : undefined} onChange={set("since")} />
            <DateInput label={t("截止日期（不含，业务时区）")} placeholder={t("截止日期")} value={filters.until} invalid={invalid.includes("until")} title={invalid.includes("until") ? t("{{tz}} 中没有这一天", { tz }) : undefined} onChange={set("until")} />
            <button type="button" className="av-btn av-btn--ghost av-btn--sm" disabled={!hasFilters} onClick={resetFilters}>
              <Icon name="refresh" small />{t("重置筛选")}
            </button>
          </div>

          <section className="av-panel">
            <div className="av-panel__hd">
              <h2 className="av-panel__title">{t("记录")}{records.isSuccess ? <> <Count n={records.data.total} /></> : null}</h2>
              <Pager offset={offset} page={PAGE} total={data?.total} paging={records.isFetching} inline alwaysShow onChange={setOffset} />
            </div>
            {/* 变更记录面板接入 QueryState，统一处理加载骨架、报错重试与空态 */}
            <QueryState query={records} rows={6} compact isEmpty={(d) => !d.items.length} emptyText={t("没有符合条件的变更")}>
              {(d) => (
                <ol className="av-audit" aria-label={t("记录")}>{d.items.map((e: Record) => {
                  const [icon, tone] = recordLook(e.kind);
                  return (
                    <li key={e.id}>
                      <Tile icon={icon} tone={tone} />
                      <div className="av-audit__body">
                        <span className="av-audit__title av-mono" data-tip={`${e.datasource} · ${e.asset ?? ""}`}>{e.asset_id ? <Link to={`/catalog/assets/${e.asset_id}`}>{shortName(e.asset) || "—"}</Link> : shortName(e.asset) || "—"}{e.column ? `.${e.column}` : ""}</span>
                        {recordDetail(e) ? <span className="av-audit__desc" data-tip={e.kind === "definition_changed" ? t("定义校验码 {{v1}} → {{v2}}", { v1: String((e.before as { [k: string]: unknown }).hash ?? "").slice(0, 8), v2: String((e.after as { [k: string]: unknown }).hash ?? "").slice(0, 8) }) : undefined}>{recordDetail(e)}</span> : null}
                        <span className="av-audit__tags"><Pill>{EVENT_LABEL[e.kind] ?? e.kind}</Pill><Actor e={e} />
                          <Link className="av-tag" to={`/changes/${e.change_set_id}`} data-tip={t("链序号 {{v1}} · {{v2}}", { v1: e.chain_seq ?? "—", v2: e.row_hash ?? "" })}>{e.change_set_id.slice(0, 8)}</Link></span>
                      </div>
                      <span className="av-audit__time">{formatTime(e.detected_at, tz)}</span>
                    </li>);
                })}</ol>
              )}
            </QueryState>
          </section>
        </div>
      </div>
    </section>
  );
}

/** 审计流里每类变化的图标与语气：新增偏正向、删除偏警示、定义变化用数据流的赭石。 */
export function recordLook(kind: string): [string, KitTone] {
  if (kind === "added" || kind.endsWith("_added")) return ["plus", "ok"];
  if (kind === "deleted" || kind.endsWith("_removed") || kind === "upstream_broken") return ["trash", "danger"];
  if (kind.includes("comment")) return ["edit", "neutral"];
  if (kind.includes("renamed") || kind.includes("rename")) return ["arrow", "accent"];
  if (kind.includes("definition") || kind.includes("derivation") || kind.includes("type") || kind === "grain_changed") return ["change", "flow"];
  if (kind.includes("identity") || kind.includes("external")) return ["link", "accent"];
  return ["audit", "neutral"];
}

export function recordDetail(e: Record): string {
  const b = e.before as { [k: string]: unknown };
  const a = e.after as { [k: string]: unknown };
  switch (e.kind) {
    case "column_comment_changed": case "comment_changed": return `${String(b.comment ?? t("（无）"))} → ${String(a.comment ?? t("（无）"))}`;
    case "column_type_changed": return `${String(b.data_type)} → ${String(a.data_type)}`;
    case "column_added": return String(a.data_type ?? "");
    case "column_removed": return String(b.data_type ?? "");
    case "renamed": case "rename_candidate": return `${String(b.name)} → ${String(a.name)}`;
    case "definition_changed": return t("定义校验码已变化");
    default: return String(a.reason ?? "");
  }
}

const ISSUE: { [kind: string]: string } = {
  content_mismatch: t("内容被改"), link_broken: t("前后不相接"), gap_unregistered: t("记录缺失"), gap_mismatch: t("锚点不符"),
  unsealed: t("未封链"), duplicate_seq: t("序号重复"), mark_mismatch: t("状态列被改"), duplicate_marks: t("标记重复"),
  head_mismatch: t("链头不符"), head_missing: t("链头缺失"),
};

function VerifyResult({ v, tz }: { v: Verify; tz: string }) {
  return (
    <section className="av-panel">
      <div className="av-panel__hd">
        <h2 className="av-panel__title">{t("哈希链核验")} {v.ok ? <Pill tone="ok">{t("完整")}</Pill> : <Pill tone="danger">{t("发现 {{count}} 处问题", { count: v.issue_count })}</Pill>}</h2>
        <span className="av-caption av-mono">{formatTime(v.verified_at, tz)} · {t("{{count}} 行 · 链头", { count: v.checked_rows })} {String(v.head?.seq ?? "—")}:{String(v.head?.hash ?? "").slice(0, 12)} {t("· 清理锚点")} {v.anchors}</span>
      </div>
      {v.issues.length ? (
        <table className="av-table">
          <thead><tr><th>{t("序号")}</th><th>{t("表")}</th><th>{t("行")}</th><th>{t("问题")}</th><th>{t("说明")}</th></tr></thead>
          <tbody>{v.issues.map((i, n) => (
            <tr key={n}>
              <td className="av-mono">{i.seq ?? "—"}</td>
              <td className="av-mono">{i.table}</td>
              <td className="av-mono">{i.row_id?.slice(0, 12) ?? "—"}</td>
              <td><Status value="failed" label={ISSUE[i.kind] ?? i.kind} /></td>
              <td className="av-caption" style={{ whiteSpace: "normal" }}>{i.detail}</td>
            </tr>))}</tbody>
        </table>
      ) : null}
    </section>
  );
}
