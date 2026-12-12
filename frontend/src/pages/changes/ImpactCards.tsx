import { useId } from "react";
import { Link } from "react-router";

import type { Schemas } from "../../api/client";
import { Count, Empty, Pill, Status } from "../../components/ui";
import { t } from "../../i18n";
import { CARD_STATE } from "./cardState";
import "./impactCards.css";

type CardImpact = Schemas["CardImpactOut"];
type DashboardImpact = { title: string; cards: Map<string, CardImpact[]> };

const PATH_ROLE: Record<CardImpact["paths"][number]["role"], string> = {
  value: t("取值"),
  filter: t("过滤"),
  join: t("关联"),
  unknown: t("未知用途"),
};

export function ImpactCards({ cards, onReview }: { cards: CardImpact[]; onReview: (id: string) => void }) {
  const headingId = useId();
  const dashboards = new Map<string, DashboardImpact>();
  let cardCount = 0;
  for (const impact of cards) {
    let dashboard = dashboards.get(impact.dashboard_id);
    if (!dashboard) {
      dashboard = { title: impact.dashboard_title, cards: new Map() };
      dashboards.set(impact.dashboard_id, dashboard);
    }
    const card = dashboard.cards.get(impact.card_id);
    if (card) {
      card.push(impact);
    } else {
      dashboard.cards.set(impact.card_id, [impact]);
      cardCount += 1;
    }
  }

  return (
    <section className="av-panel av-impact-cards" aria-labelledby={headingId}>
      <div className="av-panel__hd av-impact-cards__heading">
        <h2 id={headingId} className="av-panel__title">{t("受影响的看板卡片")} <Count n={cardCount} /></h2>
      </div>
      <p className="av-caption av-impact-cards__scope">{t("仅显示受治理的数据卡片。探索查询未纳入影响分析。")}</p>
      {cardCount ? [...dashboards].map(([dashboardId, dashboard]) => (
        <section key={dashboardId}>
          <h3 className="av-impact-cards__dashboard">{dashboard.title}</h3>
          <ul className="av-impact-cards__list">
            {[...dashboard.cards].map(([cardId, impacts]) => (
              <li className="av-impact-cards__card" key={cardId}>
                <h4 className="av-impact-cards__title">
                  <Link to={`/dashboards/${encodeURIComponent(dashboardId)}?card=${encodeURIComponent(cardId)}`}>
                    {impacts[0].card_title}
                  </Link>
                </h4>
                <ul className="av-impact-cards__list av-impact-cards__metrics">
                  {impacts.map((impact) => (
                    <ImpactMetric key={impact.metric_version_id} impact={impact} onReview={onReview} />
                  ))}
                </ul>
              </li>
            ))}
          </ul>
        </section>
      )) : <Empty compact text={t("没有可见的受影响卡片")} />}
    </section>
  );
}

function ImpactMetric({ impact, onReview }: { impact: CardImpact; onReview: (id: string) => void }) {
  const state = CARD_STATE[impact.state];
  const taskId = impact.task_id;
  return (
    <li className="av-impact-cards__metric">
      <div className="av-impact-cards__line">
        <div className="av-impact-cards__definition">
          <strong>{impact.metric_name}</strong>
          <span className="av-caption av-mono">
            {t("{{code}}：固定时 {{pinned}}，当前 {{current}}", {
              code: impact.metric_code,
              pinned: impact.pinned_no == null ? "—" : `v${impact.pinned_no}`,
              current: `v${impact.version_no}`,
            })}
          </span>
          <span className="av-caption">{t("负责人 {{name}}", { name: impact.owner_name })}</span>
        </div>
        <div className="av-impact-cards__actions">
          <Status value={impact.level} label={impact.level === "affected" ? t("受影响") : t("可能受影响")} />
          <Pill tone={state.tone}>{state.label}</Pill>
          {taskId ? <button type="button" className="av-btn av-btn--secondary av-btn--sm" onClick={() => onReview(taskId)}>
            {impact.state === "blocked" ? t("处理复核") : t("复核结论")}
          </button> : null}
        </div>
      </div>
      {impact.paths.length ? (
        <details className="av-disclosure av-impact-cards__evidence">
          <summary>{t("影响路径")}</summary>
          <ul className="av-impact-cards__list av-impact-cards__paths">
            {impact.paths.map(({ role, steps }, index) => (
              <li className="av-impact-cards__path" key={index}>
                <span className="av-tag">{PATH_ROLE[role]}</span>
                <span className="av-caption av-mono">{steps.join(" → ")}</span>
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </li>
  );
}
