import { Inbox, Lock, RotateCw, TriangleExclamationPoint } from "lucide-react";
import { forwardRef, type ComponentPropsWithoutRef, type ReactNode } from "react";
import { t } from "../i18n";
import { Button } from "./Button";
import { cn } from "./cn";
import { Skeleton } from "./Skeleton";
import { Spinner } from "./Spinner";

export interface EmptyStateProps extends Omit<ComponentPropsWithoutRef<"div">, "title"> {
  icon?: ReactNode;
  title?: ReactNode;
  description?: ReactNode;
  /** 主操作 / 次操作按钮。 */
  actions?: ReactNode;
  /** sm：表格/卡片内；md：区块；lg：整页。 */
  size?: "sm" | "md" | "lg";
  /** 加虚线框（拖放区 / 空白画布）。 */
  bordered?: boolean;
}

/** 空状态：说明为什么空、下一步做什么。 */
export const EmptyState = forwardRef<HTMLDivElement, EmptyStateProps>(function EmptyState(
  { icon, title, description, actions, size = "md", bordered, className, children, ...rest },
  ref,
) {
  return (
    <div
      ref={ref}
      className={cn(
        "flex flex-col items-center justify-center text-center",
        size === "sm" ? "gap-1.5 px-4 py-6" : size === "md" ? "gap-2 px-6 py-10" : "gap-3 px-6 py-20",
        bordered && "rounded-lg border border-dashed border-line",
        className,
      )}
      {...rest}
    >
      {icon !== null ? (
        <span
          aria-hidden
          className={cn(
            "mb-1 flex items-center justify-center rounded-md border border-line-subtle bg-raised text-fg-tertiary",
            size === "sm" ? "size-8 [&_svg]:size-4" : size === "md" ? "size-10 [&_svg]:size-5" : "size-12 [&_svg]:size-6",
          )}
        >
          {icon ?? <Inbox />}
        </span>
      ) : null}
      {title ? (
        <div className={cn("text-fg", size === "lg" ? "text-title-md" : size === "md" ? "text-title" : "text-body-compact-strong")}>{title}</div>
      ) : null}
      {description ? (
        <div className={cn("max-w-md text-fg-tertiary", size === "sm" ? "text-caption" : "text-body-compact")}>{description}</div>
      ) : null}
      {children}
      {actions ? <div className="mt-2 flex flex-wrap items-center justify-center gap-2">{actions}</div> : null}
    </div>
  );
});

export type DataStateStatus = "loading" | "empty" | "error" | "forbidden" | "ready";

export interface DataStateProps extends Omit<EmptyStateProps, "title" | "children"> {
  /** ready 时渲染 children。 */
  status: DataStateStatus;
  children?: ReactNode;
  /** loading 的表现：spinner（默认）或骨架（传入骨架节点或 true 用 3 行文字骨架）。 */
  skeleton?: ReactNode | true;
  title?: ReactNode;
  /** error 状态的详情（错误信息）。 */
  error?: ReactNode;
  /** 提供时 error 状态显示「重试」。 */
  onRetry?: () => void;
  retrying?: boolean;
}

/**
 * 数据四态统一外壳：loading / empty / error / forbidden，ready 时渲染 children。
 * 默认文案：加载中… / 暂无数据 / 加载失败 / 没有访问权限，均可用 title / description 覆盖。
 */
export const DataState = forwardRef<HTMLDivElement, DataStateProps>(function DataState(
  { status, children, skeleton, title, description, error, onRetry, retrying, icon, actions, size = "md", className, ...rest },
  ref,
) {
  if (status === "ready") return <>{children}</>;
  if (status === "loading") {
    if (skeleton) {
      return (
        <div ref={ref} aria-busy className={cn("w-full", size === "sm" ? "p-3" : "p-4", className)} {...rest}>
          {skeleton === true ? <Skeleton lines={3} /> : skeleton}
        </div>
      );
    }
    return (
      <div
        ref={ref}
        aria-busy
        className={cn("flex items-center justify-center gap-2 text-body-compact text-fg-tertiary", size === "sm" ? "py-6" : size === "md" ? "py-10" : "py-20", className)}
        {...rest}
      >
        <Spinner size="sm" label={null} />
        <span role="status">{title ?? t("加载中…")}</span>
      </div>
    );
  }
  if (status === "empty") {
    return (
      <EmptyState ref={ref} size={size} icon={icon} title={title ?? t("暂无数据")} description={description} actions={actions} className={className} {...rest} />
    );
  }
  if (status === "forbidden") {
    return (
      <EmptyState ref={ref} size={size} icon={icon ?? <Lock />} title={title ?? t("没有访问权限")} description={description} actions={actions} className={className} {...rest} />
    );
  }
  return (
    <EmptyState
      ref={ref}
      role="alert"
      size={size}
      icon={icon ?? <TriangleExclamationPoint className="text-danger" />}
      title={title ?? t("加载失败")}
      description={description ?? (error ? <span className="break-words">{error}</span> : undefined)}
      actions={
        actions ?? (onRetry ? (
          <Button size="sm" variant="secondary" iconStart={<RotateCw aria-hidden />} loading={retrying} onClick={onRetry}>
            {t("重试")}
          </Button>
        ) : undefined)
      }
      className={className}
      {...rest}
    />
  );
});
