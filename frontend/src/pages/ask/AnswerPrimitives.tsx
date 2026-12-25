// 问数与分析共享的结果展示原语（从 AskPage.tsx 解耦抽离）：
// 供 AskPage、AnswerResultSurface、DatasetSurface、MemberDrill、ResultExplorer、RunTurnView、DashboardDrawers、ChartGallery 共用。
import { Fragment, useMemo, useState } from "react";
import { Link } from "react-router";

import { useNumberStyle, useTimeZone, type Answer } from "../../api/hooks";
import { parseAnswerEvidence } from "../../components/AnswerActions";
import { headlineInsight } from "../../components/AnswerInsights";
import { MemberLabel } from "../../components/charts/MemberSelection";
import { Code, CommentDoc, Hint, Icon, Pill, Status, Tabs } from "../../components/ui";
import { formatClock, formatTime } from "../../format";
import { t } from "../../i18n";
import {
  cellText,
  changeTone,
  columnLabel,
  columnRole,
  dateRange,
  PERIOD_LABEL,
  planPeriodLabel,
  planQueries,
  sqlSections,
  TIME_GRAIN_LABEL,
  type AskIntent,
  type AskResult,
  type DerivedMetric,
  type PlanQuery,
} from "./presentation";
import { barRatio, barScales, columnTotals, isDimensionColumn } from "./tableFormat";
import "./answer-readout.css";

export const STEP_LABEL: Record<string, string> = {
  understand: t("理解"),
  clarify: t("追问"),
  govern: t("版本与权限"),
  explain: t("解释"),
};

/** 来源表更新时间：带时区的换算到业务时区；不带时区的是来源库的本地时间，原样显示（无法确定时区，不擅自换算）。 */
const HAS_ZONE = /(?:Z|[+-]\d{2}:?\d{2})$/;
function freshnessTime(at: string | null | undefined, tz: string): string {
  if (!at) return "";
  return HAS_ZONE.test(at) ? formatTime(at, tz) : at;
}

/** 每一步按它自己的结果着色：成功为绿，拦截或失败为红，追问、未执行、未知保持中性——不用最终答案代替步骤状态。 */
export function stepClass(s: Record<string, unknown>, a: { status: string }): string {
  switch (s.node) {
    case "understand":
      return s.result === "intent" ? "is-ok" : "";
    case "govern":
      return s.status === "answered"
        ? "is-ok"
        : s.status === "blocked" || s.status === "denied" || s.status === "error"
          ? "is-blocked"
          : "";
    case "explain":
      return a.status === "answered" ? "is-ok" : "";
    default:
      return "";
  }
}

