import { Icon } from "../../components/ui";
import { t } from "../../i18n";
import { Badge, Button, Select } from "../../ui";
import "./SelectionActions.css";

export type DrillGrain = "day" | "week" | "month";

type SelectionActionsProps = {
  dimension: string;
  value: string;
  extraMembers?: string[];
  scope?: string;
  denominator?: string;
  grain?: DrillGrain;
  onGrainChange?: (grain: DrillGrain) => void;
  drillDimensions?: { value: string; label: string }[];
  onDrillDimension?: (dimension: string) => void;
  onTrend: () => void;
  onCompare?: () => void;
  onQuoteToFollowup?: () => void;
  quoted?: boolean;
  onEvidence: () => void;
  onClear: () => void;
  pending?: boolean;
};

export function SelectionActions({
  dimension,
  value,
  extraMembers,
  scope,
  denominator,
  grain = "day",
  onGrainChange,
  drillDimensions,
  onDrillDimension,
  onTrend,
  onCompare,
  onQuoteToFollowup,
  quoted = false,
  onEvidence,
  onClear,
  pending = false,
}: SelectionActionsProps) {
  const allMembers = extraMembers?.length ? [value, ...extraMembers.filter((m) => m !== value)] : [value];
  const grainLabel = grain === "week" ? t("按周趋势") : grain === "month" ? t("按月趋势") : t("按日趋势");

  return (
    <div
      className="av-selection-actions"
      role="group"
      aria-label={t("选中维度")}
      onKeyDown={(event) => {
        if (event.key !== "Escape" || event.defaultPrevented || event.nativeEvent.isComposing) return;
        event.preventDefault();
        event.stopPropagation();
        onClear();
      }}
    >
      <dl className="av-selection-actions__details" aria-live="polite" aria-atomic="true">
        <div>
          <dt>{dimension}</dt>
          <dd className="flex flex-wrap items-center gap-1.5">
            <strong>{allMembers.join("、")}</strong>
            {allMembers.length > 1 ? (
              <Badge tone="accent" variant="soft" size="sm" numeric>
                {allMembers.length}
              </Badge>
            ) : null}
          </dd>
        </div>
        <div>
          <dt>{t("范围")}</dt>
          <dd>{scope?.trim() || t("未知")}</dd>
        </div>
        {denominator !== undefined ? (
          <div>
            <dt>{t("分母")}</dt>
            <dd>{denominator?.trim() || t("未知")}</dd>
          </div>
        ) : null}
      </dl>

      <div className="av-selection-actions__buttons">
        {onGrainChange ? (
          <Select
            size="sm"
            value={grain}
            onValueChange={(v) => onGrainChange(v as DrillGrain)}
            options={[
              { value: "day", label: t("按日") },
              { value: "week", label: t("按周") },
              { value: "month", label: t("按月") },
            ]}
          />
        ) : null}

        {allMembers.length > 1 && onCompare ? (
          <Button size="sm" variant="secondary" loading={pending} onClick={onCompare}>
            <Icon name="analysis" small />
            {t("成员对比")}
          </Button>
        ) : (
          <Button size="sm" variant="secondary" loading={pending} onClick={onTrend}>
            <Icon name="analysis" small />
            {grainLabel}
          </Button>
        )}

        {drillDimensions?.length && onDrillDimension ? (
          <Select
            size="sm"
            value={undefined}
            placeholder={t("继续下钻…")}
            onValueChange={(dim) => {
              if (dim) onDrillDimension(dim);
            }}
            options={drillDimensions}
          />
        ) : null}

        {onQuoteToFollowup ? (
          <Button size="sm" variant={quoted ? "primary" : "secondary"} onClick={onQuoteToFollowup}>
            <Icon name="ask" small />
            {quoted ? t("已引用") : t("引用到追问")}
          </Button>
        ) : null}

        <Button size="sm" variant="secondary" onClick={onEvidence}>
          <Icon name="audit" small />
          {t("依据")}
        </Button>
        <Button size="sm" variant="ghost" aria-keyshortcuts="Escape" onClick={onClear}>
          <Icon name="close" small />
          {t("清除")}
        </Button>
      </div>
      <span className="av-sr" role="status">
        {pending ? t("处理中…") : ""}
      </span>
    </div>
  );
}
