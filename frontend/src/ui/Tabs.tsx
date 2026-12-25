import * as TabsPrimitive from "@radix-ui/react-tabs";
import { motion } from "motion/react";
import {
  createContext,
  forwardRef,
  useContext,
  useId,
  useRef,
  useState,
  type ComponentPropsWithoutRef,
  type ElementRef,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import { cn, focusRing } from "./cn";

const SLIDE_TRANSITION = { duration: 0.2, ease: [0.22, 1, 0.36, 1] as const };

/* ---------------------------------- Segmented ---------------------------------- */

export interface SegmentedOption<V extends string = string> {
  value: V;
  label?: ReactNode;
  icon?: ReactNode;
  /** 仅图标时必填，作为读屏名称。 */
  ariaLabel?: string;
  disabled?: boolean;
}

export interface SegmentedProps<V extends string = string>
  extends Omit<ComponentPropsWithoutRef<"div">, "onChange" | "defaultValue"> {
  value: V;
  onValueChange: (value: V) => void;
  options: SegmentedOption<V>[];
  size?: "sm" | "md";
  /** 等宽分布并占满容器。 */
  block?: boolean;
  disabled?: boolean;
  /** radiogroup 的读屏名称。 */
  "aria-label"?: string;
}

/** 分段切换：2–5 个互斥视图（如 图表/表格、日/周/月）。方向键切换，选中底块共享 layoutId 平滑滑移。 */
export function Segmented<V extends string = string>({
  value, onValueChange, options, size = "md", block, disabled, className, ...rest
}: SegmentedProps<V>) {
  const pillId = useId();
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const enabled = options.map((o, i) => (!o.disabled && !disabled ? i : -1)).filter((i) => i >= 0);
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const keys = ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End"];
    if (!keys.includes(e.key) || enabled.length === 0) return;
    e.preventDefault();
    const cur = enabled.indexOf(options.findIndex((o) => o.value === value));
    let next = cur;
    if (e.key === "Home") next = 0;
    else if (e.key === "End") next = enabled.length - 1;
    else if (e.key === "ArrowLeft" || e.key === "ArrowUp") next = (cur - 1 + enabled.length) % enabled.length;
    else next = (cur + 1) % enabled.length;
    const idx = enabled[next];
    onValueChange(options[idx].value);
    refs.current[idx]?.focus();
  };
  return (
    <div
      role="radiogroup"
      aria-disabled={disabled || undefined}
      onKeyDown={onKeyDown}
      className={cn(
        "inline-flex items-center gap-0.5 rounded-sm border border-line bg-raised p-0.5",
        size === "sm" ? "h-(--size-control-sm)" : "h-(--size-control-md)",
        block ? "flex w-full" : "w-fit shrink-0",
        className,
      )}
      {...rest}
    >
      {options.map((o, i) => {
        const selected = o.value === value;
        return (
          <button
            key={o.value}
            ref={(el) => { refs.current[i] = el; }}
            type="button"
            role="radio"
            aria-checked={selected}
            aria-label={o.ariaLabel}
            tabIndex={selected || (!options.some((x) => x.value === value) && i === enabled[0]) ? 0 : -1}
            disabled={disabled || o.disabled}
            onClick={() => onValueChange(o.value)}
            className={cn(
              "avu-reset relative inline-flex h-full cursor-pointer items-center justify-center whitespace-nowrap rounded-xs px-2.5 transition-colors duration-150 motion-reduce:transition-none [&_svg]:size-4 [&_svg]:shrink-0",
              size === "sm" ? "text-caption-strong" : "text-body-compact-strong",
              block && "flex-1",
              selected ? "text-fg" : "text-fg-secondary hover:text-fg",
              "disabled:cursor-not-allowed disabled:opacity-50",
              focusRing,
            )}
          >
            {selected ? (
              <motion.span
                layoutId={`avu-seg-${pillId}`}
                aria-hidden
                transition={SLIDE_TRANSITION}
                className="pointer-events-none absolute inset-0 rounded-xs bg-seg-thumb shadow-card ring-1 ring-line-strong/60"
              />
            ) : null}
            <span className="relative z-10 inline-flex items-center gap-1.5">
              {o.icon}
              {o.label}
            </span>
          </button>
        );
      })}
    </div>
  );
}

/* ------------------------------------ Tabs ------------------------------------ */

type TabsVariant = "line" | "contained";
const TabsCtx = createContext<{
  variant: TabsVariant;
  size: "sm" | "md";
  activeValue?: string;
  layoutId: string;
}>({ variant: "line", size: "md", layoutId: "tabs" });

export interface TabsProps extends ComponentPropsWithoutRef<typeof TabsPrimitive.Root> {
  /** line：下划线（页面级）；contained：底板 + 滑块（卡片内）。 */
  variant?: TabsVariant;
  size?: "sm" | "md";
}

