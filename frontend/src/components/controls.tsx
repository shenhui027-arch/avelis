// 表单控件：下拉选择、日期、带建议的输入、二次确认。全部用 Avelis UI 的浮层样式，不用浏览器原生的
// <select>、<datalist>、type="date|time" 与 confirm()——原生弹出层由系统绘制，深色玻璃界面里会变成白底或系统风格。
// 浮层挂到 body 并按触发器位置 fixed 定位：面板的 overflow 与 backdrop-filter 不会把它裁掉。
import {
  Children, isValidElement, useEffect, useId, useLayoutEffect, useMemo, useRef, useState,
  type CSSProperties, type KeyboardEvent as ReactKeyboardEvent, type ReactElement, type ReactNode, type RefObject,
} from "react";
import { createPortal } from "react-dom";
import { AnimatePresence, motion } from "motion/react";

import { errorText } from "../api/hooks";
import { currentLanguage, t } from "../i18n";
import { Icon } from "./Icon";
import { hasOverlayAbove, restoreOverlayFocus, useOverlay } from "./overlay";

// v6 兼容层：本文件的 Select / DateInput / SuggestInput / ConfirmDialog 接入旧 Esc 栈，样式已随令牌换肤，供尚未迁移的旧浮层与表单使用。
// 新写的表单直接从 src/ui 引入 Radix 版 Select / DateRange / ConfirmDialog。

// --- 浮层定位 -----------------------------------------------------------------------

const GAP = 4;
const MAX_LIST_HEIGHT = 320;
/** 日历整体高度（标题、星期、6 行日期、底栏与内边距），用于决定向上还是向下展开。 */
const DATEPICK_HEIGHT = 360;

type Place = { top?: number; bottom?: number; left: number; minWidth: number; maxHeight: number };

/** 浮层贴着触发器：下方放得下整个浮层（最高 height）就向下，否则放在空间更大的一侧并限高滚动；
 *  滚动与窗口变化时跟随，点外部关闭。 */
function useFloating(open: boolean, anchor: RefObject<HTMLElement | null>, floating: RefObject<HTMLElement | null>,
  onClose: () => void, minWidth = 0, height = MAX_LIST_HEIGHT, onEscape?: () => void): { place: Place | null; overlayId: RefObject<symbol | null> } {
  const [place, setPlace] = useState<Place | null>(null);
  const overlayId = useOverlay(open, onEscape ?? onClose);
  useLayoutEffect(() => {
    if (!open) { setPlace(null); return; }
    const update = (e?: Event) => {
      // 浮层自己的列表滚动不影响位置；位置没变时保留原对象，避免依赖 place 的效果反复把列表滚回选中项
      if (e?.type === "scroll" && e.target instanceof Node && floating.current?.contains(e.target)) return;
      const r = anchor.current?.getBoundingClientRect();
      if (!r) return;
      const below = window.innerHeight - r.bottom - GAP * 2;
      const above = r.top - GAP * 2;
      const width = Math.max(r.width, minWidth);
      const left = Math.max(GAP, Math.min(r.left, window.innerWidth - width - GAP));
      const next: Place = below >= height || below >= above
        ? { top: r.bottom + GAP, left, minWidth: width, maxHeight: Math.min(height, below) }
        : { bottom: window.innerHeight - r.top + GAP, left, minWidth: width, maxHeight: Math.min(height, above) };
      setPlace((prev) => (prev && prev.top === next.top && prev.bottom === next.bottom && prev.left === next.left
        && prev.minWidth === next.minWidth && prev.maxHeight === next.maxHeight ? prev : next));
    };
    update();
    window.addEventListener("resize", update);
    window.addEventListener("scroll", update, true);
    return () => { window.removeEventListener("resize", update); window.removeEventListener("scroll", update, true); };
  }, [open, anchor, floating, minWidth, height]);
  useEffect(() => {
    if (!open) return;
    const outside = (e: PointerEvent) => {
      if (hasOverlayAbove(overlayId.current)) return;
      const target = e.target as Node;
      if (!anchor.current?.contains(target) && !floating.current?.contains(target)) onClose();
    };
    window.addEventListener("pointerdown", outside);
    return () => window.removeEventListener("pointerdown", outside);
  }, [open, anchor, floating, onClose, overlayId]);
  return { place, overlayId };
}

