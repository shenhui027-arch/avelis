import { forwardRef, type ComponentPropsWithoutRef, type ReactNode } from "react";
import { cn } from "./cn";

export type Tone = "neutral" | "accent" | "ok" | "warn" | "danger";
export type BadgeAppearance = "soft" | "solid" | "outline";

const BADGE: Record<BadgeAppearance, Record<Tone, string>> = {
  soft: {
    neutral: "bg-raised text-fg-secondary",
    accent: "bg-accent-subtle text-accent-text",
    ok: "bg-ok-subtle text-ok",
    warn: "bg-warn-subtle text-warn",
    danger: "bg-danger-subtle text-danger",
  },
  // 实底：文字用 surface 色，深浅主题下都与语义色形成对比。
  solid: {
    neutral: "bg-fg-secondary text-surface",
    accent: "bg-accent-solid text-on-accent",
    ok: "bg-ok text-surface",
    warn: "bg-warn text-surface",
    danger: "bg-danger-solid text-on-accent",
  },
  outline: {
    neutral: "border-line text-fg-secondary",
    accent: "border-accent text-accent-text",
    ok: "border-ok text-ok",
    warn: "border-warn text-warn",
    danger: "border-danger text-danger",
  },
};

const DOT: Record<Tone, string> = {
  neutral: "bg-fg-tertiary",
  accent: "bg-accent",
  ok: "bg-ok",
  warn: "bg-warn",
  danger: "bg-danger",
};

export interface BadgeProps extends ComponentPropsWithoutRef<"span"> {
  tone?: Tone;
  /** soft（默认）/ solid / outline。 */
  variant?: BadgeAppearance;
  size?: "sm" | "md";
  /** 前置圆点（状态类徽标）。 */
  dot?: boolean;
  icon?: ReactNode;
  /** 等宽数字（计数徽标）。 */
  numeric?: boolean;
}

/** 徽标 / 标签（胶囊形，只用于状态与分类，不可点击；可点击请用 Button）。 */
export const Badge = forwardRef<HTMLSpanElement, BadgeProps>(function Badge(
  { tone = "neutral", variant = "soft", size = "md", dot, icon, numeric, className, children, ...rest },
  ref,
) {
  return (
    <span
      ref={ref}
      data-tone={tone}
      className={cn(
        "inline-flex max-w-full shrink-0 items-center gap-1 whitespace-nowrap rounded-full border border-transparent align-middle [&_svg]:shrink-0",
        size === "sm" ? "h-[18px] px-1.5 text-micro [&_svg]:size-3" : "h-5 px-2 text-caption-strong [&_svg]:size-3.5",
        BADGE[variant][tone],
        numeric && "tabular-nums",
        className,
      )}
      {...rest}
    >
      {dot ? <span aria-hidden className={cn("size-1.5 shrink-0 rounded-full", variant === "solid" ? "bg-current" : DOT[tone])} /> : null}
      {icon}
      {children !== undefined && children !== null ? <span className="truncate">{children}</span> : null}
    </span>
  );
});

export interface StatusDotProps extends ComponentPropsWithoutRef<"span"> {
  tone?: Tone;
  size?: "sm" | "md";
  /** 外圈呼吸（运行中）。 */
  pulse?: boolean;
  /** 跟随的文字；不传时请给 aria-label。 */
  label?: ReactNode;
}

export const StatusDot = forwardRef<HTMLSpanElement, StatusDotProps>(function StatusDot(
  { tone = "neutral", size = "md", pulse, label, className, ...rest },
  ref,
) {
  return (
    <span
      ref={ref}
      role={label || !rest["aria-label"] ? undefined : "img"}
      className={cn("inline-flex items-center gap-1.5 text-body-compact text-fg-secondary", className)}
      {...rest}
    >
      <span aria-hidden className={cn("relative inline-flex shrink-0", size === "sm" ? "size-1.5" : "size-2")}>
        {pulse ? <span className={cn("absolute inset-0 animate-ping rounded-full opacity-60", DOT[tone])} /> : null}
        <span className={cn("relative inline-flex size-full rounded-full", DOT[tone])} />
      </span>
      {label}
    </span>
  );
});

export interface KbdProps extends ComponentPropsWithoutRef<"kbd"> {
  size?: "sm" | "md";
  /** 组合键，例如 ["⌘", "K"]；与 children 二选一。 */
  keys?: string[];
}

/** 键盘按键提示。 */
export const Kbd = forwardRef<HTMLElement, KbdProps>(function Kbd({ size = "md", keys, className, children, ...rest }, ref) {
  const cls = cn(
    "inline-flex items-center justify-center rounded-xs border border-line bg-raised font-code text-fg-secondary",
    size === "sm" ? "h-4 min-w-4 px-1 text-mono-micro" : "h-5 min-w-5 px-1.5 text-mono",
  );
  if (keys?.length) {
    return (
      <kbd ref={ref} className={cn("inline-flex items-center gap-0.5 font-code", className)} {...rest}>
        {keys.map((k, i) => <kbd key={i} className={cls}>{k}</kbd>)}
      </kbd>
    );
  }
  return <kbd ref={ref} className={cn(cls, className)} {...rest}>{children}</kbd>;
});
