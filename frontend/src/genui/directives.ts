// Declarative reactive directives for `avelis:ui:v2`: $cond, $filter, $sort, $format, $math, $aggregate.
// Zero eval / Function: reuses pure recursive-descent `evaluateSafeExpr`.
// Enforces Avelis governed non-additive guard: blocks client-side `sum` on truncated or non-additive columns.

import { evaluateSafeExpr } from "./safeExpr";
import { getPointerValue } from "./stateStore";

export interface CondDirective {
  path: string;
  op?: "truthy" | "falsy" | "eq" | "neq" | "in" | "not_empty";
  value?: unknown;
}

export interface FilterRule {
  column: string;
  bind_path: string;
  op?: "in" | "eq" | "neq" | "contains" | "range";
}

export interface SortDirective {
  column?: string;
  bind_path?: string;
  order?: "asc" | "desc";
}

export interface FormatDirective {
  kind?: "number" | "percent" | "currency" | "compact" | "delta";
  decimals?: number;
  unit?: string;
}

export interface MathDirective {
  expr: string;
  vars?: Record<string, string | number>;
}

export interface AggregateDirective {
  op: "sum" | "avg" | "min" | "max" | "count";
  column?: string;
}

export interface NodeDirectives {
  $cond?: CondDirective;
  $filter?: FilterRule | FilterRule[];
  $sort?: SortDirective;
  $format?: FormatDirective;
  $math?: MathDirective;
  $aggregate?: AggregateDirective;
}

export interface DirectiveDatasetLike {
  columns?: string[];
  rows?: unknown[][];
  row_count?: number;
  truncated?: boolean;
  units?: Record<string, { kind?: string | null }>;
  [k: string]: unknown;
}

export interface DirectiveProvenanceLike {
  dataset_ref?: string;
  truncated?: boolean;
  denominator_ok?: boolean;
  additive?: boolean;
}

export interface AggregateResult {
  op: AggregateDirective["op"];
  column?: string;
  value: number | null;
  blocked?: boolean;
  reason?: string;
}

export interface AppliedDatasetDirectives<T extends DirectiveDatasetLike> {
  dataset: T;
  visible: boolean;
  locallyFiltered: boolean;
  locallySorted: boolean;
  originalCount: number;
  filteredCount: number;
  aggregate?: AggregateResult;
  mathValue?: number | null;
}

const NON_ADDITIVE_KINDS = new Set(["rate", "ratio", "rate_change", "index", "avg"]);

function parseNumeric(raw: unknown): number | null {
  if (typeof raw === "number") return Number.isFinite(raw) ? raw : null;
  if (typeof raw === "string") {
    const cleaned = raw.trim().replaceAll(",", "");
    if (!cleaned) return null;
    const n = Number(cleaned);
    return Number.isFinite(n) ? n : null;
  }
  return null;
}

/** Evaluate `$cond` directive against the surface reactive state. */
export function evaluateCond(cond: CondDirective | undefined, state: Record<string, unknown>): boolean {
  if (!cond) return true;
  const val = getPointerValue(state, cond.path);
  const op = cond.op ?? "truthy";
  switch (op) {
    case "truthy":
      return Boolean(val) && (!Array.isArray(val) || val.length > 0);
    case "falsy":
      return !val || (Array.isArray(val) && val.length === 0);
    case "not_empty":
      if (Array.isArray(val)) return val.length > 0;
      if (typeof val === "string") return val.trim().length > 0;
      return val !== null && val !== undefined;
    case "eq":
      return val === cond.value;
    case "neq":
      return val !== cond.value;
    case "in":
      return Array.isArray(cond.value) ? cond.value.includes(val) : false;
    default:
      return true;
  }
}

/** Evaluate `$format` directive on a numeric value deterministically. */
export function evaluateFormat(value: number | null, fmt: FormatDirective | undefined): string {
  if (value === null || !Number.isFinite(value)) return "—";
  const decimals = typeof fmt?.decimals === "number" ? Math.max(0, Math.min(6, Math.trunc(fmt.decimals))) : 2;
  const kind = fmt?.kind ?? "number";
  const short = decimals ? value.toFixed(decimals).replace(/\.?0+$/, "") : value.toFixed(0);
  let out: string;
  if (kind === "percent") {
    out = `${(value * 100).toFixed(decimals)}%`;
  } else if (kind === "compact") {
    const abs = Math.abs(value);
    if (abs >= 1e8) out = `${(value / 1e8).toFixed(decimals)}亿`;
    else if (abs >= 1e4) out = `${(value / 1e4).toFixed(decimals)}万`;
    else out = short;
  } else if (kind === "delta") {
    const sign = value > 0 ? "+" : "";
    out = `${sign}${short}`;
  } else {
    out = short;
  }
  return fmt?.unit ? `${out} ${fmt.unit}` : out;
}

