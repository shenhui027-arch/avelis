import * as PopoverPrimitive from "@radix-ui/react-popover";
import { Calendar, ChevronLeft, ChevronRight, X } from "lucide-react";
import {
  forwardRef,
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import { currentLanguage, t } from "../i18n";
import { cn, focusRing } from "./cn";
import { CONTROL_HEIGHT, controlFrame, useFieldContext, useFieldControl, type ControlSize } from "./Field";
import { PopoverContent, PopoverRoot } from "./Popover";

/* ---------------------------------- 日期工具 ---------------------------------- */

/** 闭区间，ISO 日期字符串 YYYY-MM-DD（不带时区，按本地日历日理解）。 */
export interface DateRangeValue {
  from: string;
  to: string;
}

const pad = (n: number) => String(n).padStart(2, "0");
export function toIsoDate(d: Date): string {
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}
export function parseIsoDate(s: string): Date {
  const [y, m, d] = s.split("-").map(Number);
  return new Date(y, (m || 1) - 1, d || 1);
}
const addDays = (d: Date, n: number) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n);
const addMonths = (d: Date, n: number) => new Date(d.getFullYear(), d.getMonth() + n, 1);
const startOfMonth = (d: Date) => new Date(d.getFullYear(), d.getMonth(), 1);
const endOfMonth = (d: Date) => new Date(d.getFullYear(), d.getMonth() + 1, 0);
const monthKey = (d: Date) => d.getFullYear() * 12 + d.getMonth();
const today0 = () => {
  const n = new Date();
  return new Date(n.getFullYear(), n.getMonth(), n.getDate());
};

export interface DateRangePreset {
  key: string;
  label: ReactNode;
  /** 以「今天」为基准计算区间。 */
  range: (today: Date) => DateRangeValue;
}

/** 默认快捷预设：近 7 天 / 近 30 天 / 本月 / 上个月（均含今天所在日）。文案可逐项覆盖。 */
export function defaultDateRangePresets(labels: Partial<Record<"last7" | "last30" | "thisMonth" | "lastMonth", ReactNode>> = {}): DateRangePreset[] {
  return [
    { key: "last7", label: labels.last7 ?? t("近 7 天"), range: (d) => ({ from: toIsoDate(addDays(d, -6)), to: toIsoDate(d) }) },
    { key: "last30", label: labels.last30 ?? t("近 30 天"), range: (d) => ({ from: toIsoDate(addDays(d, -29)), to: toIsoDate(d) }) },
    { key: "thisMonth", label: labels.thisMonth ?? t("本月"), range: (d) => ({ from: toIsoDate(startOfMonth(d)), to: toIsoDate(d) }) },
    {
      key: "lastMonth",
      label: labels.lastMonth ?? t("上个月"),
      range: (d) => {
        const prev = addMonths(d, -1);
        return { from: toIsoDate(startOfMonth(prev)), to: toIsoDate(endOfMonth(prev)) };
      },
    },
  ];
}

/** 周几表头（周日起）；t() 必须传字面量，所以逐个写。 */
const weekdayLabels = () => [t("周日"), t("周一"), t("周二"), t("周三"), t("周四"), t("周五"), t("周六")];

/* ---------------------------------- 日历面板 ---------------------------------- */

export interface RangeCalendarProps {
  value: DateRangeValue | null;
  /** 选完两端后回调。 */
  onChange: (value: DateRangeValue) => void;
  /** 显示几个月，默认 2。 */
  months?: 1 | 2;
  /** 0 = 周日，1 = 周一（默认）。 */
  weekStartsOn?: 0 | 1;
  /** 可选范围（YYYY-MM-DD，闭区间）。 */
  min?: string;
  max?: string;
  /** 「今天」，默认本机日期；测试或业务时区可传入。 */
  today?: string;
  /** 是否撑满父容器宽度；在 Field 内默认 true，独立工具栏默认 false。 */
  fullWidth?: boolean;
  className?: string;
}

