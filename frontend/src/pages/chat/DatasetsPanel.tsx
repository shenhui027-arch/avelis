// 右侧证据数据集列表（升级自 AnalysisPage Datasets）：
// - 简洁去重标题（剥离冗长重复日期，以紧凑标签展示维度/时间窗/粒度）
// - 与正文 D1/D2 SourceChip 双向悬停高亮 + 点击滚动定位并闪烁 1.2s
// - 每个数据集支持一键“引用到追问”以及展开后多行勾选（接入 src/genui/selection.ts useTableSelection）
// - SQL 与口径版本使用商业 SqlBlock 展示
import { useEffect, useMemo, useState } from "react";
import { useLocation } from "react-router";

import { errorText, useNumberStyle } from "../../api/hooks";
import type { ChartSpec } from "../../components/charts/chartOption";
import { Icon } from "../../components/Icon";
import { formatDatasetTitle, formatDimensionName, useCrossHighlight, useGenUiSelection, useTableSelection } from "../../genui";
import { t } from "../../i18n";
import { Badge, Button, Checkbox, EmptyState, Notice, SqlBlock, Tooltip, cn } from "../../ui";
import { ChartSpecSurface } from "../analysis/ChartSpecSurface";
import { datasetCell, datasetLabel, datasetNumeric, useOpenDataset } from "../analysis/DatasetView";
import { PERIOD_LABEL, TIME_GRAIN_LABEL, type AskResult } from "../ask/presentation";
import { downloadApiFile, type ChatRun } from "./chatApi";
import { evidenceHighlight, useEvidenceHighlight } from "./evidenceHighlight";

type Dataset = NonNullable<ChatRun["datasets"]>[number];

const KIND_BADGE: Record<string, { label: string; tone: "ok" | "accent" | "warn" }> = {
  governed: { label: t("受治理"), tone: "ok" },
  calc: { label: t("计算"), tone: "accent" },
  context: { label: t("上下文"), tone: "accent" },
  explore: { label: t("探索"), tone: "warn" },
  ungoverned: { label: t("未治理"), tone: "warn" },
};

const shortDate = (iso: string) => (iso ? `${Number(iso.slice(5, 7))}/${Number(iso.slice(8, 10))}` : "…");

/** 精简重复日期后缀并本地化维度名、去重“按 <维度>”，让右侧列表一眼分辨各数据集。 */
function conciseTitle(dataset: Dataset): string {
  return formatDatasetTitle(dataset.title, dataset as unknown as AskResult, { stripDateRange: true });
}

