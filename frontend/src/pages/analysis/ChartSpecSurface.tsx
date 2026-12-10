import { lazy, Suspense, useMemo } from "react";
import { ErrorBoundary } from "../../components/ErrorBoundary";
import { ChartPanel } from "../../components/charts/ChartPanel";
import type { ChartSpec } from "../../components/charts/chartOption";
import { datasetMessages } from "../ask/datasetMessages";

const DatasetSurface = lazy(() => import("../ask/DatasetSurface"));

/** A materialized chart carries its own data, including rows for the chart's table view. */
export function ChartSpecSurface({ charts, title, surfaceId }: { charts: ChartSpec[]; title: string; surfaceId: string }) {
  const messages = useMemo(() => datasetMessages(surfaceId, [{ component: "DatasetChart" }]), [surfaceId]);
  const chart = <ChartPanel charts={charts} title={title} />;
  return <ErrorBoundary resetKey={surfaceId} fallback={chart}>
    <Suspense fallback={chart}>
      <DatasetSurface result={{ charts }} title={title} surfaceId={surfaceId} messages={messages} chartView={chart} fallback={chart} />
    </Suspense>
  </ErrorBoundary>;
}
