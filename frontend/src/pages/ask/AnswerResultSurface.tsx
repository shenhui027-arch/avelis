import { lazy, Suspense, type ReactNode } from "react";

import type { Answer } from "../../api/hooks";
import { ErrorBoundary } from "../../components/ErrorBoundary";
import { Skeleton } from "../../components/ui";
import { Insights } from "../../components/AnswerInsights";
import { ChartPanel, KpiCards } from "../../components/charts/ChartPanel";
import { AnswerBasis, AnswerIntentMeta, AnswerValue, ResultTable } from "./AnswerPrimitives";
import type { AnswerWidgets } from "./AskSurface";
import { Ranking, RowComparison, RowFilter } from "./ResultExplorer";
import { MemberDrill } from "./MemberDrill";
import type { AskIntent, AskResult } from "./presentation";

const AskSurface = lazy(() => import("./AskSurface"));

export default function AnswerResultSurface({ a, actions, narrative, fallback }: {
  a: Answer; actions: ReactNode; narrative: ReactNode; fallback: ReactNode;
}) {
  const messages = a.a2ui;
  if (a.status !== "answered") return fallback;
  const result = (a.result ?? {}) as AskResult;
  const intent = (a.intent ?? {}) as AskIntent;
  const source = intent.group_by?.length === 1 && (intent.metric_codes?.length ?? 1) === 1
    && a.recheck_status !== "needs_recheck" ? { answer_id: a.id } : undefined;
  if (!Array.isArray(messages) || !messages.length) return <MemberDrill source={source} result={result}>{fallback}</MemberDrill>;
  const single = result.rows?.length === 1 && result.columns?.length === 1;
  const table = <ResultTable result={result} dimensions={intent.group_by ?? []} />;
  const kpi = result.charts?.find(chart => chart.kind === "kpi");
  const onlyKpi = kpi && !result.charts?.some(chart => chart.kind !== "kpi");
  const widgets = {
    AnswerSummary: <>{!single ? <AnswerValue a={a} /> : null}<AnswerIntentMeta a={a} /></>,
    MetricCards: single ? <AnswerValue a={a} /> : <>
      {result.insights?.length ? <Insights result={result} /> : null}
      {onlyKpi ? <KpiCards kpis={kpi.kpis} /> : null}
    </>,
    ResultChart: <ChartPanel charts={result.charts ?? []} title={a.message ?? a.question}>{table}</ChartPanel>,
    ResultTable: table,
    AnswerEvidence: <AnswerBasis a={a} />,
    AnswerActions: actions,
    AnswerNarrative: narrative,
    ResultRanking: <Ranking result={result} expanded />,
    RowComparison: <RowComparison result={result} />,
    RowFilter: <RowFilter result={result} />,
  } satisfies AnswerWidgets;
  return <MemberDrill source={source} result={result}><ErrorBoundary resetKey={a.id} fallback={fallback}>
    {/* 加载期间不挂载可交互的临时结果，避免模块就绪后丢失用户的表格选择。 */}
    <Suspense fallback={<Skeleton rows={3} />}>
      <AskSurface
        messages={messages}
        fallback={fallback}
        widgets={widgets}
        answerId={a.id}
        datasets={{ [`answer:${a.id}`]: result }}
      />
    </Suspense>
  </ErrorBoundary></MemberDrill>;
}