function Floating({ place, innerRef, className, children, ...rest }: {
  place: Place; innerRef: RefObject<HTMLDivElement | null>; className: string; children: ReactNode;
  id?: string; role?: string; "aria-label"?: string; onMouseDown?: (e: React.MouseEvent) => void; onKeyDown?: (e: ReactKeyboardEvent) => void;
}) {
  const style: CSSProperties = { top: place.top, bottom: place.bottom, left: place.left, minWidth: place.minWidth, maxHeight: place.maxHeight };
  const up = place.bottom !== undefined;
  return createPortal(<div className="av-root av-float-root"><motion.div ref={innerRef} className={`av-menu av-popover ${className}`} data-motion
    style={{ ...style, transformOrigin: up ? "bottom left" : "top left" }}
    initial={{ opacity: 0, y: up ? 4 : -4, scale: 0.98 }} animate={{ opacity: 1, y: 0, scale: 1 }}
    exit={{ opacity: 0, scale: 0.98, transition: { duration: 0.12 } }} transition={{ duration: 0.2 }}
    {...rest}>{children}</motion.div></div>, document.body);
}

// --- 下拉选择 -----------------------------------------------------------------------

type Option = { value: string; label: ReactNode; text: string; disabled: boolean };

function textOf(node: ReactNode): string {
  if (node == null || typeof node === "boolean") return "";
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(textOf).join("");
  if (isValidElement(node)) return textOf((node.props as { children?: ReactNode }).children);
  return "";
}

/** 子元素沿用 <option value disabled>文字</option> 的写法，只当作选项数据读取，不会渲染成原生下拉。 */
function readOptions(children: ReactNode): Option[] {
  return Children.toArray(children).filter((c): c is ReactElement<{ value?: string | number; disabled?: boolean; children?: ReactNode }> =>
    isValidElement(c) && c.type === "option").map((c) => {
    const text = textOf(c.props.children);
    return { value: String(c.props.value ?? text), label: c.props.children, text, disabled: !!c.props.disabled };
  });
}

