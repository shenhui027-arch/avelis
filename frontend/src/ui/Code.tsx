import { Check, Copy } from "lucide-react";
import { forwardRef, useEffect, useMemo, useRef, useState, type ComponentPropsWithoutRef, type CSSProperties, type ReactNode } from "react";
import { t } from "../i18n";
import { cn, focusRing } from "./cn";
import { Tooltip } from "./Tooltip";

/* ---------------------------------- SQL 高亮 ---------------------------------- */

const KEYWORDS = new Set(
  (
    "select from where and or not in is null as on join left right inner outer full cross group by order having limit offset " +
    "union all distinct case when then else end with insert into values update set delete create table view replace drop alter " +
    "add column primary key foreign references index if exists between like ilike asc desc over partition rows range preceding " +
    "following current row unbounded interval date timestamp true false cast filter qualify using natural lateral except intersect " +
    "returning materialized recursive window nulls first last top fetch next only"
  ).split(" "),
);

type TokKind = "kw" | "fn" | "str" | "num" | "com" | "op" | "id" | "ws";
export interface CodeToken { kind: TokKind; text: string }

const TOKEN_RE =
  /(--[^\n]*|\/\*[\s\S]*?(?:\*\/|$))|('(?:[^']|'')*'?|"(?:[^"]|"")*"?|`[^`]*`?)|(\b\d+(?:\.\d+)?(?:e[+-]?\d+)?\b)|([A-Za-z_][\w$]*)|(\s+)|([^\sA-Za-z_\d]+)/gi;

/** 轻量 SQL 分词（只做着色，不做语法校验）。 */
export function tokenizeSql(src: string): CodeToken[] {
  const out: CodeToken[] = [];
  TOKEN_RE.lastIndex = 0;
  let m: RegExpExecArray | null;
  while ((m = TOKEN_RE.exec(src))) {
    const [text, com, str, num, word, ws] = m;
    if (com) out.push({ kind: "com", text });
    else if (str) out.push({ kind: str.startsWith('"') || str.startsWith("`") ? "id" : "str", text });
    else if (num) out.push({ kind: "num", text });
    else if (word) {
      const rest = src.slice(TOKEN_RE.lastIndex);
      if (KEYWORDS.has(word.toLowerCase())) out.push({ kind: "kw", text });
      else if (/^\s*\(/.test(rest)) out.push({ kind: "fn", text });
      else out.push({ kind: "id", text });
    } else if (ws) out.push({ kind: "ws", text });
    else out.push({ kind: "op", text });
  }
  return out;
}

function renderTokens(tokens: CodeToken[]): ReactNode {
  return tokens.map((tk, i) =>
    tk.kind === "ws" || tk.kind === "id" ? tk.text : <span key={i} className={`tok-${tk.kind}`}>{tk.text}</span>,
  );
}

/** 把多行 SQL 切成按行的 token 列表（跨行注释/字符串也按行着色）。 */
function tokenizeLines(src: string, language: "sql" | "text"): CodeToken[][] {
  if (language === "text") return src.split("\n").map((line) => [{ kind: "id", text: line }]);
  const lines: CodeToken[][] = [[]];
  for (const tk of tokenizeSql(src)) {
    const parts = tk.text.split("\n");
    parts.forEach((p, i) => {
      if (i > 0) lines.push([]);
      if (p) lines[lines.length - 1].push({ kind: tk.kind, text: p });
    });
  }
  return lines;
}

/* ---------------------------------- 复制按钮 ---------------------------------- */

export interface CopyButtonProps extends Omit<ComponentPropsWithoutRef<"button">, "onCopy" | "children"> {
  text: string;
  /** 按钮文字；不传则只显示图标（Tooltip 为 tooltip 或「复制」）。 */
  label?: ReactNode;
  /** 仅图标模式下的悬停提示文字（默认「复制」）。 */
  tooltip?: string;
  onCopied?: () => void;
}

export const CopyButton = forwardRef<HTMLButtonElement, CopyButtonProps>(function CopyButton(
  { text, label, tooltip, onCopied, className, onClick, ...rest },
  ref,
) {
  const [state, setState] = useState<"idle" | "ok" | "fail">("idle");
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  const run = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setState("ok");
      onCopied?.();
    } catch {
      setState("fail");
    }
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setState("idle"), 1600);
  };
  const tip = state === "ok" ? t("已复制") : state === "fail" ? t("复制失败，请手动选择") : (tooltip ?? t("复制"));
  const button = (
    <button
      ref={ref}
      type="button"
      aria-label={label ? undefined : tip}
      onClick={(e) => {
        onClick?.(e);
        void run();
      }}
      className={cn(
        "avu-reset inline-flex h-6 shrink-0 cursor-pointer items-center justify-center gap-1 whitespace-nowrap rounded-xs px-1.5 text-caption-strong text-fg-tertiary transition-colors hover:bg-active hover:text-fg",
        state === "ok" && "text-ok hover:text-ok",
        focusRing,
        className,
      )}
      {...rest}
    >
      {state === "ok" ? <Check aria-hidden className="size-3.5 shrink-0" /> : <Copy aria-hidden className="size-3.5 shrink-0" />}
      {label ? <span>{state === "ok" ? t("已复制") : label}</span> : null}
      <span className="sr-only" aria-live="polite">{state === "idle" ? "" : tip}</span>
    </button>
  );
  return label ? button : <Tooltip content={tip}>{button}</Tooltip>;
});

