// Streaming skeleton placeholder & graceful fallback for `avelis:ui:v2` surfaces.
// Mirrors Picus `A2uiPlaceholder.tsx` with Avelis design-system tokens and reduced-motion compliance.

import { Icon } from "../components/Icon";
import { t } from "../i18n";
import { Badge, Button, Skeleton } from "../ui";

const CHART_BAR_HEIGHTS = [38, 62, 48, 84, 56, 72] as const;

function shapeLabel(shape: string): string {
  switch (shape) {
    case "Chart":
      return t("正在绘制图表…");
    case "DataTable":
    case "OperationView":
      return t("正在整理数据表…");
    case "WhatIfSimulator":
      return t("正在构建敏感性推演…");
    case "StatGrid":
    case "KpiStrip":
      return t("正在汇总关键指标…");
    case "BarList":
    case "ProgressList":
    case "AttributionCard":
      return t("正在计算排行与归因…");
    case "Timeline":
      return t("正在整理时间线…");
    case "CompareMatrix":
      return t("正在生成对比矩阵…");
    default:
      return t("正在生成界面…");
  }
}

function SkeletonBody({ shape }: { shape: string }) {
  if (shape === "Chart") {
    return (
      <div aria-hidden className="flex flex-col gap-2">
        <div className="flex items-center justify-between gap-2">
          <Skeleton variant="text" width={120} height={12} />
          <div className="flex items-center gap-1.5">
            <Skeleton variant="text" width={40} height={10} />
            <Skeleton variant="text" width={40} height={10} />
          </div>
        </div>
        <div className="av-genui-placeholder__bars">
          {CHART_BAR_HEIGHTS.map((pct, i) => (
            <span key={i} className="avu-skeleton av-genui-placeholder__bar" style={{ height: `${pct}%` }} />
          ))}
        </div>
      </div>
    );
  }

  if (shape === "WhatIfSimulator") {
    return (
      <div aria-hidden className="av-genui-whatif__grid">
        <div className="flex flex-col gap-3">
          {[0, 1, 2].map((i) => (
            <div key={i} className="flex flex-col gap-1.5">
              <div className="flex items-center justify-between gap-2">
                <Skeleton variant="text" width={`${54 - i * 8}%`} height={11} />
                <Skeleton variant="text" width={44} height={11} />
              </div>
              <Skeleton variant="block" height={6} />
            </div>
          ))}
        </div>
        <div className="av-genui-grid" data-cols="2">
          {[0, 1].map((i) => (
            <div key={i} className="av-genui-whatif__metric">
              <Skeleton variant="text" width={64} height={11} />
              <Skeleton variant="text" width={88} height={22} />
              <Skeleton variant="block" height={6} />
            </div>
          ))}
        </div>
      </div>
    );
  }

  if (shape === "KpiStrip" || shape === "StatGrid") {
    return (
      <div aria-hidden className="av-genui-grid" data-cols="3">
        {[0, 1, 2].map((i) => (
          <div key={i} className="av-genui-stat">
            <Skeleton variant="text" width={68} height={11} />
            <Skeleton variant="text" width={96} height={24} />
          </div>
        ))}
      </div>
    );
  }

  if (
    shape === "DataTable" ||
    shape === "OperationView" ||
    shape === "BarList" ||
    shape === "ProgressList" ||
    shape === "KeyValue" ||
    shape === "Timeline" ||
    shape === "CompareMatrix"
  ) {
    return (
      <div aria-hidden className="flex flex-col gap-2">
        <div className="grid grid-cols-3 gap-2 pb-1">
          <Skeleton variant="text" width="70%" height={11} />
          <Skeleton variant="text" width="55%" height={11} />
          <Skeleton variant="text" width="45%" height={11} />
        </div>
        {[0, 1, 2].map((i) => (
          <div key={i} className="grid grid-cols-3 items-center gap-2">
            <Skeleton variant="text" width={`${84 - i * 10}%`} height={14} />
            <Skeleton variant="text" width="65%" height={13} />
            <Skeleton variant="text" width="50%" height={14} />
          </div>
        ))}
      </div>
    );
  }

  return (
    <div aria-hidden className="flex flex-col gap-2">
      <Skeleton variant="text" width="40%" height={14} />
      <Skeleton variant="text" width="80%" height={12} />
      <Skeleton variant="text" width="60%" height={12} />
    </div>
  );
}

/** Shape-aware streaming skeleton placeholder shown while `show_ui` is arriving. */
export function A2uiPlaceholder({ shape = "", label }: { shape?: string; label?: string }) {
  const statusLabel = label ?? shapeLabel(shape);
  return (
    <div
      role="status"
      aria-busy="true"
      data-draft-shape={shape || undefined}
      className="av-genui-card av-genui-placeholder"
    >
      <div className="flex items-center gap-2">
        <Badge tone="accent" variant="soft" size="sm" dot>
          {statusLabel}
        </Badge>
      </div>
      <SkeletonBody shape={shape} />
    </div>
  );
}

/** Graceful degraded fallback card when a surface payload cannot be rendered. */
export function A2uiFallback({ message, onRetry }: { message?: string; onRetry?: () => void }) {
  return (
    <div className="av-genui-card" role="status">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="inline-flex items-center gap-1.5 text-caption text-fg-secondary">
          <Icon name="alert" small />
          {message ?? t("界面内容无法完整渲染")}
        </span>
        {onRetry ? (
          <Button size="xs" variant="ghost" onClick={onRetry}>
            <Icon name="refresh" small />
            {t("重试")}
          </Button>
        ) : null}
      </div>
    </div>
  );
}