export function Select({ value, onChange, children, disabled, label, style, id, className, invalid, describedBy }: {
  value: string; onChange: (v: string) => void; children: ReactNode; disabled?: boolean; label?: string;
  style?: CSSProperties; id?: string; className?: string; invalid?: boolean; describedBy?: string;
}) {
  const options = readOptions(children);
  const selected = options.findIndex((o) => o.value === value);
  const current = options[selected] ?? options[0];
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const anchor = useRef<HTMLButtonElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const typed = useRef({ text: "", at: 0 });
  const listId = useId();
  const close = useMemo(() => () => setOpen(false), []);
  const { place } = useFloating(open, anchor, list, close);

  const enabled = (i: number) => i >= 0 && i < options.length && !options[i].disabled;
  const step = (from: number, dir: 1 | -1) => {
    for (let i = from + dir; i >= 0 && i < options.length; i += dir) if (enabled(i)) return i;
    return from;
  };
  const show = () => { if (disabled || !options.length) return; setActive(enabled(selected) ? selected : step(-1, 1)); setOpen(true); };
  const pick = (i: number) => { if (!enabled(i)) return; setOpen(false); anchor.current?.focus(); if (options[i].value !== value) onChange(options[i].value); };
  // 列表挂载（place 就绪）后再滚到选中项，长列表打开时选中项可见
  useEffect(() => { if (open && place) list.current?.querySelector(`[data-index="${active}"]`)?.scrollIntoView({ block: "nearest" }); }, [open, place, active]);

  const onKeyDown = (e: ReactKeyboardEvent) => {
    if (disabled) return;
    const keys: Record<string, () => void> = {
      ArrowDown: () => (open ? setActive(step(active, 1)) : show()),
      ArrowUp: () => (open ? setActive(step(active, -1)) : show()),
      Home: () => open && setActive(step(-1, 1)),
      End: () => open && setActive(step(options.length, -1)),
      Enter: () => (open ? pick(active) : show()),
      " ": () => (open ? pick(active) : show()),
    };
    if (e.key === "Tab") { setOpen(false); return; }
    if (keys[e.key]) { e.preventDefault(); e.stopPropagation(); keys[e.key](); return; }
    if (e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) {
      // 按字母跳到以它开头的选项，与原生下拉一致
      const now = Date.now();
      typed.current = { text: (now - typed.current.at < 600 ? typed.current.text : "") + e.key.toLowerCase(), at: now };
      const hit = options.findIndex((o, i) => enabled(i) && o.text.toLowerCase().startsWith(typed.current.text));
      if (hit >= 0) { if (open) setActive(hit); else if (options[hit].value !== value) onChange(options[hit].value); }
    }
  };

  return (
    <span className={`av-select-wrap${className ? ` ${className}` : ""}`} style={style}>
      <button ref={anchor} type="button" id={id} className="av-select av-select--button" role="combobox" aria-haspopup="listbox"
        aria-expanded={open} aria-controls={open ? listId : undefined} aria-label={label} aria-invalid={invalid || undefined}
        aria-describedby={describedBy} aria-activedescendant={open && active >= 0 ? `${listId}-${active}` : undefined}
        disabled={disabled} onClick={() => (open ? setOpen(false) : show())} onKeyDown={onKeyDown}>
        <span className="av-select__value">{current?.label}</span>
      </button>
      <Icon name="chevron" small />
      <AnimatePresence>{open && place ? (
        <Floating key="float" place={place} innerRef={list} id={listId} role="listbox" aria-label={label} className="av-listbox"
          onMouseDown={(e) => e.preventDefault()}>
          {options.map((o, i) => (
            <div key={`${o.value}-${i}`} id={`${listId}-${i}`} data-index={i} role="option" aria-selected={o.value === value}
              aria-disabled={o.disabled || undefined} className={`av-menu__item av-listbox__item${i === active ? " is-active" : ""}${className?.includes("av-mono") ? " av-mono" : ""}`}
              onMouseEnter={() => enabled(i) && setActive(i)} onClick={() => pick(i)}>
              <span className="av-listbox__check">{o.value === value ? <Icon name="check" small /> : null}</span>
              <span className="av-listbox__label">{o.label}</span>
            </div>
          ))}
        </Floating>
      ) : null}</AnimatePresence>
    </span>
  );
}

// --- 搜索选择 -----------------------------------------------------------------------

type SearchOption = { value: string; label: string; hint?: string };
const MORE = "__search_select_more__";

/** 选项来自服务端搜索的选择框：未聚焦时显示已选项，输入即搜索（防抖与取数由调用方负责）。
 *  clearLabel 给出时多一个“不选”的选项（例如筛选里的“全部资产”）。 */
