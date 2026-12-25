// Governed interactive dataset exploration view (`OperationView`).
// Provides zero-hallucination client-side sorting, Top-N slicing, filtering, and derived column switching
// (占比 / 基期差额 / 排名) strictly over an authorized backend dataset with ProvenanceNote & CrossHighlight.

import { useMemo, useState } from "react";

import { useNumberStyle } from "../api/hooks";
import { Icon } from "../components/Icon";
import { t } from "../i18n";
import { formatValue, toNumber } from "../numbers";
import { cellText, columnLabel, columnRole, type AskResult } from "../pages/ask/presentation";
import { Badge, Button, Checkbox, Input, Notice, Select, Table, TBody, Td, Th, THead, Tr } from "../ui";
import { useCrossHighlight, useLinkedDataset } from "./linked";
import { ProvenanceNote, type ProvenanceBinding } from "./ProvenanceNote";
import { useFigureSelection } from "./selection";

export type DerivedMode = "none" | "share" | "baseline_diff" | "rank";

export interface OperationConfig {
  sort_by?: string;
  order?: "asc" | "desc";
  limit?: number;
  filter_column?: string;
  filter_values?: string[];
  derived_mode?: DerivedMode;
}

export interface OperationViewProps {
  nodeId: string;
  title?: string;
  subtitle?: string;
  datasetRef?: string;
  result?: AskResult;
  provenance?: ProvenanceBinding;
  operation?: OperationConfig;
  allowShare?: boolean;
  defaultMeasure?: string;
  defaultDimension?: string;
  runId?: string;
  answerId?: string;
  preview?: boolean;
  onOpenDataset?: (ref: string) => void;
}

