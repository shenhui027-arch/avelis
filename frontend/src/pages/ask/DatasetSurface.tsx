import type { ReactNode } from "react";

import { ChartPanel, KpiCards } from "../../components/charts/ChartPanel";
import { MemberSelection, type OnSelectMember } from "../../components/charts/MemberSelection";
import { ResultTable } from "./AskPage";
import AskSurface from "./AskSurface";
import { Ranking, RowComparison, type RankingDefaults, type CompareDefaults } from "./ResultExplorer";
import type { AskResult } from "./presentation";

/** Analysis results and dashboard cards bind the same catalog to the current reader's data. */
export default function DatasetSurface({ result, title, surfaceId, messages, widgets, fallback, requiredComponent,
  chartView, fill = false, toolbar, dimensions, ranking, compare, editing, standalone, onSelectMember }: {
  result: AskResult; title: string; surfaceId: string; messages: unknown[];
  widgets?: Record<string, ReactNode>; fallback?: ReactNode; requiredComponent?: string;
  chartView?: ReactNode; fill?: boolean; toolbar?: HTMLElement | null; dimensions?: string[];
  ranking?: RankingDefaults | null; compare?: CompareDefaults | null; editing?: boolean; standalone?: boolean;
  onSelectMember?: OnSelectMember;
}) {
  const groupBy = dimensions ?? (result.columns ?? []).filter(column =>
    ["dimension", "time"].includes(result.column_roles?.[column]?.role ?? ""));
  const table = <ResultTable result={result} dimensions={groupBy} />;
  const charts = result.charts ?? [];
  const kpi = charts.find(chart => chart.kind === "kpi");
  const surface = <AskSurface surfaceId={surfaceId} messages={messages} requiredComponent={requiredComponent}
    fallback={fallback === undefined ? table : fallback}
    widgets={{
      DatasetTable: table, DatasetKpi: kpi ? <KpiCards kpis={kpi.kpis} /> : table,
      DatasetRanking: <Ranking key={JSON.stringify(ranking)} result={result} expanded defaults={ranking} editing={editing} standalone={standalone} />,
      DatasetCompare: <RowComparison key={JSON.stringify(compare)} result={result} expanded defaults={compare} editing={editing} standalone={standalone} />,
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
  return onSelectMember && !editing
    ? <MemberSelection.Provider value={{ select: onSelectMember }}>{surface}</MemberSelection.Provider>
    : surface;
}