export function SearchSelect({ value, selected, options, loading, onSearch, onChange, label, placeholder, emptyText, invalid,
  describedBy, disabled, id, clearLabel, mono, onMore }: {
  value: string; selected?: string; options: SearchOption[]; loading?: boolean; onSearch: (q: string) => void; onChange: (v: string) => void;
  label?: string; placeholder?: string; emptyText?: string; invalid?: boolean; describedBy?: string; disabled?: boolean; id?: string;
  clearLabel?: string; mono?: boolean;
  /** 还有更多匹配项时给出：列表末尾多一项“加载更多”，选它只追加结果、不关闭列表 */
  onMore?: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const [active, setActive] = useState(-1);
  const anchor = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const listId = useId();
  const items: SearchOption[] = [...(clearLabel ? [{ value: "", label: clearLabel }] : []), ...options,
    ...(onMore ? [{ value: MORE, label: loading ? t("加载中…") : t("加载更多") }] : [])];
  const close = useMemo(() => () => { setOpen(false); setText(""); onSearch(""); }, [onSearch]);
  const { place } = useFloating(open, anchor, list, close);
  const pick = (o: SearchOption) => {
    if (o.value === MORE) { if (!loading) onMore?.(); return; }
    onChange(o.value); close(); anchor.current?.blur();
  };
  useEffect(() => { if (open && place) list.current?.querySelector(`[data-index="${active}"]`)?.scrollIntoView({ block: "nearest" }); }, [open, place, active]);
  const shown = open ? text : (value ? selected ?? "" : "");
  return (
    <>
      <input ref={anchor} id={id} className={`av-input${mono ? " av-mono" : ""}`} value={shown} disabled={disabled}
        placeholder={open ? t("输入关键词搜索") : value ? undefined : placeholder ?? clearLabel}
        aria-label={label} aria-invalid={invalid || undefined} aria-describedby={describedBy} role="combobox" aria-autocomplete="list"
        aria-expanded={open} aria-controls={open ? listId : undefined} aria-busy={loading || undefined}
        aria-activedescendant={open && active >= 0 ? `${listId}-${active}` : undefined} autoComplete="off"
        onFocus={() => { setOpen(true); setActive(-1); }}
        onChange={(e) => { setText(e.target.value); onSearch(e.target.value); setOpen(true); setActive(-1); }}
        onKeyDown={(e) => {
          if (e.nativeEvent.isComposing || e.keyCode === 229) return;
          if (e.key === "ArrowDown") { e.preventDefault(); setOpen(true); setActive((a) => Math.min(a + 1, items.length - 1)); }
          else if (e.key === "ArrowUp") { e.preventDefault(); setActive((a) => Math.max(a - 1, 0)); }
          // 列表打开时回车只用来确认选项：没选中有效项也要拦下，不能提交外层表单（否则会带着旧选择保存）
          else if (e.key === "Enter" && open) { e.preventDefault(); if (active >= 0 && active < items.length) pick(items[active]); }
          else if (e.key === "Tab") close();
        }} />
      <AnimatePresence>{open && place ? (
        <Floating key="float" place={place} innerRef={list} id={listId} role="listbox" aria-label={label} className="av-listbox" onMouseDown={(e) => e.preventDefault()}>
          {items.map((o, i) => (
            <div key={o.value || "__clear"} id={`${listId}-${i}`} data-index={i} role="option" aria-selected={o.value === value}
              className={`av-menu__item av-listbox__item${i === active ? " is-active" : ""}${mono && o.value && o.value !== MORE ? " av-mono" : ""}${o.value === MORE ? " av-listbox__more" : ""}`}
              onMouseEnter={() => setActive(i)} onClick={() => pick(o)}>
              <span className="av-listbox__check">{o.value === value ? <Icon name="check" small /> : null}</span>
              <span className="av-listbox__label">{o.label}</span>
              {o.hint ? <span className="av-listbox__hint">{o.hint}</span> : null}
            </div>
          ))}
          {!options.length ? <div className="av-listbox__empty av-caption">{loading ? t("搜索中…") : emptyText ?? t("没有匹配项")}</div> : null}
        </Floating>
      ) : null}</AnimatePresence>
    </>
  );
}

// --- 日期 ---------------------------------------------------------------------------

const pad = (n: number) => String(n).padStart(2, "0");
const iso = (y: number, m: number, d: number) => `${y}-${pad(m + 1)}-${pad(d)}`;
function parseDate(value: string): { y: number; m: number; d: number } | null {
  const hit = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value.trim());
  if (!hit) return null;
  const y = Number(hit[1]), m = Number(hit[2]) - 1, d = Number(hit[3]);
  const dt = new Date(Date.UTC(y, m, d));
  if (dt.getUTCFullYear() !== y || dt.getUTCMonth() !== m || dt.getUTCDate() !== d) return null;
  return { y, m, d };
}
function today(): { y: number; m: number; d: number } {
  const n = new Date();
  return { y: n.getFullYear(), m: n.getMonth(), d: n.getDate() };
}
/** 日期按日历天计算（UTC 中立），不受浏览器时区影响。 */
function shift(y: number, m: number, d: number, days: number) {
  const n = new Date(Date.UTC(y, m, d + days));
  return { y: n.getUTCFullYear(), m: n.getUTCMonth(), d: n.getUTCDate() };
}
const daysIn = (y: number, m: number) => new Date(Date.UTC(y, m + 1, 0)).getUTCDate();

