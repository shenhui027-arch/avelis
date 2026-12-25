import * as CollapsiblePrimitive from "@radix-ui/react-collapsible";
import { ChevronRight, Search, X } from "lucide-react";
import {
  createContext,
  forwardRef,
  useContext,
  type ComponentPropsWithoutRef,
  type ComponentType,
  type ReactNode,
} from "react";
import { t } from "../i18n";
import { Button } from "./Button";
import { cn, focusRing } from "./cn";
import { Input } from "./Field";

/* ------------------------------------ Panel ------------------------------------ */

export interface PanelProps extends Omit<ComponentPropsWithoutRef<"section">, "title"> {
  /** card：卡片（边框 + 圆角 + surface 底）；flat：无边框无底，仅分区。 */
  variant?: "card" | "flat";
  /** 快捷写法：传 title 时自动渲染 PanelHeader + PanelBody。 */
  title?: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  footer?: ReactNode;
  /** 快捷写法下 body 的内边距。 */
  padding?: PanelBodyProps["padding"];
  /** 静止时加 shadow-card（默认无阴影）。 */
  elevated?: boolean;
}

const PanelCardContext = createContext(false);

/** 子组件（如 Table）感知是否嵌在 card 形态的 Panel 内，避免双层圆角边框。 */
export function useInsidePanelCard(): boolean {
  return useContext(PanelCardContext);
}

const PANEL_PAD = { none: "", sm: "p-3", md: "p-4", lg: "p-6" } as const;

/** 内容分区卡片。复杂结构用 PanelHeader / PanelBody / PanelFooter 自行组合。 */
export const Panel = forwardRef<HTMLElement, PanelProps>(function Panel(
  { variant = "card", title, description, actions, footer, padding, elevated, className, children, ...rest },
  ref,
) {
  return (
    <PanelCardContext.Provider value={variant === "card"}>
      <section
        ref={ref}
        className={cn(
          "flex min-w-0 flex-col",
          variant === "card" && "rounded-lg border border-line-subtle bg-surface",
          title === undefined && padding && PANEL_PAD[padding],
          elevated && "shadow-card",
          className,
        )}
        {...rest}
      >
        {title !== undefined ? (
          <>
            <PanelHeader title={title} description={description} actions={actions} flat={variant === "flat"} />
            <PanelBody padding={padding ?? (variant === "flat" ? "none" : "md")}>{children}</PanelBody>
            {footer ? <PanelFooter flat={variant === "flat"}>{footer}</PanelFooter> : null}
          </>
        ) : (
          children
        )}
      </section>
    </PanelCardContext.Provider>
  );
});

export interface PanelHeaderProps extends Omit<ComponentPropsWithoutRef<"header">, "title"> {
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  icon?: ReactNode;
  /** 去掉内边距与分隔线（flat Panel 用）。 */
  flat?: boolean;
  /** 标题后的计数或徽标。 */
  aside?: ReactNode;
  /** 标题层级，默认 h2。 */
  as?: "h2" | "h3" | "h4";
}

export const PanelHeader = forwardRef<HTMLElement, PanelHeaderProps>(function PanelHeader(
  { title, description, actions, icon, flat, aside, as: H = "h2", className, ...rest },
  ref,
) {
  return (
    <header
      ref={ref}
      className={cn("flex min-w-0 items-start gap-3", flat ? "pb-3" : "border-b border-line-subtle px-4 py-3", className)}
      {...rest}
    >
      {icon ? <span className="mt-0.5 flex shrink-0 text-fg-tertiary [&_svg]:size-4">{icon}</span> : null}
      <div className="flex min-w-0 flex-1 flex-col gap-0.5">
        <div className="flex min-w-0 items-center gap-2">
          <H className="m-0 truncate text-title text-fg">{title}</H>
          {aside}
        </div>
        {description ? <p className="m-0 text-caption text-fg-tertiary">{description}</p> : null}
      </div>
      {actions ? <div className="-my-1 flex shrink-0 items-center gap-1.5">{actions}</div> : null}
    </header>
  );
});

export interface PanelBodyProps extends ComponentPropsWithoutRef<"div"> {
  padding?: "none" | "sm" | "md" | "lg";
}

export const PanelBody = forwardRef<HTMLDivElement, PanelBodyProps>(function PanelBody({ padding = "md", className, ...rest }, ref) {
  return (
    <div
      ref={ref}
      className={cn("min-w-0 flex-1", PANEL_PAD[padding], className)}
      {...rest}
    />
  );
});

