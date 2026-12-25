// 图表基础件的纯函数：不引 React、不读 DOM，便于 node 单测（geometry.test.mjs）。

export type KpiPolarity = "up-good" | "down-good" | "neutral";
export type DeltaTone = "ok" | "danger" | "neutral";

/** 变化的好坏只看期望方向：up-good 时上升为好；方向未知、无变化或无法比较时中性。 */
export function deltaTone(value: number | null | undefined, polarity: KpiPolarity = "neutral"): DeltaTone {
  if (value == null || !Number.isFinite(value) || value === 0 || polarity === "neutral") return "neutral";
  return (value > 0) === (polarity === "up-good") ? "ok" : "danger";
}

/** 没给显示文字时的兜底：带正负号，负号用数学减号。 */
export function signed(value: number): string {
  if (value > 0) return `+${value}`;
  if (value < 0) return `−${Math.abs(value)}`;
  return "0";
}

/** 迷你趋势线画布的逻辑宽度（viewBox），实际宽度随容器拉伸。 */
export const SPARK_WIDTH = 100;

export type SparkGeometry = { line: string; area: string; last: { x: number; y: number } | null; target: number | null };

/** 把数值映射到 100 × height 的画布：上下各留 pad，空值把线断成多段，目标值计入值域。 */
export function sparkGeometry(values: readonly (number | null | undefined)[], height: number,
  target: number | null = null, pad = 3): SparkGeometry {
  const W = SPARK_WIDTH;
  const finite = values.filter((v): v is number => typeof v === "number" && Number.isFinite(v));
  if (!finite.length) return { line: "", area: "", last: null, target: null };
  const hasTarget = target != null && Number.isFinite(target);
  const domain = hasTarget ? [...finite, target] : finite;
  const lo = Math.min(...domain), hi = Math.max(...domain);
  const step = values.length > 1 ? W / (values.length - 1) : 0;
  const y = (v: number) => hi === lo ? height / 2 : pad + (1 - (v - lo) / (hi - lo)) * (height - pad * 2);
  const r = (n: number) => Math.round(n * 100) / 100;
  const segments: { x: number; y: number }[][] = [];
  let current: { x: number; y: number }[] = [];
  values.forEach((v, i) => {
    if (typeof v === "number" && Number.isFinite(v)) current.push({ x: values.length > 1 ? i * step : W / 2, y: y(v) });
    else if (current.length) { segments.push(current); current = []; }
  });
  if (current.length) segments.push(current);
  // 孤立点画成极短线段，配圆头显示为一个点
  const line = segments.map((seg) => seg.map((p, k) => `${k ? "L" : "M"}${r(p.x)} ${r(p.y)}`).join(" ")
    + (seg.length === 1 ? " h0.01" : "")).join(" ");
  const area = segments.filter((seg) => seg.length > 1).map((seg) =>
    `M${r(seg[0].x)} ${height} ` + seg.map((p) => `L${r(p.x)} ${r(p.y)}`).join(" ") + ` L${r(seg.at(-1)!.x)} ${height} Z`).join(" ");
  const tail = segments.at(-1)?.at(-1) ?? null;
  return { line, area, last: tail && { x: r(tail.x), y: r(tail.y) }, target: hasTarget ? r(y(target)) : null };
}
