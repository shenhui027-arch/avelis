// 迷你趋势线：纯 SVG，不依赖 ECharts。横向拉伸铺满容器，线宽与端点用 non-scaling-stroke 保持像素不变。
// 颜色全部经 currentColor 取自令牌（text-accent / text-ok …），不写死色值；空值断开线段，不用 0 补。
import { useId } from "react";

import { SPARK_WIDTH as W, sparkGeometry } from "./geometry";

export type SparklineTone = "accent" | "neutral" | "ok" | "danger" | "warn";

const TONE: Record<SparklineTone, string> = {
  accent: "text-accent",
  neutral: "text-viz-neutral",
  ok: "text-ok",
  danger: "text-danger",
  warn: "text-warn",
};

export type SparklineProps = {
  values: readonly (number | null | undefined)[];
  tone?: SparklineTone;
  /** 线下渐变填充（约 16% → 0）。 */
  area?: boolean;
  /** 像素高度，默认 32；宽度随容器。 */
  height?: number;
  /** 可选的目标线（同一量纲的数值），画成细虚线。 */
  target?: number | null;
  /** 无障碍名称；不传时视为装饰图形。 */
  label?: string;
  className?: string;
};

export function Sparkline({ values, tone = "accent", area = false, height = 32, target = null, label, className }: SparklineProps) {
  const id = useId();
  const g = sparkGeometry(values, height, target);
  const gradient = `spark-${id.replace(/:/g, "")}`;
  return (
    <svg
      className={["block w-full overflow-visible", TONE[tone], className].filter(Boolean).join(" ")}
      style={{ height }}
      viewBox={`0 0 ${W} ${height}`}
      preserveAspectRatio="none"
      role={label ? "img" : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
      focusable="false"
    >
      {area && g.area ? (
        <>
          <defs>
            <linearGradient id={gradient} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0" stopColor="currentColor" stopOpacity={0.16} />
              <stop offset="1" stopColor="currentColor" stopOpacity={0} />
            </linearGradient>
          </defs>
          <path d={g.area} fill={`url(#${gradient})`} stroke="none" />
        </>
      ) : null}
      {g.target != null ? (
        <line x1={0} x2={W} y1={g.target} y2={g.target} className="text-fg-tertiary" stroke="currentColor"
          strokeWidth={1} strokeDasharray="3 3" vectorEffect="non-scaling-stroke" />
      ) : null}
      {g.line ? (
        <path d={g.line} fill="none" stroke="currentColor" strokeWidth={1.5} strokeLinejoin="round" strokeLinecap="round"
          vectorEffect="non-scaling-stroke" />
      ) : null}
      {/* 末点：零长度线段配圆头，在拉伸的画布里仍是正圆 */}
      {g.last ? (
        <path d={`M${g.last.x} ${g.last.y} h0`} stroke="currentColor" strokeWidth={4} strokeLinecap="round"
          vectorEffect="non-scaling-stroke" />
      ) : null}
    </svg>
  );
}

export default Sparkline;
