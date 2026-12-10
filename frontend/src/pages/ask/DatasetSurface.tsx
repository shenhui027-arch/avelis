import type { ReactNode } from "react";

import { ChartPanel, KpiCards } from "../../components/charts/ChartPanel";
import { ResultTable } from "./AskPage";
import AskSurface from "./AskSurface";
import { Ranking, RowComparison } from "./ResultExplorer";
import type { AskResult } from "./presentation";

/** Analysis results and dashboard cards bind the same catalog to the current reader's data. */
export default function DatasetSurface({ result, title, surfaceId, messages, widgets, fallback, requiredComponent,
  chartView, fill = false, toolbar, dimensions }: {
  result: AskResult; title: string; surfaceId: string; messages: unknown[];
  widgets?: Record<string, ReactNode>; fallback?: ReactNode; requiredComponent?: string;
  chartView?: ReactNode; fill?: boolean; toolbar?: HTMLElement | null; dimensions?: string[];
}) {
  const groupBy = dimensions ?? (result.columns ?? []).filter(column =>
    ["dimension", "time"].includes(result.column_roles?.[column]?.role ?? ""));
  const table = <ResultTable result={result} dimensions={groupBy} />;
  const charts = result.charts ?? [];
  const kpi = charts.find(chart => chart.kind === "kpi");
  return <AskSurface surfaceId={surfaceId} messages={messages} requiredComponent={requiredComponent}
    fallback={fallback === undefined ? table : fallback}
    widgets={{
      DatasetTable: table, DatasetKpi: kpi ? <KpiCards kpis={kpi.kpis} /> : table,
      DatasetRanking: <Ranking result={result} expanded />, DatasetCompare: <RowComparison result={result} expanded />,
      ...widgets,
    }}
    renderChart={(kind, hasTable) => {
      if (!kind && chartView !== undefined) return chartView;
      const choices = fill ? charts : charts.filter(chart => chart.kind !== "kpi");
      const preferred = choices.find(chart => chart.kind === kind);
      if (!choices.length || (kind && !preferred)) return hasTable ? null : table;
      const ordered = preferred ? [preferred, ...choices.filter(chart => chart !== preferred)] : choices;
      return <ChartPanel key={kind} charts={ordered} title={title} fill={fill} toolbar={toolbar}
        hideTable={hasTable && requiredComponent === "LookupActions"}>{table}</ChartPanel>;
    }} />;
}
