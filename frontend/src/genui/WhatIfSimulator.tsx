// Governed What-If sensitivity simulator (`WhatIfSimulator`).
// Baselines are deterministically projected from authorized backend datasets (never hand-typed by the LLM).
// Evaluates formulas locally at 0ms latency using pure recursive-descent `evaluateSafeExpr` (zero eval/Function).

import { useMemo, useState } from "react";

import { useNumberStyle } from "../api/hooks";
import { Icon } from "../components/Icon";
import { t } from "../i18n";
import { formatValue, toNumber } from "../numbers";
import type { AskResult } from "../pages/ask/presentation";
import { Badge, Button, Input, Notice } from "../ui";
import { useLinkedDataset } from "./linked";
import { ProvenanceNote, type ProvenanceBinding } from "./ProvenanceNote";
import { evaluateSafeExpr } from "./safeExpr";
import { useGenUiSelection } from "./selection";

export interface WhatIfControlSpec {
  key: string;
  label: string;
  column?: string;
  row_index?: number;
  min_factor?: number;
  max_factor?: number;
  min?: number;
  max?: number;
  step?: number;
  default?: number;
  baseline?: number;
  unit?: string;
}

export interface WhatIfMetricSpec {
  label: string;
  expr: string;
  baseline?: number;
  unit?: string;
  max_value?: number;
  warn_at?: number;
  bad_at?: number;
  invert_tone?: boolean;
}

export interface WhatIfProjection {
  dataset_ref?: string;
  controls: {
    key: string;
    label: string;
    column?: string | null;
    row_index?: number | null;
    baseline: number;
    min: number;
    max: number;
    step: number;
    unit?: string | null;
  }[];
  metrics: {
    label: string;
    expr: string;
    baseline: number;
    unit?: string | null;
    max_value?: number | null;
    warn_at?: number | null;
    bad_at?: number | null;
    invert_tone?: boolean;
  }[];
}

export type WhatIfTone = "ok" | "warn" | "danger" | "neutral";

export function computeWhatIfTone(
  value: number | null,
  warnAt?: number | null,
  badAt?: number | null,
  invertTone = false,
): WhatIfTone {
  if (value === null || !Number.isFinite(value)) return "neutral";
  if (warnAt == null && badAt == null) return "neutral";
  if (invertTone) {
    if (badAt != null && value <= badAt) return "danger";
    if (warnAt != null && value <= warnAt) return "warn";
    return "ok";
  }
  if (badAt != null && value >= badAt) return "danger";
  if (warnAt != null && value >= warnAt) return "warn";
  return "ok";
}

function defaultStep(min: number, max: number, step?: number): number {
  if (typeof step === "number" && Number.isFinite(step) && step > 0) return step;
  const span = max - min;
  if (span >= 10 && Number.isInteger(min) && Number.isInteger(max)) return 1;
  const auto = Number((span / 100).toPrecision(2));
  return auto > 0 ? auto : 0.01;
}

function formatSimNumber(value: number | null, unit: string | null | undefined, style: ReturnType<typeof useNumberStyle>): string {
  if (value === null || !Number.isFinite(value)) return "—";
  const normalized = Object.is(value, -0) ? 0 : value;
  if (unit === "%") {
    return `${Number.isInteger(normalized) ? normalized : Number(normalized.toFixed(2))}%`;
  }
  const base = formatValue(normalized, undefined, style);
  return unit ? `${base} ${unit}` : base;
}

interface ResolvedControl {
  key: string;
  label: string;
  baseline: number;
  min: number;
  max: number;
  step: number;
  unit?: string | null;
}

function resolveControls(
  specControls: WhatIfControlSpec[] | undefined,
  projection: WhatIfProjection | undefined,
  result: AskResult | undefined,
): ResolvedControl[] {
  if (projection?.controls?.length) {
    return projection.controls.map((c) => ({
      key: c.key,
      label: c.label,
      baseline: c.baseline,
      min: c.min,
      max: c.max,
      step: defaultStep(c.min, c.max, c.step),
      unit: c.unit,
    }));
  }
  const cols = result?.columns ?? [];
  const rows = result?.rows ?? [];
  const resolved: ResolvedControl[] = [];
  for (const c of specControls ?? []) {
    let base: number | null = null;
    if (c.column) {
      const idx = cols.indexOf(c.column);
      const row = rows[c.row_index ?? 0];
      if (idx >= 0 && row) base = toNumber(row[idx]);
    } else if (typeof c.baseline === "number" && Number.isFinite(c.baseline)) {
      base = c.baseline;
    } else if (typeof c.default === "number" && Number.isFinite(c.default)) {
      base = c.default;
    }
    if (base === null) continue;
    const minVal = c.min ?? (base === 0 ? -100 : Math.min(base * (c.min_factor ?? 0.5), base * (c.max_factor ?? 1.5)));
    const maxVal = c.max ?? (base === 0 ? 100 : Math.max(base * (c.min_factor ?? 0.5), base * (c.max_factor ?? 1.5)));
    if (maxVal <= minVal) continue;
    resolved.push({
      key: c.key,
      label: c.label,
      baseline: Math.max(minVal, Math.min(maxVal, base)),
      min: minVal,
      max: maxVal,
      step: defaultStep(minVal, maxVal, c.step),
      unit: c.unit,
    });
  }
  return resolved;
}

