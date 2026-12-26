import type { Schemas } from "../api/client";
import { t } from "../i18n";
import { Tooltip, cn } from "../ui";
import { Icon } from "./Icon";

export type ExamplePrompt = Pick<Schemas["ExampleQuestionOut"], "text" | "presentation">;

function PromptSummary({ summary }: { summary: Schemas["ExamplePresentation"] }) {
  const kind = {
    ranking: { label: t("排名"), icon: "chart" },
    period_change: { label: t("环比变化"), icon: "trendUp" },
    attribution: { label: t("归因"), icon: "branch" },
    relationship: { label: t("指标关系"), icon: "scatter" },
  }[summary.kind];
  const dimension = summary.dimension && (summary.dimension_is_code
    ? t("维度代码 {{code}}", { code: summary.dimension })
    : t("按{{dimension}}", { dimension: summary.dimension }));
  return (
    <span className="flex min-w-0 flex-1 flex-col gap-1 self-stretch">
      <span className="mb-auto inline-flex flex-wrap items-center gap-x-1.5 gap-y-1">
        <span className="inline-flex items-center gap-1 text-body-compact-strong text-accent-text">
          <Icon name={kind.icon} small />{kind.label}
        </span>
        {dimension && <span className="text-caption text-fg-secondary [overflow-wrap:anywhere]">{dimension}</span>}
      </span>
      <span className="line-clamp-2 text-body-compact-strong text-fg [overflow-wrap:anywhere]">
        {summary.metric}{summary.related_metric && " × " + summary.related_metric}
      </span>
      <span className="text-caption tabular-nums text-fg-tertiary">{summary.period}</span>
    </span>
  );
}

/** 生成的示例使用服务端同源摘要。自定义问题按原文展示，点击始终使用完整提问。 */
export function ExamplePrompts({ examples, variant, onPick }: {
  examples: ExamplePrompt[];
  variant: "page" | "panel" | "inline";
  onPick: (q: string) => void;
}) {
  if (!examples.length) return null;
  const columns = variant === "panel" || examples.length === 1 ? "grid-cols-1"
    : examples.length === 3 ? "grid-cols-1 tablet:grid-cols-3" : "grid-cols-1 tablet:grid-cols-2";

  return (
    <div className={cn("grid w-full gap-2", columns)} role="group" aria-label={t("问题示例")}>
      {examples.map(({ text, presentation }) => (
        <Tooltip key={text} content={text}>
          <button
            type="button"
            aria-label={text}
            onClick={() => onPick(text)}
            className="avu-reset group flex min-w-0 cursor-pointer items-start gap-2 rounded-lg border border-line-subtle bg-surface px-3 py-2.5 text-left text-body-compact text-fg-secondary transition-colors hover:border-line-strong hover:bg-raised hover:text-fg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus"
          >
            {presentation ? <PromptSummary summary={presentation} /> : (
              <>
                <Icon name="ask" small className="mt-0.5 shrink-0 text-fg-tertiary group-hover:text-accent-text" />
                <span className="line-clamp-3 min-w-0 flex-1 [overflow-wrap:anywhere]">{text}</span>
              </>
            )}
          </button>
        </Tooltip>
      ))}
    </div>
  );
}
