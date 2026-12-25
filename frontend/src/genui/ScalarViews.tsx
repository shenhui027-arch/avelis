// Governed scalar & structured BI views (`StatGrid`, `KeyValue`, `ProgressList`, `Timeline`).
// All numeric values strictly originate from authorized backend datasets (zero model-typed business numbers).

import { useNumberStyle } from "../api/hooks";
import { CountUp } from "../components/Motion";
import { t } from "../i18n";
import { toNumber } from "../numbers";
import { cellText, columnLabel, columnRole, type AskResult } from "../pages/ask/presentation";
import { Badge, Notice } from "../ui";
import { useCrossHighlight, useLinkedDataset } from "./linked";
import { ProvenanceNote, type ProvenanceBinding } from "./ProvenanceNote";
import { figureTarget, useFigureSelection } from "./selection";

export interface GovernedScalarProps {
  nodeId: string;
  title?: string;
  subtitle?: string;
  datasetRef?: string;
  result?: AskResult;
  provenance?: ProvenanceBinding;
  columnsFilter?: string[];
  rowIndex?: number;
  dimension?: string;
  measure?: string;
  targetColumn?: string;
  timeColumn?: string;
  maxValue?: number;
  limit?: number;
  order?: "asc" | "desc";
  tone?: "info" | "good" | "warn" | "bad" | "neutral";
  streamed?: boolean;
  runId?: string;
  answerId?: string;
  onOpenDataset?: (ref: string) => void;
}

function rowDimensionIndices(result: AskResult): number[] {
  return (result.columns ?? []).flatMap((c, i) =>
    ["dimension", "time"].includes(columnRole(result, c) ?? "") ? [i] : [],
  );
}

/* -------------------------------------------------------------------------- */
/*  1. StatGridView (with CountUp / @number-flow/react rolling numbers)       */
/* -------------------------------------------------------------------------- */

export function StatGridView({
  nodeId,
  title,
  subtitle,
  datasetRef,
  result,
  provenance,
  columnsFilter,
  rowIndex = 0,
  tone = "neutral",
  streamed = false,
  runId,
  answerId,
  onOpenDataset,
}: GovernedScalarProps) {
  const style = useNumberStyle();
  const linked = useLinkedDataset(datasetRef, nodeId);
  const cross = useCrossHighlight();
  const choice = useFigureSelection(
    datasetRef
      ? {
          run_id: runId,
          answer_id: answerId,
          dataset_ref: datasetRef,
          component_id: nodeId,
          label: title ?? provenance?.title ?? datasetRef,
        }
      : null,
  );

  if (!result || !result.rows?.length) {
    return (
      <Notice tone="warn" title={title ?? t("指标概览")}>
        {t("数据不可用或无权访问")}
      </Notice>
    );
  }

  const columns = result.columns ?? [];
  const row = result.rows[Math.min(rowIndex, result.rows.length - 1)] ?? result.rows[0];
  const selectedCols = columnsFilter?.length
    ? columnsFilter.filter((c) => columns.includes(c))
    : columns.filter((c) => columnRole(result, c) === "measure" || columns.length <= 4).slice(0, 6);

  const cols: 1 | 2 | 3 | 4 = Math.min(4, Math.max(1, selectedCols.length)) as 1 | 2 | 3 | 4;

  return (
    <div
      className="av-genui-card"
      data-stat-grid="true"
      data-linked={linked.datasetHighlighted || linked.rows.size > 0 || linked.members.size > 0 ? "true" : undefined}
      {...figureTarget(choice, undefined, true)}
    >
      {title || subtitle ? (
        <div className="min-w-0">
          {title ? <h4 className="m-0 text-title text-fg">{title}</h4> : null}
          {subtitle ? <p className="m-0 mt-0.5 text-caption text-fg-tertiary">{subtitle}</p> : null}
        </div>
      ) : null}

      <div className="av-genui-grid" data-cols={cols} onMouseLeave={linked.clearHover}>
        {selectedCols.map((col) => {
          const idx = columns.indexOf(col);
          const raw = idx >= 0 ? row[idx] : null;
          const label = columnLabel(result, col);
          const formatted = cellText(result, col, raw, false, style);
          const num = toNumber(raw);
          const highlighted = cross.matchesEntity(label) || linked.members.has(label);
          const isPlainNumeric = num !== null && /^-?\d+(?:\.\d+)?$/.test(formatted.trim());
          return (
            <div
              key={col}
              className="av-genui-stat"
              data-tone={tone}
              data-cross-highlighted={highlighted ? "true" : undefined}
              onMouseEnter={() => linked.hoverRow(rowIndex, label)}
            >
              <span className="truncate text-caption text-fg-secondary">{label}</span>
              <span className="text-figure tabular-nums text-fg">
                {streamed && isPlainNumeric ? <CountUp value={formatted.trim()} /> : formatted}
              </span>
            </div>
          );
        })}
      </div>

      <ProvenanceNote provenance={provenance} result={result} onOpenDataset={onOpenDataset} />
    </div>
  );
}

