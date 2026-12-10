// 分析过程流（ADR 0013）：像对话一样实时展开模型每一步在做什么——理解、查了哪个口径或哪张表、写了什么 SQL、
// 每轮的思路；运行中可以随时插话纠偏（下一次调用模型前生效）或停止。完成后折叠在报告下方作为“分析过程”。
import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState, type ReactNode } from "react";

import { api, unwrap, type Schemas } from "../../api/client";
import { errorText, useAction } from "../../api/hooks";
import { Code, Icon, Pill, shortName } from "../../components/ui";
import { submitOnEnter } from "../../components/shortcuts";
import { DisclosureRow, TextShimmer } from "../../components/TextShimmer";
import { EvidenceLink } from "./DatasetView";
import { ContextMeter } from "./ModelPicker";
import { currentLanguage, t } from "../../i18n";
import { TIME_GRAIN_LABEL } from "../ask/presentation";

type Run = Schemas["AnalysisRunOut"];
type Step = NonNullable<Run["steps"]>[number];
type Message = { id: string; text: string; created_at: string; consumed_at?: string | null };
type Filter = { dimension?: string; values?: unknown[] };

const CALC: Record<string, string> = { contribution: t("差额拆解"), factor_decompose: t("因子拆解"), derive: t("派生计算"),
  calendar_adjust: t("日历折算"), correlate: t("相关性"), segment_compare: t("分组对比"), outliers: t("异常值"), coverage: t("覆盖度"),
  describe: t("描述统计"), chart: t("生成图表"), show_ui: `${t("展示交互卡片")} · show_ui`, view_dataset: t("查看数据集"), sample_values: t("查看取值样例") };

const filters = (f?: Filter[] | null) => (f ?? []).map((x) => `${x.dimension}=${(x.values ?? []).join("/")}`).join(t("，"));
const period = (a: Record<string, unknown>) => a.start_date ? `${a.start_date} ~ ${a.end_date}${a.compare_start ? t(" 对比 {{compare_start}} ~ {{compare_end}}", { compare_start: a.compare_start, compare_end: a.compare_end }) : ""}` : "";
const join = (...parts: unknown[]) => parts.filter((p) => p !== undefined && p !== null && p !== "").join(" · ");

