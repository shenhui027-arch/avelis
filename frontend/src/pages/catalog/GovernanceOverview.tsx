// 治理总览：五维健康度评分（元数据/血缘/语义/变更/安全）、业务域健康一览、Top 待修复队列。
import { useState } from "react";
import { Link } from "react-router";

import { errorText } from "../../api/hooks";
import { Icon } from "../../components/Icon";
import { DomainDot } from "../../components/ui";
import { t } from "../../i18n";
import {
  Badge, Button, DataState, KpiCard, PageHeader, Panel, PanelBody, PanelHeader,
  Select, StatusDot, Table, TBody, Td, Th, THead, Tr,
} from "../../ui";
import { useGovernanceOverview } from "./governanceApi";
import "./governance.css";

function fmtPct(value: number | null | undefined): string {
  return value == null ? "—" : `${value.toFixed(1)}%`;
}

function scoreTone(value: number | null | undefined): "ok" | "warn" | "danger" | "neutral" {
  if (value == null) return "neutral";
  if (value >= 85) return "ok";
  if (value >= 60) return "warn";
  return "danger";
}

const ISSUE_LABEL: Record<string, string> = {
  affected_metric: t("口径被拦截"),
  missing_column: t("字段已不存在"),
  definition_unparsed: t("定义未解析"),
  open_review_task: t("待处理复核"),
  unit_missing_metric: t("单位待补"),
  comment_gap: t("注释缺失"),
};

