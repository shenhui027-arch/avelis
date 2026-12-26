import type { useWorkbench } from "../api/hooks";

export type RoleView = "governance" | "reviewer" | "analyst";

export function availableRoleViews(roles: Set<string>): RoleView[] {
  if (roles.has("admin") || roles.has("steward")) return ["governance", "reviewer", "analyst"];
  if (roles.has("reviewer")) return ["reviewer", "analyst"];
  return ["analyst"];
}

type Snapshot = NonNullable<ReturnType<typeof useWorkbench>["data"]>;

export function projectWorkbench(d: Snapshot, metricRows: number) {
  const maxRuns = Math.max(1, ...d.cadence.map((c) => Number(c.runs) || 0));
  const todayRuns = d.cadence.reduce((sum, c) => sum + (Number(c.runs) || 0), 0);
  const changedHours = d.cadence.filter((c) => c.changed).length;

  const hasDatasources = d.datasources.length > 0;
  const hasLineage = d.datasources.some((s) => !!s.last_run_at) || Number(d.stages.find((s) => s.key === "lineage")?.value ?? 0) > 0;
  const hasMetrics = Number(d.stages.find((s) => s.key === "metric")?.value ?? 0) > 0 || d.my_metrics.length > 0;
  const hasAsk = Number(d.stages.find((s) => s.key === "ask")?.value ?? 0) > 0;
  const isColdStart = !hasDatasources || (!hasLineage && !hasMetrics);
  const visibleMetrics = d.my_metrics.slice(0, metricRows);
  const metricNameCounts = new Map<string, number>();
  for (const m of visibleMetrics) {
    const name = String(m.name);
    metricNameCounts.set(name, (metricNameCounts.get(name) ?? 0) + 1);
  }

  const metricCount = d.my_metrics.length;
  return { maxRuns, todayRuns, changedHours, hasDatasources, hasLineage, hasMetrics, hasAsk, isColdStart, visibleMetrics, metricNameCounts, metricCount };
}
