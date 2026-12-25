import type { ReactNode } from "react";

import { ChartPanel, KpiCards } from "../../components/charts/ChartPanel";
import { MemberSelection, type OnSelectMember } from "../../components/charts/MemberSelection";
import { ResultTable } from "./AnswerPrimitives";
import AskSurface from "./AskSurface";
import { Ranking, RowComparison, type RankingDefaults, type CompareDefaults } from "./ResultExplorer";
import type { AskResult } from "./presentation";

/** Analysis results and dashboard cards bind the same catalog (v1 or v2) to the current reader's data. */
export default function DatasetSurface({
  result,
  title,
  surfaceId,
  messages,
  widgets,
  fallback,
  requiredComponent,
  chartView,
  fill = false,
  toolbar,
  dimensions,
  ranking,
  compare,
  editing,
  standalone,
  onSelectMember,
  datasets,
  datasetRef,
  runId,
  onOpenDataset,
  onActionResult,
}: {
  result: AskResult;
  title: string;
  surfaceId: string;
  messages: unknown[];
  widgets?: Record<string, ReactNode>;
  fallback?: ReactNode;
  requiredComponent?: string;
  chartView?: ReactNode;
  fill?: boolean;
  toolbar?: HTMLElement | null;
  dimensions?: string[];
  ranking?: RankingDefaults | null;
  compare?: CompareDefaults | null;
  editing?: boolean;
  standalone?: boolean;
  onSelectMember?: OnSelectMember;
  datasets?: Record<string, AskResult>;
  datasetRef?: string;
  runId?: string;
  onOpenDataset?: (ref: string) => void;
  onActionResult?: (result: unknown) => void;
}) {
  const groupBy = dimensions ?? (result.columns ?? []).filter(column =>
    ["dimension", "time"].includes(result.column_roles?.[column]?.role ?? ""));
  const table = <ResultTable result={result} dimensions={groupBy} />;
  const charts = result.charts ?? [];
  const kpi = charts.find(chart => chart.kind === "kpi");
  const datasetMap = datasets ?? (datasetRef ? { [datasetRef]: result } : { D1: result });

  const surface = <AskSurface
    surfaceId={surfaceId}
    messages={messages}
    requiredComponent={requiredComponent}
    fallback={fallback === undefined ? table : fallback}
    datasets={datasetMap}
    runId={runId}
    onOpenDataset={onOpenDataset}
    onActionResult={onActionResult}
    widgets={{
      DatasetTable: table, DatasetKpi: kpi ? <KpiCards kpis={kpi.kpis} /> : table,
      DatasetRanking: <Ranking key={JSON.stringify(ranking)} result={result} expanded defaults={ranking} editing={editing} standalone={standalone} />,
      DatasetCompare: <RowComparison key={JSON.stringify(compare)} result={result} expanded defaults={compare} editing={editing} standalone={standalone} />,
      ...widgets,
    }}
    renderChart={(kind, hasTable) => {
      if (!kind && chartView !== undefined) return chartView;
      const choices = fill ? charts : charts.filter(chart => chart.kind !== "kpi");
      // 分母校验未通过时，保留同一次查询可用的分组条图，不把截断结果归一化成环图。
      const preferred = choices.find(chart => chart.kind === kind)
        ?? (fill && kind === "donut" && Object.values(result.units ?? {}).some(unit => unit.kind === "share")
          ? choices.find(chart => chart.kind === "bar") : undefined);
      if (!choices.length || (kind && !preferred)) return hasTable ? null : table;
      const ordered = preferred ? [preferred, ...choices.filter(chart => chart !== preferred)] : choices;
      return <ChartPanel key={kind} charts={ordered} title={title} fill={fill} toolbar={toolbar}
        hideTable={hasTable && requiredComponent === "LookupActions"}>{table}</ChartPanel>;
    }} />;
  return onSelectMember && !editing
    ? <MemberSelection.Provider value={{ select: onSelectMember }}>{surface}</MemberSelection.Provider>
    : surface;
}
