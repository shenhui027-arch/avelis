// 单步执行行（复刻 Picus StepRow + 保留 Avelis 受治理查询、SQL 高亮、context_pack 与 D# 溯源角标）。
import { useState } from "react";

import { Icon } from "../../components/Icon";
import { shortName } from "../../components/ui";
import { t } from "../../i18n";
import { Badge, SqlBlock, Spinner, cn } from "../../ui";
import { TIME_GRAIN_LABEL } from "../ask/presentation";
import type { ChatRun, ChatStep } from "./chatApi";
import { DatasetSourceChip } from "./DatasetSourceChip";

type Dataset = NonNullable<ChatRun["datasets"]>[number];
type Filter = { dimension?: string; values?: unknown[] };
type PackItem = { kind: string; ref: string; label: string; chars: number };

const CALC_LABEL: Record<string, string> = {
  contribution: t("差额拆解"),
  factor_decompose: t("因子拆解"),
  derive: t("派生计算"),
  sandbox_calc: t("沙箱计算"),
  calendar_adjust: t("日历折算"),
  correlate: t("相关性"),
  segment_compare: t("分组对比"),
  outliers: t("异常值"),
  coverage: t("覆盖度"),
  describe: t("描述统计"),
  chart: t("生成图表"),
  show_ui: t("展示交互卡片"),
  view_dataset: t("查看数据集"),
  sample_values: t("查看取值样例"),
};

export const TOOL_DISPLAY_NAME: Record<string, string> = {
  understand: t("理解问题"),
  submit_scope: t("理解问题"),
  describe_metric: t("查看口径"),
  search_metrics: t("检索口径"),
  search_assets: t("检索表"),
  describe_asset: t("查看表结构"),
  lineage: t("查看血缘"),
  changes: t("检查口径变更"),
  data_health: t("检查数据健康"),
  explain_change: t("自动归因"),
  query_metric: t("受治理查询"),
  query_sql: t("探索查询"),
  load_skill: t("加载技能"),
  read_skill_file: t("读取技能文件"),
  submit_proposal: t("提出依据"),
  assumptions: t("确认分析依据"),
  submit_report: t("提交报告"),
  context_pack: t("装配上下文"),
  compact: t("压缩上下文"),
  ...CALC_LABEL,
};

const PACK_KIND_LABEL: Record<string, string> = {
  metric: t("口径"),
  experience: t("经验"),
  vqr: t("标准查询"),
  dataset: t("数据集"),
  distribution: t("分布特征"),
  source_table: t("来源表"),
  reference_table: t("参考表"),
  domain_assets: t("同域资产"),
  notes: t("预检说明"),
};

const HIDDEN_KEYS = /(hash|fingerprint|checksum|digest|_id|^id)$/i;

const joinParts = (...parts: unknown[]) =>
  parts.filter((p) => p !== undefined && p !== null && p !== "").join(" · ");

const formatFilters = (f?: Filter[] | null) =>
  (f ?? []).map((x) => `${x.dimension}=${(x.values ?? []).join("/")}`).join(t("，"));

const formatPeriod = (a: Record<string, unknown>) =>
  a.start_date
    ? `${a.start_date} ~ ${a.end_date}${
        a.compare_start
          ? t(" 对比 {{compare_start}} ~ {{compare_end}}", {
              compare_start: a.compare_start,
              compare_end: a.compare_end,
            })
          : ""
      }`
    : "";

export interface StepSummary {
  icon: string;
  title: string;
  detail?: string;
  code?: string;
  userText?: string;
}

