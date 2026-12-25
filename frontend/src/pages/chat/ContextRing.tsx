// 四段式上下文用量环（复刻 Picus ContextRing）：
// 始终带清晰标签与悬停/点击明细（system / tools / history / tool_results 四段占比），
// 70% 琥珀警戒、90% 红色告警，窗口未知时绘制虚线环；支持一键手动压缩上下文。
import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { errorText } from "../../api/hooks";
import { Icon } from "../../components/Icon";
import { t } from "../../i18n";
import { Button, Popover, Tooltip, cn } from "../../ui";
import { useAnalysisModels, type ModelChoice } from "../analysis/ModelPicker";
import { compactChatRun, type ChatRun, type RunUsage } from "./chatApi";

export const CONTEXT_PARTS = [
  { key: "system" as const, label: t("系统指令"), colorVar: "var(--viz-4)" },
  { key: "tools" as const, label: t("工具定义"), colorVar: "var(--viz-1)" },
  { key: "history" as const, label: t("对话历史"), colorVar: "var(--viz-2)" },
  { key: "tool_results" as const, label: t("工具结果"), colorVar: "var(--viz-3)" },
];

const RADIUS = 7;
const CIRCUMFERENCE = 2 * Math.PI * RADIUS;

function formatTokens(n: number): string {
  if (n >= 1_000_000) return `${+(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${+(n / 1_000).toFixed(n >= 100_000 ? 0 : 1)}k`;
  return String(Math.round(n));
}

function ringToneClass(ratio: number | null): string {
  if (ratio === null) return "text-fg-tertiary";
  if (ratio >= 0.9) return "text-danger";
  if (ratio >= 0.7) return "text-warn";
  return "text-accent";
}

export function resolveRunUsage(
  run: ChatRun | null | undefined,
  models: { provider_id: string; model_id: string; context_window: number | null }[],
  selectedModel?: ModelChoice | null,
): { used: number; capacity: number; parts: RunUsage["parts"]; cumulativeInput: number } {
  const usage = run?.usage;
  const steps = run?.steps ?? [];
  const lastModel = [...steps]
    .reverse()
    .find((s) => s.kind === "model" && typeof (s.output as { input_tokens?: unknown } | null)?.input_tokens === "number");
  const fallbackUsed = Number((lastModel?.output as { input_tokens?: number } | null)?.input_tokens ?? 0);
  const cumulativeInput =
    typeof usage?.input_tokens === "number" && usage.input_tokens > 0 ? usage.input_tokens : fallbackUsed;

  const parts = usage?.parts ?? null;
  const partsTotal = CONTEXT_PARTS.reduce((sum, p) => sum + Number(parts?.[p.key] ?? 0), 0);
  // 上下文窗口装的是单轮当前提示词，不能把多轮累计计费 input_tokens 与当轮 context_parts 混算
  const used = partsTotal > 0 ? partsTotal : cumulativeInput;

  const choice = selectedModel ?? run?.model_choice ?? null;
  const modelId = choice?.model_id ?? run?.model_adapter?.split(":").slice(1).join(":");
  const matchedModel = models.find(
    (m) => m.model_id === modelId && (!choice || m.provider_id === choice.provider_id),
  );
  const capacity =
    typeof usage?.context_window === "number" && usage.context_window > 0
      ? usage.context_window
      : (matchedModel?.context_window ?? 0);

  return { used, capacity, parts, cumulativeInput };
}

export interface ContextRingProps {
  run?: ChatRun | null;
  selectedModel?: ModelChoice | null;
  live?: boolean;
  showCompact?: boolean;
  onCompactDone?: () => void;
}

