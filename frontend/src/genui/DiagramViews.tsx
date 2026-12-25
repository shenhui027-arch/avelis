// Three governed structural diagram primitives (`FormulaTree`, `CausalFlow`, `GovernedDiagram`).
// Strictly constrained by Avelis design tokens (`tokens.css`), light/dark themes, CrossHighlight,
// and zero inline business numbers (all displayed figures originate from authorized datasets).

import { useMemo } from "react";

import { useNumberStyle } from "../api/hooks";
import { Icon } from "../components/Icon";
import { t } from "../i18n";
import { formatValue, toNumber } from "../numbers";
import { cellText, columnLabel, columnRole, type AskResult } from "../pages/ask/presentation";
import { Badge, Notice } from "../ui";
import { useCrossHighlight, useLinkedDataset } from "./linked";
import { ProvenanceNote, type ProvenanceBinding } from "./ProvenanceNote";
import { figureTarget, useFigureSelection } from "./selection";

/* -------------------------------------------------------------------------- */
/*  Shared Types                                                              */
/* -------------------------------------------------------------------------- */

export type DiagramTone = "neutral" | "accent" | "ok" | "warn" | "danger";

export interface FormulaNodeSpec {
  id: string;
  label: string;
  column?: string;
  row_index?: number;
  operator?: "+" | "-" | "*" | "/" | "=";
  expression?: string;
  unit?: string;
  tone?: DiagramTone;
  children?: string[];
}

export interface FormulaTreeProjection {
  root_id: string;
  dataset_ref?: string;
  nodes: (FormulaNodeSpec & { value?: number | null })[];
}

export interface CausalFlowDriver {
  row_index: number;
  label: string;
  value: number;
  direction: "positive" | "negative";
  share: number | null;
}

export interface CausalFlowProjection {
  dataset_ref?: string;
  dimension: string;
  measure: string;
  net_delta: number;
  allow_share: boolean;
  drivers: CausalFlowDriver[];
}

export interface DiagramNodeSpec {
  id: string;
  label: string;
  role?: string;
  tone?: DiagramTone;
  metric_column?: string;
  row_index?: number;
  value?: number | null;
}

export interface DiagramEdgeSpec {
  source: string;
  target: string;
  label?: string;
  weight_column?: string;
  row_index?: number;
  weight?: number | null;
}

export interface GovernedDiagramSpec {
  kind: "flow" | "hierarchy" | "stage";
  direction: "LR" | "TB";
  nodes: DiagramNodeSpec[];
  edges: DiagramEdgeSpec[];
}

/* -------------------------------------------------------------------------- */
/*  1. FormulaTreeView (Derived Metric Breakdown Tree)                        */
/* -------------------------------------------------------------------------- */

export interface FormulaTreeViewProps {
  nodeId: string;
  title?: string;
  subtitle?: string;
  datasetRef?: string;
  result?: AskResult;
  provenance?: ProvenanceBinding;
  formulaNodes?: FormulaNodeSpec[];
  projection?: FormulaTreeProjection;
  runId?: string;
  answerId?: string;
  onOpenDataset?: (ref: string) => void;
}

