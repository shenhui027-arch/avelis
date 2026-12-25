import { ArrowDown, ArrowUp, ChevronsUpDown } from "lucide-react";
import {
  createContext,
  forwardRef,
  useContext,
  type ComponentPropsWithoutRef,
  type CSSProperties,
  type ReactNode,
} from "react";
import { cn, focusRing } from "./cn";
import { useInsidePanelCard } from "./Layout";

export type TableDensity = "comfortable" | "compact";
export type SortDirection = "asc" | "desc";

const TableCtx = createContext<{ density: TableDensity; sticky: boolean }>({ density: "comfortable", sticky: false });

export interface TableProps extends ComponentPropsWithoutRef<"table"> {
  /** comfortable：行高 var(--size-row)；compact：更紧凑。 */
  density?: TableDensity;
  /** 表头吸顶（配合 maxHeight 或外层滚动容器）。 */
  stickyHeader?: boolean;
  /** 滚动区域最大高度，设置后表格内部滚动。 */
  maxHeight?: CSSProperties["maxHeight"];
  /** 外框：card = 卡片边框圆角；plain = 无外框（放在 Panel 里）。 */
  variant?: "card" | "plain";
  /** 斑马纹。 */
  striped?: boolean;
  wrapperClassName?: string;
}

/** 数据表格外壳。列宽用 Th 的 width；数字列给 Th/Td 加 numeric。嵌在 Panel(card) 内未指定 variant 时自动采用 plain。 */
export const Table = forwardRef<HTMLTableElement, TableProps>(function Table(
  { density = "comfortable", stickyHeader, maxHeight, variant, striped, className, wrapperClassName, ...rest },
  ref,
) {
  const insideCard = useInsidePanelCard();
  const resolvedVariant = variant ?? (insideCard ? "plain" : "card");
  return (
    <TableCtx.Provider value={{ density, sticky: !!stickyHeader }}>
      <div
        className={cn(
          "avu-scroll relative w-full min-w-0 overflow-auto",
          resolvedVariant === "card" && "rounded-lg border border-line-subtle bg-surface",
          wrapperClassName,
        )}
        style={maxHeight !== undefined ? { maxHeight } : undefined}
      >
        <table
          ref={ref}
          data-density={density}
          className={cn(
            "avu-reset w-full text-body-compact text-fg",
            striped && "[&_tbody_tr:nth-child(even)]:bg-raised/40",
            className,
          )}
          {...rest}
        />
      </div>
    </TableCtx.Provider>
  );
});

export const THead = forwardRef<HTMLTableSectionElement, ComponentPropsWithoutRef<"thead">>(function THead({ className, ...rest }, ref) {
  return <thead ref={ref} className={cn(className)} {...rest} />;
});

export const TBody = forwardRef<HTMLTableSectionElement, ComponentPropsWithoutRef<"tbody">>(function TBody({ className, ...rest }, ref) {
  return <tbody ref={ref} className={cn("[&>tr:last-child>td]:border-b-0", className)} {...rest} />;
});

export const TFoot = forwardRef<HTMLTableSectionElement, ComponentPropsWithoutRef<"tfoot">>(function TFoot({ className, ...rest }, ref) {
  return <tfoot ref={ref} className={cn("bg-raised [&_td]:border-t [&_td]:border-b-0 [&_td]:border-line [&_td]:font-medium", className)} {...rest} />;
});

export interface TrProps extends ComponentPropsWithoutRef<"tr"> {
  /** 可点击行：悬停变底色、鼠标手型。 */
  interactive?: boolean;
  selected?: boolean;
}

export const Tr = forwardRef<HTMLTableRowElement, TrProps>(function Tr({ interactive, selected, className, ...rest }, ref) {
  return (
    <tr
      ref={ref}
      aria-selected={selected || undefined}
      data-selected={selected ? "" : undefined}
      className={cn(
        "transition-colors duration-100",
        (interactive || rest.onClick) && "cursor-pointer hover:bg-raised",
        selected && "bg-active hover:bg-active",
        className,
      )}
      {...rest}
    />
  );
});

const CELL_PAD: Record<TableDensity, string> = {
  comfortable: "h-(--size-row) px-3",
  compact: "h-8 px-2.5",
};

