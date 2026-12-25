import { currentLanguage, t } from "../../i18n";
import { Badge, Button, DateRange, Tooltip, type DateRangeValue } from "../../ui";
import "../../styles/board-filters.css";

type DateRangeFilter = { start_date: string; end_date: string };
type Member = { dimension: string; value: string; source: string; targets: string[] };

const cardList = new Intl.ListFormat(currentLanguage());

export function BoardFilters({ dateTargets, range, onRange, member, onClearMember, onClear }: {
  dateTargets: string[];
  range: DateRangeFilter | null;
  onRange: (next: DateRangeFilter | null) => void;
  member: Member | null;
  onClearMember: () => void;
  onClear: () => void;
}) {
  const hasDateTargets = dateTargets.length > 0;
  if (!hasDateTargets && !member) return null;

  const value: DateRangeValue | null = range
    ? { from: range.start_date, to: range.end_date }
    : null;

  const handleRangeChange = (next: DateRangeValue | null) => {
    if (!next?.from || !next?.to) {
      onRange(null);
      return;
    }
    onRange({ start_date: next.from, end_date: next.to });
  };

  const dateTargetsText = hasDateTargets ? cardList.format(dateTargets) : "";
  const memberTargetsText = member?.targets.length ? cardList.format(member.targets) : "";
  const hasAny = Boolean(range || member);

  return (
    <section
      className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-line-subtle bg-surface px-3 py-2"
      aria-label={t("看板筛选")}
      data-testid="board-filters"
    >
      <div className="flex flex-wrap items-center gap-3">
        {hasDateTargets ? (
          <div className="flex flex-wrap items-center gap-2" data-testid="board-date-range">
            <DateRange
              value={value}
              onChange={handleRangeChange}
              size="sm"
              clearable
              aria-label={t("日期")}
              placeholder={t("选择日期范围")}
            />
            <Tooltip content={t("日期作用于 {{cards}}", { cards: dateTargetsText })}>
              <Badge tone="neutral" variant="soft" size="sm" numeric>
                {t("作用于 {{count}} 张卡", { count: dateTargets.length })}
              </Badge>
            </Tooltip>
          </div>
        ) : null}

        {member ? (
          <div className="flex flex-wrap items-center gap-2 border-l border-line-subtle pl-3" data-testid="board-member-filter">
            <Badge tone="accent" variant="soft" size="sm">
              {member.dimension}: <strong>{member.value}</strong>
            </Badge>
            <Tooltip content={memberTargetsText ? t("选自 {{source}} · 作用于 {{cards}}", { source: member.source, cards: memberTargetsText }) : t("选自 {{source}}", { source: member.source })}>
              <Badge tone="neutral" variant="outline" size="sm">
                {t("联动 {{count}} 张卡", { count: member.targets.length })}
              </Badge>
            </Tooltip>
            <Button
              variant="ghost"
              size="xs"
              data-testid="board-clear-member"
              onClick={onClearMember}
            >
              {t("清除选择")}
            </Button>
          </div>
        ) : null}
      </div>

      <Button
        variant="ghost"
        size="xs"
        data-testid="board-clear-filters"
        disabled={!hasAny}
        onClick={onClear}
      >
        {t("清除筛选")}
      </Button>
    </section>
  );
}