export function FormulaTreeView({
  nodeId,
  title,
  subtitle,
  datasetRef,
  result,
  provenance,
  formulaNodes,
  projection,
  runId,
  answerId,
  onOpenDataset,
}: FormulaTreeViewProps) {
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
          label: title ?? provenance?.title ?? t("指标拆解树"),
        }
      : null,
  );

  const tree = useMemo(() => {
    const columns = result?.columns ?? [];
    const rows = result?.rows ?? [];
    const rawList = projection?.nodes?.length ? projection.nodes : (formulaNodes ?? []);
    const map = new Map<string, FormulaNodeSpec & { value: number | null }>();
    for (const item of rawList) {
      let value: number | null =
        "value" in item && typeof item.value === "number" && Number.isFinite(item.value) ? item.value : null;
      if (value === null && item.column && columns.includes(item.column)) {
        const colIdx = columns.indexOf(item.column);
        const r = rows[item.row_index ?? 0];
        if (r) value = toNumber(r[colIdx]);
      }
      map.set(item.id, { ...item, value });
    }
    const rootId = projection?.root_id ?? (map.has("root") ? "root" : rawList[0]?.id);
    return { map, rootId };
  }, [projection, formulaNodes, result]);

  if (!tree.rootId || tree.map.size === 0) {
    return (
      <Notice tone="warn" title={title ?? t("指标拆解树")}>
        {t("数据不可用或无权访问")}
      </Notice>
    );
  }

  const rootNode = tree.map.get(tree.rootId);
  const rawFormulaSubtitle = Boolean(
    subtitle &&
      (subtitle.trim() === rootNode?.expression?.trim() ||
        /^[a-z0-9_.\s+\-*/()=]+$/i.test(subtitle.trim())),
  );
  const displaySubtitle = rawFormulaSubtitle ? undefined : subtitle;

  const renderBranch = (id: string, depth: number, visited: Set<string>) => {
    if (depth > 8 || visited.has(id)) return null;
    const item = tree.map.get(id);
    if (!item) return null;
    const nextVisited = new Set(visited);
    nextVisited.add(id);

    const highlighted = cross.matchesEntity(item.label) || linked.members.has(item.label);
    const formattedVal =
      item.value !== null
        ? item.column && result
          ? cellText(result, item.column, item.value, false, style)
          : `${formatValue(item.value, undefined, style)}${item.unit ? ` ${item.unit}` : ""}`
        : null;

    return (
      <li key={id} className="av-genui-ftree__branch">
        <div
          className="av-genui-ftree__node"
          data-tone={item.tone ?? "neutral"}
          data-cross-highlighted={highlighted ? "true" : undefined}
          onMouseEnter={() => linked.hoverRow(item.row_index ?? 0, item.label)}
          onMouseLeave={linked.clearHover}
        >
          <div className="flex items-center justify-between gap-2">
            <span className="inline-flex min-w-0 items-center gap-2">
              {item.operator ? (
                <Badge tone="accent" variant="soft" size="sm" className="min-w-6 justify-center font-code">
                  {item.operator}
                </Badge>
              ) : null}
              <span className="truncate text-body-compact-strong text-fg">{item.label}</span>
            </span>
            {formattedVal !== null ? (
              <strong className="shrink-0 text-num tabular-nums text-fg">{formattedVal}</strong>
            ) : null}
          </div>
          {item.expression ? (
            <code className="av-genui-ftree__expr text-mono-micro text-fg-tertiary">{item.expression}</code>
          ) : null}
        </div>
        {item.children?.length ? (
          <ul className="av-genui-ftree__children">
            {item.children.map((cid) => renderBranch(cid, depth + 1, nextVisited))}
          </ul>
        ) : null}
      </li>
    );
  };

  return (
    <div
      className="av-genui-card"
      data-formula-tree="true"
      data-linked={linked.datasetHighlighted ? "true" : undefined}
      {...figureTarget(choice, undefined, true)}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0">
          <h4 className="m-0 text-title text-fg">{title ?? t("指标拆解树")}</h4>
          {displaySubtitle ? <p className="m-0 mt-0.5 text-caption text-fg-tertiary">{displaySubtitle}</p> : null}
        </div>
        <Badge tone="neutral" variant="soft" size="sm" icon={<Icon name="branch" small />}>
          {t("受治理公式")}
        </Badge>
      </div>
      <ul className="av-genui-ftree">{renderBranch(tree.rootId, 0, new Set())}</ul>
      <ProvenanceNote provenance={provenance} result={result} onOpenDataset={onOpenDataset} />
    </div>
  );
}

/* -------------------------------------------------------------------------- */
/*  2. CausalFlowView (Governed Attribution Flow Diagram)                     */
/* -------------------------------------------------------------------------- */

export interface CausalFlowViewProps {
  nodeId: string;
  title?: string;
  subtitle?: string;
  datasetRef?: string;
  result?: AskResult;
  provenance?: ProvenanceBinding;
  dimension?: string;
  measure?: string;
  limit?: number;
  projection?: CausalFlowProjection;
  runId?: string;
  answerId?: string;
  onOpenDataset?: (ref: string) => void;
}