/** 一步在做什么：标题、要点、可展开的代码或思路。 */
function describe(s: Step): { icon: string; title: string; detail?: string; code?: string; thinking?: string; user?: string } {
  const a = (s.args ?? {}) as Record<string, unknown>;
  const o = (s.output ?? {}) as Record<string, unknown>;
  switch (s.tool) {
    case "understand": {
      const scope = (o.scope ?? a) as Record<string, unknown>;
      const ask = scope.clarification as string | null;
      return { icon: "search", title: ask ? t("需要确认范围") : t("理解问题"),
        detail: ask ?? join(t("指标 {{v1}}", { v1: ((scope.metric_codes as string[]) ?? []).join(t("、")) || t("未确定") }),
          filters(scope.filters as Filter[]), period(scope)) };
    }
    case "describe_metric": return { icon: "chart", title: t("查看口径"), detail: join(a.code as string, o.name as string) };
    case "search_metrics": case "search_assets": {
      const hits = ((o.metrics ?? o.assets) as unknown[] | undefined)?.length;
      return { icon: "search", title: s.tool === "search_assets" ? t("检索表") : t("检索口径"),
        detail: join(a.keyword ? `“${a.keyword}”` : "", hits !== undefined ? t("{{count}} 个结果", { count: hits }) : "") };
    }
    case "describe_asset": return { icon: "table", title: t("查看表结构"), detail: shortName(a.qualified as string) };
    case "lineage": return { icon: "lineage", title: t("查看血缘"), detail: shortName(a.qualified as string) };
    case "changes": return { icon: "change", title: t("检查口径变更"), detail: join(a.metric_code as string, period(a)) };
    case "data_health": return { icon: "shield", title: t("检查数据健康"), detail: join(a.metric_code as string, period(a)) };
    case "explain_change": return { icon: "analysis", title: t("自动归因"),
      detail: join(a.metric_code as string, filters(a.filters as Filter[]), (a.dimensions as string[])?.join(t("、"))) };
    case "query_metric": return { icon: "db", title: t("受治理查询"),
      detail: join(a.metric_code as string, filters(a.filters as Filter[]),
        (a.group_by as string[])?.length ? t("按 {{v1}}", { v1: (a.group_by as string[]).join(t("、")) }) : "",
        a.time_grain ? TIME_GRAIN_LABEL[a.time_grain as string] ?? String(a.time_grain) : "",
        (a.share_by as string[])?.length ? t("占比：按 {{dims}}", { dims: (a.share_by as string[]).join(t("、")) }) : "",
        period(a)) };
    case "query_sql": return { icon: "db", title: t("探索查询"), code: a.sql as string };
    case "load_skill":
      return { icon: "skill", title: t("加载技能"), detail: String(a.name ?? o.name ?? "") || undefined };
    case "read_skill_file": {
      const name = String(a.name ?? o.name ?? "");
      const path = String(a.path ?? o.path ?? "");
      return { icon: "skill", title: t("读取技能文件"), detail: name && path ? `${name} / ${path}` : (name || path || undefined) };
    }
    case "submit_proposal": {
      const items = ((o.items as { source: string }[]) ?? []);
      return { icon: "check", title: t("提出 {{count}} 项分析依据", { count: items.length }),
        detail: t("{{count}} 项是推断，需要确认", { count: items.filter((i) => i.source === "inferred").length }) };
    }
    case "assumptions": {
      const d = ((a.decisions as { decision: string }[]) ?? []);
      return { icon: "check", title: t("你确认了分析依据"),
        detail: join(t("确认 {{count}} 项", { count: d.filter((x) => x.decision === "confirmed").length }),
          d.some((x) => x.decision === "rejected") ? t("否决 {{count}} 项", { count: d.filter((x) => x.decision === "rejected").length }) : "",
          a.supplement ? t("补充：{{supplement}}", { supplement: a.supplement }) : "") };
    }
    case "message": return { icon: "send", title: t("补充指令"), user: String(o.text ?? a.text ?? "") };
    case "compact": {
      const kt = (n: unknown) => (typeof n === "number" ? `${(n / 1000).toFixed(1)}k` : "?");
      return { icon: "fit", title: o.reason === "manual" ? t("按你的要求压缩了上下文") : t("上下文接近上限，已自动压缩"),
        detail: t("{{v1}} → {{v2}} · 早期 {{v3}} 条过程换成数据集清单与步骤摘要", { v1: kt(o.before_tokens), v2: kt(o.after_tokens), v3: o.summarized_messages ?? "?" }) };
    }
    case "context_pack": {
      const included = (o.included as PackItem[] | undefined) ?? [];
      const omitted = (o.omitted as PackItem[] | undefined) ?? [];
      return { icon: "fit", title: t("装配上下文"),
        detail: omitted.length
          ? t("放入 {{count}} 项，放不下 {{omitted}} 项", { count: included.length, omitted: omitted.length })
          : t("放入 {{count}} 项", { count: included.length }) };
    }
    case "submit_report": return { icon: "check", title: t("提交报告"),
      detail: typeof a.title === "string" ? a.title : undefined };
    case "model": {
      const tools = (o.tools as string[]) ?? [];
      return { icon: "chip", title: t("推理"),
        detail: s.status === "skipped" ? t("预算不足，未请求模型")
          : tools.length ? t("决定：{{v1}}", { v1: tools.map((tool) => TOOL_NAME[tool] ?? tool).join(t("、")) }) : t("整理结论"),
        thinking: (o.thinking as string) || undefined, user: undefined, code: undefined,
        ...(o.text ? { detail: `${o.text}` } : {}) };
    }
    default:
      return { icon: "chart", title: CALC[s.tool ?? ""] ?? s.tool ?? s.kind, detail: join(a.label as string,
        a.dataset ? t("基于 {{dataset}}", { dataset: a.dataset }) : "", (a.datasets as string[])?.join(t("、"))) };
  }
}

const TOOL_NAME: Record<string, string> = { query_metric: t("受治理查询"), query_sql: t("探索查询"), explain_change: t("自动归因"),
  describe_asset: t("查看表结构"), search_assets: t("检索表"), search_metrics: t("检索口径"), lineage: t("查看血缘"), submit_report: t("提交报告"),
  submit_proposal: t("提出依据"), submit_scope: t("理解问题"), load_skill: t("加载技能"), read_skill_file: t("读取技能文件"), ...CALC };

type Live = Schemas["AnalysisLiveOut"];
type Dataset = NonNullable<Run["datasets"]>[number];
/** 上下文装配步骤（context_pack）里的一项：只有编号、名称与长度，没有正文 */
type PackItem = { kind: string; ref: string; label: string; chars: number };