export const PanelFooter = forwardRef<HTMLElement, ComponentPropsWithoutRef<"footer"> & { flat?: boolean }>(function PanelFooter(
  { flat, className, ...rest },
  ref,
) {
  return (
    <footer
      ref={ref}
      className={cn(
        "flex min-w-0 items-center justify-between gap-3 text-caption text-fg-tertiary",
        flat ? "pt-3" : "border-t border-line-subtle px-4 py-2.5",
        className,
      )}
      {...rest}
    />
  );
});

/* ---------------------------------- PageHeader ---------------------------------- */

export interface Crumb {
  label: ReactNode;
  href?: string;
  onClick?: () => void;
}

export interface PageHeaderProps extends Omit<ComponentPropsWithoutRef<"header">, "title"> {
  title: ReactNode;
  /** 面包屑；最后一项为当前页，不渲染链接。 */
  crumbs?: Crumb[];
  /** 面包屑 nav 的读屏名称，默认「页面导航」。 */
  crumbsLabel?: string;
  /** 自定义链接组件（如 react-router 的 Link，需接受 href/to 之一）。默认 <a>。 */
  linkAs?: ComponentType<{ href: string; className?: string; children?: ReactNode }>;
  description?: ReactNode;
  /** 标题下方一行元信息（负责人、更新时间、徽标）。 */
  meta?: ReactNode;
  actions?: ReactNode;
  icon?: ReactNode;
  /** 标题后紧跟的徽标。 */
  badge?: ReactNode;
  /** 底部插槽（Tabs 等）。 */
  children?: ReactNode;
}

