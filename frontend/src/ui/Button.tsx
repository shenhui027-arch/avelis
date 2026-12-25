import { forwardRef, type ComponentPropsWithoutRef, type ReactNode } from "react";
import { cn, focusRing } from "./cn";
import { Spinner } from "./Spinner";
import { Tooltip, type TooltipProps } from "./Tooltip";

export type ButtonVariant = "primary" | "secondary" | "ghost" | "subtle" | "danger" | "link";
export type ButtonSize = "xs" | "sm" | "md" | "lg";

const VARIANT: Record<ButtonVariant, string> = {
  primary: "bg-accent-solid text-on-primary hover:bg-accent-solid-hover",
  secondary: "border border-line bg-surface text-fg hover:border-line-strong hover:bg-raised",
  ghost: "text-fg-secondary hover:bg-raised hover:text-fg aria-expanded:bg-raised aria-expanded:text-fg",
  subtle: "bg-raised text-fg hover:bg-active",
  danger: "bg-danger-solid text-on-accent hover:bg-danger-solid-hover",
  link: "h-auto px-0 text-accent-text underline-offset-2 hover:underline",
};

const SIZE: Record<ButtonSize, string> = {
  xs: "h-6 gap-1 px-2 text-caption-strong",
  sm: "h-(--size-control-sm) gap-1.5 px-2.5 text-body-compact-strong",
  md: "h-(--size-control-md) gap-1.5 px-3 text-body-compact-strong",
  lg: "h-(--size-control-lg) gap-2 px-4 text-body-strong",
};

const ICON_SIZE: Record<ButtonSize, string> = {
  xs: "[&_svg]:size-3.5",
  sm: "[&_svg]:size-3.5",
  md: "[&_svg]:size-4",
  lg: "[&_svg]:size-4",
};

const BASE =
  "avu-reset relative inline-flex shrink-0 cursor-pointer select-none items-center justify-center whitespace-nowrap rounded-sm " +
  "transition-[color,background-color,border-color,transform] duration-150 ease-[var(--ease-out)] " +
  "active:scale-[0.98] disabled:active:scale-100 data-[loading]:active:scale-100 " +
  "motion-reduce:transition-none motion-reduce:duration-0 motion-reduce:active:scale-100 " +
  "disabled:cursor-not-allowed disabled:opacity-50 aria-disabled:cursor-not-allowed aria-disabled:opacity-50 " +
  "data-[loading]:cursor-progress data-[loading]:opacity-100 [&_svg]:shrink-0 " +
  focusRing;

/** 按钮外观类名：给 <a>/<Link> 等非 button 元素套同样的样式。 */
export function buttonClass({ variant = "secondary", size = "md", block, className }: {
  variant?: ButtonVariant;
  size?: ButtonSize;
  block?: boolean;
  className?: string;
} = {}) {
  return cn(BASE, SIZE[size], ICON_SIZE[size], VARIANT[variant], block && "w-full", className);
}

export interface ButtonProps extends ComponentPropsWithoutRef<"button"> {
  variant?: ButtonVariant;
  size?: ButtonSize;
  /** 加载中：显示 Spinner、禁用点击、aria-busy。 */
  loading?: boolean;
  iconStart?: ReactNode;
  iconEnd?: ReactNode;
  /** 占满容器宽度。 */
  block?: boolean;
}

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = "secondary", size = "md", loading, iconStart, iconEnd, block, disabled, className, children, type = "button", ...rest },
  ref,
) {
  return (
    <button
      ref={ref}
      type={type}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      data-loading={loading ? "" : undefined}
      data-variant={variant}
      className={buttonClass({ variant, size, block, className })}
      {...rest}
    >
      {loading ? <Spinner size={size === "lg" ? "md" : "sm"} label={null} /> : iconStart}
      {children}
      {iconEnd}
    </button>
  );
});

const ICON_BUTTON_SIZE: Record<ButtonSize, string> = {
  xs: "size-6 rounded-xs [&_svg]:size-3.5",
  sm: "size-(--size-control-sm) [&_svg]:size-4",
  md: "size-(--size-control-md) [&_svg]:size-4",
  lg: "size-(--size-control-lg) [&_svg]:size-5",
};

export interface IconButtonProps extends Omit<ComponentPropsWithoutRef<"button">, "children" | "aria-label"> {
  /** 必填：读屏名称，同时作为 Tooltip 文案。 */
  label: string;
  icon: ReactNode;
  variant?: Exclude<ButtonVariant, "link">;
  size?: ButtonSize;
  loading?: boolean;
  /** 覆盖 Tooltip 文案（默认 label）；传 null 关闭 Tooltip。 */
  tooltip?: ReactNode | null;
  tooltipSide?: TooltipProps["side"];
  /** 切换型按钮的按下状态。 */
  pressed?: boolean;
}

export const IconButton = forwardRef<HTMLButtonElement, IconButtonProps>(function IconButton(
  { label, icon, variant = "ghost", size = "md", loading, tooltip, tooltipSide, pressed, disabled, className, type = "button", ...rest },
  ref,
) {
  const button = (
    <button
      ref={ref}
      type={type}
      aria-label={label}
      aria-pressed={pressed}
      aria-busy={loading || undefined}
      data-loading={loading ? "" : undefined}
      disabled={disabled || loading}
      className={cn(
        BASE,
        VARIANT[variant],
        ICON_BUTTON_SIZE[size],
        "px-0",
        pressed && "bg-active text-accent-text hover:bg-active",
        className,
      )}
      {...rest}
    >
      {loading ? <Spinner size="sm" label={null} /> : icon}
    </button>
  );
  return (
    <Tooltip content={tooltip === undefined ? label : tooltip} side={tooltipSide}>
      {button}
    </Tooltip>
  );
});