/** 日期输入：值是 YYYY-MM-DD 字符串（空串表示未选），与原生 date 输入相同。 */
export function DateInput({ value, onChange, label, placeholder, disabled, invalid, title, clearable = true, style }: {
  value: string; onChange: (v: string) => void; label?: string; placeholder?: string; disabled?: boolean;
  invalid?: boolean; title?: string; clearable?: boolean; style?: CSSProperties;
}) {
  const [open, setOpen] = useState(false);
  const picked = parseDate(value);
  const [focus, setFocus] = useState(() => picked ?? today());
  const [draft, setDraft] = useState(value);
  const [draftInvalid, setDraftInvalid] = useState(false);
  const anchor = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const wasReady = useRef(false);
  const focusGridRef = useRef(false);
  const close = useMemo(() => () => setOpen(false), []);
  const closeAndFocus = useMemo(() => () => { setOpen(false); anchor.current?.focus(); }, []);
  const { place, overlayId } = useFloating(open, anchor, panel, close, 280, DATEPICK_HEIGHT, closeAndFocus);
  const lang = currentLanguage();
  const monthTitle = new Intl.DateTimeFormat(lang, { year: "numeric", month: "long", timeZone: "UTC" }).format(new Date(Date.UTC(focus.y, focus.m, 1)));
  // 周一开头
  const weekdays = Array.from({ length: 7 }, (_, i) => new Intl.DateTimeFormat(lang, { weekday: "narrow", timeZone: "UTC" }).format(new Date(Date.UTC(2024, 0, 1 + i))));
  const weekdaysFull = Array.from({ length: 7 }, (_, i) => new Intl.DateTimeFormat(lang, { weekday: "long", timeZone: "UTC" }).format(new Date(Date.UTC(2024, 0, 1 + i))));
  const monthOptions = Array.from({ length: 12 }, (_, m) => ({
    value: String(m),
    label: new Intl.DateTimeFormat(lang, { month: "short", timeZone: "UTC" }).format(new Date(Date.UTC(2024, m, 1))),
  }));
  const lead = (new Date(Date.UTC(focus.y, focus.m, 1)).getUTCDay() + 6) % 7;
  const cells = Array.from({ length: 42 }, (_, i) => shift(focus.y, focus.m, 1, i - lead));
  const weeks = Array.from({ length: 6 }, (_, w) => cells.slice(w * 7, w * 7 + 7));
  const now = today();
  const minYear = Math.min(1970, focus.y - 10, now.y - 20);
  const maxYear = Math.max(2040, focus.y + 10, now.y + 10);
  const years = Array.from({ length: maxYear - minYear + 1 }, (_, i) => minYear + i);
  const same = (a: { y: number; m: number; d: number } | null, b: { y: number; m: number; d: number }) => !!a && a.y === b.y && a.m === b.m && a.d === b.d;

  useEffect(() => {
    setDraft(value);
    setDraftInvalid(false);
  }, [value, open]);

  const openPanel = () => {
    if (disabled) return;
    setFocus(picked ?? today());
    setDraft(value);
    setDraftInvalid(false);
    setOpen(true);
  };
  const choose = (c: { y: number; m: number; d: number } | null) => { onChange(c ? iso(c.y, c.m, c.d) : ""); setOpen(false); anchor.current?.focus(); };
  const month = (delta: number) => setFocus((f) => {
    const y = f.y + Math.floor((f.m + delta) / 12), m = ((f.m + delta) % 12 + 12) % 12;
    return { y, m, d: Math.min(f.d, daysIn(y, m)) };
  });
  useEffect(() => {
    const ready = !!(open && place);
    if (ready && (!wasReady.current || focusGridRef.current)) {
      focusGridRef.current = false;
      panel.current?.querySelector<HTMLButtonElement>("[data-focus='true']")?.focus();
    }
    wasReady.current = ready;
  }, [open, place, focus]);

  const onDialogKey = (e: ReactKeyboardEvent) => {
    if (e.key !== "Tab" || hasOverlayAbove(overlayId.current)) return;
    const items = Array.from(
      panel.current?.querySelectorAll<HTMLElement>("input, button, [tabindex]:not([tabindex='-1'])") ?? [],
    ).filter((el) => !el.hasAttribute("disabled") && el.tabIndex !== -1);
    if (!items.length) return;
    const first = items[0], last = items[items.length - 1];
    const inside = panel.current?.contains(document.activeElement);
    if (e.shiftKey && (document.activeElement === first || !inside)) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && (document.activeElement === last || !inside)) { e.preventDefault(); first.focus(); }
  };

  const onGridKey = (e: ReactKeyboardEvent) => {
    const moves: Record<string, () => void> = {
      ArrowLeft: () => setFocus((f) => shift(f.y, f.m, f.d, -1)), ArrowRight: () => setFocus((f) => shift(f.y, f.m, f.d, 1)),
      ArrowUp: () => setFocus((f) => shift(f.y, f.m, f.d, -7)), ArrowDown: () => setFocus((f) => shift(f.y, f.m, f.d, 7)),
      PageUp: () => month(-1), PageDown: () => month(1),
    };
    if (moves[e.key]) {
      e.preventDefault();
      e.stopPropagation();
      focusGridRef.current = true;
      moves[e.key]();
    }
  };

  return (
    <span className="av-select-wrap" style={style}>
      <button ref={anchor} type="button" className="av-select av-select--button av-date" aria-haspopup="dialog" aria-expanded={open}
        aria-label={label} aria-invalid={invalid || undefined} data-tip={title} disabled={disabled}
        onClick={() => (open ? setOpen(false) : openPanel())}
        onKeyDown={(e) => { if (e.key === "ArrowDown") { e.preventDefault(); openPanel(); } }}>
        <span className={`av-select__value${value ? " av-mono" : " av-select__placeholder"}`}>{value || placeholder || t("选择日期")}</span>
      </button>
      <Icon name="calendar" small />
      <AnimatePresence>{open && place ? (
        <Floating key="float" place={place} innerRef={panel} role="dialog" aria-label={label ?? t("选择日期")} className="av-datepick" onKeyDown={onDialogKey}>
          <input
            type="text"
            className="av-input av-mono av-datepick__input"
            value={draft}
            placeholder="YYYY-MM-DD"
            aria-label={t("输入日期（YYYY-MM-DD）")}
            aria-invalid={draftInvalid || undefined}
            onChange={(e) => {
              const next = e.target.value;
              setDraft(next);
              const parsed = parseDate(next);
              if (parsed) {
                setDraftInvalid(false);
                setFocus(parsed);
              } else if (!next.trim()) {
                setDraftInvalid(false);
              }
            }}
            onBlur={() => {
              const trimmed = draft.trim();
              if (!trimmed) { setDraftInvalid(false); return; }
              const parsed = parseDate(trimmed);
              if (parsed) {
                setDraftInvalid(false);
                const nextIso = iso(parsed.y, parsed.m, parsed.d);
                if (nextIso !== value) onChange(nextIso);
              } else {
                setDraftInvalid(true);
              }
            }}
            onKeyDown={(e) => {
              if (e.key !== "Enter") return;
              e.preventDefault();
              const trimmed = draft.trim();
              if (!trimmed && clearable) { choose(null); return; }
              const parsed = parseDate(trimmed);
              if (parsed) { setDraftInvalid(false); choose(parsed); }
              else setDraftInvalid(true);
            }}
          />
          <div className="av-datepick__hd">
            <button type="button" className="av-btn av-btn--ghost av-btn--sm av-btn--icon" aria-label={t("上个月")} onClick={() => month(-1)}><Icon name="back" small /></button>
            <div className="av-datepick__ym">
              <Select label={t("年份")} className="av-datepick__sel" value={String(focus.y)}
                onChange={(v) => setFocus((f) => ({ ...f, y: Number(v), d: Math.min(f.d, daysIn(Number(v), f.m)) }))}>
                {years.map((y) => <option key={y} value={String(y)}>{y}</option>)}
              </Select>
              <Select label={t("月份")} className="av-datepick__sel" value={String(focus.m)}
                onChange={(v) => setFocus((f) => ({ ...f, m: Number(v), d: Math.min(f.d, daysIn(f.y, Number(v))) }))}>
                {monthOptions.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
              </Select>
            </div>
            <button type="button" className="av-btn av-btn--ghost av-btn--sm av-btn--icon av-datepick__next" aria-label={t("下个月")} onClick={() => month(1)}><Icon name="back" small /></button>
          </div>
          <div className="av-datepick__grid" role="grid" aria-label={monthTitle} onKeyDown={onGridKey}>
            <div className="av-datepick__row" role="row">
              {weekdays.map((w, i) => <span key={`w${i}`} role="columnheader" aria-label={weekdaysFull[i]} className="av-datepick__wd">{w}</span>)}
            </div>
            {weeks.map((week, wi) => (
              <div key={wi} className="av-datepick__row" role="row">
                {week.map((c) => (
                  <div key={iso(c.y, c.m, c.d)} role="gridcell" aria-selected={same(picked, c) || undefined}>
                    <button type="button" tabIndex={same(focus, c) ? 0 : -1} data-focus={same(focus, c)}
                      aria-label={iso(c.y, c.m, c.d)} aria-pressed={same(picked, c)}
                      className={`av-datepick__day${c.m !== focus.m ? " is-outside" : ""}${same(now, c) ? " is-today" : ""}`}
                      onClick={() => choose(c)}
                      onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); choose(focus); } }}>{c.d}</button>
                  </div>
                ))}
              </div>
            ))}
          </div>
          <div className="av-datepick__ft">
            <button type="button" className="av-btn av-btn--ghost av-btn--sm" onClick={() => choose(now)}>{t("今天")}</button>
            {clearable && value ? <button type="button" className="av-btn av-btn--ghost av-btn--sm" onClick={() => choose(null)}>{t("清除")}</button> : null}
          </div>
        </Floating>
      ) : null}</AnimatePresence>
    </span>
  );
}

