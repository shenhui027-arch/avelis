// 通用界面件：v6 起是 src/ui 组件库的兼容适配层。
// - 展示类组件（Pill / Banner / Empty / Switch）已经委托给 src/ui（Badge / Notice / EmptyState / Switch），props 不变，
//   并保留 av-* 类名供旧样式与 e2e 定位；
// - 浮层类（Drawer / ConfirmDialog / Select / DateInput / SuggestInput）仍是接入旧 Esc 栈的实现，样式已随令牌换肤；
//   新页面请直接从 src/ui 引用 Dialog / Drawer / Select / DateRange，同一个浮层子树里不要新旧混用。
import type { UseQueryResult } from "@tanstack/react-query";
import { motion } from "motion/react";
import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Link } from "react-router";

import { t } from "../i18n";
import { Badge, type Tone as UiTone } from "../ui/Badge";
import { Switch as UiSwitch } from "../ui/Checkbox";
import { EmptyState } from "../ui/EmptyState";
import { Notice } from "../ui/Notice";
import { Icon } from "./Icon";
import { hasOverlayAbove, useOverlay } from "./overlay";

async function copySqlText(text: string): Promise<boolean> {
  if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // fall through
    }
  }
  if (typeof document === "undefined" || !document.createElement) return false;
  const el = document.createElement("textarea");
  el.value = text;
  el.setAttribute("readonly", "");
  el.style.position = "fixed";
  el.style.opacity = "0";
  document.body.appendChild(el);
  el.select();
  let ok = false;
  try {
    ok = document.execCommand("copy");
  } catch {
    ok = false;
  } finally {
    el.remove();
  }
  return ok;
}

export { Hint, Icon } from "./Icon";
export { ConfirmDialog, DateInput, Select, SuggestInput } from "./controls";

// --- 状态：状态点 + 两三个字（文字取自语言包 status.*） ----------------------------------

export type Tone = "ok" | "warn" | "danger" | "info" | "";

const STATUS: Record<string, [Tone, string]> = {
  // 指标版本
  draft: ["", t("草稿")], pending_review: ["info", t("待复核")], published: ["ok", t("已发布")], affected: ["warn", t("受影响")],
  retired: ["danger", t("失效")], archived: ["", t("归档")], rejected: ["danger", t("已驳回")],
  // 回答
  answered: ["ok", t("已回答")], blocked: ["danger", t("已拦截")], clarify: ["info", t("待澄清")], denied: ["danger", t("已拒绝")],
  error: ["danger", t("出错")],
  // 变更、复核、任务
  open: ["warn", t("待处理")], resolved: ["ok", t("已处理")], queued: ["info", t("排队中")], running: ["info", t("进行中")],
  succeeded: ["ok", t("成功")], failed: ["danger", t("失败")], stopped: ["", t("已停止")],
  // 同一张表、粒度、指纹
  confirmed: ["ok", t("同一张表")], candidate: ["warn", t("待确认")], mismatch: ["danger", t("列不一致")],
  unresolved: ["", t("未匹配")], verified: ["ok", t("已核验")], unverified: ["warn", t("未核验")], violated: ["danger", t("不唯一")],
  stale: ["warn", t("需重新声明")], timeout: ["warn", t("核验超时")], ok: ["ok", t("正常")], broken: ["danger", t("上游缺失")],
  unknown: ["warn", t("证据不全")],
  // 关联路径、导入
  pending: ["info", t("待批准")], approved: ["ok", t("已批准")], needs_params: ["warn", t("待补参数")],
  needs_review: ["warn", t("待确认")], done: ["ok", t("完成")], parsed: ["ok", t("已解析")], partial: ["warn", t("部分解析")],
  unsupported: ["", t("不支持")], skipped: ["", t("跳过")], model: ["warn", t("模型候选")], written: ["ok", t("已写入")],
  accepted: ["ok", t("已接受")], modified: ["info", t("已修改")], active: ["ok", t("有效")], deleted: ["danger", t("已删除")],
  waiting: ["info", t("待回答")], never: ["", t("未采集")], superseded: ["", t("已替换")], intermediate: ["", t("中间段")],
};