/** 答案头部的意图标签：排序、时间分组、对比、占比（ADR 0005 / 0032）；问数与分析的取数答案共用。 */
export function AnswerIntentMeta({ a }: { a: Answer }) {
  const result = (a.result ?? {}) as AskResult;
  const intent = (a.intent ?? {}) as AskIntent;
  const share = intent.share_by ?? [];
  if (!intent.order && !intent.compare && !intent.time_grain && !share.length) return null;
  const mv = a.evidence?.metric_version as { metric_code?: string; metric_name?: string } | undefined;
  // 第一个度量列：有列契约时按角色找；旧答案按“期间列 + 分组列”之后的位置
  const firstMetric = result.column_roles
    ? result.columns?.find((c) => result.column_roles?.[c]?.role === "measure")
    : result.columns?.[(intent.group_by?.length ?? 0) + (intent.time_grain ? 1 : 0)];
  const firstCode = intent.metric_codes?.[0] ?? intent.metric_code;
  const evidenceMetricName = !mv?.metric_code || !firstCode || mv.metric_code === firstCode ? mv?.metric_name : undefined;
  const firstMetricName = firstMetric && firstMetric !== "value" ? firstMetric : evidenceMetricName ?? firstCode ?? t("指标");
  const comparisonRanges = [...new Set(planQueries(a).filter((q) => q.period === intent.compare && !q.share_base).map((q) => dateRange(q.range)))];
  // 占比维度不在结果列里（只筛选了一个成员）时，后端在 share_labels 里单独给出显示名
  const dimensionName = (name: string) => result.column_roles?.[name]?.label ?? result.share_labels?.[name] ?? name;
  const nonAdditive = (a.evidence?.share_non_additive as string[] | undefined) ?? [];
  return (
    <div className="av-answer-meta">
      {intent.order ? (
        <span className="av-tag">
          {intent.limit ? t("前 {{limit}} · ", { limit: intent.limit }) : ""}
          {t("按")} {firstMetricName} {intent.order === "asc" ? t("从低到高") : t("从高到低")}
        </span>
      ) : null}
      {intent.time_grain ? <span className="av-tag">{TIME_GRAIN_LABEL[intent.time_grain] ?? intent.time_grain}</span> : null}
      {intent.compare ? <span className="av-tag">{t("对比")} {PERIOD_LABEL[intent.compare] ?? intent.compare}</span> : null}
      {share.length ? <span className="av-tag">{t("占比：按 {{dims}}", { dims: share.map(dimensionName).join(t("、")) })}</span> : null}
      {intent.compare && comparisonRanges.length ? <span className="av-caption av-mono">{comparisonRanges.join(" · ")}</span> : null}
      {nonAdditive.length ? (
        <span className="av-caption">{t("{{metrics}} 跨成员不可加，各成员占比之和可能不等于 100%", { metrics: nonAdditive.join(t("、")) })}</span>
      ) : null}
    </div>
  );
}

export function AnswerReadout({ a }: { a: Answer }) {
  return (
    <>
      <AnswerValue a={a} />
      <AnswerBasis a={a} />
    </>
  );
}

/** 从已返回的数据生成标题；旧回答缺少结果契约时保留原始说明。 */
export function AnswerValue({ a }: { a: Answer }) {
  const style = useNumberStyle();
  const result = (a.result ?? {}) as AskResult;
  const intent = (a.intent ?? {}) as AskIntent;
  const columns = result.columns ?? [];
  const rows = result.rows;
  const first = rows?.[0];
  const reading = a.status === "answered" ? headlineInsight(result, style) : null;
  if (reading) {
    return (
      <p className="av-answer-readout">
        <span>{reading.label}</span>
        <strong>{reading.value}</strong>
      </p>
    );
  }
  if (a.status !== "answered" || !first || !columns.length) {
    return (
      <p className="av-doc__lead">
        {a.status === "answered" && rows?.length === 0 ? t("没有符合条件的数据") : a.message}
      </p>
    );
  }
  const firstMeasure = columns.find((col) => columnRole(result, col) === "measure");
  const preview = columns
    .map((col, index) => ({ col, index }))
    .filter(
      ({ col }) =>
        !firstMeasure ||
        rows.length <= 1 ||
        col === firstMeasure ||
        columnRole(result, col) === "time" ||
        columnRole(result, col) === "dimension",
    );
  return (
    <div className="av-answer-readout">
      {rows.length > 1 ? <span>{t("首行")}</span> : null}
      {preview.map(({ col, index }) => (
        <span key={index}>
          {columnLabel(result, col)}{" "}
          <strong>{cellText(result, col, first[index], (intent.group_by ?? []).includes(col), style)}</strong>
        </span>
      ))}
    </div>
  );
}