/** 页面标题区：面包屑 / 标题 / 元信息 / 右侧操作。 */
export const PageHeader = forwardRef<HTMLElement, PageHeaderProps>(function PageHeader(
  { title, crumbs, crumbsLabel, linkAs: LinkAs, description, meta, actions, icon, badge, className, children, ...rest },
  ref,
) {
  const linkCls = cn("rounded-xs text-fg-tertiary no-underline transition-colors hover:text-fg hover:no-underline", focusRing);
  return (
    <header ref={ref} className={cn("flex min-w-0 flex-col gap-3", className)} {...rest}>
      {crumbs?.length ? (
        <nav aria-label={crumbsLabel ?? t("页面导航")}>
          <ol className="avu-reset m-0 flex min-w-0 flex-wrap items-center gap-1 p-0 text-caption text-fg-tertiary">
            {crumbs.map((c, i) => {
              const last = i === crumbs.length - 1;
              return (
                <li key={i} className="flex min-w-0 items-center gap-1">
                  {last ? (
                    <span aria-current="page" className="truncate text-fg-secondary">{c.label}</span>
                  ) : c.href ? (
                    LinkAs ? <LinkAs href={c.href} className={linkCls}>{c.label}</LinkAs> : <a href={c.href} onClick={c.onClick} className={linkCls}>{c.label}</a>
                  ) : c.onClick ? (
                    <button type="button" onClick={c.onClick} className={cn("avu-reset cursor-pointer", linkCls)}>{c.label}</button>
                  ) : (
                    <span className="truncate">{c.label}</span>
                  )}
                  {last ? null : <ChevronRight aria-hidden className="size-3 shrink-0 text-fg-disabled" />}
                </li>
              );
            })}
          </ol>
        </nav>
      ) : null}
      <div className="flex min-w-0 flex-wrap items-start justify-between gap-x-6 gap-y-3">
        <div className="flex min-w-0 flex-1 items-start gap-3">
          {icon ? (
            <span className="flex size-9 shrink-0 items-center justify-center rounded-md border border-line-subtle bg-raised text-fg-secondary [&_svg]:size-5">
              {icon}
            </span>
          ) : null}
          <div className="flex min-w-0 flex-col gap-1">
            <div className="flex min-w-0 flex-wrap items-center gap-2">
              <h1 className="m-0 min-w-0 truncate text-title-lg text-fg">{title}</h1>
              {badge}
            </div>
            {description ? <p className="m-0 max-w-(--size-reading) text-body-compact text-fg-secondary">{description}</p> : null}
            {meta ? <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 text-caption text-fg-tertiary">{meta}</div> : null}
          </div>
        </div>
        {actions ? <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div> : null}
      </div>
      {children}
    </header>
  );
});

/* ---------------------------------- FilterBar ---------------------------------- */

export interface FilterBarProps extends ComponentPropsWithoutRef<"div"> {
  /** 搜索框（受控）。 */
  search?: {
    value: string;
    onChange: (value: string) => void;
    /** 默认「搜索」。 */
    placeholder?: string;
    /** 宽度类名，默认 w-64。 */
    className?: string;
  };
  /** 右侧操作（导出、新建等）。 */
  actions?: ReactNode;
  /** 已生效的筛选条件数；>0 且提供 onReset 时显示「重置筛选」。 */
  activeCount?: number;
  onReset?: () => void;
  /** 下方一行：已选条件 Chips。 */
  chips?: ReactNode;
  size?: "sm" | "md";
}

/** 列表页筛选条：搜索 + 筛选控件 + 重置 + 右侧操作。筛选控件作为 children 传入。 */
export const FilterBar = forwardRef<HTMLDivElement, FilterBarProps>(function FilterBar(
  { search, actions, activeCount = 0, onReset, chips, size = "md", className, children, ...rest },
  ref,
) {
  return (
    <div ref={ref} role="search" className={cn("flex min-w-0 flex-col gap-2", className)} {...rest}>
      <div className="flex min-w-0 flex-wrap items-center gap-2">
        {search ? (
          <Input
            size={size}
            type="search"
            value={search.value}
            onChange={(e) => search.onChange(e.target.value)}
            placeholder={search.placeholder ?? t("搜索")}
            aria-label={search.placeholder ?? t("搜索")}
            prefix={<Search aria-hidden />}
            suffix={
              search.value ? (
                <button
                  type="button"
                  aria-label={t("清除")}
                  onClick={() => search.onChange("")}
                  className={cn("avu-reset flex size-5 cursor-pointer items-center justify-center rounded-xs text-fg-tertiary hover:bg-raised hover:text-fg", focusRing)}
                >
                  <X aria-hidden className="size-3.5" />
                </button>
              ) : null
            }
            wrapperClassName={cn("w-64 max-w-full", search.className)}
          />
        ) : null}
        {children}
        {onReset && activeCount > 0 ? (
          <Button variant="ghost" size={size === "sm" ? "xs" : "sm"} onClick={onReset}>
            {t("重置筛选")}
          </Button>
        ) : null}
        {actions ? <div className="ml-auto flex shrink-0 items-center gap-2">{actions}</div> : null}
      </div>
      {chips ? <div className="flex min-w-0 flex-wrap items-center gap-1.5">{chips}</div> : null}
    </div>
  );
});

/* ---------------------------------- Disclosure ---------------------------------- */

export interface DisclosureProps extends Omit<ComponentPropsWithoutRef<typeof CollapsiblePrimitive.Root>, "title"> {
  title: ReactNode;
  /** 标题右侧摘要（折叠时也可见）。 */
  summary?: ReactNode;
  /** plain：无框；card：带边框卡片。 */
  variant?: "plain" | "card";
  size?: "sm" | "md";
  contentClassName?: string;
}

/** 折叠区（Radix Collapsible）：高级选项、明细、调试信息。 */
export const Disclosure = forwardRef<HTMLDivElement, DisclosureProps>(function Disclosure(
  { title, summary, variant = "plain", size = "md", className, contentClassName, children, ...rest },
  ref,
) {
  const card = variant === "card";
  return (
    <CollapsiblePrimitive.Root
      ref={ref}
      className={cn("group/disclosure min-w-0", card && "rounded-lg border border-line-subtle bg-surface", className)}
      {...rest}
    >
      <CollapsiblePrimitive.Trigger
        className={cn(
          "avu-reset flex w-full cursor-pointer items-center gap-1.5 rounded-sm text-left transition-colors",
          size === "sm" ? "py-1 text-body-compact-strong" : "py-2 text-body-strong",
          card ? "px-3 text-fg hover:bg-raised" : "text-fg-secondary hover:text-fg data-[state=open]:text-fg",
          focusRing,
        )}
      >
        <ChevronRight
          aria-hidden
          className="size-4 shrink-0 text-fg-tertiary transition-transform duration-150 group-data-[state=open]/disclosure:rotate-90"
        />
        <span className="min-w-0 flex-1 truncate">{title}</span>
        {summary ? <span className="shrink-0 text-caption font-regular text-fg-tertiary">{summary}</span> : null}
      </CollapsiblePrimitive.Trigger>
      <CollapsiblePrimitive.Content className="avu-collapse">
        <div className="avu-collapse__inner">
          <div className={cn(card ? "border-t border-line-subtle p-3" : "pt-1 pb-2 pl-5.5", contentClassName)}>{children}</div>
        </div>
      </CollapsiblePrimitive.Content>
    </CollapsiblePrimitive.Root>
  );
});