// --- 带建议的输入 -------------------------------------------------------------------

/** 可自由输入的文本框，输入时给出候选（替代原生 datalist）。 */
export function SuggestInput({ value, onChange, suggestions, className, label, required, placeholder, disabled, invalid, describedBy }: {
  value: string; onChange: (v: string) => void; suggestions: string[]; className?: string; label?: string;
  required?: boolean; placeholder?: string; disabled?: boolean; invalid?: boolean; describedBy?: string;
}) {
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const anchor = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const listId = useId();
  const close = useMemo(() => () => setOpen(false), []);
  const needle = value.trim().toLowerCase();
  const items = suggestions.filter((s) => s.toLowerCase().includes(needle) && s !== value).slice(0, 50);
  const visible = open && items.length > 0;
  const { place } = useFloating(visible, anchor, list, close);
  const pick = (s: string) => { onChange(s); setOpen(false); setActive(-1); };
  useEffect(() => { if (visible && place) list.current?.querySelector(`[data-index="${active}"]`)?.scrollIntoView({ block: "nearest" }); }, [visible, place, active]);

  return (
    <>
      <input ref={anchor} className={className ?? "av-input"} value={value} required={required} placeholder={placeholder} disabled={disabled}
        aria-label={label} aria-invalid={invalid || undefined} aria-describedby={describedBy} role="combobox" aria-autocomplete="list" aria-expanded={visible} aria-controls={visible ? listId : undefined}
        aria-activedescendant={visible && active >= 0 ? `${listId}-${active}` : undefined} autoComplete="off"
        onFocus={() => { setOpen(true); setActive(-1); }} onChange={(e) => { onChange(e.target.value); setOpen(true); setActive(-1); }}
        onKeyDown={(e) => {
          // 输入法组合中（选词、上屏）的方向键和 Enter 交给输入法，不当作候选导航或选择
          if (e.nativeEvent.isComposing || e.keyCode === 229) return;
          if (e.key === "ArrowDown") { e.preventDefault(); setOpen(true); setActive((a) => Math.min(a + 1, items.length - 1)); }
          else if (e.key === "ArrowUp") { e.preventDefault(); setActive((a) => Math.max(a - 1, 0)); }
          else if (e.key === "Enter" && visible && active >= 0 && active < items.length) { e.preventDefault(); pick(items[active]); }
          else if (e.key === "Tab") setOpen(false);
        }} />
      <AnimatePresence>{visible && place ? (
        <Floating key="float" place={place} innerRef={list} id={listId} role="listbox" aria-label={label} className="av-listbox" onMouseDown={(e) => e.preventDefault()}>
          {items.map((s, i) => (
            <div key={s} id={`${listId}-${i}`} data-index={i} role="option" aria-selected={i === active}
              className={`av-menu__item av-listbox__item av-mono${i === active ? " is-active" : ""}`}
              onMouseEnter={() => setActive(i)} onClick={() => pick(s)}>
              <span className="av-listbox__label">{s}</span>
            </div>
          ))}
        </Floating>
      ) : null}</AnimatePresence>
    </>
  );
}