export function GovernanceOverview() {
  const [domainId, setDomainId] = useState("");
  const overview = useGovernanceOverview(domainId || undefined);

  return (
    <div className="av-pane__body">
      <div className="av-gov-overview">
        <PageHeader
          title={t("治理总览")}
          meta={
            <div className="flex items-center gap-2">
              <span className="text-caption text-fg-tertiary">{t("三层治理健康度与待修复清单")}</span>
            </div>
          }
          actions={
            <div className="flex items-center gap-2">
              {overview.data?.domains.length ? (
                <Select
                  size="sm"
                  aria-label={t("按业务域筛选")}
                  value={domainId || "__all__"}
                  onValueChange={(v) => setDomainId(v === "__all__" ? "" : v)}
                  options={[
                    { value: "__all__", label: t("全部业务域") },
                    ...overview.data.domains.map((d) => ({ value: d.id, label: d.name })),
                  ]}
                />
              ) : null}
              <Button variant="secondary" size="sm" onClick={() => overview.refetch()} disabled={overview.isFetching}>
                <Icon name="refresh" small />
                {t("刷新")}
              </Button>
            </div>
          }
        />

        <DataState
          status={overview.isPending ? "loading" : overview.isError ? "error" : "ready"}
          error={overview.error ? errorText(overview.error) : undefined}
          onRetry={() => overview.refetch()}
        >
          {overview.data ? (() => {
            const d = overview.data;
            const hs = d.health_score;
            const overallTone = scoreTone(hs.overall);
            return (
              <>
                <div className="av-gov-score-banner">
                  <div className="flex flex-col gap-1">
                    <span className="text-caption text-fg-tertiary">{t("综合治理健康度")}</span>
                    <div className="av-gov-score-main">
                      <span className="av-gov-score-value">{hs.overall == null ? "—" : hs.overall.toFixed(1)}</span>
                      <span className="text-caption text-fg-tertiary">/ 100</span>
                      <Badge tone={overallTone} variant="soft">
                        {hs.overall == null ? t("暂无数据") : overallTone === "ok" ? t("健康") : overallTone === "warn" ? t("待关注") : t("风险较高")}
                      </Badge>
                    </div>
                  </div>
                  <div className="flex flex-wrap items-center gap-4 text-caption">
                    <span className="inline-flex items-center gap-1.5 text-fg-secondary">
                      <StatusDot tone={scoreTone(hs.metadata)} />
                      {t("元数据")} <strong className="text-fg tabular-nums">{fmtPct(hs.metadata)}</strong>
                    </span>
                    <span className="inline-flex items-center gap-1.5 text-fg-secondary">
                      <StatusDot tone={scoreTone(hs.lineage)} />
                      {t("血缘")} <strong className="text-fg tabular-nums">{fmtPct(hs.lineage)}</strong>
                    </span>
                    <span className="inline-flex items-center gap-1.5 text-fg-secondary">
                      <StatusDot tone={scoreTone(hs.semantic)} />
                      {t("语义层")} <strong className="text-fg tabular-nums">{fmtPct(hs.semantic)}</strong>
                    </span>
                    <span className="inline-flex items-center gap-1.5 text-fg-secondary">
                      <StatusDot tone={scoreTone(hs.changes)} />
                      {t("变更复核")} <strong className="text-fg tabular-nums">{fmtPct(hs.changes)}</strong>
                    </span>
                    <span className="inline-flex items-center gap-1.5 text-fg-secondary">
                      <StatusDot tone={!hs.security ? "neutral" : "accent"} />
                      {t("敏感标记")} <strong className="text-fg tabular-nums">{fmtPct(hs.security)}</strong>
                    </span>
                  </div>
                </div>

                <div className="av-gov-kpi-grid">
                  <Link className="av-gov-kpi-link" to="/catalog/assets">
                    <KpiCard
                      title={t("注释覆盖率")}
                      value={fmtPct(d.metadata.comment_coverage_pct)}
                      footer={`${d.metadata.total_assets} ${t("资产")} · ${d.metadata.comment_gaps_count} ${t("处缺注释")}`}
                    />
                  </Link>
                  <Link className="av-gov-kpi-link" to="/catalog/health">
                    <KpiCard
                      title={t("血缘解析率")}
                      value={fmtPct(
                        d.lineage.parse_rate_pct
                          ?? (d.lineage.broken_links_count === 0 && d.lineage.unparsed_definitions === 0 ? 100 : null),
                      )}
                      footer={`${d.lineage.broken_links_count} ${t("处断链")} · ${d.lineage.unparsed_definitions} ${t("未解析")}`}
                    />
                  </Link>
                  <Link className="av-gov-kpi-link" to="/catalog/metrics">
                    <KpiCard
                      title={t("已发布指标")}
                      value={`${d.semantic.published_metrics} / ${d.semantic.total_metrics}`}
                      footer={`${d.semantic.affected_metrics} ${t("个指标最新版本被拦截")} · ${d.semantic.unit_missing_metrics} ${t("单位待补")}`}
                    />
                  </Link>
                  <Link className="av-gov-kpi-link" to="/changes?view=tasks">
                    <KpiCard
                      title={t("待处理复核")}
                      value={String(d.changes.open_review_tasks)}
                      footer={`${d.changes.open_change_sets} ${t("变更集")} · ${d.changes.affected_metric_versions} ${t("个版本被拦截")}`}
                    />
                  </Link>
                  <Link className="av-gov-kpi-link" to="/catalog/assets">
                    <KpiCard
                      title={t("脱敏与行级权限")}
                      value={String(d.security.tagged_columns)}
                      unit={t("列")}
                      footer={`PII ${d.security.pii_columns} · RLS ${d.security.active_rls_policies}`}
                    />
                  </Link>
                </div>

                <div className="av-gov-grid-2">
                  <Panel>
                    <PanelHeader
                      title={<span className="inline-flex items-center gap-2">{t("待修复问题清单")} <Badge tone={d.top_issues.some((i) => i.severity === "danger") ? "danger" : "neutral"}>{d.top_issues.length}</Badge></span>}
                      actions={
                        d.top_issues.some((i) => i.kind === "missing_column" || i.kind === "definition_unparsed") ? (
                          <Link className="text-caption text-accent-text hover:underline" to="/catalog/health">{t("血缘体检")}</Link>
                        ) : (
                          <span className="inline-flex items-center gap-3 text-caption">
                            <Link className="text-accent-text hover:underline" to="/catalog/metrics">{t("指标目录")}</Link>
                            <Link className="text-accent-text hover:underline" to="/catalog/assets">{t("资产目录")}</Link>
                          </span>
                        )
                      }
                    />
                    <PanelBody padding="none">
                      {d.top_issues.length ? d.top_issues.map((issue, idx) => {
                        const cleanTitle = issue.title.replace(/^default_catalog\./i, "");
                        const cleanDetail = issue.detail.replace(/default_catalog\./gi, "");
                        const isTablePath = issue.target_type === "asset"
                          || issue.kind === "comment_gap"
                          || issue.kind === "missing_column"
                          || issue.kind === "definition_unparsed"
                          || /^[a-zA-Z0-9_]+\.[a-zA-Z0-9_.]+$/.test(cleanTitle);
                        return (
                          <div key={`${issue.kind}-${issue.target_id ?? idx}`} className="av-gov-issue-row">
                            <div className="min-w-0 flex flex-col gap-0.5">
                              <div className="flex items-center gap-2 min-w-0">
                                <Badge tone={issue.severity === "danger" ? "danger" : issue.severity === "warn" ? "warn" : "neutral"} variant="soft">
                                  {ISSUE_LABEL[issue.kind] ?? issue.kind}
                                </Badge>
                                <span
                                  className={`truncate text-body-compact-strong text-fg${isTablePath ? " font-code text-mono" : ""}`}
                                  title={issue.title}
                                >
                                  {cleanTitle}
                                </span>
                              </div>
                              <span className="text-caption text-fg-tertiary truncate" title={issue.detail}>{cleanDetail}</span>
                            </div>
                            <Link className="av-btn av-btn--secondary av-btn--sm shrink-0" to={issue.action_href}>
                              {t("查看")}
                            </Link>
                          </div>
                        );
                      }) : (
                        <div className="p-6 text-center text-caption text-fg-tertiary">{t("当前范围没有待修复问题")}</div>
                      )}
                    </PanelBody>
                  </Panel>

                  <Panel>
                    <PanelHeader
                      title={<span className="inline-flex items-center gap-2">{t("业务域概览")} <Badge tone="neutral">{d.domains.length}</Badge></span>}
                      actions={<Link className="text-caption text-accent-text hover:underline" to="/catalog/domains">{t("全部")}</Link>}
                    />
                    <PanelBody padding="none">
                      <Table variant="plain" density="compact">
                        <THead>
                          <Tr>
                            <Th>{t("业务域")}</Th>
                            <Th numeric>{t("资产")}</Th>
                            <Th numeric>{t("指标")}</Th>
                            <Th className="text-right">{t("操作")}</Th>
                          </Tr>
                        </THead>
                        <TBody>
                          {d.domains.map((dom) => (
                            <Tr key={dom.id}>
                              <Td>
                                <span className="inline-flex items-center gap-1.5">
                                  <DomainDot id={dom.id} />
                                  <Link className="text-fg hover:text-accent-text" to={`/catalog/domains/${dom.id}`}>{dom.name}</Link>
                                </span>
                              </Td>
                              <Td numeric>{dom.asset_count}</Td>
                              <Td numeric>{dom.metric_count}</Td>
                              <Td className="text-right">
                                <Link className="text-caption text-accent-text hover:underline" to={`/lineage?domains=${dom.id}`}>{t("血缘")}</Link>
                              </Td>
                            </Tr>
                          ))}
                          {!d.domains.length ? (
                            <Tr><Td colSpan={4} className="text-center text-fg-tertiary">{t("暂无业务域")}</Td></Tr>
                          ) : null}
                        </TBody>
                      </Table>
                    </PanelBody>
                  </Panel>
                </div>
              </>
            );
          })() : null}
        </DataState>
      </div>
    </div>
  );
}