/* ----------------------------------- SqlBlock ---------------------------------- */

export interface SqlBlockProps extends Omit<ComponentPropsWithoutRef<"div">, "title"> {
  sql: string;
  /** 顶栏标题（如「生成的 SQL」）；不传且 copyable 时仍显示顶栏。 */
  title?: ReactNode;
  /** 顶栏右侧附加操作。 */
  actions?: ReactNode;
  copyable?: boolean;
  lineNumbers?: boolean;
  /** 自动换行（默认横向滚动）。 */
  wrap?: boolean;
  maxHeight?: CSSProperties["maxHeight"];
  language?: "sql" | "text";
  /** 无外框（嵌在其他卡片里）。 */
  bare?: boolean;
}

/** SQL 代码块：高亮 + 复制 + 可选行号。 */
export const SqlBlock = forwardRef<HTMLDivElement, SqlBlockProps>(function SqlBlock(
  { sql, title, actions, copyable = true, lineNumbers, wrap, maxHeight, language = "sql", bare, className, ...rest },
  ref,
) {
  const lines = useMemo(() => tokenizeLines(sql.replace(/\s+$/, ""), language), [sql, language]);
  const showBar = title !== undefined || copyable || actions;
  return (
    <div
      ref={ref}
      className={cn("avu-code flex min-w-0 flex-col overflow-hidden", !bare && "rounded-md border border-line-subtle bg-raised", className)}
      {...rest}
    >
      {showBar ? (
        <div className="flex h-8 shrink-0 items-center gap-2 border-b border-line-subtle pr-1.5 pl-3">
          <span className="min-w-0 flex-1 truncate text-caption-strong text-fg-tertiary">{title ?? (language === "sql" ? "SQL" : null)}</span>
          {actions}
          {copyable ? <CopyButton text={sql} /> : null}
        </div>
      ) : null}
      <pre
        className={cn("avu-scroll m-0 overflow-auto py-2.5 font-code text-mono-strong font-regular text-fg", wrap ? "whitespace-pre-wrap break-words" : "whitespace-pre")}
        style={maxHeight !== undefined ? { maxHeight } : undefined}
      >
        <code className="block min-w-fit">
          {lines.map((line, i) => (
            <div key={i} className="flex px-3">
              {lineNumbers ? (
                <span aria-hidden className="mr-4 w-6 shrink-0 select-none text-right text-fg-disabled tabular-nums">{i + 1}</span>
              ) : null}
              <span className="min-w-0 flex-1">{line.length ? renderTokens(line) : "\u200b"}</span>
            </div>
          ))}
        </code>
      </pre>
    </div>
  );
});

/* ----------------------------------- DiffCode ---------------------------------- */

export interface DiffLine {
  type: "same" | "add" | "del";
  text: string;
  /** 旧文本行号（add 行为空）。 */
  a?: number;
  /** 新文本行号（del 行为空）。 */
  b?: number;
}