const PACK_KIND: Record<string, string> = {
  metric: t("口径"), experience: t("经验"), vqr: t("标准查询"), dataset: t("数据集"), distribution: t("分布特征"),
  source_table: t("来源表"), reference_table: t("参考表"), domain_assets: t("同域资产"), notes: t("预检说明"),
};

function PackList({ label, items }: { label: string; items: PackItem[] }) {
  if (!items.length) return null;
  return (
    <div className="av-runlog__pack">
      <span className="av-caption">{label}</span>
      <ul>
        {items.map((item, i) => (
          <li key={`${item.kind}:${item.ref}:${i}`}>
            <span className="av-tag">{PACK_KIND[item.kind] ?? item.kind}</span>
            <span className="av-mono">{item.ref}</span>
            {item.label && item.label !== item.ref ? <span className="av-caption">{item.label}</span> : null}
          </li>
        ))}
      </ul>
    </div>
  );
}

function PackBody({ o }: { o: Record<string, unknown> }) {
  const included = (o.included as PackItem[] | undefined) ?? [];
  const omitted = (o.omitted as PackItem[] | undefined) ?? [];
  const cand = (o.candidates ?? {}) as { reference_tables?: { found?: number; kept?: number }; experiences?: number; vqr?: number };
  const refs = cand.reference_tables;
  return <>
    <div className="av-runlog__desc">
      {join(
        refs ? t("参考表：找到 {{found}} 张，保留 {{kept}} 张", { found: refs.found ?? 0, kept: refs.kept ?? 0 }) : "",
        cand.experiences !== undefined ? t("经验 {{count}} 条", { count: cand.experiences }) : "",
        cand.vqr !== undefined ? t("标准查询 {{count}} 条", { count: cand.vqr }) : "",
      )}
    </div>
    <PackList label={t("已放入上下文")} items={included} />
    <PackList label={t("放不下，需要时由工具读取")} items={omitted} />
  </>;
}

const reducedMotion = () => typeof window !== "undefined" && !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
const secs = (ms: unknown) => (Number(ms ?? 0) / 1000).toFixed(1);
const firstLine = (text: string) => text.trim().split("\n").find((l) => l.trim())?.trim() ?? "";
// 参数与结果里不展示的工程字段（哈希、校验码、内部编号）
const HIDDEN = /(hash|fingerprint|checksum|digest|_id|^id)$/i;

/** 参数、结果的一层字段：标量原样，列表显示为一行，嵌套对象压成一行。 */
function fields(obj: unknown, skip: string[] = []): [string, string][] {
  if (!obj || typeof obj !== "object") return [];
  const short = (v: string) => (v.length > 200 ? `${v.slice(0, 200)}…` : v);
  return Object.entries(obj as Record<string, unknown>).flatMap(([k, v]): [string, string][] => {
    if (skip.includes(k) || HIDDEN.test(k) || v === null || v === undefined || v === "" || (Array.isArray(v) && !v.length)) return [];
    if (Array.isArray(v)) return [[k, v.every((x) => typeof x !== "object") ? short(v.join(t("、"))) : short(JSON.stringify(v))]];
    return [[k, short(typeof v === "object" ? JSON.stringify(v) : String(v))]];
  });
}

