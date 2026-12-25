// 语义模型互通中心：统一收口 Apache Ossie 的按业务域导出与文件导入校验。
import { useState } from "react";

import { errorText, useDomains } from "../../api/hooks";
import { DomainDot, Icon } from "../../components/ui";
import { t } from "../../i18n";
import { useRoles } from "../../layout/Shell";
import { Badge, Button, DataState, PageHeader, Panel, PanelBody, PanelHeader, Table, TBody, Td, Th, THead, Tr } from "../../ui";
import { OssieExportButton, OssieImportDrawer } from "./OssieInterchange";
import "./governance.css";

export function OssieCenter() {
  const domains = useDomains();
  const roles = useRoles();
  const [importing, setImporting] = useState(false);
  const canImport = roles.has("steward") || roles.has("admin");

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
          <PanelBody className="p-0">
            <DataState
              status={domains.isPending ? "loading" : domains.isError ? "error" : "ready"}
              error={domains.error ? errorText(domains.error) : undefined}
              onRetry={() => domains.refetch()}
            >
              <Table density="compact">
                <THead>
                  <Tr>
                    <Th>{t("业务域")}</Th>
                    <Th>{t("编码")}</Th>
                    <Th>{t("说明")}</Th>
                    <Th className="text-right">{t("导出")}</Th>
                  </Tr>
                </THead>
                <TBody>
                  {(domains.data ?? []).map((d) => (
                    <Tr key={d.id}>
                      <Td>
                        <span className="inline-flex items-center gap-1.5">
                          <DomainDot id={d.id} />
                          <span>{d.name}</span>
                        </span>
                      </Td>
                      <Td className="font-code text-mono text-fg-secondary">{d.code}</Td>
                      <Td className="text-caption text-fg-tertiary">{d.description || "—"}</Td>
                      <Td className="text-right">
                        <OssieExportButton domainId={d.id} />
                      </Td>
                    </Tr>
                  ))}
                </TBody>
              </Table>
            </DataState>
          </PanelBody>
        </Panel>
      </div>
      {importing && canImport ? <OssieImportDrawer onClose={() => setImporting(false)} /> : null}
    </div>
  );
}
