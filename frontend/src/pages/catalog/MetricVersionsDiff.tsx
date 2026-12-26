// 指标口径版本对比（接入 GET /api/metrics/{id}/versions/diff，用 DiffCode 与结构化字段表展示）。
import { useState } from "react";

import { errorText, type Metric } from "../../api/hooks";
import { t } from "../../i18n";
import { Badge, DataState, DiffCode, Panel, PanelBody, PanelHeader, Select, Table, TBody, Td, Th, THead, Tr } from "../../ui";
import { useMetricVersionDiff } from "./governanceApi";

function fmtVal(v: unknown): string {
  if (v == null || v === "") return "—";
  if (Array.isArray(v)) return v.length ? v.join(" × ") : "—";
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}

export function MetricVersionsDiff({ metric, initial }: { metric: Metric; initial?: { from: string; to: string } }) {
  const sorted = [...metric.versions].sort((a, b) => b.version_no - a.version_no);
  const [toId, setToId] = useState(initial?.to ?? sorted[0]?.id ?? "");
  const [fromId, setFromId] = useState(initial?.from ?? sorted[1]?.id ?? "");

  const diff = useMetricVersionDiff(metric.id, fromId || undefined, toId || undefined, sorted.length >= 2);

  if (sorted.length < 2) {
    return (
      <Panel>
        <PanelHeader title={t("版本对比")} />
        <PanelBody>
          <span className="text-caption text-fg-tertiary">{t("当前只有 1 个版本，新建版本后可查看口径对比")}</span>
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
              options={sorted.map((v) => ({ value: v.id, label: `V${v.version_no}` }))}
            />
            <span className="text-caption text-fg-tertiary">→</span>
            <Select
              size="sm"
              aria-label={t("目标版本")}
              value={toId}
              onValueChange={setToId}
              options={sorted.map((v) => ({ value: v.id, label: `V${v.version_no}` }))}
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
            const changed = diff.data.fields.filter((f) => f.changed);
            const exprField = diff.data.fields.find((f) => f.field === "expression");
            return (
              <>
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone={diff.data.changed_fields.length ? "warn" : "ok"} variant="soft">
                    {diff.data.changed_fields.length
                      ? t("{{count}} 项字段变化", { count: diff.data.changed_fields.length })
                      : t("口径定义完全一致")}
                  </Badge>
                  {diff.data.dimensions.changed ? (
                    <Badge tone="accent" variant="soft">
                      {t("维度")} +{diff.data.dimensions.added.length} / -{diff.data.dimensions.removed.length} / ~{diff.data.dimensions.modified.length}
                    </Badge>
                  ) : null}
                  {diff.data.joins.changed ? (
                    <Badge tone="accent" variant="soft">
                      {t("关联")} +{diff.data.joins.added.length} / -{diff.data.joins.removed.length} / ~{diff.data.joins.modified.length}
                    </Badge>
                  ) : null}
                </div>

                {exprField?.changed ? (
                  <div className="flex flex-col gap-1.5">
                    <span className="text-caption-strong text-fg-secondary">{t("表达式对比")}</span>
                    <DiffCode before={fmtVal(exprField.before)} after={fmtVal(exprField.after)} />
                  </div>
                ) : null}

                {changed.length ? (
                  <Table density="compact">
                    <THead>
                      <Tr>
                        <Th>{t("属性")}</Th>
                        <Th>{t("变化前")}</Th>
                        <Th>{t("变化后")}</Th>
                      </Tr>
                    </THead>
                    <TBody>
                      {changed.map((f) => (
                        <Tr key={f.field}>
                          <Td className="text-fg-secondary">{f.label}</Td>
                          <Td className="font-code text-mono text-danger">{fmtVal(f.before)}</Td>
                          <Td className="font-code text-mono text-ok">{fmtVal(f.after)}</Td>
                        </Tr>
                      ))}
                    </TBody>
                  </Table>
                ) : null}
              </>
            );
          })() : null}
        </DataState>
      </PanelBody>
    </Panel>
  );
}