/* -------------------------------------------------------------------------- */
/*  2. KeyValueView (Governed definition list)                                */
/* -------------------------------------------------------------------------- */

export function KeyValueView({
  nodeId,
  title,
  subtitle,
  datasetRef,
  result,
  provenance,
  columnsFilter,
  rowIndex = 0,
  limit = 12,
  runId,
  answerId,
  onOpenDataset,
}: GovernedScalarProps) {
  const style = useNumberStyle();
  const linked = useLinkedDataset(datasetRef, nodeId);
  const cross = useCrossHighlight();
  const columns = result?.columns ?? [];
  const rows = result?.rows ?? [];

  const isTwoColList = columns.length === 2 && rows.length > 1;
  const entries = isTwoColList
    ? rows.slice(0, limit).map((r, i) => ({
        rowIdx: i,
        key: String(r[0] ?? "—"),
        value: cellText(result!, columns[1], r[1], false, style),
      }))
    : (columnsFilter?.length ? columnsFilter.filter((c) => columns.includes(c)) : columns)
        .slice(0, limit)
        .map((c) => {
          const idx = columns.indexOf(c);
          const row = rows[Math.min(rowIndex, Math.max(0, rows.length - 1))];
          const role = columnRole(result ?? {}, c);
          return {
            rowIdx: rowIndex,
            key: columnLabel(result!, c),
            value: row ? cellText(result!, c, row[idx], role === "dimension" || role === "time", style) : "—",
          };
        });

  const choice = useFigureSelection(
    datasetRef && result
      ? {
          run_id: runId,
          answer_id: answerId,
          dataset_ref: datasetRef,
          component_id: nodeId,
          label: title ?? provenance?.title ?? t("关键属性"),
          order: entries.map((e) => e.rowIdx),
          formatItem: (idx) => entries.find((e) => e.rowIdx === idx)?.key,
        }
      : null,
  );

  if (!result || !entries.length) return null;

  return (
    <div
      className="av-genui-card"
      data-key-value="true"
      data-linked={linked.datasetHighlighted ? "true" : undefined}
    >
      {title || subtitle ? (
        <div className="min-w-0">
          {title ? <h4 className="m-0 text-title text-fg">{title}</h4> : null}
          {subtitle ? <p className="m-0 mt-0.5 text-caption text-fg-tertiary">{subtitle}</p> : null}
        </div>
      ) : null}

      <dl className="av-genui-kv" onMouseLeave={linked.clearHover}>
        {entries.map((entry, idx) => {
          const picked = isTwoColList && choice.indices.includes(entry.rowIdx);
          const isLinked =
            (isTwoColList && linked.rows.has(entry.rowIdx)) ||
            linked.members.has(entry.key) ||
            cross.matchesEntity(entry.key);
          return (
            <div
              key={`${entry.key}-${idx}`}
              className="av-genui-kv__row"
              data-figure-picked={picked ? "true" : undefined}
              data-linked={isLinked ? "true" : undefined}
              data-cross-highlighted={cross.matchesEntity(entry.key) ? "true" : undefined}
              onMouseEnter={() => linked.hoverRow(isTwoColList ? entry.rowIdx : null, entry.key)}
              {...(isTwoColList ? figureTarget(choice, entry.rowIdx) : {})}
            >
              <dt className="text-caption text-fg-secondary">{entry.key}</dt>
              <dd className="m-0 text-body-compact-strong tabular-nums text-fg">{entry.value}</dd>
            </div>
          );
        })}
      </dl>

      <ProvenanceNote provenance={provenance} result={result} onOpenDataset={onOpenDataset} />
    </div>
  );
}

/* -------------------------------------------------------------------------- */
/*  3. ProgressListView (Target completion / ratio progress list)             */
/* -------------------------------------------------------------------------- */