export function OperationView({
  nodeId,
  title,
  subtitle,
  datasetRef,
  result,
  provenance,
  operation,
  allowShare = true,
  defaultMeasure,
  defaultDimension,
  runId,
  answerId,
  preview,
  onOpenDataset,
}: OperationViewProps) {
  const style = useNumberStyle();
  const columns = result?.columns ?? [];
  const rows = result?.rows ?? [];

  const measures = useMemo(
    () => columns.filter((c) => columnRole(result ?? {}, c) === "measure" || columnRole(result ?? {}, c) === "change"),
    [columns, result],
  );
  const dims = useMemo(
    () => columns.filter((c) => ["dimension", "time"].includes(columnRole(result ?? {}, c) ?? "")),
    [columns, result],
  );

  const initialSortCol =
    (operation?.sort_by && columns.includes(operation.sort_by) ? operation.sort_by : undefined) ??
    (defaultMeasure && columns.includes(defaultMeasure) ? defaultMeasure : undefined) ??
    measures[0] ??
    columns[0] ??
    "";

  const [sortCol, setSortCol] = useState<string>(initialSortCol);
  const [order, setOrder] = useState<"asc" | "desc">(operation?.order ?? "desc");
  const [topN, setTopN] = useState<number>(operation?.limit ?? 10);
  const [query, setQuery] = useState<string>("");
  const [derivedMode, setDerivedMode] = useState<DerivedMode>(
    operation?.derived_mode === "share" && !allowShare ? "none" : operation?.derived_mode ?? "none",
  );
  const [baselineRow, setBaselineRow] = useState<number>(0);

  const activeMeasure = useMemo(() => {
    if (measures.includes(sortCol)) return sortCol;
    if (defaultMeasure && measures.includes(defaultMeasure)) return defaultMeasure;
    return measures[0] ?? "";
  }, [measures, sortCol, defaultMeasure]);

  const measureIdx = activeMeasure ? columns.indexOf(activeMeasure) : -1;
  const sortIdx = sortCol ? columns.indexOf(sortCol) : -1;
  const dimIndices = useMemo(
    () =>
      defaultDimension && columns.includes(defaultDimension)
        ? [columns.indexOf(defaultDimension)]
        : dims.map((d) => columns.indexOf(d)).filter((i) => i >= 0),
    [columns, dims, defaultDimension],
  );

  const filterColIdx = operation?.filter_column ? columns.indexOf(operation.filter_column) : -1;
  const initialFilterSet = useMemo(
    () => (operation?.filter_values?.length ? new Set(operation.filter_values) : null),
    [operation?.filter_values],
  );

  const processed = useMemo(() => {
    const q = query.trim().toLocaleLowerCase();
    let indices = rows.map((_, i) => i);
    if (filterColIdx >= 0 && initialFilterSet) {
      indices = indices.filter((i) => initialFilterSet.has(String(rows[i]?.[filterColIdx] ?? "")));
    }
    if (q) {
      indices = indices.filter((i) =>
        rows[i].some((cell) => String(cell ?? "").toLocaleLowerCase().includes(q)),
      );
    }
    if (sortIdx >= 0) {
      const mult = order === "asc" ? 1 : -1;
      indices = [...indices].sort((a, b) => {
        const va = rows[a]?.[sortIdx];
        const vb = rows[b]?.[sortIdx];
        const na = toNumber(va);
        const nb = toNumber(vb);
        if (na !== null && nb !== null) return (na - nb) * mult;
        return String(va ?? "").localeCompare(String(vb ?? "")) * mult;
      });
    }
    const sliced = topN > 0 ? indices.slice(0, topN) : indices;

    // Denominator for share uses full authorized dataset sum when denominator_ok is true.
    let totalMeasure = 0;
    if (measureIdx >= 0) {
      for (const r of rows) {
        const n = toNumber(r[measureIdx]);
        if (n !== null) totalMeasure += n;
      }
    }
    const baseVal =
      measureIdx >= 0 && rows[baselineRow] ? toNumber(rows[baselineRow][measureIdx]) : null;

    return {
      totalMatched: indices.length,
      visibleIndices: sliced,
      totalMeasure,
      baseVal,
    };
  }, [rows, query, filterColIdx, initialFilterSet, sortIdx, order, topN, measureIdx, baselineRow]);

  const linked = useLinkedDataset(datasetRef, nodeId);
  const cross = useCrossHighlight();
  const choice = useFigureSelection(
    datasetRef && result
      ? {
          run_id: runId,
          answer_id: answerId,
          dataset_ref: datasetRef,
          component_id: nodeId,
          label: title ?? provenance?.title ?? t("派生探索"),
          order: processed.visibleIndices,
          formatItem: (rowIdx) =>
            rows[rowIdx] && dimIndices.length
              ? dimIndices.map((d) => String(rows[rowIdx][d] ?? "—")).join(" · ")
              : undefined,
        }
      : null,
  );

  if (!result || !columns.length) {
    return (
      <Notice tone="warn" title={title ?? t("派生探索")}>
        {t("数据不可用或无权访问")}
      </Notice>
    );
  }

  const canShare = allowShare && provenance?.denominator_ok !== false && !provenance?.truncated;
  const effectiveDerived: DerivedMode = derivedMode === "share" && !canShare ? "none" : derivedMode;
  const derivedOptions = [
    { value: "none", label: t("无派生列") },
    ...(canShare && measureIdx >= 0 ? [{ value: "share", label: t("占整体比例") }] : []),
    ...(measureIdx >= 0 && rows.length >= 2 ? [{ value: "baseline_diff", label: t("较基准行差额") }] : []),
    { value: "rank", label: t("当前排名") },
  ];

  const derivedHeading =
    effectiveDerived === "share"
      ? t("占比")
      : effectiveDerived === "baseline_diff"
        ? t("较基准差额")
        : effectiveDerived === "rank"
          ? t("排名")
          : "";

  const selectable = choice.enabled && !preview;

  return (
    <div
      className="av-genui-card"
      data-operation-view="true"
      data-linked={linked.datasetHighlighted ? "true" : undefined}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h4 className="m-0 text-title text-fg">{title ?? provenance?.title ?? t("派生探索")}</h4>
            <Badge tone="neutral" variant="soft" size="sm" numeric>
              {processed.visibleIndices.length} / {processed.totalMatched}
            </Badge>
          </div>
          {subtitle ? <p className="m-0 mt-0.5 text-caption text-fg-tertiary">{subtitle}</p> : null}
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {choice.indices.length > 0 ? (
            <Button size="xs" variant="ghost" onClick={choice.clear}>
              {t("清除")}
            </Button>
          ) : null}
          <Input
            size="sm"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={t("筛选行…")}
            wrapperClassName="w-36"
          />
        </div>
      </div>

      <div className="av-genui-op__toolbar">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="inline-flex items-center gap-1 text-caption text-fg-tertiary">
            <Icon name="sort" small />
            {t("排序")}
          </span>
          <Select
            size="sm"
            value={sortCol}
            onValueChange={setSortCol}
            options={columns.map((c) => ({ value: c, label: columnLabel(result, c) }))}
          />
          <Select
            size="sm"
            value={order}
            onValueChange={(v) => setOrder(v === "asc" ? "asc" : "desc")}
            options={[
              { value: "desc", label: t("从高到低") },
              { value: "asc", label: t("从低到高") },
            ]}
          />
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <span className="text-caption text-fg-tertiary">Top</span>
          <Select
            size="sm"
            value={String(topN)}
            onValueChange={(v) => setTopN(Number(v))}
            options={[
              { value: "5", label: "5" },
              { value: "10", label: "10" },
              { value: "20", label: "20" },
              { value: "50", label: "50" },
              { value: "0", label: t("全部") },
            ]}
          />
          <Select
            size="sm"
            value={effectiveDerived}
            onValueChange={(v) => setDerivedMode(v as DerivedMode)}
            options={derivedOptions}
          />
          {effectiveDerived === "baseline_diff" && rows.length >= 2 ? (
            <Select
              size="sm"
              value={String(baselineRow)}
              onValueChange={(v) => setBaselineRow(Number(v))}
              options={rows.slice(0, 30).map((r, i) => ({
                value: String(i),
                label: dimIndices.length ? dimIndices.map((d) => String(r[d] ?? "—")).join(" · ") : `#${i + 1}`,
              }))}
            />
          ) : null}
        </div>
      </div>

      <div className="av-genui-table-scroll avu-scroll">
        <Table density="compact" variant="plain" stickyHeader>
          <THead>
            <Tr>
              {selectable ? <Th width="36px" /> : null}
              {columns.map((c) => {
                const role = columnRole(result, c);
                const numeric = role !== "dimension" && role !== "time";
                return (
                  <Th key={c} numeric={numeric}>
                    {columnLabel(result, c)}
                  </Th>
                );
              })}
              {effectiveDerived !== "none" ? <Th numeric>{derivedHeading}</Th> : null}
            </Tr>
          </THead>
          <TBody onMouseLeave={linked.clearHover}>
            {processed.visibleIndices.map((rowIdx, position) => {
              const row = rows[rowIdx];
              const picked = choice.indices.includes(rowIdx);
              const dimVal = dimIndices.length === 1 ? String(row[dimIndices[0]] ?? "") : undefined;
              const isLinked =
                linked.rows.has(rowIdx) ||
                (dimVal !== undefined && (linked.members.has(dimVal) || cross.matchesEntity(dimVal)));

              let derivedCell = "—";
              if (effectiveDerived === "rank") {
                derivedCell = `#${position + 1}`;
              } else if (measureIdx >= 0) {
                const val = toNumber(row[measureIdx]);
                if (effectiveDerived === "share" && val !== null && Math.abs(processed.totalMeasure) > 1e-9) {
                  derivedCell = `${((val / processed.totalMeasure) * 100).toFixed(1)}%`;
                } else if (effectiveDerived === "baseline_diff" && val !== null && processed.baseVal !== null) {
                  const diff = val - processed.baseVal;
                  const unit = result.units?.[activeMeasure];
                  derivedCell = formatValue(diff, { ...unit, kind: "delta" }, style);
                }
              }

              return (
                <Tr
                  key={rowIdx}
                  interactive={selectable}
                  selected={picked}
                  className="av-genui-row"
                  data-figure-picked={picked ? "true" : undefined}
                  data-linked={isLinked ? "true" : undefined}
                  data-cross-highlighted={dimVal !== undefined && cross.matchesEntity(dimVal) ? "true" : undefined}
                  onMouseEnter={() => linked.hoverRow(rowIdx, dimVal)}
                  onClick={() => {
                    if (!selectable) return;
                    const exists = choice.indices.includes(rowIdx);
                    const next = exists ? choice.indices.filter((x) => x !== rowIdx) : [...choice.indices, rowIdx];
                    choice.setIndices(next);
                  }}
                >
                  {selectable ? (
                    <Td className="av-genui-row-select-cell">
                      <span className="av-genui-row-select-hit">
                        <Checkbox
                          size="sm"
                          checked={picked}
                          onCheckedChange={() => {
                            const exists = choice.indices.includes(rowIdx);
                            const next = exists
                              ? choice.indices.filter((x) => x !== rowIdx)
                              : [...choice.indices, rowIdx];
                            choice.setIndices(next);
                          }}
                        />
                      </span>
                    </Td>
                  ) : null}
                  {columns.map((c, j) => {
                    const role = columnRole(result, c);
                    const numeric = role !== "dimension" && role !== "time";
                    return (
                      <Td key={c} numeric={numeric} truncate>
                        {cellText(result, c, row[j], role === "dimension" || role === "time", style)}
                      </Td>
                    );
                  })}
                  {effectiveDerived !== "none" ? (
                    <Td numeric className="text-fg-secondary">
                      {derivedCell}
                    </Td>
                  ) : null}
                </Tr>
              );
            })}
          </TBody>
        </Table>
      </div>

      <ProvenanceNote provenance={provenance} onOpenDataset={onOpenDataset} />
    </div>
  );
}