export function statusOf(status: string | null | undefined): [Tone, string] {
  return STATUS[status ?? ""] ?? ["", status ?? "—"];
}

export function Status({ value, label }: { value: string | null | undefined; label?: string }) {
  const [tone, text] = statusOf(value);
  return <span className={`av-status${tone ? ` av-status--${tone}` : ""}`}>{label ?? text}</span>;
}

const UI_TONE: Record<Tone, UiTone> = { ok: "ok", warn: "warn", danger: "danger", info: "accent", "": "neutral" };

/** 状态胶囊：委托给 src/ui 的 Badge（保留 av-pill 类名供旧的布局选择器）。 */
export function Pill({ tone = "", children, title }: { tone?: Tone; children: ReactNode; title?: string }) {
  return <Badge tone={UI_TONE[tone]} className="av-pill" title={title}>{children}</Badge>;
}

// 状态圆点：可选悬浮提示与读屏文字，避免仅靠颜色传达状态
export function Dot({ tone = "", label, className }: { tone?: Tone; label?: string; className?: string }) {
  return (
    <span className={`av-dot${tone ? ` av-dot--${tone}` : ""}${className ? ` ${className}` : ""}`} data-tip={label || undefined}>
      {label ? <span className="av-sr">{label}</span> : null}
    </span>
  );
}

export function Count({ n }: { n: number }) {
  return <span className="av-count">{n}</span>;
}

/** 统一分页条：兼容无总数的 hasNext 翻页与已知 total 的范围翻页。 */
export function Pager({ offset, shown, page, total, hasNext, busy, paging, align, inline, compact, alwaysShow, label, ariaLabel, onChange }: {
  offset: number; page: number; shown?: number; total?: number; hasNext?: boolean;
  /** 占位数据加载中：暂停向后翻，避免连点越过末页 */
  busy?: boolean;
  /** 整页切换加载中：前后翻页均暂停 */
  paging?: boolean;
  align?: "end" | "center";
  inline?: boolean;
  compact?: boolean;
  alwaysShow?: boolean;
  label?: ReactNode;
  /** 同页有多个分页条时用于区分的读屏名称 */
  ariaLabel?: string;
  onChange: (offset: number) => void;
}) {
  const prevRef = useRef<HTMLButtonElement>(null);
  const nextRef = useRef<HTMLButtonElement>(null);
  const pendingFocus = useRef<"prev" | "next" | null>(null);
  const more = hasNext ?? (total !== undefined ? offset + page < total : false);
  const prevDisabled = !!(paging || offset === 0);
  const nextDisabled = !!(paging || busy || !more);
  // 首末页按钮因翻页变为禁用时将焦点移至另一侧可用按钮，避免键盘焦点丢失到 body
  useEffect(() => {
    const side = pendingFocus.current;
    if (!side || paging || busy) return;
    pendingFocus.current = null;
    if (side === "prev") {
      if (!prevDisabled) prevRef.current?.focus();
      else if (!nextDisabled) nextRef.current?.focus();
    } else {
      if (!nextDisabled) nextRef.current?.focus();
      else if (!prevDisabled) prevRef.current?.focus();
    }
  }, [offset, more, paging, busy, prevDisabled, nextDisabled]);
  if (!alwaysShow && offset === 0 && !more) return null;
  const range = label ?? (total !== undefined
    ? (total > 0 ? `${offset + 1}–${Math.min(offset + (shown ?? page), total)}${inline || compact ? "" : ` / ${total}`}` : "0")
    : (shown ? `${offset + 1}–${offset + shown}` : "—"));
  const cls = `av-pager${align === "center" ? " av-pager--center" : ""}${inline ? " av-pager--inline" : ""}${compact ? " av-pager--compact" : ""}`;
  return (
    <nav className={cls} aria-label={ariaLabel ?? t("分页")}>
      <button ref={prevRef} type="button" className="av-btn av-btn--ghost av-btn--sm" disabled={prevDisabled}
        onClick={() => { if (document.activeElement === prevRef.current) pendingFocus.current = "prev"; onChange(Math.max(0, offset - page)); }}>{t("上一页")}</button>
      <span className={`av-caption${label ? "" : " av-mono"}`}>{range}</span>
      <button ref={nextRef} type="button" className="av-btn av-btn--ghost av-btn--sm" disabled={nextDisabled}
        onClick={() => { if (document.activeElement === nextRef.current) pendingFocus.current = "next"; onChange(offset + page); }}>{t("下一页")}</button>
    </nav>
  );
}