export function ProgressListView({
  nodeId,
  title,
  subtitle,
  datasetRef,
  result,
  provenance,
  dimension,
  measure,
  targetColumn,
  maxValue,
  limit = 8,
  order = "desc",
  runId,
  answerId,
  onOpenDataset,
}: GovernedScalarProps) {
  const style = useNumberStyle();
  const linked = useLinkedDataset(datasetRef, nodeId);
  const cross = useCrossHighlight();
  const columns = result?.columns ?? [];
  const rows = result?.rows ?? [];

  const dims = result ? rowDimensionIndices(result) : [];
  const dimIdx = dimension && columns.includes(dimension) ? columns.indexOf(dimension) : (dims[0] ?? 0);
  const measureCol =
    (measure && columns.includes(measure) ? measure : undefined) ??
    columns.find((c) => columnRole(result ?? {}, c) === "measure") ??
    columns[1];
  const measureIdx = measureCol ? columns.indexOf(measureCol) : -1;
  const targetIdx = targetColumn && columns.includes(targetColumn) ? columns.indexOf(targetColumn) : -1;

  const items = rows
    .flatMap((row, rowIdx) => {
      if (measureIdx < 0) return [];
      const val = toNumber(row[measureIdx]);
      if (val === null) return [];
      const targetVal = targetIdx >= 0 ? toNumber(row[targetIdx]) : null;
      return [
        {
          rowIdx,
          label: String(row[dimIdx] ?? `#${rowIdx + 1}`),
          value: val,
          raw: row[measureIdx],
          targetVal,
        },
      ];
    })
    .sort((a, b) => (order === "desc" ? b.value - a.value : a.value - b.value))
    .slice(0, limit);

  const scaleMax =
    maxValue ??
    (result?.units?.[measureCol ?? ""]?.kind === "rate" ? 1 : Math.max(1e-9, ...items.map((x) => Math.abs(x.value))));

  const choice = useFigureSelection(
    datasetRef && result
      ? {
          run_id: runId,
          answer_id: answerId,
          dataset_ref: datasetRef,
          component_id: nodeId,
          label: title ?? provenance?.title ?? t("进度一览"),
          order: items.map((x) => x.rowIdx),
          formatItem: (idx) => items.find((x) => x.rowIdx === idx)?.label,
        }
      : null,
  );

  if (!result || !measureCol || !items.length) return null;

  return (
    <div
      className="av-genui-card"
      data-progress-list="true"
      data-linked={linked.datasetHighlighted ? "true" : undefined}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0">
          <h4 className="m-0 text-title text-fg">{title ?? t("进度一览")}</h4>
          {subtitle ? <p className="m-0 mt-0.5 text-caption text-fg-tertiary">{subtitle}</p> : null}
        </div>
        <Badge tone="neutral" variant="soft" size="sm">
          {columnLabel(result, measureCol)}
        </Badge>
      </div>

      <div className="av-genui-barlist" onMouseLeave={linked.clearHover}>
        {items.map((item) => {
          const denom = item.targetVal && item.targetVal > 0 ? item.targetVal : scaleMax;
          const pct = Math.max(0, Math.min(100, denom > 0 ? (item.value / denom) * 100 : 0));
          const picked = choice.indices.includes(item.rowIdx);
          const isLinked =
            linked.rows.has(item.rowIdx) ||
            linked.members.has(item.label) ||
            cross.matchesEntity(item.label);
          const barTone = item.targetVal != null ? (pct >= 100 ? "ok" : pct < 60 ? "danger" : undefined) : undefined;
          return (
            <div
              key={item.rowIdx}
              className="av-genui-progress__row"
              data-figure-picked={picked ? "true" : undefined}
              data-linked={isLinked ? "true" : undefined}
              data-cross-highlighted={cross.matchesEntity(item.label) ? "true" : undefined}
              onMouseEnter={() => linked.hoverRow(item.rowIdx, item.label)}
              {...figureTarget(choice, item.rowIdx)}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="min-w-0 truncate text-body-compact text-fg">{item.label}</span>
                <span className="shrink-0 text-num tabular-nums text-fg">
                  {cellText(result, measureCol, item.raw, false, style)}
                  {item.targetVal != null ? (
                    <span className="ml-1 text-caption text-fg-tertiary">({pct.toFixed(0)}%)</span>
                  ) : null}
                </span>
              </div>
              <div className="av-genui-barlist__track">
                <div className="av-genui-barlist__fill" data-tone={barTone} style={{ width: `${pct.toFixed(1)}%` }} />
              </div>
            </div>
          );
        })}
      </div>

      <ProvenanceNote provenance={provenance} result={result} onOpenDataset={onOpenDataset} />
    </div>
  );
}

