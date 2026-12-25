import { Select } from "../../ui";
import { t } from "../../i18n";
import type { DashboardCard } from "./dashboardApi";

const NO_LINK = "__none__";

export function LinkTargets({ card, cards, onChange }: {
  card: DashboardCard;
  cards: DashboardCard[];
  onChange: (patch: Partial<DashboardCard>) => void;
}) {
  if (card.access === "forbidden" || card.source?.type === "explore" || card.presentation?.components.includes("text")) return null;

  const customComparison = card.intent?.compare === "custom";
  const dateLinkable = card.date_linkable === true && !customComparison;
  const dateReasonId = `dashboard-date-link-reason-${card.id}`;
  const availableCards = cards.filter(target => target.id !== card.id && target.access !== "forbidden");
  const dimensions = Object.entries(card.presentation?.components.includes("kpi") ? {} : card.link_candidates ?? {})
    .map(([key, ids]) => ({ key, targets: availableCards.filter(target => ids.includes(target.id)) }))
    .filter(({ targets }) => targets.length > 0);
  const dimension = dimensions.find(({ key }) => key === card.link_dimension);
  const selectedIds = dimension?.targets.filter(target => card.link_targets?.includes(target.id)).map(target => target.id) ?? [];

  return <>
    {dateLinkable || customComparison ? <div className="av-field">
      <label className="av-check">
        <input type="checkbox" data-testid="dashboard-date-linked" checked={dateLinkable && card.date_linked === true}
          disabled={!dateLinkable} aria-describedby={customComparison ? dateReasonId : undefined}
          onChange={event => onChange({ date_linked: event.target.checked })} />
        <span>{t("响应看板日期")}</span>
      </label>
      {customComparison ? <p id={dateReasonId} className="av-caption">{t("使用自定义对比期的卡片无法响应看板日期。")}</p> : null}
    </div> : null}
    {dimensions.length > 0 ? <div className="av-field">
      <span className="av-label">{t("联动维度")}</span>
      <Select
        fullWidth
        aria-label={t("联动维度")}
        value={dimension?.key ?? NO_LINK}
        onValueChange={(key) => onChange({ link_dimension: key === NO_LINK ? null : key, link_targets: [] })}
        options={[
          { value: NO_LINK, label: t("不联动") },
          ...dimensions.map(({ key }) => ({ value: key, label: key })),
        ]}
      />
    </div> : null}
    {dimension ? <div className="av-field" role="group" aria-label={t("联动目标")}>
      <span className="av-label">{t("联动目标")}</span>
      {dimension.targets.map(target => <label className="av-check" key={target.id}>
        <input type="checkbox" data-testid={`dashboard-link-target-${target.id}`} checked={selectedIds.includes(target.id)}
          onChange={event => onChange({
            link_targets: event.target.checked ? [...selectedIds, target.id] : selectedIds.filter(id => id !== target.id),
          })} />
        <span className="av-dash-link-target__title">{target.title}</span>
      </label>)}
    </div> : null}
  </>;
}
