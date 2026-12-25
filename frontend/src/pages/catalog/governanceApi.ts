// Wave 1 后端数据治理增强 API 的前端类型化封装（位于 catalog 模块内，避免触碰全局 api/hooks.ts）。
import { useQuery } from "@tanstack/react-query";

import { apiFetch } from "../../api/client";
import type { Graph } from "../../api/hooks";

// --- 类型定义 ---

export interface GovernanceOverview {
  scope_domain_id: string | null;
  health_score: {
    overall: number | null;
    metadata: number | null;
    lineage: number | null;
    semantic: number | null;
    changes: number | null;
    security: number | null;
  };
  domains: { id: string; code: string; name: string; asset_count: number; metric_count: number }[];
  metadata: {
    total_assets: number;
    active_assets: number;
    unassigned_assets: number;
    commented_assets: number;
    comment_covered_columns: number;
    comment_total_columns: number;
    comment_coverage_pct: number | null;
    comment_gaps_count: number;
  };
  lineage: {
    active_edges: number;
    parsed_definitions: number;
    unparsed_definitions: number;
    parse_rate_pct: number | null;
    broken_links_count: number;
    missing_column_count: number;
    uncollected_source_count: number;
    pending_candidates_count: number;
    truncated: boolean;
  };
  semantic: {
    total_metrics: number;
    published_metrics: number;
    draft_metrics: number;
    pending_review_metrics: number;
    affected_metrics: number;
    unit_missing_metrics: number;
    join_paths_pending: number;
    verified_queries_total: number;
    verified_queries_pending: number;
  };
  changes: {
    open_change_sets: number;
    open_review_tasks: number;
    my_open_review_tasks: number;
    affected_metric_versions: number;
  };
  security: {
    tagged_columns: number;
    pii_columns: number;
    sensitive_columns: number;
    confidential_columns: number;
    total_columns: number;
    pii_coverage_pct: number | null;
    active_rls_policies: number;
    assets_with_rls: number;
  };
  top_issues: {
    kind: string;
    severity: "danger" | "warn" | "info";
    title: string;
    target_type: string;
    target_id: string | null;
    domain_id: string | null;
    detail: string;
    action_href: string;
  }[];
}

export interface GlobalLineageHealth {
  scope: "asset" | "all";
  findings: {
    code: "missing_column" | "uncollected_source" | "definition_unparsed" | "pending_candidates" | "low_confidence";
    severity: "danger" | "warn" | "info";
    asset_id: string | null;
    subject: string;
    detail: Record<string, unknown>;
  }[];
  summary: Record<string, number>;
  truncated: boolean;
}

export interface AssetVersionBrief {
  id: string;
  version_no: number;
  observed_at: string | null;
  kind: string;
  comment: string | null;
  content_hash: string;
}

export interface AssetVersionDiff {
  asset_id: string;
  has_previous: boolean;
  from_version: AssetVersionBrief | null;
  to_version: AssetVersionBrief;
  columns: {
    added: { name: string; ordinal: number; data_type: string; nullable: boolean; is_key: boolean; comment: string | null }[];
    removed: { name: string; ordinal: number; data_type: string; nullable: boolean; is_key: boolean; comment: string | null }[];
    modified: { name: string; changes: { field: string; before: unknown; after: unknown }[] }[];
  };
  table_comment: { changed: boolean; before: string | null; after: string | null };
  definition: { changed: boolean; from_hash: string | null; to_hash: string | null; from_sql: string | null; to_sql: string | null };
  summary: {
    added_count: number;
    removed_count: number;
    modified_count: number;
    definition_changed: boolean;
    table_comment_changed: boolean;
  };
}

export interface MetricVersionDiff {
  metric_id: string;
  metric_code: string;
  metric_name: string;
  has_previous: boolean;
  from_version: { id: string; version_no: number; status: string; kind: string; published_at: string | null; created_at: string | null } | null;
  to_version: { id: string; version_no: number; status: string; kind: string; published_at: string | null; created_at: string | null };
  changed_fields: string[];
  fields: { field: string; label: string; changed: boolean; before: unknown; after: unknown }[];
  dimensions: { added: Record<string, unknown>[]; removed: Record<string, unknown>[]; modified: { key: string; before: Record<string, unknown>; after: Record<string, unknown> }[]; changed: boolean };
  joins: { added: Record<string, unknown>[]; removed: Record<string, unknown>[]; modified: { key: string; before: Record<string, unknown>; after: Record<string, unknown> }[]; changed: boolean };
  components: { added: Record<string, unknown>[]; removed: Record<string, unknown>[]; modified: { key: string; before: Record<string, unknown>; after: Record<string, unknown> }[]; changed: boolean };
}

export interface BatchResult {
  action?: string;
  total: number;
  succeeded: number;
  failed: number;
  results: { id: string; ok: boolean; status: string | null; error: string | null }[];
}

export interface FieldConfirmBatchResult {
  asset_id: string;
  total: number;
  succeeded: number;
  failed: number;
  results: { column: string; ok: boolean; note: Record<string, unknown> | null; error: string | null }[];
}

export interface SecurityPreviewResult {
  asset_id: string;
  simulated_roles: string[];
  simulated_domain_ids: string[];
  simulated_username: string;
  for_llm: boolean;
  columns: {
    column: string;
    data_type: string;
    classification: string | null;
    masking_strategy: string;
    exempt_roles: string[];
    exempt_matched: boolean;
    effective_masked: boolean;
    preview_input: unknown;
    preview_output: unknown;
  }[];
  rls_policies: {
    id: string;
    name: string;
    scope_type: string;
    scope_value: string | null;
    predicate_sql: string;
    bound_sql: string;
  }[];
  combined_where_sql: string | null;
  note: string;
}