export function describeStep(s: ChatStep): StepSummary {
  const a = (s.args ?? {}) as Record<string, unknown>;
  const o = (s.output ?? {}) as Record<string, unknown>;
  switch (s.tool) {
    case "understand": {
      const scope = (o.scope ?? a) as Record<string, unknown>;
      const ask = scope.clarification as string | null;
      return {
        icon: "search",
        title: ask ? t("需要确认范围") : t("理解问题"),
        detail:
          ask ??
          joinParts(
            t("指标 {{v1}}", { v1: ((scope.metric_codes as string[]) ?? []).join(t("、")) || t("未确定") }),
            formatFilters(scope.filters as Filter[]),
            formatPeriod(scope),
          ),
      };
    }
    case "describe_metric":
      return { icon: "metric", title: t("查看口径"), detail: joinParts(a.code as string, o.name as string) };
    case "search_metrics":
    case "search_assets": {
      const hits = ((o.metrics ?? o.assets) as unknown[] | undefined)?.length;
      return {
        icon: "search",
        title: s.tool === "search_assets" ? t("检索表") : t("检索口径"),
        detail: joinParts(a.keyword ? `“${a.keyword}”` : "", hits !== undefined ? t("{{count}} 个结果", { count: hits }) : ""),
      };
    }
    case "describe_asset":
      return { icon: "table", title: t("查看表结构"), detail: shortName(a.qualified as string) };
    case "lineage":
      return { icon: "lineage", title: t("查看血缘"), detail: shortName(a.qualified as string) };
    case "changes":
      return { icon: "change", title: t("检查口径变更"), detail: joinParts(a.metric_code as string, formatPeriod(a)) };
    case "data_health":
      return { icon: "shield", title: t("检查数据健康"), detail: joinParts(a.metric_code as string, formatPeriod(a)) };
    case "explain_change":
      return {
        icon: "analysis",
        title: t("自动归因"),
        detail: joinParts(a.metric_code as string, formatFilters(a.filters as Filter[]), (a.dimensions as string[])?.join(t("、"))),
      };
    case "query_metric":
      return {
        icon: "db",
        title: t("受治理查询"),
        detail: joinParts(
          a.metric_code as string,
          formatFilters(a.filters as Filter[]),
          (a.group_by as string[])?.length ? t("按 {{v1}}", { v1: (a.group_by as string[]).join(t("、")) }) : "",
          a.time_grain ? TIME_GRAIN_LABEL[a.time_grain as string] ?? String(a.time_grain) : "",
          (a.share_by as string[])?.length ? t("占比：按 {{dims}}", { dims: (a.share_by as string[]).join(t("、")) }) : "",
          formatPeriod(a),
        ),
      };
    case "query_sql":
      return { icon: "sql", title: t("探索查询"), code: a.sql as string };
    case "load_skill":
      return { icon: "skill", title: t("加载技能"), detail: String(a.name ?? o.name ?? "") || undefined };
    case "read_skill_file": {
      const name = String(a.name ?? o.name ?? "");
      const path = String(a.path ?? o.path ?? "");
      return { icon: "skill", title: t("读取技能文件"), detail: name && path ? `${name} / ${path}` : name || path || undefined };
    }
    case "submit_proposal": {
      const items = (o.items as { source: string }[]) ?? [];
      return {
        icon: "check",
        title: t("提出 {{count}} 项分析依据", { count: items.length }),
        detail: t("{{count}} 项是推断，需要确认", { count: items.filter((i) => i.source === "inferred").length }),
      };
    }
    case "assumptions": {
      const d = (a.decisions as { decision: string }[]) ?? [];
      return {
        icon: "check",
        title: t("你确认了分析依据"),
        detail: joinParts(
          t("确认 {{count}} 项", { count: d.filter((x) => x.decision === "confirmed").length }),
          d.some((x) => x.decision === "rejected") ? t("否决 {{count}} 项", { count: d.filter((x) => x.decision === "rejected").length }) : "",
          a.supplement ? t("补充：{{supplement}}", { supplement: a.supplement }) : "",
        ),
      };
    }
    case "message":
      return { icon: "send", title: t("补充指令"), userText: String(o.text ?? a.text ?? "") };
    case "compact": {
      const kt = (n: unknown) => (typeof n === "number" ? `${(n / 1000).toFixed(1)}k` : "?");
      return {
        icon: "fit",
        title: o.reason === "manual" ? t("按你的要求压缩了上下文") : t("上下文接近上限，已自动压缩"),
        detail: t("{{v1}} → {{v2}} · 早期 {{v3}} 条过程换成数据集清单与步骤摘要", {
          v1: kt(o.before_tokens),
          v2: kt(o.after_tokens),
          v3: o.summarized_messages ?? "?",
        }),
      };
    }
    case "context_pack": {
      const included = (o.included as PackItem[] | undefined) ?? [];
      const omitted = (o.omitted as PackItem[] | undefined) ?? [];
      return {
        icon: "fit",
        title: t("装配上下文"),
        detail: omitted.length
          ? t("放入 {{count}} 项，放不下 {{omitted}} 项", { count: included.length, omitted: omitted.length })
          : t("放入 {{count}} 项", { count: included.length }),
      };
    }
    case "submit_report":
      return { icon: "check", title: t("提交报告"), detail: typeof a.title === "string" ? a.title : undefined };
    case "model": {
      const tools = (o.tools as string[]) ?? [];
      return {
        icon: "brain",
        title: t("推理"),
        detail:
          s.status === "skipped"
            ? t("预算不足，未请求模型")
            : tools.length
              ? t("决定：{{v1}}", { v1: tools.map((tool) => TOOL_DISPLAY_NAME[tool] ?? tool).join(t("、")) })
              : t("整理结论"),
      };
    }
    default:
      return {
        icon: "chart",
        title: TOOL_DISPLAY_NAME[s.tool ?? ""] ?? s.tool ?? s.kind,
        detail: joinParts(
          a.label as string,
          a.dataset ? t("基于 {{dataset}}", { dataset: a.dataset }) : "",
          (a.datasets as string[])?.join(t("、")),
        ),
      };
  }
}

