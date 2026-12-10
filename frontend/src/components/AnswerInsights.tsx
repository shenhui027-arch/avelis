// 问数回答的文字部分：确定性要点卡（后端 ask/insights.py 算出，不依赖模型）与模型解读。问数页与分析页的取数答案共用。
import { GroundingWarning, type GroundingInfo } from "./AnswerActions";
import { Hint, Icon } from "./ui";
import { t } from "../i18n";
import { changeTone, columnLabel, type AskResult, type Insight } from "../pages/ask/presentation";
import { formatValue, type NumberStyle } from "../numbers";
import { useNumberStyle } from "../api/hooks";

const INSIGHT_LOOK: Record<string, { label: string; tone: string }> = {
  total: { label: t("合计"), tone: "collect" }, change: { label: t("变化"), tone: "neutral" }, peak: { label: t("最高"), tone: "lineage" },
  low: { label: t("最低"), tone: "change" }, share: { label: t("集中度"), tone: "catalog" }, spread: { label: t("差距"), tone: "flow" },
};

/** 确定性要点：后端从结果直接算出（合计、变化、最高最低、集中度），不依赖模型，每条一张小卡。 */
function insightReading(item: Insight, result: AskResult, style: NumberStyle) {
  if (item.value == null || !Number.isFinite(item.value) || Math.abs(item.value) > Number.MAX_SAFE_INTEGER || !item.column) return null;
  const base = result.units?.[item.column];
  const delta = item.kind === "change" || item.kind === "spread";
  const unit = item.kind === "share" ? { kind: "share" } : delta && base?.kind && base.kind !== "unknown"
    ? { ...base, kind: "delta", of_ratio: !base.unit && ["ratio", "rate_change", "share"].includes(base.kind) } : base;
  if (!unit || !INSIGHT_LOOK[item.kind]) return null;
  return { label: [columnLabel(result, item.column), item.category, INSIGHT_LOOK[item.kind].label].filter(Boolean).join(" · "),
    value: formatValue(item.value, unit, style) };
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
    <ul className="av-insights" aria-label={t("要点")}>
      {items.map((item, i) => {
        const look = INSIGHT_LOOK[item.kind] ?? { label: t("要点"), tone: "accent" };
        const tone = item.kind === "change" && item.column
          ? changeTone(item.value, result.polarity?.[item.column]) || look.tone : look.tone;
        const reading = insightReading(item, result, style);
        return <li key={i} className={`av-insight tone-${tone}`}><span className="av-insight__label">{look.label}</span>
          {reading ? <strong className="av-insight__reading">{reading.value}</strong> : null}
          {reading && item.category && item.column && (item.kind === "peak" || item.kind === "low")
            ? `${columnLabel(result, item.column)} · ${item.category}` : item.text}</li>;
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
  // 列表标记后必须有空白，行首的负数（如“-5%”）不是列表项
  const bullet = /^[-•·*]\s+/;
  const points = lines.filter((line) => bullet.test(line)).map((line) => line.replace(bullet, ""));
  const lead = lines.filter((line) => !bullet.test(line) && !/^(追问|追問|Follow-up)[:：]/i.test(line)).join(" ");
  const content = <>
      {lead ? <p className="av-narrative__lead">{lead}</p> : null}
      {points.length ? <ul className="av-narrative__points">{points.map((p, i) => <li key={i}>{p}</li>)}</ul> : null}
      {follow ? <button type="button" className="av-narrative__follow" disabled={disabled}
        onClick={(e) => { e.stopPropagation(); onPick(follow); }}><Icon name="arrow" small />{follow}</button> : null}
  </>;
  if (compact) return <>
    <GroundingWarning grounding={grounding} />
    <details className="av-result-card">
      <summary>{t("模型解读")}</summary>
      <div className="av-result-card__body">{content}</div>
    </details>
  </>;
  return (
    <section className="av-narrative" aria-label={t("模型解读")}>
      <div className="av-narrative__hd"><Icon name="analysis" small />{t("模型解读")}
        <Hint text={t("模型基于上面的结果与要点所写，只引用其中的数值；原因需要进一步拆解确认")} />
        <GroundingWarning grounding={grounding} /></div>
      {content}
    </section>
  );
}
