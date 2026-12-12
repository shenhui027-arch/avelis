import { Icon } from "../../components/ui";
import { t } from "../../i18n";
import "./SelectionActions.css";

type SelectionActionsProps = {
  dimension: string;
  value: string;
  scope?: string;
  denominator?: string;
  onTrend: () => void;
  onEvidence: () => void;
  onClear: () => void;
  pending?: boolean;
};

export function SelectionActions({
  dimension, value, scope, denominator, onTrend, onEvidence, onClear, pending = false,
}: SelectionActionsProps) {
  return (
    <div className="av-selection-actions" role="group" aria-label={t("选中维度")} onKeyDown={(event) => {
      if (event.key !== "Escape" || event.defaultPrevented || event.nativeEvent.isComposing) return;
      event.preventDefault();
      event.stopPropagation();
      onClear();
    }}>
      <dl className="av-selection-actions__details" aria-live="polite" aria-atomic="true">
        <div>
          <dt>{dimension}</dt>
          <dd><strong>{value}</strong></dd>
        </div>
        <div>
          <dt>{t("范围")}</dt>
          <dd>{scope?.trim() || t("未知")}</dd>
        </div>
        {denominator !== undefined ? <div>
          <dt>{t("分母")}</dt>
          <dd>{denominator?.trim() || t("未知")}</dd>
        </div> : null}
      </dl>
      <div className="av-selection-actions__buttons">
        <button type="button" className="av-btn av-btn--secondary" aria-disabled={pending || undefined}
          aria-busy={pending || undefined} onClick={() => { if (!pending) onTrend(); }}>
          {pending ? <span className="av-spinner" aria-hidden="true" /> : <Icon name="analysis" />}
          {t("按日趋势")}
        </button>
        <button type="button" className="av-btn av-btn--secondary" onClick={onEvidence}>
          <Icon name="audit" />{t("依据")}
        </button>
        <button type="button" className="av-btn av-btn--ghost" aria-keyshortcuts="Escape" onClick={onClear}>
          <Icon name="close" />{t("清除")}
        </button>
      </div>
      <span className="av-sr" role="status">{pending ? t("处理中…") : ""}</span>
    </div>
  );
}