function extractFields(obj: unknown, skip: string[] = []): [string, string][] {
  if (!obj || typeof obj !== "object") return [];
  const short = (v: string) => (v.length > 200 ? `${v.slice(0, 200)}…` : v);
  return Object.entries(obj as Record<string, unknown>).flatMap(([k, v]): [string, string][] => {
    if (skip.includes(k) || HIDDEN_KEYS.test(k) || v === null || v === undefined || v === "" || (Array.isArray(v) && !v.length)) {
      return [];
    }
    if (Array.isArray(v)) {
      return [[k, v.every((x) => typeof x !== "object") ? short(v.join(t("、"))) : short(JSON.stringify(v))]];
    }
    return [[k, short(typeof v === "object" ? JSON.stringify(v) : String(v))]];
  });
}

function formatDuration(ms: number | null | undefined): string {
  if (!ms || ms <= 0) return "";
  return ms < 10_000 ? `${(ms / 1000).toFixed(1)}s` : `${Math.round(ms / 1000)}s`;
}

function PackInspector({ o }: { o: Record<string, unknown> }) {
  const included = (o.included as PackItem[] | undefined) ?? [];
  const omitted = (o.omitted as PackItem[] | undefined) ?? [];
  return (
    <div className="flex flex-col gap-2">
      {included.length > 0 ? (
        <div>
          <div className="mb-1 text-micro text-fg-tertiary">{t("已放入上下文")}</div>
          <div className="flex flex-wrap gap-1.5">
            {included.map((item, i) => (
              <Badge key={`${item.kind}:${item.ref}:${i}`} tone="neutral" size="sm">
                <span>{PACK_KIND_LABEL[item.kind] ?? item.kind}</span>
                <span className="font-code">{item.ref}</span>
              </Badge>
            ))}
          </div>
        </div>
      ) : null}
      {omitted.length > 0 ? (
        <div>
          <div className="mb-1 text-micro text-fg-tertiary">{t("放不下，需要时由工具读取")}</div>
          <div className="flex flex-wrap gap-1.5">
            {omitted.map((item, i) => (
              <Badge key={`${item.kind}:${item.ref}:${i}`} tone="neutral" variant="outline" size="sm">
                <span>{PACK_KIND_LABEL[item.kind] ?? item.kind}</span>
                <span className="font-code">{item.ref}</span>
              </Badge>
            ))}
          </div>
        </div>
      ) : null}
    </div>
  );
}

export interface StepRowProps {
  step: ChatStep;
  runId: string;
  datasets: Dataset[];
  turnIndex?: number;
  running?: boolean;
  onFocusDataset?: (refId: string) => void;
}

