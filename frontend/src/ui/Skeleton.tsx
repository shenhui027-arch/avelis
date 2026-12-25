import { forwardRef, type ComponentPropsWithoutRef, type CSSProperties } from "react";
import { t } from "../i18n";
import { cn } from "./cn";

export interface SkeletonProps extends ComponentPropsWithoutRef<"div"> {
  /** text：行高文字条；block：块；circle：头像。 */
  variant?: "text" | "block" | "circle";
  width?: CSSProperties["width"];
  height?: CSSProperties["height"];
  /** variant=text 时渲染多行，最后一行 60% 宽。 */
  lines?: number;
}

/** 骨架占位：保持最终布局尺寸，避免加载完成时跳动。 */
export const Skeleton = forwardRef<HTMLDivElement, SkeletonProps>(function Skeleton(
  { variant = "text", width, height, lines = 1, className, style, ...rest },
  ref,
) {
  const shape = variant === "circle" ? "rounded-full" : variant === "block" ? "rounded-md" : "h-3.5 rounded-xs";
  if (variant === "text" && lines > 1) {
    return (
      <div ref={ref} role="status" aria-label={t("加载中…")} className={cn("flex flex-col gap-2", className)} style={{ width, ...style }} {...rest}>
        {Array.from({ length: lines }, (_, i) => (
          <div key={i} className={cn("avu-skeleton", shape)} style={{ width: i === lines - 1 ? "60%" : "100%", height }} />
        ))}
      </div>
    );
  }
  return (
    <div
      ref={ref}
      aria-hidden
      className={cn("avu-skeleton", shape, variant === "circle" && !width && "size-8", className)}
      style={{ width, height, ...style }}
      {...rest}
    />
  );
});