const PLAT: Record<string, string> = {
  starrocks: "StarRocks", mysql: "MySQL", postgres: "PostgreSQL", clickhouse: "ClickHouse", doris: "Doris", sqlserver: "SQL Server",
  oracle: "Oracle", hive: "Hive", tidb: "TiDB", trino: "Trino", spark: "Spark SQL", fake: t("测试适配器"),
};

/** 引擎名：显示全称（与后端引擎登记的 label 一致），未知类型原样显示。 */
export function Plat({ kind }: { kind: string }) {
  return <span className="av-plat">{PLAT[kind] ?? kind}</span>;
}

export const KIND_LABEL: Record<string, string> = {
  table: t("表"), view: t("视图"), materialized_view: t("物化视图"), external_table: t("外部表"), catalog_table: t("Catalog 表"),
  design_time: t("设计时"),
};

export const RELATION_LABEL: Record<string, string> = {
  value_direct: t("直接"), value_computed: t("计算"), value_aggregated: t("聚合"), filter: t("过滤"), join_key: t("关联键"),
  group_by: t("分组"), table: t("表级"),
};

export const CARD_LABEL: Record<string, string> = { n1: "N:1", "11": "1:1", "1n": "1:N", nn: "N:N", unknown: t("未知") };

// --- 控件 -------------------------------------------------------------------------

/** 开关：委托给 src/ui 的 Switch（Radix，role=switch + aria-checked）。 */
export function Switch({ checked, onChange, disabled, label }: {
  checked: boolean; onChange: (v: boolean) => void; disabled?: boolean; label: string;
}) {
  return <UiSwitch checked={checked} onCheckedChange={onChange} disabled={disabled} aria-label={label} />;
}

export function Seg<T extends string>({ value, options, onChange, label }: {
  value: T; options: { value: T; label: ReactNode }[]; onChange: (v: T) => void; label: string;
}) {
  const id = useId();
  return (
    <div className="av-seg" role="group" aria-label={label}>
      {options.map((o) => (
        <button key={o.value} type="button" aria-pressed={o.value === value} onClick={() => onChange(o.value)}>
          {o.value === value ? <motion.span layoutId={`seg${id}`} className="av-seg__pill" aria-hidden /> : null}
          <span className="av-seg__label">{o.label}</span>
        </button>
      ))}
    </div>
  );
}

// 共享标签页：支持 roving tabIndex 与左右方向键、Home/End 循环切换
export function Tabs<T extends string>({ value, options, onChange }: {
  value: T; options: { value: T; label: ReactNode }[]; onChange: (v: T) => void;
}) {
  const id = useId();
  const tabsRef = useRef<(HTMLButtonElement | null)[]>([]);
  const activeIndex = Math.max(0, options.findIndex((o) => o.value === value));
  const onKeyDown = (e: KeyboardEvent<HTMLButtonElement>, i: number) => {
    const len = options.length;
    if (!len) return;
    const next = e.key === "ArrowRight" ? (i + 1) % len
      : e.key === "ArrowLeft" ? (i + len - 1) % len
      : e.key === "Home" ? 0 : e.key === "End" ? len - 1 : -1;
    if (next < 0) return;
    e.preventDefault();
    onChange(options[next].value);
    tabsRef.current[next]?.focus();
  };
  return (
    <div className="av-tabs" role="tablist">
      {options.map((o, i) => (
        <button key={o.value} ref={(el) => { tabsRef.current[i] = el; }} type="button" className="av-tab" role="tab"
          aria-selected={o.value === value} tabIndex={i === activeIndex ? 0 : -1}
          onClick={() => onChange(o.value)} onKeyDown={(e) => onKeyDown(e, i)}>{o.label}
          {o.value === value ? <motion.span layoutId={`tab${id}`} className="av-tab__bar" aria-hidden /> : null}</button>
      ))}
    </div>
  );
}

