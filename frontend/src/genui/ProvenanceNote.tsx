// Server-projected provenance footer for every governed data component in avelis:ui:v2.
// Never trusts model-authored citations — reads strictly from updateDataModel.provenance[componentId].

import { Badge, SourceChip } from "../ui";
import { t } from "../i18n";
import { columnLabel, type AskResult } from "../pages/ask/presentation";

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

const TECHNICAL_DIMENSIONS = new Set(["rows", "row_count", "_rows"]);

const RAW_DIMENSION_LABELS: Record<string, () => string> = {
  region: () => t("区域"),
  status: () => t("状态"),
  category: () => t("类目"),
  channel: () => t("渠道"),
  city: () => t("城市"),
  order_date: () => t("日期"),
  stat_date: () => t("日期"),
};

export function isTechnicalDimension(raw: string | null | undefined): boolean {
  if (!raw) return true;
  return TECHNICAL_DIMENSIONS.has(raw.trim().toLowerCase());
}

export function formatDimensionName(col: string, label?: string | null): string | null {
  if (isTechnicalDimension(col) || (label && isTechnicalDimension(label))) return null;
  const trimmedLabel = label?.trim();
  if (trimmedLabel) {
    const mappedLabel = RAW_DIMENSION_LABELS[trimmedLabel.toLowerCase()];
    if (mappedLabel) return mappedLabel();
    return trimmedLabel;
  }
  const trimmedCol = col.trim();
  if (!trimmedCol) return null;
  const mappedCol = RAW_DIMENSION_LABELS[trimmedCol.toLowerCase()];
  return mappedCol ? mappedCol() : trimmedCol;
}

export function formatDatasetTitle(
  raw: string | null | undefined,
  result?: AskResult,
  options?: { stripDateRange?: boolean },
): string {
  if (!raw) return "";
  let text = options?.stripDateRange
    ? raw
        .replace(/\s*\d{4}-\d{2}-\d{2}\s*[~–-]\s*\d{4}-\d{2}-\d{2}/g, "")
        .replace(/\s*对比\s*$/g, "")
    : raw.replace(/(\d{4}-\d{2}-\d{2})\s*[~–-]\s*\1/g, "$1");

  const knownDimLabels = new Set<string>();

  // 将标题中裸露的英文维度列名（如“按region”/“按 region·status”）替换为已本地化的维度名
  if (result?.column_roles) {
    for (const [col, meta] of Object.entries(result.column_roles)) {
      if (!meta || (meta.role !== "dimension" && meta.role !== "time")) continue;
      if (isTechnicalDimension(col)) continue;
      const roleLabel = columnLabel(result, col);
      const localized = formatDimensionName(col, roleLabel) ?? roleLabel;
      if (localized) knownDimLabels.add(localized);
      if (!localized || localized === col) continue;
      const escaped = col.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      text = text.replace(new RegExp(`(按\\s*(?:[^，,;；（）()\\s]*?[·、/])?)${escaped}(?![A-Za-z0-9_])`, "gi"), `$1${localized}`);
    }
  }

  for (const [col, getLabel] of Object.entries(RAW_DIMENSION_LABELS)) {
    const localized = getLabel();
    knownDimLabels.add(localized);
    const escaped = col.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    text = text.replace(new RegExp(`(按\\s*(?:[^，,;；（）()\\s]*?[·、/])?)${escaped}(?![A-Za-z0-9_])`, "gi"), `$1${localized}`);
  }

  // 过滤技术性伪维度（如 rows）
  text = text.replace(/\s*按\s*(?:rows|row_count|_rows)(?![A-Za-z0-9_])/gi, "");

  // 规范“按”字前后空格
  const sortedLabels = [...knownDimLabels].sort((a, b) => b.length - a.length);
  if (sortedLabels.length > 0) {
    const alt = sortedLabels.map((s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|");
    text = text.replace(
      new RegExp(`([^\\s（(【\\[])?按\\s*(${alt})`, "g"),
      (_m, pre: string | undefined, dim: string) => (pre ? `${pre} 按 ${dim}` : `按 ${dim}`),
    );
  }
  text = text.replace(
    /([^\s（(【\[])?按([A-Za-z][A-Za-z0-9_]*)/g,
    (_m, pre: string | undefined, dim: string) => (pre ? `${pre} 按 ${dim}` : `按 ${dim}`),
  );

  // 去重重复的“按 区域 占比 按 区域”或重复的“按 <维度>”
  text = text.replace(/(按\s+([^\s·，,；;（()）]+))(\s*占比)\s*按\s+\2(?![\u4e00-\u9fffA-Za-z0-9_])/g, "$1$3");
  const seenByDim = new Set<string>();
  text = text.replace(/\s*按\s+([^\s·，,；;（()）]+)/g, (match, dim: string) => {
    const key = dim.toLowerCase();
    if (seenByDim.has(key)) return "";
    seenByDim.add(key);
    return match;
  });

  text = text.replace(/\s{2,}/g, " ").trim();
  return text || raw.trim();
}

function formatProvenanceTitle(raw: string | null | undefined, result?: AskResult): string | undefined {
  if (!raw) return undefined;
  return formatDatasetTitle(raw, result);
}

export function ProvenanceNote({
  provenance,
  result,
  onOpenDataset,
}: {
  provenance?: ProvenanceBinding | null;
  result?: AskResult;
  onOpenDataset?: (ref: string) => void;
}) {
  if (!provenance) return null;
  const ref = provenance.dataset_ref;
  const seq = /^D([1-9]\d*)$/.exec(ref)?.[1];
  const win = provenance.window ?? {};
  const start = win.start ?? win.start_date;
  const end = win.end ?? win.end_date;
  const timeRange = start && end ? (start === end ? start : `${start} ~ ${end}`) : start || end || undefined;
  const versionCount = provenance.metric_version_ids?.length ?? 0;
  const label = formatProvenanceTitle(provenance.title, result) ?? ref;

  return (
    <div className="av-genui-provenance text-caption" data-provenance-ref={ref}>
      {seq ? (
        <SourceChip
          index={Number(seq)}
          label={label}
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
