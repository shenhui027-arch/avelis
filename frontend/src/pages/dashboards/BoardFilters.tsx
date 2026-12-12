import { useEffect, useState } from "react";

import { DateInput } from "../../components/controls";
import { Pill } from "../../components/ui";
import { currentLanguage, t } from "../../i18n";
import "../../styles/board-filters.css";

type DateRange = { start_date: string; end_date: string };
type Member = { dimension: string; value: string; source: string; targets: string[] };

const cardList = new Intl.ListFormat(currentLanguage());

export function BoardFilters({ dateTargets, range, onRange, member, onClearMember, onClear }: {
  dateTargets: string[];
  range: DateRange | null;
  onRange: (next: DateRange | null) => void;
  member: Member | null;
  onClearMember: () => void;
  onClear: () => void;
}) {
  const appliedStart = range?.start_date ?? "";
  const appliedEnd = range?.end_date ?? "";
  const [start, setStart] = useState(appliedStart);
  const [end, setEnd] = useState(appliedEnd);
  const hasDateTargets = dateTargets.length > 0;

  useEffect(() => {
    setStart(hasDateTargets ? appliedStart : "");
    setEnd(hasDateTargets ? appliedEnd : "");
  }, [appliedStart, appliedEnd, hasDateTargets]);

  if (!hasDateTargets && !member) return null;

  const dirty = start !== appliedStart || end !== appliedEnd;
  const reversed = Boolean(start && end && start > end);
  const canApply = dirty && Boolean(start && end) && !reversed;
  const hasDates = hasDateTargets && Boolean(range || start || end);
  const clearDraft = () => {
    setStart("");
    setEnd("");
  };

  return (
    <section className="av-board-filters" aria-label={t("看板筛选")} data-testid="board-filters">
      <div className="av-board-filters__groups">
        {hasDateTargets ? (
          <div className="av-board-filters__group">
            <div className="av-board-filters__row">
              <div className="av-board-filters__dates" role="group" aria-label={t("日期")}>
                <DateInput label={t("开始日期")} placeholder={t("开始日期")} value={start} onChange={setStart} invalid={reversed} />
                <DateInput label={t("结束日期")} placeholder={t("结束日期")} value={end} onChange={setEnd} invalid={reversed} />
              </div>
              <div className="av-board-filters__row">
                <button type="button" className="av-btn av-btn--secondary av-btn--sm" data-testid="board-apply-date"
                  disabled={!canApply} onClick={() => onRange({ start_date: start, end_date: end })}>
                  {t("应用日期")}
                </button>
                <button type="button" className="av-btn av-btn--ghost av-btn--sm" data-testid="board-clear-date" disabled={!hasDates}
                  onClick={() => { clearDraft(); if (range) onRange(null); }}>
                  {t("清除日期")}
                </button>
              </div>
            </div>
            {reversed ? <p className="av-caption av-board-filters__error" role="alert">{t("开始日期不能晚于结束日期")}</p> : null}
            {range && dirty ? <p className="av-caption">{t("已应用日期 {{start}} 至 {{end}}", { start: appliedStart, end: appliedEnd })}</p> : null}
            <p className="av-caption">{t("日期作用于 {{cards}}", { cards: cardList.format(dateTargets) })}</p>
          </div>
        ) : null}
        {member ? (
          <div className="av-board-filters__group" data-testid="board-member-filter">
            <div className="av-board-filters__row">
              <Pill tone="info">{member.dimension} <strong>{member.value}</strong></Pill>
              <span className="av-caption">{t("选自 {{source}}", { source: member.source })}</span>
              <button type="button" className="av-btn av-btn--ghost av-btn--sm" data-testid="board-clear-member" onClick={onClearMember}>
                {t("清除选择")}
              </button>
            </div>
            {member.targets.length > 0 ? <p className="av-caption">{t("选择作用于 {{cards}}", { cards: cardList.format(member.targets) })}</p> : null}
          </div>
        ) : null}
      </div>
      <button type="button" className="av-btn av-btn--ghost av-btn--sm" data-testid="board-clear-filters"
        disabled={!hasDates && !member} onClick={() => { clearDraft(); onClear(); }}>
        {t("清除筛选")}
      </button>
    </section>
  );
}
