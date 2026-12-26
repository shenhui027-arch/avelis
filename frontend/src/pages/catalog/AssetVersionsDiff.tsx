// 资产版本 Schema 与视图 SQL 定义 Diff 视图（接入 GET /api/assets/{id}/versions/diff）。
import { useState } from "react";

import { errorText, type AssetDetail } from "../../api/hooks";
import { t } from "../../i18n";
import { Badge, DataState, DiffCode, Panel, PanelBody, PanelHeader, Select, Table, TBody, Td, Th, THead, Tr } from "../../ui";
import { useAssetVersionDiff } from "./governanceApi";

const FIELD_LABEL: Record<string, string> = {
  data_type: t("类型"),
  nullable: t("可为空"),
  is_key: t("主键"),
  comment: t("注释"),
};

export function AssetVersionsDiff({ asset, initial }: { asset: AssetDetail; initial?: { from: string; to: string } }) {
  const sorted = [...asset.versions].sort((a, b) => b.version_no - a.version_no);
  const [toId, setToId] = useState(initial?.to ?? sorted[0]?.id ?? "");
  const [fromId, setFromId] = useState(initial?.from ?? sorted[1]?.id ?? "");

  const diff = useAssetVersionDiff(asset.id, fromId || undefined, toId || undefined, sorted.length > 0);

  if (sorted.length < 2) {
    return (
      <Panel>
        <PanelHeader title={t("版本对比")} />
        <PanelBody>
          <span className="text-caption text-fg-tertiary">{t("当前只有 1 个版本，采集到变更后可查看结构对比")}</span>
        </PanelBody>
      </Panel>
    );
  }

  return (
    <Panel>
      <PanelHeader
        title={t("版本对比")}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Select
              size="sm"
              aria-label={t("基准版本")}
              value={fromId}
              onValueChange={setFromId}
              options={sorted.map((v) => ({ value: v.id, label: `v${v.version_no}` }))}
            />
            <span className="text-caption text-fg-tertiary">→</span>
            <Select
              size="sm"
              aria-label={t("目标版本")}
              value={toId}
              onValueChange={setToId}
              options={sorted.map((v) => ({ value: v.id, label: `v${v.version_no}` }))}
            />
          </div>
        }
      />
      <PanelBody className="flex flex-col gap-3">
        <DataState
          status={diff.isPending ? "loading" : diff.isError ? "error" : "ready"}
          error={diff.error ? errorText(diff.error) : undefined}
          onRetry={() => diff.refetch()}
        >
          {diff.data ? (() => {
            const s = diff.data.summary;
            const noChange = !s.added_count && !s.removed_count && !s.modified_count && !s.definition_changed && !s.table_comment_changed;
            return (
              <>
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone={s.added_count ? "ok" : "neutral"} variant="soft">+{s.added_count} {t("新增列")}</Badge>
                  <Badge tone={s.removed_count ? "danger" : "neutral"} variant="soft">-{s.removed_count} {t("删除列")}</Badge>
                  <Badge tone={s.modified_count ? "warn" : "neutral"} variant="soft">~{s.modified_count} {t("变更列")}</Badge>
                  {s.table_comment_changed ? <Badge tone="warn" variant="soft">{t("表注释变更")}</Badge> : null}
                  {s.definition_changed ? <Badge tone="accent" variant="soft">{t("视图定义变更")}</Badge> : null}
                  {noChange ? <span className="text-caption text-fg-tertiary">{t("两个版本结构一致")}</span> : null}
                </div>

                {s.table_comment_changed ? (
                  <div className="rounded-md border border-line-subtle bg-raised p-2.5 text-caption">
                    <span className="text-fg-tertiary">{t("表注释")}：</span>
                    <span className="text-danger line-through mr-2">{diff.data.table_comment.before || t("（无）")}</span>
                    <span className="text-ok">{diff.data.table_comment.after || t("（无）")}</span>
                  </div>
                ) : null}

                {(diff.data.columns.added.length || diff.data.columns.removed.length || diff.data.columns.modified.length) ? (
                  <Table density="compact">
                    <THead>
                      <Tr>
                        <Th>{t("字段")}</Th>
                        <Th>{t("变更")}</Th>
                        <Th>{t("变化前")}</Th>
                        <Th>{t("变化后")}</Th>
                      </Tr>
                    </THead>
                    <TBody>
                      {diff.data.columns.added.map((c) => (
                        <Tr key={`add-${c.name}`}>
                          <Td className="font-code text-mono">{c.name}</Td>
                          <Td><Badge tone="ok" variant="soft">{t("新增列")}</Badge></Td>
                          <Td className="text-fg-tertiary">—</Td>
                          <Td className="font-code text-mono">{c.data_type}</Td>
                        </Tr>
                      ))}
                      {diff.data.columns.removed.map((c) => (
                        <Tr key={`rem-${c.name}`}>
                          <Td className="font-code text-mono">{c.name}</Td>
                          <Td><Badge tone="danger" variant="soft">{t("删除列")}</Badge></Td>
                          <Td className="font-code text-mono">{c.data_type}</Td>
                          <Td className="text-fg-tertiary">—</Td>
                        </Tr>
                      ))}
                      {diff.data.columns.modified.flatMap((m) =>
                        m.changes.map((ch) => (
                          <Tr key={`mod-${m.name}-${ch.field}`}>
                            <Td className="font-code text-mono">{m.name}</Td>
                            <Td><Badge tone="warn" variant="soft">{FIELD_LABEL[ch.field] ?? ch.field}</Badge></Td>
                            <Td className="font-code text-mono text-danger">{String(ch.before ?? "—")}</Td>
                            <Td className="font-code text-mono text-ok">{String(ch.after ?? "—")}</Td>
                          </Tr>
                        )),
                      )}
                    </TBody>
                  </Table>
                ) : null}

                {diff.data.definition.changed ? (
                  <div className="flex flex-col gap-1.5">
                    <span className="text-caption-strong text-fg-secondary">{t("视图定义对比")}</span>
                    <DiffCode
                      before={diff.data.definition.from_sql ?? ""}
                      after={diff.data.definition.to_sql ?? ""}
                    />
                  </div>
                ) : null}
              </>
            );
          })() : null}
        </DataState>
      </PanelBody>
    </Panel>
  );
}
