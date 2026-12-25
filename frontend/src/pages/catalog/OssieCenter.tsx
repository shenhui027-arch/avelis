// 语义模型互通中心：统一收口 Apache Ossie 的按业务域导出与文件导入校验。
import { useMemo, useState } from "react";

import { errorText, useDomains, useMetrics } from "../../api/hooks";
import { DomainDot, Icon } from "../../components/ui";
import { t } from "../../i18n";
import { useRoles } from "../../layout/Shell";
import { Badge, Button, DataState, PageHeader, Panel, PanelBody, PanelHeader, Table, TBody, Td, Th, THead, Tr } from "../../ui";
import { OssieExportButton, OssieImportDrawer } from "./OssieInterchange";
import "./governance.css";

export function OssieCenter() {
  const domains = useDomains();
  const metrics = useMetrics();
  const roles = useRoles();
  const [importing, setImporting] = useState(false);
  const canImport = roles.has("steward") || roles.has("admin");

  const publishedByDomain = useMemo(() => {
    const counts = new Map<string, number>();
    for (const m of metrics.data ?? []) {
      if (m.domain_id && m.versions.some((v) => v.status === "published")) {
        counts.set(m.domain_id, (counts.get(m.domain_id) ?? 0) + 1);
      }
    }
    return counts;
  }, [metrics.data]);

  return (
    <div className="av-pane__body">
      <div className="av-gov-overview">
        <PageHeader
          title={t("语义模型互通")}
          meta={<span className="text-caption text-fg-tertiary">{t("按 Apache Ossie 规范导出已发布口径或校验导入为草稿")}</span>}
          actions={
            canImport ? (
              <Button variant="primary" size="sm" onClick={() => setImporting(true)}>
                <Icon name="upload" small />{t("导入 Ossie")}
              </Button>
            ) : null
          }
        />

        <Panel>
          <PanelHeader title={<span className="inline-flex items-center gap-2">{t("按业务域导出")} <Badge tone="neutral">{domains.data?.length ?? 0}</Badge></span>} />
          <PanelBody padding="none">
            <DataState
              status={domains.isPending ? "loading" : domains.isError ? "error" : "ready"}
              error={domains.error ? errorText(domains.error) : undefined}
              onRetry={() => domains.refetch()}
            >
              <Table variant="plain" density="compact">
                <THead>
                  <Tr>
                    <Th>{t("业务域")}</Th>
                    <Th>{t("编码")}</Th>
                    <Th>{t("说明")}</Th>
                    <Th numeric>{t("已发布指标")}</Th>
                    <Th className="text-right">{t("导出")}</Th>
                  </Tr>
                </THead>
                <TBody>
                  {(domains.data ?? []).map((d) => {
                    const publishedCount = publishedByDomain.get(d.id) ?? 0;
                    const exportDisabled = metrics.isSuccess && publishedCount === 0;
                    return (
                      <Tr key={d.id}>
                        <Td>
                          <span className="inline-flex items-center gap-1.5">
                            <DomainDot id={d.id} />
                            <span>{d.name}</span>
                          </span>
                        </Td>
                        <Td className="font-code text-mono text-fg-secondary">{d.code}</Td>
                        <Td className="text-caption text-fg-tertiary">{d.description || "—"}</Td>
                        <Td numeric>{metrics.isSuccess ? publishedCount : "—"}</Td>
                        <Td className="text-right">
                          {exportDisabled ? (
                            <span className="inline-flex" title={t("暂无可导出的已发布指标")}>
                              <Button
                                variant="secondary"
                                size="sm"
                                disabled
                                title={t("暂无可导出的已发布指标")}
                              >
                                <Icon name="download" small />{t("导出 Ossie")}
                              </Button>
                            </span>
                          ) : (
                            <OssieExportButton domainId={d.id} />
                          )}
                        </Td>
                      </Tr>
                    );
                  })}
                </TBody>
              </Table>
            </DataState>
            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line-subtle bg-raised px-4 py-3 text-caption text-fg-tertiary">
              <span>{t("支持 Apache Ossie 0.2.0.dev0 规范（YAML / JSON，≤ 5 MiB）：导出仅包含已发布口径；导入经结构、模型内部与目录三层校验后生成草稿，仍需复核发布。")}</span>
            </div>
          </PanelBody>
        </Panel>
      </div>
      {importing && canImport ? <OssieImportDrawer onClose={() => setImporting(false)} /> : null}
    </div>
  );
}
