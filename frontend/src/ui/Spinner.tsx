import { forwardRef, type ComponentPropsWithoutRef } from "react";
import { t } from "../i18n";
import { cn } from "./cn";

const SPINNER_SIZE = { xs: "size-3", sm: "size-3.5", md: "size-4", lg: "size-5", xl: "size-6" } as const;

export interface SpinnerProps extends Omit<ComponentPropsWithoutRef<"span">, "children"> {
  size?: keyof typeof SPINNER_SIZE;
  /** 读屏文案，默认「加载中…」；传 null 表示装饰性（父元素已有说明）。 */
  label?: string | null;
}

/** 圆环加载指示，颜色随 currentColor。 */
export const Spinner = forwardRef<HTMLSpanElement, SpinnerProps>(function Spinner(
  { size = "md", label, className, ...rest },
  ref,
) {
  const text = label === undefined ? t("加载中…") : label;
  return (
    <span
      ref={ref}
      role={text ? "status" : undefined}
      aria-label={text ?? undefined}
      aria-hidden={text ? undefined : true}
      className={cn("inline-flex shrink-0 items-center justify-center", SPINNER_SIZE[size], className)}
      {...rest}
    >
      <svg viewBox="0 0 16 16" fill="none" className="avu-spin size-full">
        <circle cx="8" cy="8" r="6.25" stroke="currentColor" strokeOpacity="0.22" strokeWidth="1.75" />
        <path d="M14.25 8A6.25 6.25 0 0 0 8 1.75" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" />
      </svg>
    </span>
  );
});
