import type { Schemas } from "../../api/client";

export type PricingDraft = {
  provider_code: string;
  model_id: string;
  input_per_1m: string;
  output_per_1m: string;
  cache_hit_per_1m: string;
  currency: string;
};

export type QuotaDraft = {
  scope_type: "global" | "user" | "domain";
  scope_id: string;
  daily_token_limit: string;
  monthly_token_limit: string;
  daily_cost_limit: string;
  monthly_cost_limit: string;
  rpm_limit: string;
  enabled: boolean;
};

// A blank optional limit is unlimited. Invalid limits must never acquire that meaning.
function numberField(raw: string, integer = false): number | null | undefined {
  if (!raw.trim()) return null;
  const value = Number(raw);
  if (!Number.isFinite(value) || value < 0 || (integer && !Number.isSafeInteger(value))) return undefined;
  return value;
}

export function quotaRequest(draft: QuotaDraft): Schemas["QuotaUpsertIn"] | null {
  const daily = numberField(draft.daily_token_limit, true);
  const monthly = numberField(draft.monthly_token_limit, true);
  const dailyCost = numberField(draft.daily_cost_limit);
  const monthlyCost = numberField(draft.monthly_cost_limit);
  const rpm = numberField(draft.rpm_limit, true);
  const scope = draft.scope_type === "global" ? "*" : draft.scope_id.trim();
  if (!scope || (scope === "*" && draft.scope_type !== "global") ||
      daily === undefined || monthly === undefined || dailyCost === undefined ||
      monthlyCost === undefined || rpm === undefined) return null;
  return {
    scope_type: draft.scope_type, scope_id: scope, enabled: draft.enabled,
    daily_token_limit: daily, monthly_token_limit: monthly,
    daily_cost_limit: dailyCost, monthly_cost_limit: monthlyCost, rpm_limit: rpm,
  };
}

export function pricingRequest(draft: PricingDraft): Schemas["PricingItemIn"] | null {
  const input = numberField(draft.input_per_1m);
  const output = numberField(draft.output_per_1m);
  const cache = numberField(draft.cache_hit_per_1m);
  if (!draft.model_id.trim() || input == null || output == null || cache === undefined) return null;
  return {
    provider_code: draft.provider_code.trim() || "*", model_id: draft.model_id.trim(),
    input_per_1m: input, output_per_1m: output, cache_hit_per_1m: cache,
    currency: draft.currency || "USD",
  };
}