/** 按行 LCS diff。行数过大（> 4M 格）时退化为整段替换。 */
export function diffLines(before: string, after: string): DiffLine[] {
  const A = before.split("\n");
  const B = after.split("\n");
  const n = A.length;
  const m = B.length;
  if (n * m > 4_000_000) {
    return [
      ...A.map((text, i) => ({ type: "del" as const, text, a: i + 1 })),
      ...B.map((text, j) => ({ type: "add" as const, text, b: j + 1 })),
    ];
  }
  const w = m + 1;
  const dp = new Uint32Array((n + 1) * w);
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      dp[i * w + j] = A[i] === B[j] ? dp[(i + 1) * w + j + 1] + 1 : Math.max(dp[(i + 1) * w + j], dp[i * w + j + 1]);
    }
  }
  const out: DiffLine[] = [];
  let i = 0;
  let j = 0;
  while (i < n && j < m) {
    if (A[i] === B[j]) {
      out.push({ type: "same", text: A[i], a: i + 1, b: j + 1 });
      i++;
      j++;
    } else if (dp[(i + 1) * w + j] >= dp[i * w + j + 1]) {
      out.push({ type: "del", text: A[i], a: i + 1 });
      i++;
    } else {
      out.push({ type: "add", text: B[j], b: j + 1 });
      j++;
    }
  }
  while (i < n) { out.push({ type: "del", text: A[i], a: i + 1 }); i++; }
  while (j < m) { out.push({ type: "add", text: B[j], b: j + 1 }); j++; }
  return out;
}

const DIFF_ROW: Record<DiffLine["type"], string> = {
  same: "",
  add: "bg-ok-subtle",
  del: "bg-danger-subtle",
};
const DIFF_MARK: Record<DiffLine["type"], { sign: string; cls: string }> = {
  same: { sign: " ", cls: "text-fg-disabled" },
  add: { sign: "+", cls: "text-ok" },
  del: { sign: "-", cls: "text-danger" },
};

export interface DiffCodeProps extends Omit<ComponentPropsWithoutRef<"div">, "title"> {
  before: string;
  after: string;
  language?: "sql" | "text";
  /** unified（默认）：单栏 +/-；split：左右两栏。 */
  mode?: "unified" | "split";
  /** 只显示改动附近 N 行上下文；不传显示全部。 */
  context?: number;
  title?: ReactNode;
  /** 两栏标题，例如 { before: "v3", after: "v4" }。 */
  labels?: { before?: ReactNode; after?: ReactNode };
  maxHeight?: CSSProperties["maxHeight"];
  /** 顶栏显示 +N / -N 统计。默认 true。 */
  stats?: boolean;
}

function highlightLine(text: string, language: "sql" | "text"): ReactNode {
  if (!text) return "\u200b";
  return language === "sql" ? renderTokens(tokenizeSql(text)) : text;
}

