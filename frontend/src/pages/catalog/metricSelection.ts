import type { Metric } from "../../api/hooks";

export type Action = "submit" | "archive" | "assign_domain";
type Target = { id: string; name: string; targetId?: string; version?: number };
export type Plan = { action: Action; rows: Target[]; domainId: string; hidden: number };

export function targets(metrics: Metric[], action: Action): Target[] {
  return metrics.map(({ id, name, versions }) => {
    if (action === "assign_domain") return { id, name, targetId: id };
    // The latest revision can be a draft even while an older revision is live.
    const status = action === "archive" ? "published" : "draft";
    const version = versions.find(v => v.status === status);
    return { id, name, targetId: version?.id, version: version?.version_no };
  });
}

export function filterMetrics(metrics: Metric[], term: string, domain: string, status: string) {
  const normalized = term.trim().toLocaleLowerCase();
  return metrics.filter(metric => {
    if (normalized && ![metric.name, metric.code, ...metric.aliases].some(value => value?.toLocaleLowerCase().includes(normalized))) return false;
    if (domain && metric.domain_id !== domain) return false;
    const latest = metric.versions[0];
    if (status === "unit_missing") return !!latest && !latest.unit;
    return !status || latest?.status === status;
  });
}

export function visibleSelection(visible: Metric[], selected: ReadonlySet<string>) {
  const current = visible.filter(m => selected.has(m.id));
  return { current, hidden: selected.size - current.length };
}