export interface AffectedVqr {
  id: string;
  title: string;
  question: string;
  domain_id: string;
  status: string;
  metric_codes: string[];
  match_reason: "metric_code" | "asset_reference";
  matched_values: string[];
}

export type EnhancedGraphNode = Graph["nodes"][number] & {
  metric_count?: number;
  affected_metric_count?: number;
};

export type EnhancedGraphEdge = Graph["edges"][number] & {
  column_edge_count?: number;
  relation_counts?: Record<string, number>;
};

export type EnhancedGraph = Omit<Graph, "nodes" | "edges"> & {
  nodes: EnhancedGraphNode[];
  edges: EnhancedGraphEdge[];
  identity_links: Graph["identity_links"];
  joins: Graph["joins"];
  stats?: {
    node_count: number;
    edge_count: number;
    column_edge_count: number;
    design_time_count: number;
    join_count: number;
    metric_id: string | null;
  };
};

// --- Fetch helper ---

async function jsonRequest<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await apiFetch(url, init);
  return (await resp.json()) as T;
}

// --- React Query Hooks ---

export function useGovernanceOverview(domainId?: string) {
  const qs = domainId ? `?${new URLSearchParams({ domain_id: domainId })}` : "";
  return useQuery({
    queryKey: ["governance-overview", domainId ?? "all"],
    queryFn: ({ signal }) => jsonRequest<GovernanceOverview>(`/api/governance/overview${qs}`, { signal }),
  });
}

export function useGlobalLineageHealth(enabled = true) {
  return useQuery({
    queryKey: ["lineage-health", "all"],
    enabled,
    queryFn: ({ signal }) => jsonRequest<GlobalLineageHealth>("/api/lineage/health", { signal }),
  });
}

export function useAssetVersionDiff(assetId: string, fromVersionId?: string, toVersionId?: string, enabled = true) {
  const params = new URLSearchParams();
  if (fromVersionId) params.set("from_version_id", fromVersionId);
  if (toVersionId) params.set("to_version_id", toVersionId);
  const qs = params.toString() ? `?${params}` : "";
  return useQuery({
    queryKey: ["asset-version-diff", assetId, fromVersionId ?? "", toVersionId ?? ""],
    enabled: enabled && Boolean(assetId),
    queryFn: ({ signal }) => jsonRequest<AssetVersionDiff>(`/api/assets/${encodeURIComponent(assetId)}/versions/diff${qs}`, { signal }),
  });
}

export function useMetricVersionDiff(metricId: string, fromVersionId?: string, toVersionId?: string, enabled = true) {
  const params = new URLSearchParams();
  if (fromVersionId) params.set("from_version_id", fromVersionId);
  if (toVersionId) params.set("to_version_id", toVersionId);
  const qs = params.toString() ? `?${params}` : "";
  return useQuery({
    queryKey: ["metric-version-diff", metricId, fromVersionId ?? "", toVersionId ?? ""],
    enabled: enabled && Boolean(metricId),
    queryFn: ({ signal }) => jsonRequest<MetricVersionDiff>(`/api/metrics/${encodeURIComponent(metricId)}/versions/diff${qs}`, { signal }),
  });
}

export function useEnhancedGraph(domainIds: string[], assetId?: string, metricId?: string) {
  const params = new URLSearchParams();
  if (metricId) params.set("metric_id", metricId);
  else if (domainIds.length) params.set("domain_ids", domainIds.join(","));
  else if (assetId) params.set("asset_id", assetId);
  const qs = params.toString() ? `?${params}` : "";
  return useQuery({
    queryKey: ["graph", { domainIds, assetId: assetId ?? "", metricId: metricId ?? "" }],
    queryFn: ({ signal }) => jsonRequest<EnhancedGraph>(`/api/lineage/graph${qs}`, { signal }),
  });
}

export function useHistoryStatus(enabled = true) {
  return useQuery({
    queryKey: ["history-status"],
    enabled,
    queryFn: ({ signal }) => jsonRequest<{
      retention_days: number;
      purge_interval_hours: number;
      export_max_rows: number;
      chain_head: { seq?: number; hash?: string } | null;
      chained_rows: number;
      last_purge: { at: string; action: string; detail: Record<string, unknown> } | null;
    }>("/api/history/status", { signal }),
  });
}

// --- Mutation helpers ---

export function batchMetricsAction(body: {
  action: "submit" | "archive" | "assign_domain";
  metric_ids?: string[];
  version_ids?: string[];
  domain_id?: string | null;
  reason?: string | null;
}): Promise<BatchResult> {
  return jsonRequest<BatchResult>("/api/metrics/batch", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function batchConfirmFieldNotes(
  assetId: string,
  body: {
    items?: { column: string; text: string; expected_basis_hash?: string | null; expected_updated_at?: string | null }[];
    confirm_all_drafts?: boolean;
  },
): Promise<FieldConfirmBatchResult> {
  return jsonRequest<FieldConfirmBatchResult>(`/api/assets/${encodeURIComponent(assetId)}/fields/confirm-batch`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function previewAssetSecurity(
  assetId: string,
  body: {
    target_roles: string[];
    target_domain_ids?: string[];
    target_username?: string;
    target_user_id?: string;
    for_llm: boolean;
    sample_values?: Record<string, unknown>;
  },
): Promise<SecurityPreviewResult> {
  return jsonRequest<SecurityPreviewResult>(`/api/assets/${encodeURIComponent(assetId)}/security/preview`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function acknowledgeChangeSetsBatch(body: {
  change_set_ids: string[];
  note?: string | null;
}): Promise<BatchResult> {
  return jsonRequest<BatchResult>("/api/changesets/acknowledge-batch", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}