export function CausalFlowView({
  nodeId,
  title,
  subtitle,
  datasetRef,
  result,
  provenance,
  dimension,
  measure,
  limit = 8,
  projection,
  runId,
  answerId,
  onOpenDataset,
}: CausalFlowViewProps) {
  const style = useNumberStyle();
  const linked = useLinkedDataset(datasetRef, nodeId);
  const cross = useCrossHighlight();

  const resolved = useMemo<CausalFlowProjection | null>(() => {
    if (projection?.drivers?.length) return projection;
    if (!result?.columns?.length || !result.rows?.length) return null;
    const cols = result.columns;
    const dimCol =
      (dimension && cols.includes(dimension) ? dimension : undefined) ??
      cols.find((c) => ["dimension", "time"].includes(columnRole(result, c) ?? "")) ??
      cols[0];
    const valCol =
      (measure && cols.includes(measure) ? measure : undefined) ??
      cols.find((c) => columnRole(result, c) === "change") ??
      cols.find((c) => columnRole(result, c) === "measure") ??
      cols[cols.length - 1];
    const dimIdx = cols.indexOf(dimCol);
    const valIdx = cols.indexOf(valCol);

    const drivers: CausalFlowDriver[] = [];
    let totalAbs = 0;
    let netDelta = 0;
    result.rows.forEach((row, idx) => {
      const num = toNumber(row[valIdx]);
      if (num === null) return;
      totalAbs += Math.abs(num);
      netDelta += num;
      drivers.push({
        row_index: idx,
        label: String(row[dimIdx] ?? `#${idx + 1}`),
        value: num,
        direction: num >= 0 ? "positive" : "negative",
        share: null,
      });
    });
    drivers.sort((a, b) => Math.abs(b.value) - Math.abs(a.value));
    const allowShare = provenance?.denominator_ok !== false && !provenance?.truncated && totalAbs > 1e-12;
    const top = drivers.slice(0, limit).map((d) => ({
      ...d,
      share: allowShare ? Math.abs(d.value) / totalAbs : null,
    }));
    return {
      dataset_ref: datasetRef,
      dimension: dimCol,
      measure: valCol,
      net_delta: netDelta,
      allow_share: allowShare,
      drivers: top,
    };
  }, [projection, result, dimension, measure, limit, provenance, datasetRef]);

  const choice = useFigureSelection(
    datasetRef && resolved
      ? {
          run_id: runId,
          answer_id: answerId,
          dataset_ref: datasetRef,
          component_id: nodeId,
          label: title ?? provenance?.title ?? t("因果归因流"),
          order: resolved.drivers.map((d) => d.row_index),
          formatItem: (rowIdx) => resolved.drivers.find((d) => d.row_index === rowIdx)?.label,
        }
      : null,
  );

  if (!resolved || !resolved.drivers.length) {
    return (
      <Notice tone="warn" title={title ?? t("因果归因流")}>
        {t("数据不可用或无权访问")}
      </Notice>
    );
  }

  const maxAbs = Math.max(1e-9, ...resolved.drivers.map((d) => Math.abs(d.value)));
  const unit = result?.units?.[resolved.measure];

  return (
    <div
      className="av-genui-card"
      data-causal-flow="true"
      data-linked={linked.datasetHighlighted ? "true" : undefined}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0">
          <h4 className="m-0 text-title text-fg">{title ?? t("因果归因流")}</h4>
          {subtitle ? <p className="m-0 mt-0.5 text-caption text-fg-tertiary">{subtitle}</p> : null}
        </div>
        <Badge tone="accent" variant="soft" size="sm" icon={<Icon name="lineage" small />}>
          {result ? columnLabel(result, resolved.measure) : resolved.measure}
        </Badge>
      </div>

      <div className="av-genui-causal" onMouseLeave={linked.clearHover}>
        <div className="av-genui-causal__drivers">
          {resolved.drivers.map((driver) => {
            const pct = Math.min(100, Math.max(6, (Math.abs(driver.value) / maxAbs) * 100));
            const picked = choice.indices.includes(driver.row_index);
            const isCross = cross.matchesEntity(driver.label);
            const isLinked = linked.rows.has(driver.row_index) || linked.members.has(driver.label) || isCross;
            const formatted = formatValue(driver.value, { ...unit, kind: "delta" }, style);
            return (
              <div
                key={driver.row_index}
                className="av-genui-causal__driver"
                data-direction={driver.direction}
                data-figure-picked={picked ? "true" : undefined}
                data-linked={isLinked ? "true" : undefined}
                data-cross-highlighted={isCross ? "true" : undefined}
                onMouseEnter={() => linked.hoverRow(driver.row_index, driver.label)}
                {...figureTarget(choice, driver.row_index)}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="inline-flex min-w-0 items-center gap-1.5">
                    <Icon
                      name={driver.direction === "positive" ? "trendUp" : "trendDown"}
                      small
                    />
                    <span className="truncate text-body-compact text-fg">{driver.label}</span>
                  </span>
                  <span className="shrink-0 text-num tabular-nums text-fg">
                    {formatted}
                    {driver.share !== null ? (
                      <span className="ml-1 text-caption text-fg-tertiary">
                        ({(driver.share * 100).toFixed(1)}%)
                      </span>
                    ) : null}
                  </span>
                </div>
                <div className="av-genui-barlist__track">
                  <div
                    className="av-genui-barlist__fill"
                    data-tone={driver.direction === "positive" ? "ok" : "danger"}
                    style={{ width: `${pct.toFixed(1)}%` }}
                  />
                </div>
              </div>
            );
          })}
        </div>

        <div className="av-genui-causal__connector" aria-hidden>
          <svg viewBox="0 0 36 80" className="av-genui-causal__svg">
            <path d="M 2 16 C 18 16, 18 40, 34 40" className="av-genui-diagram__edge" />
            <path d="M 2 40 L 34 40" className="av-genui-diagram__edge" />
            <path d="M 2 64 C 18 64, 18 40, 34 40" className="av-genui-diagram__edge" />
          </svg>
        </div>

        <div className="av-genui-causal__outcome" data-direction={resolved.net_delta >= 0 ? "positive" : "negative"}>
          <span className="text-caption text-fg-secondary">{t("净变动汇总")}</span>
          <strong className="text-title-md tabular-nums text-fg">
            {formatValue(resolved.net_delta, { ...unit, kind: "delta" }, style)}
          </strong>
          <span className="text-micro text-fg-tertiary">
            {t("驱动因子")} · {resolved.drivers.length}
          </span>
        </div>
      </div>

      <ProvenanceNote provenance={provenance} result={result} onOpenDataset={onOpenDataset} />
    </div>
  );
}