/** 自绘区间日历：点击起点 → 点击终点；方向键移动、Enter 选择、PageUp/PageDown 翻月。 */
export function RangeCalendar({ value, onChange, months = 2, weekStartsOn = 1, min, max, today, className }: RangeCalendarProps) {
  const todayDate = useMemo(() => (today ? parseIsoDate(today) : today0()), [today]);
  const todayIso = toIsoDate(todayDate);
  const [anchor, setAnchor] = useState<string | null>(null);
  const [hover, setHover] = useState<string | null>(null);
  const [focusIso, setFocusIso] = useState(value?.to ?? todayIso);
  const [view, setView] = useState(() => {
    const base = startOfMonth(parseIsoDate(value?.to ?? todayIso));
    return months === 2 ? addMonths(base, -1) : base;
  });
  const refs = useRef(new Map<string, HTMLButtonElement>());
  const shouldFocus = useRef(false);

  useEffect(() => {
    if (!shouldFocus.current) return;
    shouldFocus.current = false;
    refs.current.get(focusIso)?.focus();
  }, [focusIso, view]);

  const lang = currentLanguage();
  const monthFmt = useMemo(() => new Intl.DateTimeFormat(lang, { year: "numeric", month: "long" }), [lang]);
  const dayFmt = useMemo(() => new Intl.DateTimeFormat(lang, { year: "numeric", month: "long", day: "numeric", weekday: "long" }), [lang]);

  const outOfBounds = (iso: string) => (min !== undefined && iso < min) || (max !== undefined && iso > max);

  // 预览区间：已选起点时用悬停/焦点日期作终点
  const [lo, hi] = useMemo(() => {
    if (anchor) {
      const other = hover ?? anchor;
      return anchor <= other ? [anchor, other] : [other, anchor];
    }
    return value ? [value.from, value.to] : [null, null];
  }, [anchor, hover, value]);

  const pick = (iso: string) => {
    if (outOfBounds(iso)) return;
    if (!anchor) {
      setAnchor(iso);
      setHover(iso);
      return;
    }
    const range = anchor <= iso ? { from: anchor, to: iso } : { from: iso, to: anchor };
    setAnchor(null);
    setHover(null);
    onChange(range);
  };

  const moveFocus = (next: Date) => {
    const iso = toIsoDate(next);
    shouldFocus.current = true;
    setFocusIso(iso);
    if (anchor) setHover(iso);
    const first = monthKey(view);
    const last = first + months - 1;
    const k = monthKey(next);
    if (k < first) setView(startOfMonth(next));
    else if (k > last) setView(addMonths(startOfMonth(next), -(months - 1)));
  };

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const cur = parseIsoDate(focusIso);
    const map: Record<string, () => Date> = {
      ArrowLeft: () => addDays(cur, -1),
      ArrowRight: () => addDays(cur, 1),
      ArrowUp: () => addDays(cur, -7),
      ArrowDown: () => addDays(cur, 7),
      PageUp: () => new Date(cur.getFullYear(), cur.getMonth() - 1, Math.min(cur.getDate(), endOfMonth(addMonths(cur, -1)).getDate())),
      PageDown: () => new Date(cur.getFullYear(), cur.getMonth() + 1, Math.min(cur.getDate(), endOfMonth(addMonths(cur, 1)).getDate())),
      Home: () => addDays(cur, -((cur.getDay() - weekStartsOn + 7) % 7)),
      End: () => addDays(cur, 6 - ((cur.getDay() - weekStartsOn + 7) % 7)),
    };
    const fn = map[e.key];
    if (fn) {
      e.preventDefault();
      moveFocus(fn());
    } else if (e.key === "Escape" && anchor) {
      e.preventDefault();
      e.stopPropagation();
      setAnchor(null);
      setHover(null);
    }
  };

  const allWeekdays = weekdayLabels();
  const weekdays = Array.from({ length: 7 }, (_, i) => allWeekdays[(i + weekStartsOn) % 7]);
  const focusKey = monthKey(parseIsoDate(focusIso));
  const focusInView = focusKey >= monthKey(view) && focusKey < monthKey(view) + months;

  const renderMonth = (month: Date, idx: number) => {
    const first = startOfMonth(month);
    const lead = (first.getDay() - weekStartsOn + 7) % 7;
    const start = addDays(first, -lead);
    const cells = Array.from({ length: 42 }, (_, i) => addDays(start, i));
    const rows = Array.from({ length: 6 }, (_, r) => cells.slice(r * 7, r * 7 + 7));
    return (
      <div key={monthKey(month)} className="flex w-[238px] flex-col gap-2">
        <div className="relative flex h-7 items-center justify-center">
          {idx === 0 ? (
            <button
              type="button"
              aria-label={t("上个月")}
              onClick={() => setView(addMonths(view, -1))}
              className={cn("avu-reset absolute left-0 flex size-7 cursor-pointer items-center justify-center rounded-sm text-fg-secondary hover:bg-raised hover:text-fg", focusRing)}
            >
              <ChevronLeft aria-hidden className="size-4" />
            </button>
          ) : null}
          <span className="text-body-compact-strong text-fg tabular-nums" aria-live="polite">{monthFmt.format(month)}</span>
          {idx === months - 1 ? (
            <button
              type="button"
              aria-label={t("下个月")}
              onClick={() => setView(addMonths(view, 1))}
              className={cn("avu-reset absolute right-0 flex size-7 cursor-pointer items-center justify-center rounded-sm text-fg-secondary hover:bg-raised hover:text-fg", focusRing)}
            >
              <ChevronRight aria-hidden className="size-4" />
            </button>
          ) : null}
        </div>
        <table role="grid" aria-label={monthFmt.format(month)} className="avu-reset w-full table-fixed">
          <thead>
            <tr>
              {weekdays.map((w, i) => (
                <th key={i} scope="col" className="h-7 p-0 text-center text-caption font-regular text-fg-tertiary">{w}</th>
              ))}
            </tr>
          </thead>
          <tbody onMouseLeave={() => anchor && setHover(anchor)}>
            {rows.map((row, r) => (
              <tr key={r}>
                {row.map((d) => {
                  const iso = toIsoDate(d);
                  const inMonth = d.getMonth() === month.getMonth();
                  if (!inMonth) return <td key={iso} className="h-8 p-0" />;
                  const disabled = outOfBounds(iso);
                  const isStart = lo === iso;
                  const isEnd = hi === iso;
                  const inRange = lo !== null && hi !== null && iso > lo && iso < hi;
                  const edge = isStart || isEnd;
                  return (
                    <td
                      key={iso}
                      role="gridcell"
                      aria-selected={edge || inRange || undefined}
                      className={cn(
                        "h-8 p-0",
                        (inRange || (edge && lo !== hi)) && "bg-accent-subtle",
                        isStart && lo !== hi && "rounded-l-sm",
                        isEnd && lo !== hi && "rounded-r-sm",
                      )}
                    >
                      <button
                        ref={(el) => {
                          if (el) refs.current.set(iso, el);
                          else refs.current.delete(iso);
                        }}
                        type="button"
                        tabIndex={(focusInView ? iso === focusIso : idx === 0 && d.getDate() === 1) ? 0 : -1}
                        disabled={disabled}
                        aria-label={dayFmt.format(d)}
                        aria-current={iso === todayIso ? "date" : undefined}
                        onClick={() => { setFocusIso(iso); pick(iso); }}
                        onMouseEnter={() => anchor && setHover(iso)}
                        onFocus={() => { if (iso !== focusIso) setFocusIso(iso); if (anchor) setHover(iso); }}
                        className={cn(
                          "avu-reset relative flex size-8 w-full cursor-pointer items-center justify-center rounded-sm text-body-compact tabular-nums transition-colors",
                          edge
                            ? "bg-accent-solid text-on-accent hover:bg-accent-solid-hover"
                            : inRange
                              ? "text-accent-text hover:bg-active"
                              : "text-fg hover:bg-raised",
                          iso === todayIso && !edge && "font-semibold text-accent-text",
                          disabled && "cursor-not-allowed text-fg-disabled hover:bg-transparent",
                          focusRing,
                          "focus-visible:outline-offset-0",
                        )}
                      >
                        {d.getDate()}
                      </button>
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  };

  return (
    <div className={cn("flex gap-5", className)} onKeyDown={onKeyDown}>
      {Array.from({ length: months }, (_, i) => renderMonth(addMonths(view, i), i))}
    </div>
  );
}

/* ---------------------------------- DateRange ---------------------------------- */

export interface DateRangeProps {
  value: DateRangeValue | null;
  onChange: (value: DateRangeValue | null) => void;
  /** 快捷预设；默认 defaultDateRangePresets()。传 [] 隐藏预设栏。 */
  presets?: DateRangePreset[];
  /** 触发器占位，默认「选择日期」。 */
  placeholder?: ReactNode;
  size?: ControlSize;
  months?: 1 | 2;
  weekStartsOn?: 0 | 1;
  min?: string;
  max?: string;
  today?: string;
  /** 显示「清除日期」，选择后可回到空值。默认 true。 */
  clearable?: boolean;
  disabled?: boolean;
  invalid?: boolean;
  id?: string;
  align?: "start" | "center" | "end";
  /** 触发器上的日期格式化，默认 YYYY-MM-DD。 */
  formatValue?: (value: DateRangeValue) => ReactNode;
  /** 是否撑满父容器宽度；在 Field 内默认 true，独立工具栏默认 false。 */
  fullWidth?: boolean;
  className?: string;
  "aria-label"?: string;
  "aria-describedby"?: string;
}

/** 日期区间选择：Popover + 自绘日历 + 快捷预设。禁止使用原生日期输入。 */
export const DateRange = forwardRef<HTMLButtonElement, DateRangeProps>(function DateRange(
  {
    value, onChange, presets, placeholder, size = "md", months = 2, weekStartsOn = 1, min, max, today, clearable = true,
    disabled, invalid, id, align = "start", formatValue, fullWidth, className, ...aria
  },
  ref,
) {
  const [open, setOpen] = useState(false);
  const inField = useFieldContext() !== null;
  const isFullWidth = fullWidth ?? inField;
  const wired = useFieldControl({ id, disabled, "aria-invalid": invalid || undefined, "aria-describedby": aria["aria-describedby"] });
  const list = presets ?? defaultDateRangePresets();
  const todayDate = today ? parseIsoDate(today) : today0();
  const activePreset = value
    ? list.find((p) => {
        const r = p.range(todayDate);
        return r.from === value.from && r.to === value.to;
      })
    : undefined;
  const label = value ? (formatValue ? formatValue(value) : `${value.from} – ${value.to}`) : null;
  const commit = (v: DateRangeValue | null) => {
    onChange(v);
    setOpen(false);
  };

  return (
    <PopoverRoot open={open} onOpenChange={setOpen}>
      <PopoverPrimitive.Trigger asChild>
        <button
          ref={ref}
          type="button"
          id={wired.id}
          disabled={wired.disabled}
          aria-label={aria["aria-label"]}
          aria-describedby={wired["aria-describedby"]}
          aria-invalid={wired["aria-invalid"]}
          data-invalid={wired["aria-invalid"] ? "" : undefined}
          className={cn(
            "avu-reset inline-flex min-w-0 cursor-pointer items-center gap-2 px-2.5 text-left outline-none",
            controlFrame,
            CONTROL_HEIGHT[size],
            isFullWidth ? "w-full" : "w-auto shrink-0",
            "data-[state=open]:border-accent data-[state=open]:shadow-ring",
            className,
          )}
        >
          <Calendar aria-hidden className="size-4 shrink-0 text-fg-tertiary" />
          <span className={cn("min-w-0 flex-1 truncate tabular-nums", !label && "text-fg-tertiary")}>
            {activePreset && value ? (
              <>
                <span className="text-fg">{activePreset.label}</span>
                <span className="ml-1.5 text-fg-tertiary">{label}</span>
              </>
            ) : (
              label ?? placeholder ?? t("选择日期")
            )}
          </span>
        </button>
      </PopoverPrimitive.Trigger>
      <PopoverContent align={align} padding="none" className="flex max-w-[calc(100vw-16px)]">
            {list.length ? (
              <div className="flex w-36 shrink-0 flex-col gap-0.5 border-r border-line-subtle p-2">
                {list.map((p) => {
                  const on = activePreset?.key === p.key;
                  return (
                    <button
                      key={p.key}
                      type="button"
                      aria-pressed={on}
                      onClick={() => commit(p.range(todayDate))}
                      className={cn(
                        "avu-reset flex h-8 cursor-pointer items-center rounded-sm px-2 text-left text-body-compact transition-colors",
                        on ? "bg-active text-accent-text" : "text-fg-secondary hover:bg-raised hover:text-fg",
                        focusRing,
                      )}
                    >
                      {p.label}
                    </button>
                  );
                })}
              </div>
            ) : null}
            <div className="flex flex-col gap-3 p-3">
              <RangeCalendar
                value={value}
                onChange={(v) => commit(v)}
                months={months}
                weekStartsOn={weekStartsOn}
                min={min}
                max={max}
                today={today}
              />
              {clearable && value ? (
                <div className="flex items-center justify-between border-t border-line-subtle pt-2.5">
                  <span className="text-caption text-fg-tertiary tabular-nums">{value.from} – {value.to}</span>
                  <button
                    type="button"
                    onClick={() => commit(null)}
                    className={cn("avu-reset inline-flex h-6 cursor-pointer items-center gap-1 rounded-xs px-1.5 text-caption-strong text-fg-secondary hover:bg-raised hover:text-fg", focusRing)}
                  >
                    <X aria-hidden className="size-3.5" />
                    {t("清除日期")}
                  </button>
                </div>
              ) : null}
            </div>
      </PopoverContent>
    </PopoverRoot>
  );
});
