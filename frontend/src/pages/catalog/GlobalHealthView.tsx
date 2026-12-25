// 全局血缘体检视图：直连无参 GET /api/lineage/health，汇总断链、未采集来源、定义未解析、待确认与低置信候选。
import { useMemo, useState } from "react";
import { Link } from "react-router";

import { errorText } from "../../api/hooks";
import { Icon } from "../../components/Icon";
import { t } from "../../i18n";
import {
  Badge, Button, DataState, EmptyState, FilterBar, PageHeader, Panel, PanelBody, PanelHeader,
  Segmented, Table, TBody, Td, Th, THead, Tr,
} from "../../ui";
import { findingText, SEVERITY_TONE } from "../lineage/HealthPanel";
import { useGlobalLineageHealth } from "./governanceApi";
import "./governance.css";

const CODE_LABEL: Record<string, string> = {
  missing_column: t("字段已不存在"),
  uncollected_source: t("来源未采集"),
  definition_unparsed: t("定义未解析"),
  pending_candidates: t("待确认候选"),
  low_confidence: t("低置信候选"),
};

type SeverityFilter = "all" | "danger" | "warn" | "info";

export function GlobalHealthView() {
  const health = useGlobalLineageHealth(true);
  const [severity, setSeverity] = useState<SeverityFilter>("all");
  const [codeFilter, setCodeFilter] = useState("");
  const [search, setSearch] = useState("");

  const rows = useMemo(() => {
    const q = search.trim().toLowerCase();
    return (health.data?.findings ?? []).filter((f) => {
      if (severity !== "all" && f.severity !== severity) return false;
      if (codeFilter && f.code !== codeFilter) return false;
      if (q && !f.subject.toLowerCase().includes(q) && !findingText(f).toLowerCase().includes(q)) return false;
      return true;
    });
  }, [health.data, severity, codeFilter, search]);

  const summary = health.data?.summary ?? {};
  const dangerCount = (health.data?.findings ?? []).filter((f) => f.severity === "danger").length;
  const warnCount = (health.data?.findings ?? []).filter((f) => f.severity === "warn").length;
  const infoCount = (health.data?.findings ?? []).filter((f) => f.severity === "info").length;

  return (
    <div className="av-pane__body">
      <div className="av-gov-overview">
        <PageHeader
          title={t("血缘体检")}
          meta={<span className="text-caption text-fg-tertiary">{t("全量扫描可见范围内的血缘断链、未解析定义与待确认候选")}</span>}
          actions={
            <div className="flex items-center gap-2">
              <Link className="av-btn av-btn--secondary av-btn--sm" to="/lineage">
                <Icon name="lineage" small />{t("血缘图")}
              </Link>
              <Button variant="secondary" size="sm" onClick={() => health.refetch()} disabled={health.isFetching}>
                <Icon name="refresh" small />{t("刷新")}
              </Button>
            </div>
          }
        />

        <DataState
          status={health.isPending ? "loading" : health.isError ? "error" : "ready"}
          error={health.error ? errorText(health.error) : undefined}
          onRetry={() => health.refetch()}
        >
          {health.data ? (
            health.data.findings.length === 0 ? (
              <Panel>
                <EmptyState
                  icon={<Icon name="success" className="text-ok" />}
                  title={t("没有发现问题")}
                  description={t("当前范围没有待修复问题")}
                />
              </Panel>
            ) : (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <Button variant={codeFilter === "" ? "subtle" : "ghost"} size="sm" onClick={() => setCodeFilter("")}>
                  {t("全部")} <Badge tone="neutral">{health.data.findings.length}</Badge>
                </Button>
                {Object.entries(summary).map(([code, count]) => (
                  <Button
                    key={code}
                    variant={codeFilter === code ? "subtle" : "ghost"}
                    size="sm"
                    onClick={() => setCodeFilter(codeFilter === code ? "" : code)}
                  >
                    {CODE_LABEL[code] ?? code} <Badge tone={code === "missing_column" ? "danger" : code === "definition_unparsed" || code === "uncollected_source" ? "warn" : "neutral"}>{count}</Badge>
                  </Button>
                ))}
                {health.data.truncated ? (
                  <Badge tone="warn" variant="soft">{t("只显示前 200 项")}</Badge>
                ) : null}
              </div>

              <FilterBar
                size="sm"
                search={{ value: search, onChange: setSearch, placeholder: t("搜索表、字段或说明") }}
              >
                <Segmented<SeverityFilter>
                  size="sm"
                  aria-label={t("严重级别")}
                  value={severity}
                  onValueChange={setSeverity}
                  options={[
                    { value: "all", label: t("全部") },
                    { value: "danger", label: `${t("严重")} (${dangerCount})` },
                    { value: "warn", label: `${t("警告")} (${warnCount})` },
                    { value: "info", label: `${t("提示")} (${infoCount})` },
                  ]}
                />
              </FilterBar>

              <Panel>
                <PanelHeader title={<span className="inline-flex items-center gap-2">{t("体检发现")} <Badge tone="neutral">{rows.length}</Badge></span>} />
                <PanelBody padding="none">
                  <Table variant="plain" density="compact">
                    <THead>
                      <Tr>
                        <Th>{t("类型")}</Th>
                        <Th>{t("对象")}</Th>
                        <Th>{t("说明")}</Th>
                        <Th className="text-right">{t("操作")}</Th>
                      </Tr>
                    </THead>
                    <TBody>
                      {rows.map((f, idx) => (
                        <Tr key={`${f.code}-${f.subject}-${idx}`}>
                          <Td>
                            <Badge tone={SEVERITY_TONE[f.severity] === "danger" ? "danger" : SEVERITY_TONE[f.severity] === "warn" ? "warn" : "neutral"} variant="soft">
                              {CODE_LABEL[f.code] ?? f.code}
                            </Badge>
                          </Td>
                          <Td className="font-code text-mono">{f.subject}</Td>
                          <Td className="text-caption text-fg-secondary">{findingText(f)}</Td>
                          <Td className="text-right">
                            <div className="inline-flex items-center gap-1.5">
                              {f.asset_id ? (
                                <>
                                  <Link className="av-btn av-btn--secondary av-btn--sm" to={`/lineage?asset=${f.asset_id}`}>
                                    {t("定位血缘")}
                                  </Link>
                                  <Link className="av-btn av-btn--ghost av-btn--sm" to={`/catalog/assets/${f.asset_id}`}>
                                    {t("资产")}
                                  </Link>
                                </>
                              ) : (
                                <Link className="av-btn av-btn--ghost av-btn--sm" to="/lineage/import">
                                  {t("导入记录")}
                                </Link>
                              )}
                            </div>
                          </Td>
                        </Tr>
                      ))}
                      {!rows.length ? (
                        <Tr><Td colSpan={4} className="py-8 text-center text-caption text-fg-tertiary">{t("没有发现问题")}</Td></Tr>
                      ) : null}
                    </TBody>
                  </Table>
                </PanelBody>
              </Panel>
            </>
            )
          ) : null}
        </DataState>
      </div>
    </div>
  );
}