export function AnswerBasis({ a }: { a: Answer }) {
  const tz = useTimeZone();
  const [expanded, setExpanded] = useState(false);
  const result = (a.result ?? {}) as AskResult;
  const intent = (a.intent ?? {}) as AskIntent & {
    start_date?: string;
    end_date?: string;
    filters?: { dimension: string; values: string[] }[];
  };
  const mv = a.evidence?.metric_version as
    | { id?: string; metric_name?: string; metric_code?: string; version_no?: number }
    | undefined;
  const sources = (a.evidence?.sources ?? []) as { asset_id?: string; qualified: string }[];
  const metric = mv?.metric_name || mv?.metric_code;
  const metricLabel = metric && `${metric}${mv?.version_no != null ? ` V${mv.version_no}` : ""}`;
  const warning = a.evidence?.warning;
  const governed = a.steps?.some((step) => step.node === "govern" && step.status === "answered");
  const restrictedTables = ((a.evidence?.rls_applied ?? []) as { qualified?: string }[])
    .map((row) => row.qualified)
    .filter(Boolean);
  const maskedColumns = ((a.evidence?.pii_masking ?? []) as { column?: string }[])
    .map((mask) => mask.column)
    .filter(Boolean);
  const accessNotes = [
    a.status === "denied" && a.error_code === "permission" ? t("没有访问权限") : governed ? t("查询时通过来源权限检查") : "",
    restrictedTables.length ? `${t("行级权限")} · ${restrictedTables.join(t("、"))}` : "",
    maskedColumns.length ? `${t("脱敏列")} · ${maskedColumns.join(t("、"))}` : "",
  ].filter(Boolean);
  return (
    <>
      <div className="av-answer-basis">
        {metricLabel ? (
          <span>
            {t("口径")} ·{" "}
            {mv?.id ? <Link to={`/catalog/metrics?version_id=${encodeURIComponent(mv.id)}`}>{metricLabel}</Link> : metricLabel}
          </span>
        ) : null}
        {sources.length ? (
          <span>
            {t("来源")} ·{" "}
            {sources.map((source, i) => (
              <Fragment key={source.qualified}>
                {i ? t("、") : ""}
                {source.asset_id ? <Link to={`/catalog/assets/${source.asset_id}`}>{source.qualified}</Link> : source.qualified}
              </Fragment>
            ))}
          </span>
        ) : null}
        {intent.start_date ? <span>{dateRange([...new Set([intent.start_date, intent.end_date ?? intent.start_date])])}</span> : null}
        {intent.filters?.map((filter, i) => (
          <span key={i}>
            {filter.dimension} = {filter.values.join(t("、"))}
          </span>
        ))}
        {a.executed_at ? <span>{t("执行")} · {formatTime(a.executed_at, tz)}</span> : null}
        <span>{t("权限依据")} · {accessNotes.length ? accessNotes.join(" · ") : t("此回答未记录权限明细")}</span>
        {result.row_count != null ? <span>{t("{{count}} 行", { count: result.row_count })}</span> : null}
      </div>
      {result.truncated || (typeof warning === "string" && warning) ? (
        <span className="av-caption av-answer-warning" role="status">
          {typeof warning === "string" && warning ? warning : t("结果已截断，仅展示返回的数据")}
        </span>
      ) : null}
      <details className="av-disclosure av-doc__more av-answer-evidence" onToggle={(e) => setExpanded(e.currentTarget.open)}>
        <summary>{a.sql ? t("口径、来源与 SQL") : t("口径与来源")}</summary>
        {expanded ? (
          <div className="av-doc__evidence">
            <Evidence a={a} />
          </div>
        ) : null}
      </details>
    </>
  );
}