// --- 布局件 -----------------------------------------------------------------------

export function PaneHeader({ title, count, children }: { title: ReactNode; count?: number; children?: ReactNode }) {
  return (
    <div className="av-pane-hd">
      <h2>{title}{count !== undefined ? <Count n={count} /> : null}</h2>
      {children ? <div className="av-actions">{children}</div> : null}
    </div>
  );
}

/**
 * 详情页顶部的层级：第一项是返回上一级的链接，其余是所在位置，只读。
 * 用在“列表 → 详情”的二级页，不用再点侧栏栏目才能退回列表。
 */
export function Crumbs({ back, items = [] }: { back: { label: string; to: string }; items?: ReactNode[] }) {
  return (
    <nav className="av-crumbs" aria-label={t("位置")}>
      <Link className="av-crumbs__back" to={back.to}><Icon name="back" small />{back.label}</Link>
      {items.map((item, i) => <span key={i} className="av-crumbs__item">{item}</span>)}
    </nav>
  );
}

/**
 * 页头：可选的层级导航，下面是标题行。标题右侧紧跟 meta（说明、状态、分区切换），
 * 最右边是 children（本页操作，用 .av-actions 包住）。所有页面顶部都用它，层级、标题与操作的位置保持一致。
 */
export function PageHeader({ crumbs, title, meta, children, className, as: Tag = "div" }: {
  crumbs?: { back: { label: string; to: string }; items?: ReactNode[] };
  title: ReactNode;
  meta?: ReactNode;
  children?: ReactNode;
  className?: string;
  as?: "div" | "header";
}) {
  return (
    <>
      {crumbs ? <Crumbs back={crumbs.back} items={crumbs.items} /> : null}
      <Tag className={className ? `av-pagehd ${className}` : "av-pagehd"}>
        <div className="av-pagehd__title"><h1>{title}</h1>{meta}</div>
        {children}
      </Tag>
    </>
  );
}

/** 空态：委托给 src/ui 的 EmptyState（图标 + 一句话 + 一个主操作），保留 av-empty 类名。 */
export function Empty({ text, action, compact, icon }: { text: string; action?: ReactNode; compact?: boolean; icon?: string }) {
  return (
    <EmptyState className={`av-empty${compact ? " av-empty--compact" : ""}`} size={compact ? "sm" : "md"}
      icon={icon ? <Icon name={icon} /> : undefined} title={text} actions={action} />
  );
}

// --- 套件件（styles/kit.css）：图标块、进度轨、分段比例条、来源角标 --------------------------------------

export type KitTone = "neutral" | "accent" | "ok" | "warn" | "danger" | "flow" | "collect" | "ask" | "lineage" | "catalog" | "change";

/** 图标块：统计卡、空态、审计流、确认卡、表格行首共用一种形状。 */
export function Tile({ icon, tone = "neutral", size }: { icon: string; tone?: KitTone; size?: "sm" | "lg" }) {
  return <span className={`av-tile tone-${tone}${size ? ` av-tile--${size}` : ""}`} aria-hidden><Icon name={icon} /></span>;
}

/** 进度轨：value / max，超过 60% 提醒、85% 警示（可用 tone 覆盖）。 */
export function Meter({ value, max, tone, label }: { value: number; max: number; tone?: KitTone; label: string }) {
  const ratio = max > 0 ? Math.min(1, Math.max(0, value / max)) : 0;
  const auto: KitTone = ratio > 0.85 ? "danger" : ratio > 0.6 ? "warn" : "accent";
  return <span className={`av-meter tone-${tone ?? auto}`} role="meter" aria-label={label} aria-valuemin={0} aria-valuemax={max} aria-valuenow={value}>
    <i style={{ transform: `scaleX(${ratio})` }} /></span>;
}

