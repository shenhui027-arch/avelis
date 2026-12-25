import { CircleCheck, CircleExclamationPoint, Info, TriangleExclamationPoint, X } from "lucide-react";
import { forwardRef, type ComponentPropsWithoutRef, type ReactNode } from "react";
import { t } from "../i18n";
import { cn, focusRing } from "./cn";

export type NoticeTone = "info" | "ok" | "warn" | "danger";

export const NOTICE_ICON = {
  info: Info,
  ok: CircleCheck,
  warn: TriangleExclamationPoint,
  danger: CircleExclamationPoint,
} as const;

const TONE: Record<NoticeTone, { box: string; icon: string }> = {
  info: { box: "border-line-subtle bg-raised", icon: "text-accent-text" },
  ok: { box: "border-transparent bg-ok-subtle", icon: "text-ok" },
  warn: { box: "border-transparent bg-warn-subtle", icon: "text-warn" },
  danger: { box: "border-transparent bg-danger-subtle", icon: "text-danger" },
};

export interface NoticeProps extends Omit<ComponentPropsWithoutRef<"div">, "title"> {
  tone?: NoticeTone;
  /** block：带底色的提示块（默认）；inline：无底色的单行提示。 */
  variant?: "block" | "inline";
  title?: ReactNode;
  /** 覆盖默认图标；传 null 隐藏。 */
  icon?: ReactNode | null;
  /** 右侧操作（按钮）。 */
  actions?: ReactNode;
  /** 提供时显示关闭按钮。 */
  onDismiss?: () => void;
}

/** 页内提示：信息 / 成功 / 警告 / 错误。danger、warn 默认 role=alert，其余 role=status。 */
export const Notice = forwardRef<HTMLDivElement, NoticeProps>(function Notice(
  { tone = "info", variant = "block", title, icon, actions, onDismiss, className, children, role, ...rest },
  ref,
) {
  const Icon = NOTICE_ICON[tone];
  const iconNode = icon === null ? null : icon ?? <Icon aria-hidden className="size-4" />;
  const inline = variant === "inline";
  return (
    <div
      ref={ref}
      role={role ?? (tone === "danger" || tone === "warn" ? "alert" : "status")}
      data-tone={tone}
      className={cn(
        "flex min-w-0 items-start gap-2.5 text-body-compact text-fg",
        inline ? "py-1" : cn("rounded-md border px-3 py-2.5", TONE[tone].box),
        className,
      )}
      {...rest}
    >
      {iconNode ? <span className={cn("mt-0.5 flex shrink-0 [&_svg]:size-4", TONE[tone].icon)}>{iconNode}</span> : null}
      <div className="flex min-w-0 flex-1 flex-col gap-0.5">
        {title ? <div className="text-body-compact-strong text-fg">{title}</div> : null}
        {children ? <div className={cn(title ? "text-fg-secondary" : "text-fg")}>{children}</div> : null}
      </div>
      {actions ? <div className="flex shrink-0 items-center gap-2 self-center">{actions}</div> : null}
      {onDismiss ? (
        <button
          type="button"
          aria-label={t("关闭")}
          onClick={onDismiss}
          className={cn("avu-reset -mr-1 flex size-6 shrink-0 cursor-pointer items-center justify-center rounded-xs text-fg-tertiary hover:bg-active hover:text-fg", focusRing)}
        >
          <X aria-hidden className="size-4" />
        </button>
      ) : null}
    </div>
  );
});
