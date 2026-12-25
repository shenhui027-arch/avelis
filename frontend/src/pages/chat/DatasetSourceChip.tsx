// Avelis 一等公民溯源角标（D1/D2…）：
// 封装 ui/SourceChip，接入双向悬停高亮（evidenceHighlight）、点击定位闪烁右侧证据栏、以及 HoverCard 内“引用到追问”。
import type { MouseEvent } from "react";

import { Icon } from "../../components/Icon";
import { formatDatasetTitle, useCrossHighlight, useGenUiSelection } from "../../genui";
import { t } from "../../i18n";
import { Badge, Button, SourceChip } from "../../ui";
import type { AskResult } from "../ask/presentation";
import type { ChatRun } from "./chatApi";
import { evidenceHighlight, useEvidenceHighlight } from "./evidenceHighlight";

type Dataset = NonNullable<ChatRun["datasets"]>[number];

const KIND_BADGE: Record<string, { label: string; tone: "ok" | "accent" | "warn" }> = {
  governed: { label: t("受治理"), tone: "ok" },
  calc: { label: t("计算"), tone: "accent" },
  context: { label: t("上下文"), tone: "accent" },
  explore: { label: t("探索"), tone: "warn" },
  ungoverned: { label: t("未治理"), tone: "warn" },
};

export interface DatasetSourceChipProps {
  runId: string;
  refId: string;
  dataset?: Dataset;
  turnIndex?: number;
  size?: "sm" | "md";
  showLabel?: boolean;
  onFocusDataset?: (refId: string) => void;
}

export function DatasetSourceChip({
  runId,
  refId,
  dataset,
  turnIndex,
  size = "sm",
  showLabel = false,
  onFocusDataset,
}: DatasetSourceChipProps) {
  const { hovered, flash } = useEvidenceHighlight();
  const selection = useGenUiSelection();
  const cross = useCrossHighlight();

  const isActive =
    (hovered?.runId === runId && hovered.ref === refId) ||
    (flash?.runId === runId && flash.ref === refId) ||
    cross.matchesDataset(refId);

  const kindInfo = dataset ? KIND_BADGE[dataset.kind] ?? { label: dataset.kind, tone: "accent" as const } : undefined;
  const win = (dataset as { window?: { start?: string; end?: string } | null } | undefined)?.window;
  const timeRange = win?.start && win?.end ? `${win.start} ~ ${win.end}` : undefined;
  const sqlFirstLine = dataset?.sql?.trim().split("\n")[0]?.slice(0, 96);

  const displayTitle = dataset
    ? formatDatasetTitle(dataset.title, dataset as unknown as AskResult, { stripDateRange: true })
    : undefined;

  const handleClick = (e: MouseEvent<HTMLButtonElement>) => {
    e.stopPropagation();
    evidenceHighlight.focusDataset(runId, refId);
    onFocusDataset?.(refId);
  };

  const handleAttach = (e: MouseEvent<HTMLButtonElement>) => {
    e.stopPropagation();
    const prefix = turnIndex && turnIndex > 1 ? `#${turnIndex}·${refId}` : refId;
    selection.addSelection({
      id: `dataset:${runId}:${refId}`,
      run_id: runId,
      dataset_ref: refId,
      kind: "dataset",
      label: displayTitle ? `${prefix} ${displayTitle}` : prefix,
      detail: dataset ? t("{{count}} 行", { count: dataset.row_count }) : undefined,
    });
  };

  return (
    <SourceChip
      index={refId}
      size={size}
      active={isActive}
      label={showLabel ? displayTitle : undefined}
      dataset={displayTitle ?? refId}
      definition={
        kindInfo ? (
          <span className="inline-flex items-center gap-1.5">
            <Badge tone={kindInfo.tone} size="sm">{kindInfo.label}</Badge>
            {dataset ? <span className="tabular-nums text-fg-secondary">{t("{{count}} 行", { count: dataset.row_count })}</span> : null}
          </span>
        ) : undefined
      }
      timeRange={timeRange}
      details={
        sqlFirstLine
          ? [{ label: "SQL", value: <code className="font-code text-mono-micro text-fg-secondary">{sqlFirstLine}</code> }]
          : undefined
      }
      footer={
        <div className="flex items-center justify-between gap-2">
          <Button size="xs" variant="ghost" onClick={handleClick}>
            <Icon name="inspect" small />
            {t("在证据栏查看")}
          </Button>
          {selection.enabled ? (
            <Button size="xs" variant="secondary" onClick={handleAttach}>
              <Icon name="source" small />
              {t("引用到追问")}
            </Button>
          ) : null}
        </div>
      }
      onClick={handleClick}
      onMouseEnter={() => {
        evidenceHighlight.hover(runId, refId);
        cross.setActiveDataset(refId);
      }}
      onMouseLeave={() => {
        evidenceHighlight.hover(runId, null);
        cross.setActiveDataset(null);
      }}
      onFocus={() => {
        evidenceHighlight.hover(runId, refId);
        cross.setActiveDataset(refId);
      }}
      onBlur={() => {
        evidenceHighlight.hover(runId, null);
        cross.setActiveDataset(null);
      }}
    />
  );
}