/** 列表加载时的占位行：保持布局，不先显示 0 或空态。 */
export function Skeleton({ rows = 5, height = 44 }: { rows?: number; height?: number }) {
  return (
    <div className="av-skeleton" aria-busy="true" aria-label={t("加载中")}>
      {Array.from({ length: rows }, (_, i) => <span key={i} style={{ height }} />)}
    </div>
  );
}

/**
 * 一次查询的四种状态：加载（骨架）、失败（原因 + 重试）、成功但为空（空态，可带下一步动作）、有数据。
 * 只有成功后才显示“0 条”或业务空态，避免加载中、失败被误读为“没有数据”。
 */
export function QueryState<T>({ query, isEmpty, emptyText, emptyAction, emptyIcon, rows, compact, children }: {
  query: UseQueryResult<T>; isEmpty?: (data: T) => boolean; emptyText?: string; emptyAction?: ReactNode;
  emptyIcon?: string; rows?: number; compact?: boolean; children: (data: T) => ReactNode;
}) {
  if (query.isPending) return <Skeleton rows={rows} />;
  // 已有数据时后台刷新失败不替换内容（避免卸载正在编辑的输入），只有首次加载失败才显示报错
  if (query.isError && query.data === undefined) {
    return (
      <div className="av-query-error" role="alert">
        <span className="av-banner av-banner--danger"><Icon name="info" />{query.error instanceof Error ? query.error.message : t("加载失败")}</span>
        <button type="button" className="av-btn av-btn--secondary av-btn--sm" onClick={() => query.refetch()}>
          <Icon name="refresh" />{t("重试")}
        </button>
      </div>
    );
  }
  const data = query.data as T;
  if (isEmpty?.(data)) return <Empty text={emptyText ?? t("暂无数据")} action={emptyAction} compact={compact} icon={emptyIcon} />;
  return <>{children(data)}</>;
}

type BannerMessage = { ok: boolean; text: string; tone?: "ok" | "info" | "warn" | "danger" };

/** 页内提示：委托给 src/ui 的 Notice（保留 av-banner--<tone> 类名供 e2e 与旧布局定位）。 */
export function Banner({ message }: { message: BannerMessage | null }) {
  if (!message) return null;
  const tone = message.tone ?? (message.ok ? "ok" : "danger");
  const role = tone === "danger" || tone === "warn" ? "alert" : "status";
  return <Notice tone={tone} role={role} className={`av-banner--${tone}`}>{message.text}</Notice>;
}

