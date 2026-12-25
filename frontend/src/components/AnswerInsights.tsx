// 问数回答的文字部分：确定性要点卡（后端 ask/insights.py 算出，不依赖模型）与模型解读。问数页与分析页的取数答案共用。
// v6 商业化改版：彻底消除 4 色彩虹洞察卡，统一采用石墨·钴靛中性表面卡片，仅在“变化”项按指标极性使用 ok/danger 语义色。
import { GroundingWarning, type GroundingInfo } from "./AnswerActions";
import { Hint, Icon } from "./ui";
import { t } from "../i18n";
import { changeTone, columnLabel, type AskResult, type Insight } from "../pages/ask/presentation";
import { formatValue, type NumberStyle } from "../numbers";
import { useNumberStyle } from "../api/hooks";
import { cn } from "../ui";

const INSIGHT_LABEL: Record<string, string> = {
  total: t("合计"),
  change: t("变化"),
  peak: t("最高"),
  low: t("最低"),
  share: t("集中度"),
  spread: t("差距"),
};

/** 确定性要点：后端从结果直接算出（合计、变化、最高最低、集中度），不依赖模型，每条一张克制商业小卡。 */
function insightReading(item: Insight, result: AskResult, style: NumberStyle) {
  if (item.value == null || !Number.isFinite(item.value) || Math.abs(item.value) > Number.MAX_SAFE_INTEGER || !item.column) {
    return null;
  }
  const base = result.units?.[item.column];
  const delta = item.kind === "change" || item.kind === "spread";
  const unit =
    item.kind === "share"
      ? { kind: "share" }
      : delta && base?.kind && base.kind !== "unknown"
        ? { ...base, kind: "delta", of_ratio: !base.unit && ["ratio", "rate_change", "share"].includes(base.kind) }
        : base;
  if (!unit || !INSIGHT_LABEL[item.kind]) return null;
  return {
    label: [columnLabel(result, item.column), item.category, INSIGHT_LABEL[item.kind]].filter(Boolean).join(" · "),
    value: formatValue(item.value, unit, style),
  };
}

/** 仅提升单独读来也成立的要点，变化与占比需要原句里的比较基准。 */
export function headlineInsight(result: AskResult, style: NumberStyle) {
  const item = result.insights?.[0];
  return item && !result.truncated && ["total", "peak", "low"].includes(item.kind) ? insightReading(item, result, style) : null;
}

export function Insights({ result }: { result: AskResult }) {
  const style = useNumberStyle();
  const items = result.insights?.slice(headlineInsight(result, style) ? 1 : 0);
  if (!items?.length) return null;

  return (
    <ul
      className="m-0 grid list-none grid-cols-1 gap-2.5 p-0 tablet:grid-cols-2 desktop:grid-cols-4"
      aria-label={t("要点")}
    >
      {items.map((item, i) => {
        const label = INSIGHT_LABEL[item.kind] ?? t("要点");
        const polarityTone =
          item.kind === "change" && item.column ? changeTone(item.value, result.polarity?.[item.column]) : "";
        const reading = insightReading(item, result, style);
        const valueTone =
          polarityTone === "ok"
            ? "text-ok"
            : polarityTone === "danger"
              ? "text-danger"
              : "text-fg";
        const subtitle =
          reading && item.category && item.column && (item.kind === "peak" || item.kind === "low")
            ? `${columnLabel(result, item.column)} · ${item.category}`
            : item.text;

        return (
          <li
            key={i}
            className="flex flex-col gap-1 rounded-lg border border-line-subtle bg-surface p-3"
          >
            <span className="text-micro text-fg-tertiary">{label}</span>
            {reading ? (
              <strong className={cn("font-ui text-title-md tabular-nums", valueTone)}>{reading.value}</strong>
            ) : null}
            <span className="text-caption text-fg-secondary">{subtitle}</span>
          </li>
        );
      })}
    </ul>
  );
}

/** 模型的解读：首行是结论，“- ”开头的是观察，“追问：”开头的变成一键追问。 */
export function Narrative({
  text,
  onPick,
  disabled,
  grounding,
  compact = false,
}: {
  text: string;
  onPick: (q: string) => void;
  disabled: boolean;
  grounding?: GroundingInfo | null;
  compact?: boolean;
}) {
  const lines = text.split(/\n+/).map((line) => line.trim()).filter(Boolean);
  const follow = lines.find((line) => /^(追问|追問|Follow-up)[:：]/i.test(line))?.replace(/^[^:：]+[:：]\s*/, "");
  const bullet = /^[-•·*]\s+/;
  const points = lines.filter((line) => bullet.test(line)).map((line) => line.replace(bullet, ""));
  const lead = lines.filter((line) => !bullet.test(line) && !/^(追问|追問|Follow-up)[:：]/i.test(line)).join(" ");

  const content = (
    <div className="flex flex-col gap-2">
      {lead ? <p className="m-0 text-body text-fg">{lead}</p> : null}
      {points.length ? (
        <ul className="m-0 flex list-disc flex-col gap-1 pl-5 text-body-compact text-fg-secondary">
          {points.map((p, i) => (
            <li key={i}>{p}</li>
          ))}
        </ul>
      ) : null}
      {follow ? (
        <button
          type="button"
          disabled={disabled}
          onClick={(e) => {
            e.stopPropagation();
            onPick(follow);
          }}
          className="avu-reset mt-1 inline-flex w-fit cursor-pointer items-center gap-1.5 rounded-sm border border-line-subtle bg-raised px-2.5 py-1.5 text-left text-caption-strong text-accent-text transition-colors hover:border-line-strong hover:bg-active disabled:cursor-not-allowed disabled:opacity-50"
        >
          <Icon name="arrow" small />
          <span>{follow}</span>
        </button>
      ) : null}
    </div>
  );

  if (compact) {
    return (
      <>
        <GroundingWarning grounding={grounding} />
        <details className="rounded-lg border border-line-subtle bg-surface px-3.5 py-2.5">
          <summary className="cursor-pointer text-caption-strong text-fg">{t("模型解读")}</summary>
          <div className="mt-2">{content}</div>
        </details>
      </>
    );
  }

  return (
    <section
      className="flex flex-col gap-2 rounded-lg border border-line-subtle bg-surface p-3.5"
      aria-label={t("模型解读")}
    >
      <div className="flex items-center gap-1.5 text-caption-strong text-fg-secondary">
        <Icon name="analysis" small className="text-accent-text" />
        <span>{t("模型解读")}</span>
        <Hint text={t("模型基于上面的结果与要点所写，只引用其中的数值；原因需要进一步拆解确认")} />
        <GroundingWarning grounding={grounding} />
      </div>
      {content}
    </section>
  );
}
