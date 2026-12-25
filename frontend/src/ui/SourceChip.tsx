import { forwardRef, type ComponentPropsWithoutRef, type ReactNode } from "react";
import { t } from "../i18n";
import { cn, focusRing } from "./cn";
import { HoverCard } from "./Popover";

export interface SourceChipDetail {
  label: ReactNode;
  value: ReactNode;
}

export interface SourceChipProps extends Omit<ComponentPropsWithoutRef<"button">, "children"> {
  /** 来源编号：数字自动加前缀（1 → D1），字符串原样显示。 */
  index: number | string;
  /** 编号前缀，默认 "D"。 */
  prefix?: string;
  /** 角标上的简短标签（数据集短名 / 指标名）。不传时只显示编号块。 */
  label?: ReactNode;
  /** HoverCard：数据集名。 */
  dataset?: ReactNode;
  /** HoverCard：口径（指标定义 / 过滤条件）。 */
  definition?: ReactNode;
  /** HoverCard：时间范围。 */
  timeRange?: ReactNode;
  /** HoverCard 追加的行。 */
  details?: SourceChipDetail[];
  /** HoverCard 底部插槽（如「查看血缘」链接）。 */
  footer?: ReactNode;
  size?: "sm" | "md";
  /** 高亮（与正文引用联动时）。 */
  active?: boolean;
  /** 关闭 HoverCard（只做角标）。 */
  noCard?: boolean;
}

/** 溯源角标：编号块 + 标签；悬停/聚焦显示数据集、口径与时间范围。点击行为由调用方提供 onClick。 */
export const SourceChip = forwardRef<HTMLButtonElement, SourceChipProps>(function SourceChip(
  {
    index, prefix = "D", label, dataset, definition, timeRange, details, footer, size = "md", active, noCard,
    className, type = "button", ...rest
  },
  ref,
) {
  const code = typeof index === "number" ? `${prefix}${index}` : index;
  const chip = (
    <button
      ref={ref}
      type={type}
      data-active={active ? "" : undefined}
      className={cn(
        "avu-reset group inline-flex max-w-full min-w-0 cursor-pointer items-center gap-1 rounded-full border border-line-subtle bg-raised align-middle transition-colors",
        size === "sm" ? "h-[18px] pr-1.5 pl-0.5" : "h-5 pr-2 pl-0.5",
        !label && "pr-0.5",
        "hover:border-line-strong hover:bg-active data-[active]:border-accent data-[active]:bg-active",
        focusRing,
        className,
      )}
      {...rest}
    >
      <span
        className={cn(
          "inline-flex shrink-0 items-center justify-center rounded-full bg-accent-subtle font-code text-accent-text tabular-nums",
          size === "sm" ? "h-3.5 min-w-3.5 px-1 text-mono-micro" : "h-4 min-w-4 px-1 text-mono-micro",
          "group-data-[active]:bg-accent-solid group-data-[active]:text-on-accent",
        )}
      >
        {code}
      </span>
      {label ? (
        <span className={cn("min-w-0 truncate text-fg-secondary group-hover:text-fg", size === "sm" ? "text-micro" : "text-caption")}>{label}</span>
      ) : null}
    </button>
  );
  const rows: SourceChipDetail[] = [
    ...(dataset !== undefined ? [{ label: t("数据集"), value: dataset }] : []),
    ...(definition !== undefined ? [{ label: t("口径"), value: definition }] : []),
    ...(timeRange !== undefined ? [{ label: t("时间范围"), value: timeRange }] : []),
    ...(details ?? []),
  ];
  if (noCard || (!rows.length && !footer)) return chip;
  return (
    <HoverCard trigger={chip} side="top" align="start" padding="none" contentClassName="w-80">
      <div className="flex items-center gap-2 border-b border-line-subtle px-3 py-2">
        <span className="inline-flex h-5 min-w-5 items-center justify-center rounded-full bg-accent-subtle px-1.5 font-code text-mono-micro text-accent-text">{code}</span>
        <span className="min-w-0 flex-1 truncate text-body-compact-strong text-fg">{label ?? dataset}</span>
        <span className="text-caption text-fg-tertiary">{t("来源")}</span>
      </div>
      <dl className="m-0 grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1.5 px-3 py-2.5">
        {rows.map((r, i) => (
          <div key={i} className="contents">
            <dt className="text-caption text-fg-tertiary">{r.label}</dt>
            <dd className="m-0 text-caption break-words text-fg">{r.value}</dd>
          </div>
        ))}
      </dl>
      {footer ? <div className="border-t border-line-subtle px-3 py-2 text-caption">{footer}</div> : null}
    </HoverCard>
  );
});