export function Drawer({ title, onClose, children, footer, width }: {
  title: string; onClose: () => void; children: ReactNode; footer?: ReactNode; width?: number;
}) {
  const ref = useRef<HTMLElement>(null);
  // Esc、点遮罩、✕ 先播放滑出，播完再通知调用方卸载；调用方直接卸载（如底栏“取消”）时立即消失
  const [closing, setClosing] = useState(false);
  const close = useRef(onClose);
  close.current = onClose;
  const done = useRef(false);
  const mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  // 调用方可以拒绝关闭（如保存进行中时 onClose 不卸载）：仍挂着就恢复显示，下次还能再关
  const finish = () => {
    if (done.current) return;
    done.current = true;
    close.current();
    window.setTimeout(() => { if (mounted.current) { done.current = false; setClosing(false); } }, 0);
  };
  const requestClose = () => setClosing(true);
  const overlayId = useOverlay(true, requestClose);
  // 动画帧被暂停（后台标签页等）时也要能关上：滑出时长之后兜底收尾
  useEffect(() => {
    if (!closing) return;
    const timer = window.setTimeout(finish, 320);
    return () => window.clearTimeout(timer);
  }, [closing]);
  // 模态行为：打开时聚焦第一个可操作元素，Tab 在抽屉内循环，Escape 由浮层栈顶层处理，关闭后把焦点还给触发者
  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    const focusables = () => Array.from(ref.current?.querySelectorAll<HTMLElement>(
      "input, select, textarea, button, a[href], [tabindex]:not([tabindex='-1'])") ?? []).filter((el) => !el.hasAttribute("disabled"));
    (focusables().find((el) => el.tagName !== "BUTTON") ?? focusables()[0])?.focus();
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key !== "Tab" || hasOverlayAbove(overlayId.current)) return;
      const items = focusables();
      if (!items.length) return;
      const first = items[0], last = items[items.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    };
    window.addEventListener("keydown", onKey);
    return () => { window.removeEventListener("keydown", onKey); opener?.focus?.(); };
  }, [overlayId]);
  // 挂到 body：面板的 overflow 与层叠上下文不能裁掉抽屉
  return createPortal(
    <div className="av-root">
      <motion.div className="av-backdrop" data-motion onClick={requestClose}
        initial={{ opacity: 0 }} animate={{ opacity: closing ? 0 : 1 }} transition={{ duration: closing ? 0.18 : 0.24 }} />
      <motion.aside ref={ref} className="av-drawer" data-motion role="dialog" aria-modal="true" aria-label={title} style={width ? { width } : undefined}
        initial={{ opacity: 0, x: 24 }} animate={closing ? { opacity: 0, x: 24 } : { opacity: 1, x: 0 }}
        transition={{ duration: closing ? 0.2 : 0.36 }}
        onAnimationComplete={() => { if (closing) finish(); }}>
        <PaneHeader title={title}>
          <button type="button" className="av-btn av-btn--ghost av-btn--sm av-btn--icon" aria-label={t("关闭")} onClick={requestClose}>
            <Icon name="close" />
          </button>
        </PaneHeader>
        <div className="av-drawer__bd">{children}</div>
        {footer ? <div className="av-drawer__ft">{footer}</div> : null}
      </motion.aside>
    </div>,
    document.body,
  );
}

// --- SQL 与差异 --------------------------------------------------------------------

const KEYWORDS = new Set(("SELECT FROM WHERE GROUP BY ORDER HAVING JOIN INNER LEFT RIGHT OUTER ON AS AND OR NOT IN IS " +
  "NULL LIMIT BETWEEN CASE WHEN THEN ELSE END DISTINCT INSERT INTO OVERWRITE CREATE TABLE VIEW TEMPORARY WITH UNION " +
  "ALL USE DROP").split(" "));

