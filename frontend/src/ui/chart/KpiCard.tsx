// 指标卡：标题、读数（text-figure + tabular-nums）、单位、同比 / 环比变化（自动箭头，好坏按 polarity 着色）、
// 迷你趋势线、可选目标线、来源角标插槽与加载骨架。文案全部由 props 传入；只用 en.json 里已有的键做无障碍文字。
// 不依赖 src/ui 其余组件，卡片样式与 ChartFrame 一致：bg-surface、1px border-line-subtle、rounded-lg、静止无阴影。
import { ArrowDown, ArrowUp, Minus } from "lucide-react";
import type { ReactNode } from "react";

import { t } from "../../i18n";
import { deltaTone, signed, type DeltaTone, type KpiPolarity } from "./geometry";
import { Sparkline, type SparklineTone } from "./Sparkline";

export type KpiDelta = {
  /** 变化量或变化率，只用于判断方向与好坏；为空表示无法比较。 */
  value: number | null | undefined;
  /** 显示文字（已格式化，如 "+12.3%"）；不传时按数值加正负号显示。 */
  text?: ReactNode;
  /** 比较口径，如“同比”“环比”“vs. prior”。 */
  label?: ReactNode;
};

export type KpiTarget = {
  /** 与趋势同一量纲的目标值；给出时在迷你趋势线上画虚线。 */
  value?: number | null;
  /** 目标的显示文字，如“目标 1,200 万”。 */
  label?: ReactNode;
};

export type KpiCardProps = {
  title: ReactNode;
  /** 已格式化的读数；为空时显示“—”。 */
  value: ReactNode;
  unit?: ReactNode;
  delta?: KpiDelta | readonly KpiDelta[];
  /** 期望方向：up-good 越高越好、down-good 越低越好、neutral 不着色。默认 neutral。 */
  polarity?: KpiPolarity;
  trend?: readonly (number | null | undefined)[];
  trendTone?: SparklineTone;
  target?: KpiTarget;
  /** 右上角来源角标插槽（如数据源徽标、口径链接）。 */
  source?: ReactNode;
  loading?: boolean;
  footer?: ReactNode;
  /** card：独立描边圆角卡（默认）；strip：无外框无圆角，用于单外框细线分隔的指标条。 */
  variant?: "card" | "strip";
  className?: string;
};

const TONE_CLASS: Record<DeltaTone, string> = { ok: "text-ok", danger: "text-danger", neutral: "text-fg-tertiary" };

function Delta({ delta, polarity }: { delta: KpiDelta; polarity: KpiPolarity }) {
  const v = delta.value;
  const comparable = v != null && Number.isFinite(v);
  const tone = deltaTone(v, polarity);
  const Icon = !comparable || v === 0 ? Minus : v > 0 ? ArrowUp : ArrowDown;
  const direction = !comparable ? "" : v > 0 ? t("上升") : v < 0 ? t("下降") : t("无变化");
  return (
    <span className="inline-flex items-center gap-1 text-caption">
      <span className={`inline-flex items-center gap-0.5 text-caption-strong tabular-nums ${TONE_CLASS[tone]}`}>
        <Icon aria-hidden size={12} strokeWidth={2.25} />
        {direction ? <span className="sr-only">{direction}</span> : null}
        {delta.text ?? (comparable ? signed(v) : "—")}
      </span>
      {delta.label ? <span className="text-fg-tertiary">{delta.label}</span> : null}
    </span>
  );
}

const CARD = "relative flex min-w-0 flex-col gap-2 rounded-lg border border-line-subtle bg-surface p-4";
const STRIP = "relative flex min-w-0 flex-col gap-2 bg-surface p-4";

export function KpiCard({
  title, value, unit, delta, polarity = "neutral", trend, trendTone = "accent", target, source, loading = false, footer, variant = "card", className,
}: KpiCardProps) {
  const card = [variant === "strip" ? STRIP : CARD, className].filter(Boolean).join(" ");
  if (loading) {
    return (
      <div className={card} aria-busy="true">
        <span className="sr-only">{t("加载中")}</span>
        <div className="h-3 w-24 rounded-sm bg-raised motion-safe:animate-pulse" />
        <div className="h-7 w-32 rounded-sm bg-raised motion-safe:animate-pulse" />
        <div className="h-3 w-20 rounded-sm bg-raised motion-safe:animate-pulse" />
        {trend ? <div className="h-8 w-full rounded-sm bg-raised motion-safe:animate-pulse" /> : null}
      </div>
    );
  }
  const deltas = delta == null ? [] : Array.isArray(delta) ? (delta as readonly KpiDelta[]) : [delta as KpiDelta];
  const empty = value == null || value === "";
  return (
    <div className={card}>
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0 truncate text-caption text-fg-tertiary">{title}</div>
        {source ? <div className="shrink-0 text-micro text-fg-tertiary">{source}</div> : null}
      </div>
      <div className="flex min-w-0 flex-wrap items-baseline gap-x-1">
        <span className="min-w-0 text-figure tabular-nums text-fg [overflow-wrap:anywhere]">{empty ? "—" : value}</span>
        {unit && !empty ? <span className="min-w-0 text-body-compact text-fg-tertiary [overflow-wrap:anywhere]">{unit}</span> : null}
      </div>
      {deltas.length || target?.label ? (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          {deltas.map((d, i) => <Delta key={i} delta={d} polarity={polarity} />)}
          {target?.label ? <span className="text-caption text-fg-tertiary tabular-nums">{target.label}</span> : null}
        </div>
      ) : null}
      {trend && trend.length ? (
        <Sparkline values={trend} tone={trendTone} area height={32} target={target?.value ?? null} className="mt-1" />
      ) : null}
      {footer ? <div className="mt-auto border-t border-line-subtle pt-2 text-caption text-fg-tertiary">{footer}</div> : null}
    </div>
  );
}

export default KpiCard;