export function ContextRing({ run, selectedModel, live, showCompact = true, onCompactDone }: ContextRingProps) {
  const list = useAnalysisModels();
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [compacting, setCompacting] = useState(false);
  const [note, setNote] = useState<string | null>(null);

  const { used, capacity, parts, cumulativeInput } = resolveRunUsage(run, list.data?.models ?? [], selectedModel);
  if ((!run && used <= 0) || (used <= 0 && capacity <= 0)) return null;

  const hasCapacity = capacity > 0;
  const ratio = hasCapacity ? Math.min(1, used / capacity) : null;
  const pct = ratio !== null ? Math.round(ratio * 100) : null;
  const toneClass = ringToneClass(ratio);
  const label = hasCapacity
    ? t("上下文 {{v1}} / {{v2}}（{{pct}}%）", {
        v1: formatTokens(used),
        v2: formatTokens(capacity),
        pct: pct ?? 0,
      })
    : used > 0
      ? t("上下文 {{v1}} tokens", { v1: formatTokens(used) })
      : t("上下文窗口未知");

  const partValues = CONTEXT_PARTS.map((p) => ({
    ...p,
    value: Number(parts?.[p.key] ?? 0),
  }));
  const partsTotal = partValues.reduce((sum, p) => sum + p.value, 0);
  const showCumulative = partsTotal > 0 && cumulativeInput > used * 1.15;
  const scale = hasCapacity ? Math.max(capacity, used) : Math.max(used, 1);

  const handleCompact = async () => {
    if (!run || compacting) return;
    setCompacting(true);
    setNote(null);
    try {
      await compactChatRun(run.id);
      setNote(live ? t("将在下一步之前压缩") : t("上下文已压缩"));
      void qc.invalidateQueries({ queryKey: ["analysis-run", run.id] });
      onCompactDone?.();
    } catch (err) {
      setNote(errorText(err));
    } finally {
      setCompacting(false);
    }
  };

  const trigger = (
    <Tooltip content={label} disabled={open}>
      <button
        type="button"
        aria-label={label}
        className={cn(
          "avu-reset inline-flex h-7 cursor-pointer items-center gap-1.5 rounded-sm px-2 text-caption text-fg-secondary transition-colors hover:bg-raised hover:text-fg",
          toneClass,
        )}
      >
        <svg width="16" height="16" viewBox="0 0 18 18" aria-hidden="true" className="shrink-0">
          <circle
            cx="9"
            cy="9"
            r={RADIUS}
            fill="none"
            stroke="var(--line-strong)"
            strokeWidth="2"
            strokeDasharray={hasCapacity ? undefined : "2.5 2.5"}
          />
          {hasCapacity && used > 0 ? (
            <circle
              cx="9"
              cy="9"
              r={RADIUS}
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeDasharray={`${Math.max(0.04, ratio ?? 0) * CIRCUMFERENCE} ${CIRCUMFERENCE}`}
              transform="rotate(-90 9 9)"
            />
          ) : null}
        </svg>
        <span className="tabular-nums text-caption">
          {pct !== null ? `${pct}%` : used > 0 ? formatTokens(used) : t("上下文")}
        </span>
      </button>
    </Tooltip>
  );

  return (
    <Popover
      open={open}
      onOpenChange={setOpen}
      trigger={trigger}
      side="top"
      align="end"
      padding="md"
      contentClassName="w-72"
    >
      <div className="flex flex-col gap-3">
        <div className="flex items-baseline justify-between gap-2">
          <span className="text-caption-strong text-fg">{t("上下文用量")}</span>
          <span className={cn("font-code text-mono tabular-nums", toneClass)}>
            {formatTokens(used)}
            {hasCapacity ? ` / ${formatTokens(capacity)}` : " tokens"}
          </span>
        </div>

        {/* 四段堆叠条（或单段占比条） */}
        <div className="flex h-2 w-full overflow-hidden rounded-full bg-raised" role="img" aria-label={label}>
          {partsTotal > 0 ? (
            partValues.map((p) => {
              if (p.value <= 0) return null;
              const widthPct = Math.max(1.5, (p.value / scale) * 100);
              return (
                <span
                  key={p.key}
                  style={{ width: `${widthPct}%`, backgroundColor: p.colorVar }}
                  title={`${p.label}: ${formatTokens(p.value)}`}
                />
              );
            })
          ) : (
            <span
              className={cn(
                "h-full transition-all",
                ratio !== null && ratio >= 0.9
                  ? "bg-danger"
                  : ratio !== null && ratio >= 0.7
                    ? "bg-warn"
                    : "bg-accent",
              )}
              style={{ width: `${hasCapacity ? Math.min(100, (used / scale) * 100) : 0}%` }}
            />
          )}
        </div>

        {partsTotal > 0 ? (
          <dl className="m-0 grid grid-cols-2 gap-x-3 gap-y-1.5 text-caption">
            {partValues.map((p) => (
              <div key={p.key} className="flex items-center justify-between gap-1.5">
                <dt className="flex items-center gap-1.5 text-fg-secondary">
                  <span
                    className="inline-block h-2 w-2 shrink-0 rounded-full"
                    style={{ backgroundColor: p.colorVar }}
                    aria-hidden="true"
                  />
                  {p.label}
                </dt>
                <dd className="m-0 font-code tabular-nums text-fg">{formatTokens(p.value)}</dd>
              </div>
            ))}
          </dl>
        ) : null}

        {hasCapacity ? (
          <div className="flex items-center justify-between gap-2 text-caption text-fg-tertiary">
            <span>{t("剩余 {{v1}} tokens", { v1: formatTokens(Math.max(0, capacity - used)) })}</span>
            {ratio !== null && ratio >= 0.7 ? (
              <span className={cn("inline-flex items-center gap-1", ratio >= 0.9 ? "text-danger" : "text-warn")}>
                <Icon name="alert" small />
                {ratio >= 0.9 ? t("接近上限") : t("占用较高")}
              </span>
            ) : showCumulative ? (
              <span className="font-code text-mono-micro tabular-nums">
                {t("累计消耗 {{v1}}", { v1: formatTokens(cumulativeInput) })}
              </span>
            ) : null}
          </div>
        ) : (
          <p className="m-0 text-caption text-fg-tertiary">{t("当前模型未上报上下文窗口大小")}</p>
        )}
        {hasCapacity && ratio !== null && ratio >= 0.7 && showCumulative ? (
          <div className="font-code text-mono-micro tabular-nums text-fg-tertiary">
            {t("累计消耗 {{v1}}", { v1: formatTokens(cumulativeInput) })}
          </div>
        ) : null}

        {showCompact && run ? (
          <div className="flex items-center justify-between gap-2 border-t border-line-subtle pt-2.5">
            <Button size="xs" variant="secondary" loading={compacting} onClick={() => void handleCompact()}>
              <Icon name="fit" small />
              {t("压缩上下文")}
            </Button>
            {note ? <span className="truncate text-caption text-fg-secondary">{note}</span> : null}
          </div>
        ) : null}
      </div>
    </Popover>
  );
}