export function highlight(line: string): ReactNode[] {
  const out: ReactNode[] = [];
  const re = /(--.*$)|('(?:[^'\\]|\\.)*')|(`[^`]*`)|([A-Za-z_][A-Za-z0-9_]*)(\s*\()?|([^A-Za-z_'`-]+|-)/g;
  let m: RegExpExecArray | null;
  let i = 0;
  while ((m = re.exec(line)) !== null) {
    const key = i++;
    if (m[1]) out.push(<span key={key} className="c">{m[1]}</span>);
    else if (m[2]) out.push(<span key={key} className="s">{m[2]}</span>);
    else if (m[3]) out.push(m[3]);
    else if (m[4]) {
      if (m[5]) out.push(<span key={key} className="f">{m[4]}</span>, m[5]);
      else if (KEYWORDS.has(m[4].toUpperCase())) out.push(<span key={key} className="k">{m[4]}</span>);
      else out.push(m[4]);
    } else out.push(m[0]);
  }
  return out;
}

/** 把一行很长的规范化 SQL 按子句断行，便于阅读与比较。 */
export function formatSql(sql: string | null | undefined): string {
  if (!sql) return "";
  return sql
    .replace(/\s+/g, " ")
    .replace(/\s+(FROM|WHERE|GROUP BY|HAVING|ORDER BY|LIMIT|(?:INNER |LEFT |RIGHT )?JOIN)\s+/gi, "\n$1 ")
    .replace(/,\s*(?![^()]*\))/g, ",\n  ")
    .trim();
}

export function Code({ sql, raw }: { sql: string; raw?: boolean }) {
  const text = raw ? sql : formatSql(sql);
  const [copied, setCopied] = useState(false);
  const timerRef = useRef<number | null>(null);
  useEffect(() => () => {
    if (timerRef.current !== null) window.clearTimeout(timerRef.current);
  }, []);
  const copy = async () => {
    if (await copySqlText(text)) {
      setCopied(true);
      if (timerRef.current !== null) window.clearTimeout(timerRef.current);
      timerRef.current = window.setTimeout(() => setCopied(false), 1800);
    }
  };
  return (
    <div className="av-code-wrap">
      <button
        type="button"
        className="av-btn av-btn--ghost av-btn--sm av-code__copy"
        aria-label={copied ? t("已复制") : t("复制 SQL")}
        onClick={() => void copy()}
      >
        <Icon name={copied ? "check" : "copy"} small />
        {copied ? t("已复制") : t("复制")}
      </button>
      <pre className="av-code">{text.split("\n").map((line, i) => <span key={i}>{highlight(line)}{"\n"}</span>)}</pre>
    </div>
  );
}

/** 两段 SQL 按行比较：删除行用 del，新增行用 add。 */
export function DiffCode({ before, after }: { before: string; after: string }) {
  const a = formatSql(before).split("\n");
  const b = formatSql(after).split("\n");
  const inB = new Set(b);
  const inA = new Set(a);
  return (
    <div style={{ display: "grid", gridTemplateColumns: "repeat(2, minmax(0, 1fr))", gap: "var(--space-3)" }}>
      <pre className="av-code">{a.map((line, i) => <span key={i} className={inB.has(line) ? undefined : "del"}>{highlight(line)}{"\n"}</span>)}</pre>
      <pre className="av-code">{b.map((line, i) => <span key={i} className={inA.has(line) ? undefined : "add"}>{highlight(line)}{"\n"}</span>)}</pre>
    </div>
  );
}

// --- 小工具 -----------------------------------------------------------------------

export function useMessage() {
  return useState<{ ok: boolean; text: string } | null>(null);
}

export const SWATCHES = ["violet", "teal", "sky", "rose", "lime", "sand"];

/** 域色由业务域 ID 决定，搜索、分页和不同角色的可见范围都不会改变它。 */
export function domainSwatch(id: string) {
  let hash = 0;
  for (const char of id) hash = (Math.imul(hash, 31) + char.charCodeAt(0)) | 0;
  return SWATCHES[(hash >>> 0) % SWATCHES.length];
}

export function DomainDot({ id, name }: { id: string; name?: string }) {
  return <span className={`av-swatch av-swatch--${domainSwatch(id)}`} title={name} aria-hidden />;
}

export function shortName(qualified: string | null | undefined): string {
  if (!qualified) return "";
  const parts = qualified.split(".");
  return parts.length >= 2 ? parts.slice(-2).join(".") : qualified;
}

// --- 字段注释 ----------------------------------------------------------------------

/** 字段含义以数据库列注释为准（后端 governance/column_docs.py）。列名原样展示，注释缺失如实标出，推动数据库侧补齐。 */
export type ColumnDoc = { status: "ok" | "linked" | "inherited" | "missing"; comment?: string | null; source?: string | null };

export function CommentDoc({ doc }: { doc: ColumnDoc | null | undefined }) {
  if (!doc) return null;
  if (doc.status === "ok") return <span className="av-coldoc">{doc.comment}</span>;
  if (doc.status === "linked") {
    return <span className="av-coldoc" title={t("取自源表 {{source}}", { source: doc.source })}>{doc.comment}</span>;
  }
  if (doc.status === "inherited") {
    return (
      <span className="av-coldoc av-coldoc--gap" title={t("本列没有数据库注释；上游 {{source}} 的注释可沿用", { source: doc.source })}>
        <Pill tone="warn">{t("缺注释")}</Pill><span>{t("上游：{{comment}}", { comment: doc.comment })}</span>
      </span>
    );
  }
  return <span className="av-coldoc av-coldoc--gap" title={t("本列与上游都没有数据库注释")}><Pill tone="warn">{t("注释缺失")}</Pill></span>;
}