function Fields({ label, rows }: { label: string; rows: [string, string][] }) {
  if (!rows.length) return null;
  return (
    <div className="av-runlog__fields">
      <span className="av-runlog__label">{label}</span>
      <dl>{rows.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
    </div>
  );
}

/** 每秒刷新一次（只在运行中），让“已用 N 秒”走起来。 */
function useTicker(active: boolean) {
  const [, setTick] = useState(0);
  useEffect(() => {
    if (!active) return;
    const id = window.setInterval(() => setTick((n) => n + 1), 1000);
    return () => window.clearInterval(id);
  }, [active]);
}

/** 两次轮询（约 2 秒）之间新到的字逐字补上，像流式输出；实时 SSE 直连或减少动态效果时立即显示。 */
function useReveal(text: string, streaming = false) {
  const [shown, setShown] = useState(text.length);
  const prev = useRef(text);
  useEffect(() => {
    const before = prev.current;
    prev.current = text;
    if (streaming || reducedMotion() || !text.startsWith(before) || text.length - before.length > 4000) {
      setShown(text.length);
      return;
    }
    const from = before.length;
    if (from >= text.length) { setShown(text.length); return; }
    const start = performance.now();
    let lastEmit = start;
    let frame = 0;
    const step = (now: number) => {
      const k = Math.min(1, (now - start) / 1800);
      if (k >= 1 || now - lastEmit >= 100) {
        lastEmit = now;
        const next = Math.round(from + (text.length - from) * k);
        setShown((curr) => (curr === next ? curr : next));
      }
      if (k < 1) frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frame);
  }, [text, streaming]);
  return streaming || reducedMotion() ? text : text.slice(0, shown);
}

// —— 对话轮次的呈现照 DeepSeek Harness 的结构（ui-chat：TurnProcessNodeView / ChatGroupSeat / ReasoningRow / ToolRow）：
// 顶部一行“已完成，用时 N 秒”（运行中是“思考中，用时 N 秒”加转圈），下面一条分隔线；
// 过程按“一段连续的推理与工具调用”分组，完成后每组折成一行“已查阅元数据，已查询数据等”；运行中平铺，进行中的那一行光扫。

/** 工具归到哪类工作：分组标题取出现最多的前三类。 */
type Work = "scope" | "context" | "metadata" | "skill" | "query" | "compute" | "proposal" | "report";
const WORK_OF: Record<string, Work> = {
  understand: "scope", submit_scope: "scope", context_pack: "context", compact: "context",
  describe_metric: "metadata", search_metrics: "metadata", search_assets: "metadata", describe_asset: "metadata",
  lineage: "metadata", changes: "metadata", data_health: "metadata", load_skill: "skill", read_skill_file: "skill",
  query_metric: "query", query_sql: "query", submit_proposal: "proposal", assumptions: "proposal", submit_report: "report",
};
const workOf = (tool?: string | null): Work => WORK_OF[tool ?? ""] ?? "compute";
const WORK_DONE: Record<Work, string> = {
  scope: t("已理解问题"), context: t("已装配上下文"), metadata: t("已查阅元数据"), skill: t("已加载技能"),
  query: t("已查询数据"), compute: t("已完成计算"), proposal: t("已提出分析依据"), report: t("已提交报告"),
};
const WORK_ICON: Record<Work, string> = {
  scope: "search", context: "fit", metadata: "catalog", skill: "skill", query: "db", compute: "analysis", proposal: "check", report: "check",
};

/** 组标题：前三类工作，不带次数（DeepSeek Harness 的 processTitle）；两类时共用“已”前缀，超过三类加“等”。 */
function processTitle(works: Work[]): string {
  const counts = new Map<Work, number>();
  for (const w of works) counts.set(w, (counts.get(w) ?? 0) + 1);
  const ranked = [...counts.entries()].sort((a, b) => b[1] - a[1]).map(([w]) => WORK_DONE[w]);
  if (!ranked.length) return t("已完成分析");
  if (ranked.length === 1) return ranked[0];
  const lower = (s: string) => s.charAt(0).toLowerCase() + s.slice(1);
  if (ranked.length === 2) {
    const prefix = currentLanguage() === "en" ? "" : "已";
    const second = prefix && ranked[0].startsWith(prefix) && ranked[1].startsWith(prefix) ? ranked[1].slice(prefix.length) : ranked[1];
    return t("{{first}}并{{second}}", { first: ranked[0], second: lower(second) });
  }
  const title = [ranked[0], ...ranked.slice(1, 3).map(lower)].join(t("，"));
  return ranked.length > 3 ? t("{{title}}等", { title }) : title;
}

/** 时长：不足一分钟“N 秒”，否则“N 分 N 秒”。 */
function duration(ms: number): string {
  const total = Math.max(1, Math.round(ms / 1000));
  return total < 60 ? t("{{s}} 秒", { s: total }) : t("{{m}} 分 {{s}} 秒", { m: Math.floor(total / 60), s: total % 60 });
}

/** 流式推理的预览：最近一个已写完段落的首行（DeepSeek Harness 的 latestCompletedParagraphFirstLine）。 */
function latestParagraphFirstLine(text: string): string {
  let summary = "";
  let start = 0;
  const separator = /\r?\n(?:[\t ]*\r?\n)+/g;
  for (;;) {
    const next = separator.exec(text);
    const end = next === null ? text.length : next.index + next[0].indexOf("\n");
    const newline = text.indexOf("\n", start);
    if (newline !== -1 && newline <= end) {
      const candidate = text.slice(start, newline).trim();
      if (candidate) summary = candidate;
    }
    if (next === null) return summary;
    start = next.index + next[0].length;
  }
}

const Dot = () => <span className="av-drow__dot" data-shimmer-decoration aria-hidden />;
const Spin = () => <span className="av-spinner" aria-hidden />;

/** 收起时跟在标题后的摘要：小圆点 + 截断的一行字。 */
function Summary({ text, streaming, tone }: { text?: string; streaming?: boolean; tone?: "bad" }) {
  if (!text) return null;
  return <><Dot /><span className="av-drow__summary" data-streaming={streaming || undefined} data-tone={tone}>
    <span className="av-drow__summary-text"><TextShimmer>{text}</TextShimmer></span></span></>;
}

/** 一段推理：标题“思考”，收起时预览首行；展开是灰色小字全文。 */
function ReasoningRow({ thinking, text, decided, error, running = false, note, tone }: {
  thinking: string; text?: string; decided?: string; error?: ReactNode; running?: boolean; note?: string; tone?: "bad" | "skip";
}) {
  const [open, setOpen] = useState(false);
  const preview = (running ? latestParagraphFirstLine(thinking) : firstLine(thinking)).replaceAll("**", "") || firstLine(text ?? "") || note;
  const expandable = !!(thinking || text || error);
  return (
    <div className="av-turn__item">
      {running ? <span className="av-sr">{t("运行中")}</span> : null}
      <DisclosureRow icon={running ? <Spin /> : <Icon name="sparkle" small />} title={t("思考")} running={running} tone={tone}
        open={open} expandable={expandable} onToggle={() => setOpen(!open)}
        collapsedContent={<Summary text={preview} streaming={running} />}>
        <div className="av-turn__think">
          {thinking ? <p className="av-thought__text">{thinking}</p> : null}
          {text ? <div className="av-runlog__said">{text}</div> : null}
          {decided ? <span className="av-caption">{decided}</span> : null}
          {error}
        </div>
      </DisclosureRow>
    </div>
  );
}

/** 一次工具调用：自己的图标、标题、摘要；有数据集时右侧是证据角标；展开看参数与结果。失败时摘要换成错误首行。 */
function ToolRow({ icon, title, summary, body, running = false, tone, accessory }: {
  icon: string; title: string; summary?: string; body?: ReactNode; running?: boolean; tone?: "bad" | "skip"; accessory?: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  return (
    <div className="av-turn__item">
      {running ? <span className="av-sr">{t("运行中")}</span> : tone === "bad" ? <span className="av-sr">{t("失败")}</span> : null}
      <DisclosureRow icon={running ? <Spin /> : <Icon name={tone === "bad" ? "close" : icon} small />} title={title} running={running}
        tone={tone} open={open} expandable={!!body} onToggle={() => setOpen(!open)} accessory={accessory}
        collapsedContent={<Summary text={summary} tone={tone === "bad" ? "bad" : undefined} />}>
        <div className="av-turn__detail">{body}</div>
      </DisclosureRow>
    </div>
  );
}

function StepRow({ s, runId, datasets }: { s: Step; runId: string; datasets: Dataset[] }) {
  const d = describe(s);
  const bad = s.status !== "ok" && s.status !== "skipped";
  const tone = bad ? "bad" as const : s.status === "skipped" ? "skip" as const : undefined;
  const o = (s.output ?? {}) as Record<string, unknown>;
  const errorText = bad ? String(o.error ?? o.message ?? s.status) : "";
  const error = bad ? <div className="av-runlog__err">{errorText}</div> : null;
  const time = s.duration_ms ? <span className="av-turn__time">{t("耗时 {{seconds}} 秒", { seconds: secs(s.duration_ms) })}</span> : null;
  if (s.kind === "model") {
    const thinking = typeof o.thinking === "string" ? o.thinking : "";
    const text = typeof o.text === "string" ? o.text : "";
    const tools = (o.tools as string[] | undefined) ?? [];
    const decided = tools.length ? t("决定：{{v1}}", { v1: tools.map((tool) => TOOL_NAME[tool] ?? tool).join(t("、")) }) : "";
    if (!thinking && !text && !tone) return null;
    return <ReasoningRow thinking={thinking} text={text} decided={decided} error={error} tone={tone}
      note={tone === "skip" ? d.detail : bad ? firstLine(errorText) : undefined} />;
  }
  if (s.tool === "context_pack") {
    return <ToolRow icon={d.icon} title={d.title} summary={bad ? firstLine(errorText) : d.detail} tone={tone}
      body={<><PackBody o={o} />{time}{error}</>} />;
  }
  const dataset = s.dataset ? datasets.find((x) => x.ref === s.dataset) : undefined;
  const rowsNote = dataset
    ? join(t("{{count}} 行", { count: dataset.row_count }), dataset.truncated ? t("已截断") : "")
    : "";
  const result: [string, string][] = dataset
    ? [[t("数据集"), `${dataset.ref} · ${dataset.title}`], [t("行数"), String(dataset.row_count)]]
    : fields(o, ["error", "message", "dataset"]);
  const body = <>
    {s.reason ? <div className="av-runlog__desc is-reason">{s.reason}</div> : null}
    {d.code ? <Code sql={d.code} /> : null}
    <Fields label={t("参数")} rows={fields(s.args, ["sql", "purpose"])} />
    <Fields label={t("结果")} rows={result} />
    {time}
    {error}
  </>;
  return <ToolRow icon={d.icon} title={d.title} tone={tone} body={body}
    summary={bad ? firstLine(errorText) : join(d.detail ?? s.reason ?? "", rowsNote) || undefined}
    accessory={s.dataset ? <EvidenceLink runId={runId} refId={s.dataset} /> : null} />;
}

/** 正在进行的一步：流式到达的推理，或正在执行的工具。 */
function LiveRow({ live, streaming = false }: { live: Live; streaming?: boolean }) {
  const thinking = useReveal(live.thinking ?? "", streaming);
  const text = useReveal(live.text ?? "", streaming);
  if (live.phase === "tool") {
    const d = describe({ seq: live.after_seq + 1, kind: "tool", tool: live.tool, status: "running", args: live.args ?? {}, output: {} } as Step);
    const args = fields(live.args, ["sql", "purpose"]);
    return <ToolRow running icon={d.icon} title={d.title} summary={d.detail}
      body={args.length || d.code ? <>{d.code ? <Code sql={d.code} /> : null}<Fields label={t("参数")} rows={args} /></> : undefined} />;
  }
  return <ReasoningRow running thinking={thinking} text={text}
    note={live.restricted ? t("推理内容可能涉及你当前无权查看的数据，运行中不显示") : undefined} />;
}

/** 一组连续的推理与工具调用：完成后折成一行，标题是做了哪几类工作；组体过高时内部滚动，上下边缘渐隐。 */
function ProcessGroup({ steps, runId, datasets }: { steps: Step[]; runId: string; datasets: Dataset[] }) {
  const [open, setOpen] = useState(false);
  const works = steps.filter((s) => s.kind === "tool").map((s) => workOf(s.tool));
  const failed = steps.filter((s) => s.kind === "tool" && s.status !== "ok" && s.status !== "skipped").length;
  const top = works.length ? [...works].sort((a, b) => works.filter((w) => w === b).length - works.filter((w) => w === a).length)[0] : null;
  const body = useRef<HTMLDivElement>(null);
  const [fade, setFade] = useState({ top: false, bottom: false });
  useEffect(() => {
    const el = body.current;
    if (!open || !el) return;
    const update = () => setFade({ top: el.scrollTop > 1, bottom: el.scrollHeight - el.scrollTop - el.clientHeight > 1 });
    update();
    el.addEventListener("scroll", update, { passive: true });
    return () => el.removeEventListener("scroll", update);
  }, [open]);
  return (
    <div className="av-turn__group">
      <DisclosureRow icon={<Icon name={top ? WORK_ICON[top] : "sparkle"} small />} title={processTitle(works)} open={open} expandable
        onToggle={() => setOpen(!open)}
        collapsedContent={failed ? <Summary text={t("{{count}} 次失败", { count: failed })} tone="bad" /> : null}>
        <div ref={body} className="av-turn__groupbody" data-fade-top={fade.top || undefined} data-fade-bottom={fade.bottom || undefined}>
          {steps.map((s) => <StepRow key={s.seq} s={s} runId={runId} datasets={datasets} />)}
        </div>
      </DisclosureRow>
    </div>
  );
}

/** 把步骤切成段：插话单独成段；有可见文字的推理之后另起一组（DeepSeek Harness 的 step run）。 */
type Segment = { kind: "group"; steps: Step[] } | { kind: "user"; step: Step };
function segments(steps: Step[]): Segment[] {
  const out: Segment[] = [];
  let group: Step[] = [];
  const flush = () => { if (group.length) out.push({ kind: "group", steps: group }); group = []; };
  for (const s of steps) {
    if (describe(s).user !== undefined) { flush(); out.push({ kind: "user", step: s }); continue; }
    group.push(s);
    if (s.kind === "model" && typeof (s.output as { text?: unknown } | null)?.text === "string" && (s.output as { text: string }).text.trim()) flush();
  }
  flush();
  return out;
}

/** 思考与过程：顶部一行轮次状态（运行中“思考中，用时 N 秒”并钉在对话区顶部；完成后“已完成，用时 N 秒”，点开看过程）。
 *  运行中过程平铺、跟到最新一步（用户往上翻时不打扰）；完成后按组折叠。插话与停止在页面底部的固定输入框里。 */
export function RunTranscript({ run, live, streaming = false, footer, autoFollow = true }: {
  run: Run; live?: boolean; streaming?: boolean; footer?: ReactNode; autoFollow?: boolean;
}) {
  const [open, setOpen] = useState(!!live);
  useEffect(() => { setOpen(!!live); }, [live]);
  const steps = run.steps ?? [];
  const messages = ((run as Run & { messages?: Message[] }).messages ?? []).filter((m) => !m.consumed_at);
  const running = !!live && run.status === "running";
  // 实时过程随运行详情一起轮询（与步骤同一套当前权限投影）；记下收到的时刻，让耗时在两次轮询之间继续走
  const data = running ? run.live ?? null : null;
  const received = useRef({ live: data, at: Date.now() });
  if (received.current.live !== data) received.current = { live: data, at: Date.now() };
  const polledAt = received.current.at;
  // 已经出现更新的步骤时，这条实时状态已过时（那一步完成并写入了步骤记录）
  const current = data && !steps.some((s) => s.seq > data.after_seq) ? data : null;
  useTicker(running);
  const end = useRef<HTMLDivElement>(null);
  // 打开的是对话里较早的一轮时不抢滚动位置，用户滚到底部后再跟
  const [follow, setFollow] = useState(autoFollow);
  useEffect(() => {
    if (!live) return;
    const scroller = end.current?.closest(".av-analysis__scroll");
    if (!scroller) return;
    const onScroll = () => setFollow(scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 120);
    scroller.addEventListener("scroll", onScroll, { passive: true });
    return () => scroller.removeEventListener("scroll", onScroll);
  }, [live]);
  // 运行中轮次行吸在报告标题栏（同样吸顶、高度随标题换行变化）的下沿
  const section = useRef<HTMLElement>(null);
  useEffect(() => {
    const el = section.current;
    const head = el?.closest(".av-analysis__scroll")?.querySelector<HTMLElement>(".av-doc__hd");
    if (!live || !el || !head) return;
    const sync = () => el.style.setProperty("--av-turn-top", `${head.offsetHeight}px`);
    sync();
    const ro = new ResizeObserver(sync);
    ro.observe(head);
    return () => ro.disconnect();
  }, [live]);
  // 跟到对话区最底部（等待确认时确认面板在过程流下方，也要露出来；推理文字增长时也跟）
  const streamed = (current?.thinking?.length ?? 0) + (current?.text?.length ?? 0);
  useEffect(() => {
    if (!live || !follow) return;
    const scroller = end.current?.closest(".av-analysis__scroll");
    if (!scroller) return;
    const id = requestAnimationFrame(() => { scroller.scrollTop = scroller.scrollHeight; });
    return () => cancelAnimationFrame(id);
  }, [live, follow, steps.length, messages.length, run.status, streamed, current?.phase]);
  const spent = steps.reduce((sum, s) => sum + Number(s.duration_ms ?? 0), 0);
  const liveMs = current ? Number(current.elapsed_ms ?? 0) + Math.max(0, Date.now() - polledAt) : 0;
  const datasets = run.datasets ?? [];
  const status = run.status;
  const label = live
    ? status === "waiting" ? t("已暂停，等你确认分析依据")
      : status === "queued" ? t("排队中")
        : t("思考中，用时 {{duration}}", { duration: duration(spent + liveMs) })
    : status === "failed" ? t("处理失败")
      : status === "stopped" ? t("已停止")
        : t("已完成，用时 {{duration}}", { duration: duration(spent) });
  const announce = live ? (status === "waiting" ? t("已暂停，等你确认分析依据") : t("思考中"))
    : status === "failed" ? t("处理失败") : status === "stopped" ? t("已停止") : t("已完成");
  const rows = (s: Step) => <StepRow key={s.seq} s={s} runId={run.id} datasets={datasets} />;
  return (
    <section ref={section} className={`av-runlog${live ? " is-live" : ""}`} aria-label={t("思考与过程")}>
      <span className="av-sr" role="status" aria-live="polite" aria-atomic="true">{announce}</span>
      <button type="button" className="av-turn__hd" data-live={live || undefined} data-open={open || undefined}
        aria-expanded={open} onClick={() => setOpen(!open)}>
        {running ? <Spin /> : null}
        <TextShimmer active={running} className="av-turn__label">{label}</TextShimmer>
        <Icon name="chevron" small />
      </button>
      {open ? <>
        <div className="av-turn__flow">
          {live
            ? steps.map((s) => describe(s).user !== undefined
              ? <div key={s.seq} className="av-runlog__user"><span className="av-runlog__bubble">{describe(s).user}</span><span className="av-caption">{t("已生效")}</span></div>
              : rows(s))
            : segments(steps).map((seg) => seg.kind === "user"
              ? <div key={seg.step.seq} className="av-runlog__user"><span className="av-runlog__bubble">{describe(seg.step).user}</span><span className="av-caption">{t("已生效")}</span></div>
              : <ProcessGroup key={seg.steps[0].seq} steps={seg.steps} runId={run.id} datasets={datasets} />)}
          {messages.map((m) => (
            <div key={m.id} className="av-runlog__user"><span className="av-runlog__bubble">{m.text}</span>
              <Pill tone="warn">{t("待生效")}</Pill></div>))}
          {current ? <LiveRow key={`${current.phase}-${current.after_seq}`} live={current} streaming={streaming} />
            : live && status === "queued" ? <div className="av-turn__item av-turn__queued"><Spin /><Queued /></div>
              : live && status !== "waiting" ? <div className="av-turn__item"><DisclosureRow icon={<Spin />} running open={false} expandable={false}
                onToggle={() => {}} title={steps.length ? t("正在思考下一步") : t("正在分析请求")} /></div> : null}
        </div>
        {footer && !live ? <div className="av-think__ft">{footer}</div> : null}
      </> : null}
      <div ref={end} />
    </section>
  );
}

/** 运行中的插话与停止：固定在对话区下方。 */
export function Interject({ run }: { run: Run }) {
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const send = useAction(() => unwrap(api.POST("/api/analysis/runs/{run_id}/messages" as never, {
    params: { path: { run_id: run.id } }, body: { text } } as never)), ["analysis-run"]);
  const stop = useAction(() => unwrap(api.POST("/api/analysis/runs/{run_id}/stop" as never, {
    params: { path: { run_id: run.id } } } as never)), ["analysis-run", "analysis-runs"]);
  const submit = () => {
    if (!text.trim()) return;
    setError(null);
    send.mutate(undefined, { onSuccess: () => setText(""), onError: (e) => setError(errorText(e)) });
  };
  return (
    <div className="av-runlog__composer">
      {error ? <div className="av-banner av-banner--danger" role="alert">{error}</div> : null}
      <div className="av-compose av-compose--inline">
        {/* 运行中补充输入改为严谨书面短语 */}
        <label htmlFor={`int-${run.id}`} className="av-sr">{t("补充指令")}</label>
        <textarea id={`int-${run.id}`} rows={2} maxLength={2000} value={text}
          placeholder={t("补充说明或修正方向，将在下一步生效，例如：改用编码关联而非名称")}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => { if (submitOnEnter(e, "enter")) { e.preventDefault(); submit(); } }} />
        <div className="av-compose__bar">
          <span className="av-compose__spacer" />
          <ContextMeter run={run} live />
          <button type="button" className="av-btn av-btn--ghost av-btn--sm" disabled={stop.isPending}
            onClick={() => stop.mutate(undefined, { onError: (e) => setError(errorText(e)) })}>{t("停止")}</button>
          <button type="button" className="av-btn av-btn--primary av-btn--sm" disabled={send.isPending || !text.trim()} onClick={submit}
            title={t("Enter 发送 · Shift+Enter 换行")}>
            <Icon name="send" />{t("发送")}</button>
        </div>
      </div>
    </div>
  );
}

/** 排队中：后台执行器（worker）在跑就等它领取；没在跑时说清楚原因，不让人对着“排队中”干等。 */
function Queued() {
  const worker = useQuery({
    queryKey: ["worker-health"], refetchInterval: 10_000,
    queryFn: ({ signal }) => unwrap(api.GET("/api/health/worker", { signal })),
  });
  if (worker.data && !worker.data.alive) {
    return <span className="av-runlog__queued"><span className="av-caption">{t("排队中")}</span>
      <span className="av-banner av-banner--warn" role="status"><Icon name="info" small />{t("后台执行器没有在运行，任务会在它启动后自动开始。请联系管理员检查 worker 服务。")}</span></span>;
  }
  return <span className="av-caption">{t("排队中，等待后台执行器领取")}</span>;
}