/* -------------------------------------------------------------------------- */
/*  4. TimelineView (Governed chronological events / periods)                 */
/* -------------------------------------------------------------------------- */

export function TimelineView({
  nodeId,
  title,
  subtitle,
  datasetRef,
  result,
  provenance,
  timeColumn,
  dimension,
  measure,
  limit = 12,
  runId,
  answerId,
  onOpenDataset,
}: GovernedScalarProps) {
  const style = useNumberStyle();
  const linked = useLinkedDataset(datasetRef, nodeId);
  const cross = useCrossHighlight();
  const columns = result?.columns ?? [];
  const rows = result?.rows ?? [];

  const timeCol =
    (timeColumn && columns.includes(timeColumn) ? timeColumn : undefined) ??
    columns.find((c) => columnRole(result ?? {}, c) === "time") ??
    columns[0];
  const timeIdx = timeCol ? columns.indexOf(timeCol) : 0;

  const labelCol =
    (dimension && columns.includes(dimension) ? dimension : undefined) ??
    columns.find((c) => c !== timeCol && columnRole(result ?? {}, c) === "dimension");
  const labelIdx = labelCol ? columns.indexOf(labelCol) : -1;

  const measureCol =
    (measure && columns.includes(measure) ? measure : undefined) ??
    columns.find((c) => columnRole(result ?? {}, c) === "measure" || columnRole(result ?? {}, c) === "change");
  const measureIdx = measureCol ? columns.indexOf(measureCol) : -1;

  const entries = rows.slice(0, limit).map((row, rowIdx) => ({
    rowIdx,
    time: String(row[timeIdx] ?? "—"),
    label: labelIdx >= 0 ? String(row[labelIdx] ?? "") : "",
    value: measureIdx >= 0 && measureCol ? cellText(result!, measureCol, row[measureIdx], false, style) : "",
    numeric: measureIdx >= 0 ? toNumber(row[measureIdx]) : null,
  }));

  const choice = useFigureSelection(
    datasetRef && result
      ? {
          run_id: runId,
          answer_id: answerId,
          dataset_ref: datasetRef,
          component_id: nodeId,
          label: title ?? provenance?.title ?? t("时间线"),
          order: entries.map((e) => e.rowIdx),
          formatItem: (idx) => {
            const found = entries.find((e) => e.rowIdx === idx);
            return found ? (found.label ? `${found.time} · ${found.label}` : found.time) : undefined;
          },
        }
      : null,
  );

  if (!result || !entries.length) return null;

  return (
    <div
      className="av-genui-card"
      data-timeline="true"
      data-linked={linked.datasetHighlighted ? "true" : undefined}
    >
      {title || subtitle ? (
        <div className="min-w-0">
          {title ? <h4 className="m-0 text-title text-fg">{title}</h4> : null}
          {subtitle ? <p className="m-0 mt-0.5 text-caption text-fg-tertiary">{subtitle}</p> : null}
        </div>
      ) : null}

      <ol className="av-genui-timeline" onMouseLeave={linked.clearHover}>
        {entries.map((item) => {
          const matchKey = item.label || item.time;
          const picked = choice.indices.includes(item.rowIdx);
          const isLinked =
            linked.rows.has(item.rowIdx) ||
            linked.members.has(matchKey) ||
            cross.matchesEntity(matchKey);
          return (
            <li
              key={item.rowIdx}
              className="av-genui-timeline__item"
              data-figure-picked={picked ? "true" : undefined}
              data-linked={isLinked ? "true" : undefined}
              data-cross-highlighted={cross.matchesEntity(matchKey) ? "true" : undefined}
              onMouseEnter={() => linked.hoverRow(item.rowIdx, matchKey)}
              {...figureTarget(choice, item.rowIdx)}
            >
              <span className="av-genui-timeline__dot" aria-hidden />
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <span className="text-caption tabular-nums text-fg-tertiary">{item.time}</span>
                  {item.value ? <strong className="text-num tabular-nums text-fg">{item.value}</strong> : null}
                </div>
                {item.label ? <div className="text-body-compact text-fg">{item.label}</div> : null}
              </div>
            </li>
          );
        })}
      </ol>

      <ProvenanceNote provenance={provenance} result={result} onOpenDataset={onOpenDataset} />
    </div>
  );
}