/* -------------------------------------------------------------------------- */
/*  3. GovernedDiagramView (Whitelisted Structural Flow / Stage / Hierarchy)  */
/* -------------------------------------------------------------------------- */

export interface GovernedDiagramViewProps {
  nodeId: string;
  title?: string;
  subtitle?: string;
  datasetRef?: string;
  result?: AskResult;
  provenance?: ProvenanceBinding;
  diagramSpec?: GovernedDiagramSpec;
  projection?: GovernedDiagramSpec;
  runId?: string;
  answerId?: string;
  onOpenDataset?: (ref: string) => void;
}

export function GovernedDiagramView({
  nodeId,
  title,
  subtitle,
  datasetRef,
  result,
  provenance,
  diagramSpec,
  projection,
  runId,
  answerId,
  onOpenDataset,
}: GovernedDiagramViewProps) {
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
          label: title ?? provenance?.title ?? t("结构流程图"),
        }
      : null,
  );

  const spec = useMemo<GovernedDiagramSpec | null>(() => {
    const base = projection ?? diagramSpec;
    if (!base?.nodes?.length) return null;
    const cols = result?.columns ?? [];
    const rows = result?.rows ?? [];
    const nodes = base.nodes.map((n) => {
      let val = typeof n.value === "number" && Number.isFinite(n.value) ? n.value : null;
      if (val === null && n.metric_column && cols.includes(n.metric_column)) {
        const idx = cols.indexOf(n.metric_column);
        const r = rows[n.row_index ?? 0];
        if (r) val = toNumber(r[idx]);
      }
      return { ...n, value: val };
    });
    const edges = (base.edges ?? []).map((e) => {
      let weight = typeof e.weight === "number" && Number.isFinite(e.weight) ? e.weight : null;
      if (weight === null && e.weight_column && cols.includes(e.weight_column)) {
        const idx = cols.indexOf(e.weight_column);
        const r = rows[e.row_index ?? 0];
        if (r) weight = toNumber(r[idx]);
      }
      return { ...e, weight };
    });
    return { ...base, nodes, edges };
  }, [projection, diagramSpec, result]);

  if (!spec) {
    return (
      <Notice tone="warn" title={title ?? t("结构流程图")}>
        {t("数据不可用或无权访问")}
      </Notice>
    );
  }

  const nodeMap = new Map(spec.nodes.map((n) => [n.id, n]));

  return (
    <div
      className="av-genui-card"
      data-governed-diagram={spec.kind}
      data-linked={linked.datasetHighlighted ? "true" : undefined}
      {...figureTarget(choice, undefined, true)}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0">
          <h4 className="m-0 text-title text-fg">{title ?? t("结构流程图")}</h4>
          {subtitle ? <p className="m-0 mt-0.5 text-caption text-fg-tertiary">{subtitle}</p> : null}
        </div>
        <Badge tone="neutral" variant="soft" size="sm" icon={<Icon name="network" small />}>
          {spec.kind === "hierarchy" ? t("层级结构") : spec.kind === "stage" ? t("阶段流转") : t("受治理流程")}
        </Badge>
      </div>

      <div
        className="av-genui-diagram"
        data-direction={spec.direction}
        onMouseLeave={linked.clearHover}
      >
        {spec.nodes.map((item, idx) => {
          const highlighted = cross.matchesEntity(item.label) || linked.members.has(item.label);
          const outgoing = spec.edges.filter((e) => e.source === item.id);
          const formattedVal =
            item.value !== null && item.value !== undefined
              ? item.metric_column && result
                ? cellText(result, item.metric_column, item.value, false, style)
                : formatValue(item.value, undefined, style)
              : null;
          return (
            <div key={item.id} className="av-genui-diagram__step">
              <div
                className="av-genui-diagram__node"
                data-tone={item.tone ?? "neutral"}
                data-cross-highlighted={highlighted ? "true" : undefined}
                onMouseEnter={() => linked.hoverRow(item.row_index ?? 0, item.label)}
              >
                {item.role ? <span className="text-micro text-fg-tertiary">{item.role}</span> : null}
                <span className="text-body-compact-strong text-fg">{item.label}</span>
                {formattedVal !== null ? (
                  <strong className="text-num tabular-nums text-fg">{formattedVal}</strong>
                ) : null}
              </div>
              {idx < spec.nodes.length - 1 ? (
                <div className="av-genui-diagram__arrow" aria-hidden>
                  <Icon name={spec.direction === "TB" ? "arrowDown" : "arrow"} small />
                  {outgoing[0]?.label ? (
                    <span className="text-micro text-fg-tertiary">{outgoing[0].label}</span>
                  ) : null}
                </div>
              ) : null}
            </div>
          );
        })}
      </div>

      {spec.edges.length > 0 ? (
        <div className="av-genui-diagram__edges">
          {spec.edges.map((edge, i) => {
            const srcLabel = nodeMap.get(edge.source)?.label ?? edge.source;
            const tgtLabel = nodeMap.get(edge.target)?.label ?? edge.target;
            return (
              <span key={`${edge.source}-${edge.target}-${i}`} className="av-genui-diagram__edge-pill text-micro text-fg-secondary">
                {srcLabel} → {tgtLabel}
                {edge.label ? ` · ${edge.label}` : ""}
                {edge.weight != null ? ` (${formatValue(edge.weight, undefined, style)})` : ""}
              </span>
            );
          })}
        </div>
      ) : null}

      <ProvenanceNote provenance={provenance} result={result} onOpenDataset={onOpenDataset} />
    </div>
  );
}