/** Evaluate `$math` directive using pure zero-eval `evaluateSafeExpr`. */
export function evaluateMath(
  math: MathDirective | undefined,
  state: Record<string, unknown>,
  extraVars?: Record<string, number>,
): number | null {
  if (!math?.expr) return null;
  const resolved: Record<string, number> = { ...(extraVars ?? {}) };
  for (const [key, source] of Object.entries(math.vars ?? {})) {
    if (key === "aggregate" && extraVars) continue;
    if (typeof source === "number" && Number.isFinite(source)) {
      resolved[key] = source;
    } else if (typeof source === "string" && source.startsWith("/")) {
      const val = parseNumeric(getPointerValue(state, source));
      if (val !== null) resolved[key] = val;
    }
  }
  return evaluateSafeExpr(math.expr, resolved);
}

/**
 * Evaluate `$aggregate` directive over rows while strictly respecting Avelis's governed non-additive guard.
 * Refuses client-side `sum` when dataset is truncated, `denominator_ok === false`, or column unit is non-additive.
 */
export function evaluateAggregate(
  agg: AggregateDirective | undefined,
  columns: readonly string[],
  rows: readonly unknown[][],
  units?: Record<string, { kind?: string | null }>,
  provenance?: DirectiveProvenanceLike,
): AggregateResult | undefined {
  if (!agg) return undefined;
  if (agg.op === "count") {
    return { op: "count", column: agg.column, value: rows.length };
  }
  const col = agg.column;
  if (!col) return { op: agg.op, value: null, blocked: true, reason: "missing_column" };
  const idx = columns.indexOf(col);
  if (idx < 0) return { op: agg.op, column: col, value: null, blocked: true, reason: "unknown_column" };

  const unitKind = String(units?.[col]?.kind ?? "").toLowerCase();
  const nonAdditive =
    provenance?.additive === false ||
    provenance?.denominator_ok === false ||
    provenance?.truncated === true ||
    NON_ADDITIVE_KINDS.has(unitKind);

  if (agg.op === "sum" && nonAdditive) {
    return { op: "sum", column: col, value: null, blocked: true, reason: "non_additive_or_truncated" };
  }

  const nums: number[] = [];
  for (const row of rows) {
    const n = parseNumeric(row[idx]);
    if (n !== null) nums.push(n);
  }
  if (!nums.length) return { op: agg.op, column: col, value: null };

  switch (agg.op) {
    case "sum":
      return { op: "sum", column: col, value: nums.reduce((a, b) => a + b, 0) };
    case "avg":
      return { op: "avg", column: col, value: nums.reduce((a, b) => a + b, 0) / nums.length };
    case "min":
      return { op: "min", column: col, value: Math.min(...nums) };
    case "max":
      return { op: "max", column: col, value: Math.max(...nums) };
    default:
      return { op: agg.op, column: col, value: null };
  }
}

function matchesFilterRule(cell: unknown, boundValue: unknown, op: FilterRule["op"]): boolean {
  // Empty / unset state means "no active filter" (pass through all rows).
  if (boundValue === undefined || boundValue === null || boundValue === "") return true;
  if (Array.isArray(boundValue) && boundValue.length === 0) return true;

  const effectiveOp = op ?? (Array.isArray(boundValue) ? "in" : typeof boundValue === "object" ? "range" : "eq");
  const cellStr = String(cell ?? "");

  switch (effectiveOp) {
    case "in": {
      const list = Array.isArray(boundValue) ? boundValue.map(String) : [String(boundValue)];
      return list.includes(cellStr);
    }
    case "eq":
      return cellStr === String(boundValue);
    case "neq":
      return cellStr !== String(boundValue);
    case "contains":
      return cellStr.toLocaleLowerCase().includes(String(boundValue).toLocaleLowerCase());
    case "range": {
      if (typeof boundValue !== "object" || boundValue === null) return true;
      const range = boundValue as { from?: unknown; to?: unknown; start?: unknown; end?: unknown };
      const lo = range.from ?? range.start;
      const hi = range.to ?? range.end;
      if (lo == null && hi == null) return true;
      const numCell = parseNumeric(cell);
      const numLo = lo != null ? parseNumeric(lo) : null;
      const numHi = hi != null ? parseNumeric(hi) : null;
      if (numCell !== null && (numLo !== null || numHi !== null)) {
        if (numLo !== null && numCell < numLo) return false;
        if (numHi !== null && numCell > numHi) return false;
        return true;
      }
      // ISO date / lexicographical range comparison (e.g. YYYY-MM-DD)
      if (lo != null && cellStr < String(lo)) return false;
      if (hi != null && cellStr > String(hi)) return false;
      return true;
    }
    default:
      return true;
  }
}

