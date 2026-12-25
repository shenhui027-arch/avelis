// Server-projected provenance footer for every governed data component in avelis:ui:v2.
// Never trusts model-authored citations — reads strictly from updateDataModel.provenance[componentId].

import { Badge, SourceChip } from "../ui";
import { t } from "../i18n";

export interface ProvenanceBinding {
  dataset_ref: string;
  metric_version_ids?: string[];
  kind: string;
  truncated?: boolean;
  denominator_ok?: boolean;
  row_count?: number;
  title?: string | null;
  window?: { start?: string; end?: string; start_date?: string; end_date?: string };
}

const KIND_TONE: Record<string, "ok" | "warn" | "neutral" | "accent"> = {
  governed: "ok",
  calc: "accent",
  context: "neutral",
  explore: "warn",
  ungoverned: "warn",
};

function kindLabel(kind: string): string {
  switch (kind) {
    case "governed":
      return t("受治理");
    case "calc":
      return t("计算");
    case "context":
      return t("上下文");
    case "explore":
      return t("探索");
    default:
      return t("未治理");
  }
}

export function ProvenanceNote({
  provenance,
  onOpenDataset,
}: {
  provenance?: ProvenanceBinding | null;
  onOpenDataset?: (ref: string) => void;
}) {
  if (!provenance) return null;
  const ref = provenance.dataset_ref;
  const seq = /^D([1-9]\d*)$/.exec(ref)?.[1];
  const win = provenance.window ?? {};
  const start = win.start ?? win.start_date;
  const end = win.end ?? win.end_date;
  const timeRange = start && end ? `${start} ~ ${end}` : undefined;
  const versionCount = provenance.metric_version_ids?.length ?? 0;

  return (
    <div className="av-genui-provenance text-caption" data-provenance-ref={ref}>
      {seq ? (
        <SourceChip
          index={Number(seq)}
          label={provenance.title ?? ref}
          dataset={ref}
          timeRange={timeRange}
          definition={versionCount > 0 ? t("{{count}} 个口径版本", { count: versionCount }) : undefined}
          onClick={onOpenDataset ? () => onOpenDataset(ref) : undefined}
        />
      ) : (
        <Badge tone="neutral" variant="soft" size="sm">
          {ref}
        </Badge>
      )}
      <Badge tone={KIND_TONE[provenance.kind] ?? "neutral"} variant="soft" size="sm">
        {kindLabel(provenance.kind)}
      </Badge>
      {typeof provenance.row_count === "number" ? (
        <span className="tabular-nums">{t("共 {{count}} 行", { count: provenance.row_count })}</span>
      ) : null}
      {provenance.truncated ? (
        <Badge tone="warn" variant="soft" size="sm">
          {t("部分结果")}
        </Badge>
      ) : null}
      {provenance.denominator_ok === false ? (
        <Badge tone="danger" variant="soft" size="sm">
          {t("分母未完整")}
        </Badge>
      ) : null}
    </div>
  );
}