/** 代码差异（SQL / 文本），按行对比。 */
export const DiffCode = forwardRef<HTMLDivElement, DiffCodeProps>(function DiffCode(
  { before, after, language = "sql", mode = "unified", context, title, labels, maxHeight, stats = true, className, ...rest },
  ref,
) {
  const lines = useMemo(() => diffLines(before.replace(/\s+$/, ""), after.replace(/\s+$/, "")), [before, after]);
  const added = lines.filter((l) => l.type === "add").length;
  const removed = lines.filter((l) => l.type === "del").length;

  // 上下文折叠：标记每行是否可见，连续隐藏段渲染为「…」
  const visible = useMemo(() => {
    if (context === undefined) return lines.map(() => true);
    const v = lines.map(() => false);
    lines.forEach((l, idx) => {
      if (l.type === "same") return;
      for (let k = Math.max(0, idx - context); k <= Math.min(lines.length - 1, idx + context); k++) v[k] = true;
    });
    return v;
  }, [lines, context]);

  const gap = (key: string, cols: number) => (
    <tr key={key}>
      <td colSpan={cols} className="h-6 bg-raised px-3 text-center text-mono-micro text-fg-tertiary select-none">⋯</td>
    </tr>
  );
  const num = "w-10 shrink-0 select-none px-2 text-right align-top text-fg-disabled tabular-nums";
  const codeCls = "px-2 align-top whitespace-pre";

  const rows: ReactNode[] = [];
  if (mode === "unified") {
    let hidden = false;
    lines.forEach((l, idx) => {
      if (!visible[idx]) {
        if (!hidden) rows.push(gap(`g${idx}`, 4));
        hidden = true;
        return;
      }
      hidden = false;
      rows.push(
        <tr key={idx} className={DIFF_ROW[l.type]}>
          <td className={num}>{l.a ?? ""}</td>
          <td className={num}>{l.b ?? ""}</td>
          <td className={cn("w-4 select-none text-center align-top", DIFF_MARK[l.type].cls)} aria-hidden>{DIFF_MARK[l.type].sign}</td>
          <td className={codeCls}>{highlightLine(l.text, language)}</td>
        </tr>,
      );
    });
  } else {
    // 两栏：相邻的 del/add 段两两配对
    let idx = 0;
    let hidden = false;
    while (idx < lines.length) {
      const l = lines[idx];
      if (!visible[idx]) {
        if (!hidden) rows.push(gap(`g${idx}`, 4));
        hidden = true;
        idx++;
        continue;
      }
      hidden = false;
      if (l.type === "same") {
        rows.push(
          <tr key={idx}>
            <td className={num}>{l.a}</td>
            <td className={cn(codeCls, "w-1/2 border-r border-line-subtle")}>{highlightLine(l.text, language)}</td>
            <td className={num}>{l.b}</td>
            <td className={cn(codeCls, "w-1/2")}>{highlightLine(l.text, language)}</td>
          </tr>,
        );
        idx++;
        continue;
      }
      const dels: DiffLine[] = [];
      const adds: DiffLine[] = [];
      while (idx < lines.length && lines[idx].type === "del") dels.push(lines[idx++]);
      while (idx < lines.length && lines[idx].type === "add") adds.push(lines[idx++]);
      for (let k = 0; k < Math.max(dels.length, adds.length); k++) {
        const d = dels[k];
        const a = adds[k];
        rows.push(
          <tr key={`p${idx}-${k}`}>
            <td className={cn(num, d && DIFF_ROW.del)}>{d?.a ?? ""}</td>
            <td className={cn(codeCls, "w-1/2 border-r border-line-subtle", d ? DIFF_ROW.del : "bg-raised")}>{d ? highlightLine(d.text, language) : ""}</td>
            <td className={cn(num, a && DIFF_ROW.add)}>{a?.b ?? ""}</td>
            <td className={cn(codeCls, "w-1/2", a ? DIFF_ROW.add : "bg-raised")}>{a ? highlightLine(a.text, language) : ""}</td>
          </tr>,
        );
      }
    }
  }

  const showBar = title !== undefined || stats || labels;
  return (
    <div ref={ref} className={cn("avu-code flex min-w-0 flex-col overflow-hidden rounded-md border border-line-subtle bg-surface", className)} {...rest}>
      {showBar ? (
        <div className="flex h-8 shrink-0 items-center gap-3 border-b border-line-subtle bg-raised px-3">
          <span className="min-w-0 flex-1 truncate text-caption-strong text-fg-tertiary">{title}</span>
          {stats ? (
            <span className="flex shrink-0 items-center gap-2 text-mono-micro tabular-nums">
              <span className="text-ok">+{added}</span>
              <span className="text-danger">−{removed}</span>
            </span>
          ) : null}
        </div>
      ) : null}
      {mode === "split" && (labels?.before || labels?.after) ? (
        <div className="grid shrink-0 grid-cols-2 border-b border-line-subtle text-caption-strong text-fg-secondary">
          <div className="truncate border-r border-line-subtle px-3 py-1.5">{labels?.before}</div>
          <div className="truncate px-3 py-1.5">{labels?.after}</div>
        </div>
      ) : null}
      <div className="avu-scroll overflow-auto" style={maxHeight !== undefined ? { maxHeight } : undefined}>
        <table className="avu-reset w-full font-code text-mono-strong font-regular text-fg">
          <tbody>{rows}</tbody>
        </table>
      </div>
    </div>
  );
});