/** Collect every JSON Pointer referenced by a node's directives for fine-grained path subscription. */
export function directiveBoundPaths(directives: NodeDirectives | undefined): string[] {
  if (!directives) return [];
  const paths = new Set<string>();
  if (directives.$cond?.path) paths.add(directives.$cond.path);
  if (directives.$filter) {
    const rules = Array.isArray(directives.$filter) ? directives.$filter : [directives.$filter];
    for (const r of rules) if (r.bind_path) paths.add(r.bind_path);
  }
  if (directives.$sort?.bind_path) paths.add(directives.$sort.bind_path);
  if (directives.$math?.vars) {
    for (const v of Object.values(directives.$math.vars)) {
      if (typeof v === "string" && v.startsWith("/")) paths.add(v);
    }
  }
  return [...paths];
}

/**
 * Apply `$cond`, `$filter`, `$sort`, `$aggregate`, and `$math` reactively to a bound dataset.
 * Never mutates the original dataset; marks `locallyFiltered: true` whenever any row is filtered out.
 */
export function applyDatasetDirectives<T extends DirectiveDatasetLike>(
  dataset: T | undefined,
  directives: NodeDirectives | undefined,
  state: Record<string, unknown>,
  provenance?: DirectiveProvenanceLike,
): AppliedDatasetDirectives<T> {
  const visible = evaluateCond(directives?.$cond, state);
  const originalRows = dataset?.rows ?? [];
  const columns = dataset?.columns ?? [];

  if (!dataset || !directives) {
    return {
      dataset: dataset as T,
      visible,
      locallyFiltered: false,
      locallySorted: false,
      originalCount: originalRows.length,
      filteredCount: originalRows.length,
    };
  }

  let rows = originalRows;
  let locallyFiltered = false;
  let locallySorted = false;

  if (directives.$filter) {
    const rules = Array.isArray(directives.$filter) ? directives.$filter : [directives.$filter];
    const activeRules = rules
      .map((rule) => ({
        rule,
        colIdx: columns.indexOf(rule.column),
        bound: getPointerValue(state, rule.bind_path),
      }))
      .filter(
        ({ colIdx, bound }) =>
          colIdx >= 0 &&
          bound !== undefined &&
          bound !== null &&
          bound !== "" &&
          (!Array.isArray(bound) || bound.length > 0),
      );
    if (activeRules.length > 0) {
      rows = originalRows.filter((row) =>
        activeRules.every(({ rule, colIdx, bound }) => matchesFilterRule(row[colIdx], bound, rule.op)),
      );
      locallyFiltered = true;
    }
  }

  if (directives.$sort) {
    const boundCol = directives.$sort.bind_path ? getPointerValue(state, directives.$sort.bind_path) : undefined;
    const sortCol = typeof boundCol === "string" && columns.includes(boundCol) ? boundCol : directives.$sort.column;
    const sortIdx = sortCol ? columns.indexOf(sortCol) : -1;
    if (sortIdx >= 0) {
      const mult = directives.$sort.order === "asc" ? 1 : -1;
      rows = [...rows].sort((a, b) => {
        const na = parseNumeric(a[sortIdx]);
        const nb = parseNumeric(b[sortIdx]);
        if (na !== null && nb !== null) return (na - nb) * mult;
        return String(a[sortIdx] ?? "").localeCompare(String(b[sortIdx] ?? "")) * mult;
      });
      locallySorted = true;
    }
  }

  const aggregate = evaluateAggregate(directives.$aggregate, columns, rows, dataset.units, {
    ...provenance,
    truncated: !!(provenance?.truncated || dataset.truncated || (dataset.row_count ?? 0) > originalRows.length),
  });
  const mathValue = aggregate?.blocked ? null : evaluateMath(
    directives.$math,
    state,
    aggregate?.value != null ? { aggregate: aggregate.value } : undefined,
  );

  // When locally filtered, also narrow embedded chart category/series slices if categories match row dim 0.
  let nextDataset: T = dataset;
  if (locallyFiltered || locallySorted) {
    nextDataset = {
      ...dataset,
      rows,
      row_count: rows.length,
    };
  }

  return {
    dataset: nextDataset,
    visible,
    locallyFiltered,
    locallySorted,
    originalCount: originalRows.length,
    filteredCount: rows.length,
    aggregate,
    mathValue,
  };
}