export function ResultTable({ result, dimensions }: { result: AskResult; dimensions: string[] }) {
  const style = useNumberStyle();
  const columns = result.columns ?? [];
  const [sort, setSort] = useState<{ index: number; desc: boolean } | null>(null);
  const rows = sortedRows(result.rows ?? [], sort);
  // 条件格式按返回行和量纲计算，排序不改变比例尺或合计。
  const format = useMemo(() => {
    const input = {
      columns,
      rows: result.rows ?? [],
      dimensions: dimensions.length,
      truncated: result.truncated,
      roles: Object.fromEntries(columns.map((c) => [c, columnRole(result, c)])),
      units: result.units,
      additive: Object.fromEntries(columns.map((c) => [c, result.units?.[c]?.additive === true])),
      timeAggregations: result.time_aggregations,
    };
    return { bars: barScales(input), totals: columnTotals(input) };
  }, [result, columns, dimensions.length]);
  return (
    <div
      className={`av-panel av-answer-result${rows.length > 20 ? " av-answer-result--scroll" : ""}`}
      role="region"
      aria-label={t("问数结果")}
      tabIndex={0}
    >
      <table className="av-table av-answer-table">
        <thead>
          <tr>
            {columns.map((column, index) => {
              const dimension = isDimensionColumn(columnRole(result, column), index, dimensions.length);
              const order = sort?.index === index ? (sort.desc ? "descending" : "ascending") : "none";
              return (
                <th
                  key={`${column}-${index}`}
                  scope="col"
                  aria-sort={order}
                  className={
                    dimension
                      ? "av-answer-table__dimension"
                      : `av-answer-table__number${format.bars[index] != null ? " has-scale" : ""}`
                  }
                >
                  <button
                    type="button"
                    className="av-answer-table__sort"
                    title={t("按此列排序")}
                    onClick={() => setSort(nextSort(sort, index, !dimension))}
                  >
                    <span className="av-answer-table__head">{columnLabel(result, column)}</span>
                    {order !== "none" ? <span aria-hidden="true">{order === "descending" ? "↓" : "↑"}</span> : null}
                  </button>
                  {dimension ? <CommentDoc doc={result.column_docs?.[column]} /> : null}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => (
            <tr key={index}>
              {columns.map((column, columnIndex) => {
                const dimension = isDimensionColumn(columnRole(result, column), columnIndex, dimensions.length);
                const value = row[columnIndex];
                const role = columnRole(result, column);
                const changing = !dimension && (role === "change" || role === "rate");
                const tone = changing ? changeTone(value, result.polarity?.[column]) : "";
                const ratio = barRatio(value, format.bars[columnIndex]);
                // 变化列在数字前加方向箭头（方向是事实，总是显示）；颜色只按期望方向，未知时不着色
                const sign = changing ? (Number(value) > 0 ? "▲" : Number(value) < 0 ? "▼" : "") : "";
                const label = cellText(result, column, value, dimension, style);
                return (
                  <td
                    key={columnIndex}
                    className={`${dimension ? "av-answer-table__dimension" : "av-answer-table__number"}${tone ? ` av-answer-change--${tone}` : ""}`}
                  >
                    {role === "dimension" ? (
                      <MemberLabel dimension={column} value={value}>
                        {label}
                      </MemberLabel>
                    ) : format.bars[columnIndex] != null ? (
                      <span className="av-answer-table__measure">
                        <span className="av-answer-table__value">{label}</span>
                        {ratio != null ? (
                          <span className="av-answer-table__track" aria-hidden="true">
                            <span className="av-answer-table__bar" style={{ width: `${ratio * 100}%` }} />
                          </span>
                        ) : null}
                      </span>
                    ) : (
                      <>
                        {sign ? (
                          <span className="av-answer-table__sign" aria-hidden="true">
                            {sign}
                          </span>
                        ) : null}
                        {label}
                      </>
                    )}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
        {format.totals ? (
          <tfoot>
            <tr>
              {columns.map((column, index) => {
                const total = format.totals!.values[index];
                const label = index === format.totals!.label;
                return (
                  <td
                    key={index}
                    className={
                      label || isDimensionColumn(columnRole(result, column), index, dimensions.length)
                        ? "av-answer-table__dimension"
                        : "av-answer-table__number"
                    }
                  >
                    {label ? (
                      t("合计")
                    ) : total != null ? (
                      <span className={format.bars[index] != null ? "av-answer-table__measure" : undefined}>
                        <span className="av-answer-table__value">{cellText(result, column, total, false, style)}</span>
                      </span>
                    ) : (
                      ""
                    )}
                  </td>
                );
              })}
            </tr>
          </tfoot>
        ) : null}
      </table>
    </div>
  );
}

/** 表头的排序循环：数值列先降序、维度列先升序；再点一次反向，第三次恢复原顺序。 */
function nextSort(sort: { index: number; desc: boolean } | null, index: number, firstDesc: boolean) {
  if (sort?.index !== index) return { index, desc: firstDesc };
  return sort.desc === firstDesc ? { index, desc: !firstDesc } : null;
}

/** 点表头排序：数值列按数值，其余按文字。 */
function sortedRows(rows: unknown[][], sort: { index: number; desc: boolean } | null): unknown[][] {
  if (!sort) return rows;
  const key = (v: unknown) =>
    v == null
      ? null
      : typeof v === "number"
        ? v
        : Number.isFinite(Number(v)) && String(v).trim() !== ""
          ? Number(v)
          : String(v);
  return [...rows].sort((a, b) => {
    const x = key(a[sort.index]);
    const y = key(b[sort.index]);
    if (x === null || y === null) return x === y ? 0 : x === null ? 1 : -1;
    const c = typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y));
    return sort.desc ? -c : c;
  });
}

/** 答案当前的依据状态：上游变化让所用口径待复核时标出来；历史数值保留，只是不再代表当前结构。 */
export function BasisState({ a }: { a: Answer }) {
  return a.recheck_status === "needs_recheck" ? <Pill tone="warn">{t("依据已受影响")}</Pill> : null;
}

export function Evidence({ a }: { a: Answer }) {
  const tz = useTimeZone();
  const [tab, setTab] = useState<"source" | "sql" | "steps">("source");
  const ev = a.evidence ?? {};
  const mv = ev.metric_version as
    | { metric_name?: string; version_no?: number; owner?: string; reviewed_by?: string; expression?: string; published_at?: string; status?: string }
    | undefined;
  const sources = (ev.sources as { asset_id?: string; qualified: string; kind: string; datasource: string; version_no?: number; is_test_adapter?: boolean }[] | undefined) ?? [];
  const lineage = (ev.lineage as { column: string; role: string; sources: { source: string; relation: string }[] }[] | undefined) ?? [];
  const limits = ev.limits as { query_timeout_seconds?: number; max_rows?: number } | undefined;
  const fresh = a.freshness as { tables?: Record<string, string | null>; last_collected_at?: string; note?: string };
  const queries = planQueries(a);
  const partiallyCompleted = !a.executed_at && queries.some((q) => q.status === "answered");
  const derived = (ev.derived as DerivedMetric[] | undefined) ?? [];
  const { vqrRefs, semanticCache } = parseAnswerEvidence(a);
  return (
    <>
      <div className="av-inspector__hd">
        <div className="av-evidence-hd__top">
          <span className="av-section-label">{t("依据")}</span>
        </div>
        <span className="av-evidence-hd__question">{a.question}</span>
      </div>
      <div className="av-evidence-tabs">
        <Tabs
          value={tab}
          onChange={setTab}
          options={[
            { value: "source", label: t("口径与来源") },
            { value: "sql", label: "SQL" },
            { value: "steps", label: t("步骤") },
          ]}
        />
      </div>
      <div className="av-inspector__bd">
        {tab === "source" ? (
          <>
            {mv ? (
              <div className="av-evidence-section">
                <span className="av-section-label">{t("口径")}</span>
                <div className="av-evidence-tags">
                  <span className="av-tag">
                    {mv.metric_name} V{mv.version_no}
                  </span>
                  <Status value={mv.status} />
                </div>
                <dl className="av-kv">
                  <dt>{t("负责人")}</dt>
                  <dd>{mv.owner}</dd>
                  <dt>{t("复核")}</dt>
                  <dd>{mv.reviewed_by ?? "—"}</dd>
                  <dt>{t("表达式")}</dt>
                  <dd className="av-mono">{mv.expression}</dd>
                  <dt>{t("发布于")}</dt>
                  <dd className="av-mono">{formatTime(mv.published_at, tz)}</dd>
                </dl>
              </div>
            ) : null}
            {derived.map((metric) => (
              <section
                key={metric.metric_code}
                className="av-evidence-section"
                aria-label={t("派生指标 {{metric_code}}", { metric_code: metric.metric_code })}
              >
                <span className="av-section-label">
                  {t("派生指标")} <span className="av-mono">{metric.metric_code}</span>
                </span>
                <code className="av-derived-formula">{metric.formula}</code>
                <span className="av-caption">{t("锁定的组成版本")}</span>
                <ul className="av-derived-components">
                  {metric.components.map((component) => (
                    <li key={`${component.metric_code}-${component.version_id}`}>
                      {component.metric_id ? (
                        <Link to={`/catalog/metrics/${component.metric_id}`}>
                          {component.metric_name} · V{component.version_no}
                        </Link>
                      ) : (
                        <span>
                          {component.metric_name} · V{component.version_no}
                        </span>
                      )}
                      {component.kind === "derived" ? <Pill>{t("派生")}</Pill> : null}
                      <span className="av-caption av-mono">{component.metric_code}</span>
                    </li>
                  ))}
                </ul>
              </section>
            ))}
            {lineage.length ? (
              <div className="av-evidence-section">
                <span className="av-section-label">{t("字段来源")}</span>
                {lineage
                  .filter((l) => l.role === "measure")
                  .map((l) => (
                    <div key={l.column} className="av-chain">
                      <div className="av-chain__item">
                        <span>{l.column.split(".").slice(-2).join(".")}</span>
                      </div>
                      {l.sources
                        .filter((s) => s.relation.startsWith("value"))
                        .map((s) => (
                          <Fragment key={s.source}>
                            <div className="av-chain__link" />
                            <div className="av-chain__item">
                              <span>{s.source.split(".").slice(-2).join(".")}</span>
                            </div>
                          </Fragment>
                        ))}
                    </div>
                  ))}
              </div>
            ) : null}
            {sources.length ? (
              <div className="av-evidence-section">
                <span className="av-section-label">
                  {t("读取的来源")} <Hint text={t("沿血缘与“同一张表”找到的全部来源；每个都需要业务域权限")} />
                </span>
                {sources.map((s) => (
                  <span key={s.qualified} className="av-chain__item av-evidence-source">
                    <span className="av-plat">{s.datasource}</span>
                    <span className="av-evidence-source__name">
                      {s.asset_id ? <Link to={`/catalog/assets/${s.asset_id}`}>{s.qualified}</Link> : s.qualified}
                    </span>
                    {s.version_no ? <span className="av-tag av-evidence-source__ver">v{s.version_no}</span> : null}
                  </span>
                ))}
              </div>
            ) : null}
            {vqrRefs.length ? (
              <div className="av-evidence-section">
                <span className="av-section-label">{t("参考标准查询")}</span>
                <div className="av-evidence-tags">
                  {vqrRefs.map((ref) => (
                    <Link key={ref.id} to={`/catalog/queries?id=${encodeURIComponent(ref.id)}`} className="av-pill av-pill--info">
                      <Icon name="check" small />
                      {ref.title}
                    </Link>
                  ))}
                </div>
              </div>
            ) : null}
            <dl className="av-kv">
              <dt>{t("执行")}</dt>
              <dd className="av-mono">
                {a.executed_at ? formatTime(a.executed_at, tz) : partiallyCompleted ? t("部分子查询已完成") : t("未执行")}
                {a.cache_hit ? (semanticCache?.hit ? t(" · 语义缓存") : t(" · 缓存")) : ""}
              </dd>
              <dt>{t("限制")}</dt>
              <dd>
                {limits
                  ? t("只读 · 超时 {{query_timeout_seconds}}s · ≤{{max_rows}} 行", {
                      query_timeout_seconds: limits.query_timeout_seconds,
                      max_rows: limits.max_rows,
                    })
                  : "—"}
              </dd>
              <dt>{t("元数据")}</dt>
              <dd className="av-mono">{fresh?.last_collected_at ? formatTime(fresh.last_collected_at, tz) : "—"}</dd>
              <dt>{t("数据")}</dt>
              <dd className="av-mono">
                {Object.entries(fresh?.tables ?? {})
                  .map(([table, at]) => `${table} ${freshnessTime(at, tz)}`)
                  .join(" · ") || "—"}
                {Object.values(fresh?.tables ?? {}).some((at) => at && !HAS_ZONE.test(at)) ? (
                  <span className="av-caption av-evidence-fresh-note">{t("表更新时间按来源库的本地时间显示")}</span>
                ) : null}
              </dd>
              <dt>{t("模型")}</dt>
              <dd>{String((ev.model as { adapter?: string })?.adapter ?? "") || "—"}</dd>
            </dl>
            {/* 固定的产品说明按界面语言显示；旧回答里存的是简体原文 */}
            <span className="av-caption">
              {ev.traceability
                ? t("可追溯 ≠ 可复现：保存了 SQL、口径与元数据版本，但不保存数据快照，历史答案不保证能按当时数据重算。")
                : t("可追溯 ≠ 可复现：不保存数据快照。")}
            </span>
          </>
        ) : null}
        {tab === "sql" ? (
          a.sql ? (
            <div className="av-sql-sections">
              {sqlSections(a.sql).map((section, index) => (
                <section key={index} className="av-sql-section">
                  {section.title ? <span className="av-section-label">{section.title}</span> : null}
                  <Code sql={section.sql} />
                </section>
              ))}
            </div>
          ) : (
            <span className="av-muted">
              {t("没有生成或执行 SQL")}
              {a.message ? `：${a.message}` : ""}
            </span>
          )
        ) : null}
        {tab === "steps" ? (
          <>
            {queries.length ? <QueryPlan queries={queries} /> : null}
            <ol className="av-steps">
              {(a.steps ?? []).map((s, i) => (
                <li key={i} className={`av-step ${stepClass(s, a)}`}>
                  <span className="av-step__dot" />
                  <span className="av-step__body">
                    <span className="av-step__title">
                      {STEP_LABEL[String(s.node)] ?? String(s.node)} {s.result ? `· ${String(s.result)}` : ""}
                      {s.status ? ` · ${String(s.status)}` : ""}
                    </span>
                    <span className="av-step__meta">
                      {Array.isArray(s.tool_calls) ? (s.tool_calls as { tool: string }[]).map((c) => c.tool).join(" → ") : ""}{" "}
                      {formatClock(String(s.at ?? ""), tz)}
                    </span>
                  </span>
                </li>
              ))}
            </ol>
          </>
        ) : null}
      </div>
    </>
  );
}

function QueryPlan({ queries }: { queries: PlanQuery[] }) {
  return (
    <section className="av-evidence-section" aria-label={t("执行计划")}>
      <span className="av-section-label">{t("执行计划 · {{count}} 个子查询", { count: queries.length })}</span>
      <ol className="av-query-plan">
        {queries.map((query, index) => (
          <li
            key={`${query.metric_code}-${query.period}-${query.share_base ? "base" : ""}-${index}`}
            className="av-query-plan__item"
          >
            <div className="av-query-plan__header">
              <span className="av-mono">{query.metric_code}</span>
              <span className="av-tag">{planPeriodLabel(query)}</span>
              <Status value={query.status} />
            </div>
            <div className="av-query-plan__meta">
              <span className="av-mono">{dateRange(query.range)}</span>
              <span>
                {query.cache_hit === true ? t("命中缓存") : query.cache_hit === false ? t("未命中缓存") : t("缓存状态未知")}
              </span>
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}