export function StepRow({ step, runId, datasets, turnIndex, running = false, onFocusDataset }: StepRowProps) {
  const [open, setOpen] = useState(false);
  const info = describeStep(step);
  const failed = !running && step.status !== "ok" && step.status !== "skipped";
  const skipped = !running && step.status === "skipped";
  const o = (step.output ?? {}) as Record<string, unknown>;
  const errMsg = failed ? String(o.error ?? o.message ?? step.status) : "";
  const dataset = step.dataset ? datasets.find((d) => d.ref === step.dataset) : undefined;
  const rowsNote = dataset ? joinParts(t("{{count}} 行", { count: dataset.row_count }), dataset.truncated ? t("已截断") : "") : "";
  const summaryText = failed ? errMsg.split("\n")[0] : joinParts(info.detail ?? step.reason ?? "", rowsNote);

  const argFields = extractFields(step.args, ["sql", "purpose"]);
  const resultFields: [string, string][] = dataset
    ? [[t("数据集"), `${dataset.ref} · ${dataset.title}`], [t("行数"), String(dataset.row_count)]]
    : extractFields(o, ["error", "message", "dataset", "ui"]);
  const hasDetail = Boolean(step.reason || info.code || argFields.length || resultFields.length || errMsg || step.tool === "context_pack");
  const dur = formatDuration(typeof step.duration_ms === "number" ? step.duration_ms : null);

  return (
    <div className="flex flex-col">
      <div className="flex min-h-7 items-center gap-1.5">
        <button
          type="button"
          disabled={!hasDetail}
          aria-expanded={hasDetail ? open : undefined}
          onClick={() => hasDetail && setOpen((v) => !v)}
          className={cn(
            "avu-reset flex min-w-0 flex-1 items-center gap-2 rounded-sm px-1.5 py-1 text-left text-body-compact transition-colors",
            hasDetail ? "cursor-pointer hover:bg-raised" : "cursor-default",
            failed ? "text-danger" : skipped ? "text-fg-tertiary" : "text-fg-secondary",
          )}
        >
          <span className="inline-flex h-4 w-4 shrink-0 items-center justify-center text-fg-tertiary">
            {running ? (
              <Spinner size="xs" label={null} />
            ) : failed ? (
              <Icon name="error" small className="text-danger" />
            ) : (
              <Icon name={info.icon} small />
            )}
          </span>
          <span className={cn("shrink-0 font-medium", failed ? "text-danger" : "text-fg")}>{info.title}</span>
          {summaryText ? (
            <span className={cn("min-w-0 flex-1 truncate text-caption", failed ? "text-danger" : "text-fg-tertiary")}>
              {summaryText}
            </span>
          ) : (
            <span className="flex-1" />
          )}
          {dur ? <span className="shrink-0 font-code text-mono-micro tabular-nums text-fg-tertiary">{dur}</span> : null}
          {hasDetail ? (
            <Icon
              name="chevronRight"
              small
              className={cn("shrink-0 text-fg-tertiary transition-transform", open && "rotate-90")}
            />
          ) : null}
        </button>
        {step.dataset ? (
          <span className="shrink-0">
            <DatasetSourceChip
              runId={runId}
              refId={step.dataset}
              dataset={dataset}
              turnIndex={turnIndex}
              onFocusDataset={onFocusDataset}
            />
          </span>
        ) : null}
      </div>

      {open && hasDetail ? (
        <div className="mt-1 mb-2 ml-5 flex flex-col gap-2 rounded-md border border-line-subtle bg-raised/60 p-2.5 text-caption">
          {step.reason ? <p className="m-0 text-fg-secondary">{step.reason}</p> : null}
          {step.tool === "context_pack" ? <PackInspector o={o} /> : null}
          {info.code ? <SqlBlock sql={info.code} bare maxHeight={200} /> : null}
          {argFields.length > 0 ? (
            <div>
              <div className="mb-1 text-micro text-fg-tertiary">{t("参数")}</div>
              <dl className="m-0 grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1">
                {argFields.map(([k, v]) => (
                  <div key={k} className="contents">
                    <dt className="font-code text-fg-tertiary">{k}</dt>
                    <dd className="m-0 break-words font-code text-fg">{v}</dd>
                  </div>
                ))}
              </dl>
            </div>
          ) : null}
          {resultFields.length > 0 && step.tool !== "context_pack" ? (
            <div>
              <div className="mb-1 text-micro text-fg-tertiary">{t("结果")}</div>
              <dl className="m-0 grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1">
                {resultFields.map(([k, v]) => (
                  <div key={k} className="contents">
                    <dt className="font-code text-fg-tertiary">{k}</dt>
                    <dd className="m-0 break-words text-fg">{v}</dd>
                  </div>
                ))}
              </dl>
            </div>
          ) : null}
          {errMsg ? (
            <div className="rounded-sm border border-danger/30 bg-danger-subtle px-2.5 py-1.5 text-caption text-danger">
              {errMsg}
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