function SelectablePreviewTable({ runId, dataset }: { runId: string; dataset: Dataset }) {
  const style = useNumberStyle();
  const selection = useGenUiSelection();
  const cross = useCrossHighlight();
  const shownRows = useMemo(() => dataset.rows.slice(0, 12), [dataset.rows]);
  const order = useMemo(() => shownRows.map((_, i) => i), [shownRows]);
  const numCols = useMemo(
    () => dataset.columns.map((_, j) => datasetNumeric(dataset, j)),
    [dataset],
  );
  const firstDimCol = useMemo(
    () => dataset.columns.findIndex((c, j) => dataset.column_roles?.[c]?.role === "dimension" || !numCols[j]),
    [dataset, numCols],
  );

  const selectionId = `rows:${runId}:${dataset.ref}`;
  const currentEntry = selection.selections.find((s) => s.id === selectionId);
  const selectedRows = currentEntry?.rows ?? [];

  const commitRows = (rows: number[]) => {
    if (!selection.enabled) return;
    if (rows.length === 0) {
      selection.removeSelection(selectionId);
      return;
    }
    const sorted = [...new Set(rows)].sort((a, b) => a - b);
    selection.replaceSelection(selectionId, {
      id: selectionId,
      run_id: runId,
      dataset_ref: dataset.ref,
      component_id: `evidence-table-${dataset.ref}`,
      kind: "rows",
      rows: sorted,
      label: `${dataset.ref} ${conciseTitle(dataset)}`,
      detail: t("已选 {{count}} 行", { count: sorted.length }),
    });
  };

  const clearRows = () => selection.removeSelection(selectionId);

  const tableSel = useTableSelection({
    enabled: selection.enabled,
    order,
    selected: selectedRows,
    whole: false,
    onCommit: commitRows,
    onClear: clearRows,
  });

  const activeSet = new Set(tableSel.preview ?? selectedRows);

  return (
    <div className="overflow-x-auto rounded-md border border-line-subtle bg-surface">
      <table
        className="av-dataset__table w-full border-collapse text-left text-caption"
        onKeyDown={tableSel.onKeyDown}
      >
        <thead>
          <tr className="border-b border-line-subtle bg-raised/60">
            {selection.enabled ? (
              <th className="w-8 px-2 py-1.5">
                <Checkbox
                  size="sm"
                  aria-label={t("全选当前预览行")}
                  checked={order.length > 0 && selectedRows.length === order.length}
                  indeterminate={selectedRows.length > 0 && selectedRows.length < order.length}
                  onCheckedChange={(checked) => {
                    if (checked) commitRows(order);
                    else clearRows();
                  }}
                />
              </th>
            ) : null}
            {dataset.columns.map((c, j) => (
              <th
                key={c}
                className={cn(
                  "whitespace-nowrap px-2.5 py-1.5 font-medium text-fg-secondary",
                  numCols[j] && "text-right",
                )}
              >
                {datasetLabel(dataset, c)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {shownRows.map((row, i) => {
            const picked = activeSet.has(i);
            const rowEntity = firstDimCol >= 0 && row[firstDimCol] != null ? String(row[firstDimCol]) : null;
            const crossMatched = Boolean(rowEntity && cross.matchesEntity(rowEntity));
            return (
              <tr
                key={i}
                tabIndex={selection.enabled ? 0 : undefined}
                data-selected={picked || undefined}
                onMouseDown={(e) => tableSel.onRowMouseDown(i, e)}
                onMouseEnter={() => {
                  tableSel.onRowMouseEnter(i);
                  if (rowEntity) cross.setActiveEntity(rowEntity, dataset.ref);
                }}
                onMouseLeave={() => {
                  if (rowEntity) cross.clearHighlight();
                }}
                onClick={(e) => {
                  if (!selection.enabled) return;
                  if ((e.target as HTMLElement).closest("button,a,input,[role=checkbox]")) return;
                  tableSel.choose(i, e.shiftKey);
                }}
                className={cn(
                  "border-b border-line-subtle/60 last:border-b-0 transition-colors",
                  selection.enabled && "cursor-pointer hover:bg-raised/60",
                  picked && "bg-accent-subtle/60",
                  !picked && crossMatched && "bg-accent-subtle/35",
                )}
              >
                {selection.enabled ? (
                  <td className="px-2 py-1.5">
                    <Checkbox
                      size="sm"
                      checked={picked}
                      aria-label={t("选择第 {{n}} 行", { n: i + 1 })}
                      onCheckedChange={() => tableSel.choose(i, false)}
                    />
                  </td>
                ) : null}
                {row.map((v, j) => (
                  <td
                    key={j}
                    className={cn(
                      "whitespace-nowrap px-2.5 py-1.5 font-code tabular-nums text-fg",
                      numCols[j] && "text-right",
                    )}
                  >
                    {datasetCell(dataset, dataset.columns[j], v, style)}
                  </td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export interface DatasetsPanelProps {
  run: ChatRun;
  onOpenFullDataset?: (refId: string) => void;
}

export function DatasetsPanel({ run, onOpenFullDataset }: DatasetsPanelProps) {
  const { hash } = useLocation();
  const main = useOpenDataset();
  const selection = useGenUiSelection();
  const cross = useCrossHighlight();
  const { hovered, flash } = useEvidenceHighlight();

  const [openRefs, setOpenRefs] = useState<Set<string>>(() => new Set());
  const [error, setError] = useState<string | null>(null);

  const datasets = run.datasets ?? [];

  // 响应 URL hash（旧链接兼容）
  useEffect(() => {
    const ref = decodeURIComponent(hash).replace("#dataset-", "");
    if (!ref || ref === hash) return;
    setOpenRefs((prev) => new Set(prev).add(ref));
    requestAnimationFrame(() => document.getElementById(`dataset-${ref}`)?.scrollIntoView({ block: "nearest", behavior: "smooth" }));
  }, [hash, datasets.length]);

  // 响应 SourceChip 点击联动：自动展开、滚动定位并闪烁 1.2s
  useEffect(() => {
    if (!flash || flash.runId !== run.id) return;
    setOpenRefs((prev) => new Set(prev).add(flash.ref));
    requestAnimationFrame(() => {
      document.getElementById(`dataset-${flash.ref}`)?.scrollIntoView({ block: "nearest", behavior: "smooth" });
    });
  }, [flash, run.id]);

  const toggleOpen = (ref: string) => {
    setOpenRefs((prev) => {
      const next = new Set(prev);
      if (next.has(ref)) next.delete(ref);
      else next.add(ref);
      return next;
    });
  };

  if (!datasets.length) {
    return (
      <EmptyState
        size="sm"
        icon={<Icon name="db" />}
        title={t("暂无证据数据集")}
        description={t("分析过程中查询与计算的数据集会实时显示在这里")}
      />
    );
  }

  return (
    <div className="flex flex-col gap-2">
      {error ? <Notice tone="danger" onDismiss={() => setError(null)}>{error}</Notice> : null}

      {datasets.map((d) => {
        const badge = KIND_BADGE[d.kind] ?? { label: d.kind, tone: "accent" as const };
        const isOpen = openRefs.has(d.ref);
        const isHovered = (hovered?.runId === run.id && hovered.ref === d.ref) || cross.matchesDataset(d.ref);
        const isFlashing = flash?.runId === run.id && flash.ref === d.ref;

        const dims = Object.entries(d.column_roles ?? {})
          .filter(([, r]) => r.role === "dimension")
          .map(([col, r]) => formatDimensionName(col, r.label))
          .filter((name): name is string => Boolean(name))
          .filter((name, idx, arr) => arr.indexOf(name) === idx)
          .slice(0, 2);
        const winMeta = (d as { window?: { start?: string; end?: string } | null }).window;
        const winText =
          winMeta?.start && winMeta?.end
            ? winMeta.start === winMeta.end
              ? shortDate(winMeta.start)
              : `${shortDate(winMeta.start)}~${shortDate(winMeta.end)}`
            : "";
        const cmpRaw = (d as { compare?: string | null }).compare;
        const cmpText = cmpRaw ? PERIOD_LABEL[cmpRaw] ?? cmpRaw : "";
        const grainRaw = d.time_grain;
        const metaTags = [
          dims.length ? t("按 {{dims}}", { dims: dims.join("·") }) : "",
          winText,
          grainRaw ? TIME_GRAIN_LABEL[grainRaw] ?? grainRaw : "",
          cmpText,
        ].filter(Boolean);

        const shortTitle = conciseTitle(d);

        return (
          <section
            key={d.ref}
            id={`dataset-${d.ref}`}
            onMouseEnter={() => {
              evidenceHighlight.hover(run.id, d.ref);
              cross.setActiveDataset(d.ref);
            }}
            onMouseLeave={() => {
              evidenceHighlight.hover(run.id, null);
              cross.setActiveDataset(null);
            }}
            className={cn(
              "av-dataset rounded-lg border bg-surface transition-colors",
              isFlashing
                ? "chat-evidence-flash border-accent"
                : isHovered
                  ? "border-accent/60 bg-active/40"
                  : "border-line-subtle",
            )}
          >
            <div className="flex items-start gap-2 p-2.5">
              <button
                type="button"
                aria-expanded={isOpen}
                onClick={() => toggleOpen(d.ref)}
                className="avu-reset av-dataset__hd flex min-w-0 flex-1 cursor-pointer items-start gap-2 text-left"
              >
                <span
                  className={cn(
                    "mt-0.5 inline-flex h-5 min-w-7 shrink-0 items-center justify-center rounded-sm px-1.5 font-code text-mono-micro tabular-nums",
                    isHovered || isFlashing
                      ? "bg-accent-solid text-on-accent"
                      : "bg-accent-subtle text-accent-text",
                  )}
                >
                  {d.ref}
                </span>
                <span className="flex min-w-0 flex-1 flex-col gap-1">
                  <span className="line-clamp-2 text-body-compact-strong text-fg" title={d.title}>
                    {shortTitle}
                  </span>
                  <span className="flex flex-wrap items-center gap-1 text-micro text-fg-tertiary">
                    <Badge tone={badge.tone} size="sm">{badge.label}</Badge>
                    {metaTags.map((tag) => (
                      <span key={tag} className="rounded-xs bg-raised px-1.5 py-0.5">
                        {tag}
                      </span>
                    ))}
                  </span>
                </span>
              </button>

              <div className="flex shrink-0 items-center gap-1">
                {selection.enabled && !d.restricted ? (
                  <Tooltip content={t("引用该数据集到追问")}>
                    <button
                      type="button"
                      aria-label={t("引用该数据集到追问")}
                      onClick={() =>
                        selection.addSelection({
                          id: `dataset:${run.id}:${d.ref}`,
                          run_id: run.id,
                          dataset_ref: d.ref,
                          kind: "dataset",
                          label: `${d.ref} ${shortTitle}`,
                          detail: t("{{count}} 行", { count: d.row_count }),
                        })
                      }
                      className="avu-reset inline-flex h-6 w-6 cursor-pointer items-center justify-center rounded-sm text-fg-tertiary transition-colors hover:bg-raised hover:text-accent-text"
                    >
                      <Icon name="source" small />
                    </button>
                  </Tooltip>
                ) : null}
                <button
                  type="button"
                  aria-label={isOpen ? t("收起") : t("展开")}
                  onClick={() => toggleOpen(d.ref)}
                  className="avu-reset inline-flex h-6 w-6 cursor-pointer items-center justify-center rounded-sm text-fg-tertiary hover:bg-raised hover:text-fg"
                >
                  <Icon name="chevronRight" small className={cn("transition-transform", isOpen && "rotate-90")} />
                </button>
              </div>
            </div>

            {isOpen ? (
              <div className="flex flex-col gap-2.5 border-t border-line-subtle px-2.5 py-2.5">
                {d.restricted ? (
                  <p className="m-0 text-caption text-fg-tertiary">{t("你已没有该数据的访问权限")}</p>
                ) : (
                  <>
                    {d.charts?.length ? (
                      <ChartSpecSurface
                        charts={d.charts as ChartSpec[]}
                        title={shortTitle}
                        surfaceId={`evidence-${run.id}-${d.ref}`}
                      />
                    ) : null}

                    <SelectablePreviewTable runId={run.id} dataset={d} />

                    <div className="av-dataset__ft flex flex-wrap items-center justify-between gap-2 text-caption text-fg-tertiary">
                      <span className="tabular-nums">
                        {t("{{count}} 行", { count: d.row_count })}
                        {d.inputs?.length ? t(" · 输入 {{v1}}", { v1: d.inputs.join(t("、")) }) : ""}
                      </span>
                      <div className="flex items-center gap-1">
                        <Button
                          size="xs"
                          variant="secondary"
                          onClick={() => (onOpenFullDataset ? onOpenFullDataset(d.ref) : main.open(d.ref))}
                        >
                          <Icon name="expand" small />
                          {t("展开")}
                        </Button>
                        <Button
                          size="xs"
                          variant="ghost"
                          onClick={() =>
                            downloadApiFile(
                              `/api/analysis/runs/${encodeURIComponent(run.id)}/datasets/${d.seq}/csv`,
                              `analysis-${run.id}-${d.ref}.csv`,
                            ).catch((e) => setError(errorText(e)))
                          }
                        >
                          <Icon name="download" small />
                          CSV
                        </Button>
                      </div>
                    </div>

                    {d.sql ? (
                      <details className="rounded-md border border-line-subtle bg-raised/40 px-2.5 py-1.5">
                        <summary className="cursor-pointer text-caption-strong text-fg-secondary">
                          {t("SQL 与口径版本")}
                        </summary>
                        <div className="mt-2">
                          <SqlBlock sql={d.sql} bare maxHeight={200} />
                        </div>
                      </details>
                    ) : null}
                  </>
                )}
              </div>
            ) : null}
          </section>
        );
      })}
    </div>
  );
}
