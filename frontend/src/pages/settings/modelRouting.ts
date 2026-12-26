import type { Schemas } from "../../api/client";
import type { BackupTarget, ModelSettingsOut, RoutingConfig } from "../../api/hooks";

export type Effort = NonNullable<Schemas["Target"]["reasoning_effort"]>;
export type ModelOption = {
  value: string;
  label: string;
  tools: boolean | null | undefined;
  efforts: Schemas["EffortOut"][];
};

export const MAX_BACKUPS = 5;

export function parseTargetValue(v: string): { provider_id: string; model_id: string } | null {
  if (!v) return null;
  const idx = v.indexOf("|");
  if (idx <= 0 || idx === v.length - 1) return null;
  return { provider_id: v.slice(0, idx), model_id: v.slice(idx + 1) };
}

export function targetKey(t?: { provider_id?: string | null; model_id?: string | null } | null): string {
  return t?.provider_id && t?.model_id ? `${t.provider_id}|${t.model_id}` : "";
}

export function effortResolver(options: ModelOption[]) {
  const choices = new Map(options.map(option => [option.value, option.efforts]));
  return (key: string, wanted?: string | null, fallback?: string) => {
    const efforts = choices.get(key) ?? [];
    return efforts.find(e => e.value === wanted) ?? efforts.find(e => e.value === fallback) ?? efforts[0];
  };
}

export function routingRequest(
  settings: ModelSettingsOut, effortOf: ReturnType<typeof effortResolver>,
  draft: {
    choice: Record<string, string>;
    effort: Record<string, string>;
    backups: Record<string, BackupTarget[]>;
    routing: RoutingConfig;
    policy: ModelSettingsOut["policy"];
  },
): Schemas["SettingsBody"] {
  function normalized(target: BackupTarget, fallback?: string) {
    const { provider_id, model_id, reasoning_effort } = target;
    const value = effortOf(targetKey(target), reasoning_effort, fallback)?.value;
    return { provider_id, model_id, reasoning_effort: (value ?? null) as Effort | null };
  }
  const assignments: NonNullable<Schemas["SettingsBody"]["assignments"]> = {};
  for (const [purpose, value] of Object.entries(draft.choice)) {
    const parsed = parseTargetValue(value);
    const fallback = settings.assignments[purpose]?.default_effort;
    assignments[purpose] = parsed ? {
      ...parsed,
      reasoning_effort: (effortOf(value, draft.effort[purpose], fallback)?.value ?? null) as Effort | null,
      backups: (draft.backups[purpose] ?? []).map(target => normalized(target)),
    } : null;
  }
  const { enabled, simple_target, complex_target } = draft.routing;
  return { assignments, policy: draft.policy, routing: {
    enabled: !!enabled,
    simple_target: simple_target ? normalized(simple_target) : null,
    complex_target: complex_target ? normalized(complex_target) : null,
  } };
}