// --- 二次确认 -----------------------------------------------------------------------

/** 二次确认对话框（替代 window.confirm）：挂到 body，Esc 或点遮罩取消。 */
export function ConfirmDialog({ title, body, confirm, danger, onConfirm, onCancel, children }: {
  title: string; body?: string; confirm: string; danger?: boolean; onConfirm: () => Promise<void> | void; onCancel: () => void;
  children?: ReactNode;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const dialog = useRef<HTMLDivElement>(null);
  const initialButton = useRef<HTMLButtonElement>(null);
  const cancel = useRef(onCancel);
  cancel.current = onCancel;
  const bodyId = useId();
  // 关闭后将焦点还给触发者。
  const [opener] = useState(() => document.activeElement as HTMLElement | null);
  const overlayId = useOverlay(true, () => { if (!busy) cancel.current(); });
  // 模态：Tab 只在对话框内循环，Esc 由浮层栈处理，关闭后焦点回到打开它的按钮（与 Drawer 一致）
  useEffect(() => {
    initialButton.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Tab" || hasOverlayAbove(overlayId.current)) return;
      const items = Array.from(dialog.current?.querySelectorAll<HTMLElement>("button, [href], input, select, textarea, [tabindex]:not([tabindex='-1'])") ?? [])
        .filter((el) => !el.hasAttribute("disabled"));
      if (!items.length) { e.preventDefault(); return; }
      const first = items[0], last = items[items.length - 1];
      const inside = dialog.current?.contains(document.activeElement);
      if (e.shiftKey && (document.activeElement === first || !inside)) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && (document.activeElement === last || !inside)) { e.preventDefault(); first.focus(); }
    };
    window.addEventListener("keydown", onKey);
    return () => { window.removeEventListener("keydown", onKey); restoreOverlayFocus(opener); };
  }, [opener, overlayId]);
  return createPortal(
    <div className="av-root av-dialog__scrim" onPointerDown={(e) => { if (e.target === e.currentTarget && !busy) onCancel(); }}>
      <div ref={dialog} className="av-dialog" role="alertdialog" aria-modal="true" aria-label={title}
        aria-describedby={body ? bodyId : undefined}>
        <h2>{title}</h2>
        {body ? <p id={bodyId}>{body}</p> : null}
        {children}
        {error ? <div className="av-banner av-banner--danger" role="alert">{error}</div> : null}
        <div className="av-actions">
          <button type="button" className="av-btn av-btn--ghost av-btn--sm" ref={danger ? initialButton : undefined} onClick={onCancel} disabled={busy}>{t("取消")}</button>
          <button type="button" className={`av-btn av-btn--sm ${danger ? "av-btn--danger" : "av-btn--primary"}`} ref={danger ? undefined : initialButton} disabled={busy}
            onClick={async () => { setBusy(true); try { await onConfirm(); } catch (e) { setError(errorText(e)); setBusy(false); } }}>
            {busy ? t("处理中…") : confirm}</button>
        </div>
      </div>
    </div>, document.body);
}