export interface ThProps extends Omit<ComponentPropsWithoutRef<"th">, "align"> {
  /** 数字列：右对齐。 */
  numeric?: boolean;
  align?: "left" | "center" | "right";
  /** 可排序：显示排序图标，点击回调 onSort。 */
  sortable?: boolean;
  /** 当前排序方向；未按此列排序时为 null / undefined。 */
  sort?: SortDirection | null;
  onSort?: () => void;
  width?: CSSProperties["width"];
  /** 列标题下的辅助说明（单位等）。 */
  hint?: ReactNode;
}

export const Th = forwardRef<HTMLTableCellElement, ThProps>(function Th(
  { numeric, align, sortable, sort, onSort, width, hint, className, style, children, scope = "col", ...rest },
  ref,
) {
  const { density, sticky } = useContext(TableCtx);
  const textAlign = align ?? (numeric ? "right" : "left");
  const SortIcon = sort === "asc" ? ArrowUp : sort === "desc" ? ArrowDown : ChevronsUpDown;
  const content = (
    <span className={cn("inline-flex flex-col gap-0", textAlign === "right" && "items-end", textAlign === "center" && "items-center")}>
      <span>{children}</span>
      {hint ? <span className="text-micro font-regular text-fg-tertiary normal-case">{hint}</span> : null}
    </span>
  );
  return (
    <th
      ref={ref}
      scope={scope}
      aria-sort={sortable ? (sort === "asc" ? "ascending" : sort === "desc" ? "descending" : "none") : undefined}
      style={{ width, ...style }}
      className={cn(
        "border-b border-line-subtle bg-surface text-left align-middle text-caption-strong whitespace-nowrap text-fg-tertiary",
        CELL_PAD[density],
        sticky && "sticky top-0 z-10",
        textAlign === "right" && "text-right",
        textAlign === "center" && "text-center",
        sortable && "p-0",
        className,
      )}
      {...rest}
    >
      {sortable ? (
        <button
          type="button"
          onClick={onSort}
          className={cn(
            "avu-reset group inline-flex h-full w-full cursor-pointer items-center gap-1 transition-colors hover:text-fg",
            density === "compact" ? "px-2.5" : "px-3",
            textAlign === "right" && "flex-row-reverse text-right",
            textAlign === "center" && "justify-center",
            sort && "text-fg",
            focusRing,
            "focus-visible:-outline-offset-2",
          )}
        >
          {content}
          <SortIcon
            aria-hidden
            className={cn("size-3.5 shrink-0", sort ? "text-accent-text" : "text-fg-disabled group-hover:text-fg-tertiary")}
          />
        </button>
      ) : (
        content
      )}
    </th>
  );
});

export interface TdProps extends Omit<ComponentPropsWithoutRef<"td">, "align"> {
  /** 数字列：右对齐 + 等宽数字。 */
  numeric?: boolean;
  align?: "left" | "center" | "right";
  /** 单行截断（配合 Th width / max-w-*）。 */
  truncate?: boolean;
  mono?: boolean;
  /** 次要文字色。 */
  muted?: boolean;
}

export const Td = forwardRef<HTMLTableCellElement, TdProps>(function Td(
  { numeric, align, truncate, mono, muted, className, ...rest },
  ref,
) {
  const { density } = useContext(TableCtx);
  const textAlign = align ?? (numeric ? "right" : "left");
  return (
    <td
      ref={ref}
      className={cn(
        "border-b border-line-subtle align-middle",
        CELL_PAD[density],
        density === "compact" ? "py-1" : "py-1.5",
        numeric && "tabular-nums",
        mono && "font-code text-mono",
        muted && "text-fg-secondary",
        textAlign === "right" && "text-right",
        textAlign === "center" && "text-center",
        truncate && "max-w-0 truncate",
        className,
      )}
      {...rest}
    />
  );
});

/** 排序工具：点击同一列在 asc → desc → 取消 之间循环。 */
export function nextSort<K extends string>(current: { key: K; dir: SortDirection } | null, key: K): { key: K; dir: SortDirection } | null {
  if (!current || current.key !== key) return { key, dir: "asc" };
  if (current.dir === "asc") return { key, dir: "desc" };
  return null;
}