export interface WhatIfSimulatorProps {
  nodeId: string;
  title?: string;
  subtitle?: string;
  text?: string;
  datasetRef?: string;
  result?: AskResult;
  provenance?: ProvenanceBinding;
  controlsSpec?: WhatIfControlSpec[];
  metricsSpec?: WhatIfMetricSpec[];
  projection?: WhatIfProjection;
  runId?: string;
  answerId?: string;
  preview?: boolean;
  onOpenDataset?: (ref: string) => void;
}

export function WhatIfSimulatorView({
  nodeId,
  title,
  subtitle,
  text,
  datasetRef,
  result,
  provenance,
  controlsSpec,
  metricsSpec,
  projection,
  runId,
  answerId,
  preview,
  onOpenDataset,
}: WhatIfSimulatorProps) {
  const style = useNumberStyle();
  const { addSelection } = useGenUiSelection();
  const linked = useLinkedDataset(datasetRef, nodeId);

  const controls = useMemo(
    () => resolveControls(controlsSpec, projection, result),
    [controlsSpec, projection, result],
  );

  const metrics = useMemo<WhatIfMetricSpec[]>(() => {
    if (projection?.metrics?.length) {
      return projection.metrics.map((m) => ({
        label: m.label,
        expr: m.expr,
        baseline: m.baseline,
        unit: m.unit ?? undefined,
        max_value: m.max_value ?? undefined,
        warn_at: m.warn_at ?? undefined,
        bad_at: m.bad_at ?? undefined,
        invert_tone: m.invert_tone,
      }));
    }
    return metricsSpec ?? [];
  }, [projection, metricsSpec]);

  const defaults = useMemo(() => {
    const map: Record<string, number> = {};
    for (const c of controls) map[c.key] = c.baseline;
    return map;
  }, [controls]);

  const [overrides, setOverrides] = useState<Record<string, number>>({});

  const values = useMemo(() => {
    const merged: Record<string, number> = {};
    for (const c of controls) {
      const raw = Object.hasOwn(overrides, c.key) ? overrides[c.key] : c.baseline;
      const num = typeof raw === "number" && Number.isFinite(raw) ? raw : c.baseline;
      merged[c.key] = Math.max(c.min, Math.min(c.max, num));
    }
    return merged;
  }, [controls, overrides]);

  const modified = useMemo(
    () => controls.some((c) => Math.abs((values[c.key] ?? c.baseline) - c.baseline) > 1e-9),
    [controls, values],
  );

  const evaluated = useMemo(
    () =>
      metrics.map((m) => {
        const value = evaluateSafeExpr(m.expr, values);
        const baseline = m.baseline ?? evaluateSafeExpr(m.expr, defaults);
        const delta = value !== null && baseline !== null ? value - baseline : null;
        const deltaPct = delta !== null && baseline !== null && Math.abs(baseline) > 1e-9 ? (delta / Math.abs(baseline)) * 100 : null;
        const tone = computeWhatIfTone(value, m.warn_at, m.bad_at, m.invert_tone);
        const barMax = m.max_value ?? (m.unit === "%" ? 100 : baseline !== null && baseline > 0 ? baseline * 2 : undefined);
        const ratio =
          value !== null && barMax !== undefined && barMax > 0
            ? Math.max(0, Math.min(100, (value / barMax) * 100))
            : null;
        return { metric: m, value, baseline, delta, deltaPct, tone, barMax, ratio };
      }),
    [metrics, values, defaults],
  );

  if (!controls.length || !metrics.length) {
    return (
      <Notice tone="warn" title={title ?? t("敏感性推演")}>
        {t("推演参数或数据集基准不可用")}
      </Notice>
    );
  }

  const updateControl = (key: string, next: number) => {
    if (!Number.isFinite(next)) return;
    setOverrides((prev) => ({ ...prev, [key]: next }));
  };

  const resetBaseline = () => setOverrides({});

  const askWithScenario = () => {
    if (!datasetRef) return;
    const paramSummary = controls
      .map((c) => `${c.label}=${formatSimNumber(values[c.key] ?? c.baseline, c.unit, style)}`)
      .join("，");
    addSelection({
      id: `whatif:${datasetRef}:${nodeId}`,
      run_id: runId,
      answer_id: answerId,
      dataset_ref: datasetRef,
      component_id: nodeId,
      kind: "dataset",
      quote: paramSummary,
      label: `${title ?? t("敏感性推演")} · ${datasetRef}`,
      detail: paramSummary,
    });
  };

  return (
    <div
      className="av-genui-card"
      data-whatif-simulator="true"
      data-linked={linked.datasetHighlighted ? "true" : undefined}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h4 className="m-0 text-title text-fg">{title ?? t("敏感性推演")}</h4>
            <Badge tone="accent" variant="soft" size="sm">
              <Icon name="wand" small />
              {t("受治理基准推演")}
            </Badge>
          </div>
          {subtitle ? <p className="m-0 mt-0.5 text-caption text-fg-tertiary">{subtitle}</p> : null}
        </div>
        <div className="flex shrink-0 flex-wrap items-center gap-1.5">
          <Button size="xs" variant="ghost" disabled={!modified} onClick={resetBaseline}>
            <Icon name="refresh" small />
            {t("重置基准")}
          </Button>
          {!preview && datasetRef ? (
            <Button size="xs" variant="secondary" onClick={askWithScenario}>
              <Icon name="sparkle" small />
              {t("按当前假设追问")}
            </Button>
          ) : null}
        </div>
      </div>

      <div className="av-genui-whatif__grid">
        <div className="flex min-w-0 flex-col gap-3">
          {controls.map((control) => {
            const current = values[control.key] ?? control.baseline;
            const pct =
              control.max > control.min
                ? Math.max(0, Math.min(100, ((current - control.min) / (control.max - control.min)) * 100))
                : 0;
            return (
              <div key={control.key} className="av-genui-whatif__control">
                <div className="flex items-center justify-between gap-2">
                  <label htmlFor={`whatif-${nodeId}-${control.key}`} className="min-w-0 truncate text-caption-strong text-fg">
                    {control.label}
                  </label>
                  <div className="flex shrink-0 items-center gap-1.5">
                    <Input
                      id={`whatif-${nodeId}-${control.key}`}
                      type="number"
                      size="sm"
                      min={control.min}
                      max={control.max}
                      step={control.step}
                      value={String(current)}
                      aria-label={control.label}
                      onChange={(e) => {
                        const n = Number(e.target.value);
                        if (Number.isFinite(n)) updateControl(control.key, n);
                      }}
                      wrapperClassName="w-24"
                    />
                    {control.unit ? <span className="text-caption text-fg-tertiary">{control.unit}</span> : null}
                  </div>
                </div>
                <input
                  type="range"
                  aria-label={`${control.label} ${t("滑块")}`}
                  min={control.min}
                  max={control.max}
                  step={control.step}
                  value={current}
                  onChange={(e) => updateControl(control.key, Number(e.target.value))}
                  className="av-genui-whatif__range"
                  style={{
                    background: `linear-gradient(to right, var(--accent) 0%, var(--accent) ${pct}%, var(--bg-raised) ${pct}%, var(--bg-raised) 100%)`,
                  }}
                />
                <div className="flex items-center justify-between text-micro tabular-nums text-fg-tertiary">
                  <span>{formatSimNumber(control.min, control.unit, style)}</span>
                  <span>
                    {t("基准")}：{formatSimNumber(control.baseline, control.unit, style)}
                  </span>
                  <span>{formatSimNumber(control.max, control.unit, style)}</span>
                </div>
              </div>
            );
          })}
        </div>

        <div className="av-genui-whatif__metrics">
          {evaluated.map(({ metric, value, baseline, delta, deltaPct, tone, ratio }, idx) => (
            <div key={idx} className="av-genui-whatif__metric" data-whatif-tone={tone}>
              <div className="flex items-center justify-between gap-2">
                <span className="min-w-0 truncate text-caption text-fg-secondary">{metric.label}</span>
                {tone !== "neutral" ? (
                  <Badge tone={tone} variant="soft" size="sm" dot>
                    {tone === "ok" ? t("正常") : tone === "warn" ? t("预警") : t("超限")}
                  </Badge>
                ) : null}
              </div>
              <output className="text-title-md tabular-nums text-fg">
                {formatSimNumber(value, metric.unit, style)}
              </output>
              {delta !== null && Math.abs(delta) > 1e-9 ? (
                <div className="flex flex-wrap items-center gap-1.5 text-caption tabular-nums text-fg-tertiary">
                  <span>
                    {t("较基准")} {delta > 0 ? "+" : ""}
                    {formatSimNumber(delta, metric.unit, style)}
                  </span>
                  {deltaPct !== null ? (
                    <span>({deltaPct > 0 ? "+" : ""}{deltaPct.toFixed(1)}%)</span>
                  ) : null}
                </div>
              ) : baseline !== null ? (
                <div className="text-caption tabular-nums text-fg-tertiary">
                  {t("基准")}：{formatSimNumber(baseline, metric.unit, style)}
                </div>
              ) : null}
              {ratio !== null ? (
                <div className="av-genui-barlist__track">
                  <div
                    className="av-genui-barlist__fill"
                    data-tone={tone === "ok" ? "ok" : tone === "danger" ? "danger" : undefined}
                    style={{ width: `${ratio.toFixed(1)}%` }}
                  />
                </div>
              ) : null}
            </div>
          ))}
        </div>
      </div>

      {text ? <p className="m-0 text-caption text-fg-tertiary">{text}</p> : null}
      <ProvenanceNote provenance={provenance} onOpenDataset={onOpenDataset} />
    </div>
  );
}