export const Tabs = forwardRef<ElementRef<typeof TabsPrimitive.Root>, TabsProps>(function Tabs(
  { variant = "line", size = "md", value, defaultValue, onValueChange, className, ...rest },
  ref,
) {
  const layoutId = useId();
  const [innerValue, setInnerValue] = useState<string | undefined>(defaultValue);
  const activeValue = value !== undefined ? value : innerValue;
  const handleValueChange = (next: string) => {
    if (value === undefined) setInnerValue(next);
    onValueChange?.(next);
  };
  return (
    <TabsCtx.Provider value={{ variant, size, activeValue, layoutId }}>
      <TabsPrimitive.Root
        ref={ref}
        value={value}
        defaultValue={defaultValue}
        onValueChange={handleValueChange}
        className={cn("flex min-w-0 flex-col", className)}
        {...rest}
      />
    </TabsCtx.Provider>
  );
});

export const TabsList = forwardRef<ElementRef<typeof TabsPrimitive.List>, ComponentPropsWithoutRef<typeof TabsPrimitive.List>>(
  function TabsList({ className, ...rest }, ref) {
    const { variant } = useContext(TabsCtx);
    return (
      <TabsPrimitive.List
        ref={ref}
        className={cn(
          "flex min-w-0 items-center",
          variant === "line"
            ? "avu-scroll gap-1 overflow-x-auto border-b border-line-subtle"
            : "inline-flex w-fit shrink-0 gap-0.5 rounded-sm border border-line bg-raised p-0.5",
          className,
        )}
        {...rest}
      />
    );
  },
);

export interface TabsTriggerProps extends ComponentPropsWithoutRef<typeof TabsPrimitive.Trigger> {
  icon?: ReactNode;
  /** 右侧计数（等宽数字）。 */
  count?: number | string;
}

export const TabsTrigger = forwardRef<ElementRef<typeof TabsPrimitive.Trigger>, TabsTriggerProps>(function TabsTrigger(
  { className, icon, count, children, value, ...rest },
  ref,
) {
  const { variant, size, activeValue, layoutId } = useContext(TabsCtx);
  const hasTracked = activeValue !== undefined;
  const isActive = hasTracked && activeValue === value;
  return (
    <TabsPrimitive.Trigger
      ref={ref}
      value={value}
      className={cn(
        "avu-reset group relative inline-flex shrink-0 cursor-pointer items-center whitespace-nowrap transition-colors duration-150 motion-reduce:transition-none [&_svg]:size-4",
        size === "sm" ? "text-body-compact-strong" : "text-body-strong",
        "text-fg-secondary hover:text-fg data-[state=active]:text-fg data-[disabled]:cursor-not-allowed data-[disabled]:opacity-50",
        variant === "line"
          ? cn(
              size === "sm" ? "h-9" : "h-10",
              "rounded-xs px-2 outline-none focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-focus/40",
              !hasTracked && "after:pointer-events-none after:absolute after:inset-x-0 after:bottom-0 after:h-0.5 after:rounded-full after:bg-transparent data-[state=active]:after:bg-accent",
            )
          : cn(
              size === "sm" ? "h-6 px-2" : "h-7 px-2.5",
              "rounded-xs",
              !hasTracked && "data-[state=active]:bg-seg-thumb data-[state=active]:shadow-card data-[state=active]:ring-1 data-[state=active]:ring-line-strong/60",
              focusRing,
            ),
        className,
      )}
      {...rest}
    >
      {isActive && variant === "contained" ? (
        <motion.span
          layoutId={`avu-tab-${layoutId}`}
          aria-hidden
          transition={SLIDE_TRANSITION}
          className="pointer-events-none absolute inset-0 rounded-xs bg-seg-thumb shadow-card ring-1 ring-line-strong/60"
        />
      ) : null}
      <span className="relative z-10 inline-flex items-center gap-1.5">
        {icon}
        {children}
        {count !== undefined ? (
          <span className="rounded-full bg-raised px-1.5 text-mono-micro tabular-nums text-fg-tertiary group-data-[state=active]:bg-accent-subtle group-data-[state=active]:text-accent-text">
            {count}
          </span>
        ) : null}
      </span>
      {isActive && variant === "line" ? (
        <motion.span
          layoutId={`avu-tab-${layoutId}`}
          aria-hidden
          transition={SLIDE_TRANSITION}
          className="pointer-events-none absolute inset-x-0 bottom-0 h-0.5 rounded-full bg-accent"
        />
      ) : null}
    </TabsPrimitive.Trigger>
  );
});

export const TabsContent = forwardRef<ElementRef<typeof TabsPrimitive.Content>, ComponentPropsWithoutRef<typeof TabsPrimitive.Content>>(
  function TabsContent({ className, ...rest }, ref) {
    return (
      <TabsPrimitive.Content
        ref={ref}
        className={cn("avu-view-enter min-w-0 pt-4 outline-none", className)}
        {...rest}
      />
    );
  },
);
