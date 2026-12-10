import type { UnitMeta } from "../../numbers";

// 结果表格的条件格式：单元格内条形与合计行。
// 条形只画在“量”上（不画变化、变化率、时间与维度），且整列非负；合计只对登记为可加的列求和，
// 有时间列时还要求跨期聚合为求和（与 ask/insights.py 一致），结果被截断时不算。

export type TableInput = {
  columns: string[];
  rows: unknown[][];
  /** 没有列角色的历史答案按前几列作维度。 */
  dimensions: number;
  roles: Record<string, string | undefined>;
  units?: Record<string, UnitMeta>;
  additive: Record<string, boolean | undefined>;
  /** 度量跨期的聚合方式；可加只说明跨成员可加，跨期还要看它（存量指标取期末或平均，不能跨期相加）。 */
  timeAggregations?: Record<string, string | null | undefined>;
  truncated?: boolean;
};

const NOT_MAGNITUDE = new Set(["change", "rate", "time", "dimension"]);

export function isDimensionColumn(role: string | undefined, index: number, legacyCount: number): boolean {
  return role === undefined ? index < legacyCount : role === "dimension" || role === "time";
}

/** 有限数值；字符串数字可以，空串与文字不是（与 numbers.toNumber 一致）。 */
function numeric(value: unknown): number | null {
  if (typeof value === "number") return Number.isFinite(value) ? value : null;
  if (typeof value === "string" && value.trim() !== "") {
    const n = Number(value);
    return Number.isFinite(n) ? n : null;
  }
  return null;
}

/** 占比的满格值是整体 1；其余非负数量按同列最大值比较。没有可解释尺度的列只显示文字。 */
export function barScales(input: TableInput): (number | null)[] {
  return input.columns.map((column, index) => {
    const role = input.roles[column];
    const unit = input.units?.[column];
    if (isDimensionColumn(role, index, input.dimensions) || NOT_MAGNITUDE.has(role ?? "")) return null;
    if (unit?.kind === "delta" || unit?.kind === "rate_change" || (unit?.kind === "ratio" && !unit.unit && role !== "share")) return null;
    const values = input.rows.map((row) => numeric(row[index])).filter((v): v is number => v != null);
    if (values.length < 2 || values.some((v) => v < 0)) return null;
    const max = Math.max(...values);
    if (role === "share" || unit?.kind === "share") return max <= 1 ? 1 : null;
    return max > 0 ? max : null;
  });
}

/** 条形长度（0–1）：满格值缺失或单元格不是数值时为 null。 */
export function barRatio(value: unknown, max: number | null): number | null {
  const n = numeric(value);
  return max == null || n == null ? null : Math.min(1, Math.max(0, n / max));
}

/**
 * 合计行：只对登记为可加的列求和，其余为 null；没有任何可加列、少于两行或结果被截断时返回 null。
 * label 是放“合计”二字的列下标，优先放在维度列。
 */
export function columnTotals(input: TableInput): { values: (number | null)[]; label: number } | null {
  if (input.rows.length < 2 || input.truncated) return null;
  // 与后端 ask/insights.py 一致：有时间列时，只有跨期聚合为 sum 的列可以合计；只有一期时任何已知的聚合方式都可以
  const time = input.columns.findIndex((column) => input.roles[column] === "time");
  const onePeriod = time >= 0 && input.rows[0][time] != null && input.rows.every((row) => row[time] === input.rows[0][time]);
  const acrossTime = (column: string) => {
    if (time < 0) return true;
    const aggregation = input.timeAggregations?.[column];
    return aggregation === "sum" || (aggregation != null && onePeriod);
  };
  const values = input.columns.map((column, index) => {
    if (isDimensionColumn(input.roles[column], index, input.dimensions) || input.additive[column] !== true || NOT_MAGNITUDE.has(input.roles[column] ?? "")) return null;
    if (!acrossTime(column)) return null;
    const present = input.rows.map((row) => numeric(row[index])).filter((v): v is number => v != null);
    return present.length ? present.reduce((sum, v) => sum + v, 0) : null;
  });
  if (!values.some((v) => v != null)) return null;
  const dimension = input.columns.findIndex((column, index) => isDimensionColumn(input.roles[column], index, input.dimensions));
  return { values, label: dimension >= 0 ? dimension : values[0] == null ? 0 : -1 };
}
