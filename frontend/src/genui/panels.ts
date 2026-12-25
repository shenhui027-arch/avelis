/**
 * Same-turn panel revision and deduplication engine for streaming/historical A2UI surfaces.
 * Mirrors Picus `panels.ts`: steps sharing a `panel_id` overwrite their original slot in place
 * (keeping layout order stable and avoiding duplicate cards), while immutable audit steps remain untouched.
 */

export interface PanelStepLike {
  id?: string | number;
  seq: number;
  tool?: string;
  status?: string;
  args?: Record<string, unknown>;
  output?: Record<string, unknown>;
}

export interface ProjectedPanel {
  key: string;
  panelId?: string;
  stepId?: string | number;
  stepSeq: number;
  messages: unknown[];
  datasets: string[];
  preview?: boolean;
  pinnableSource?: unknown;
  revised: boolean;
  revisionCount: number;
}

const PANEL_SURFACE_PREFIX = "analysis-panel-";

/** Extract canonical `panel_id` from step output, args, or emitted A2UI createSurface.surfaceId. */
export function extractPanelId(step: PanelStepLike): string | undefined {
  const fromOutput = step.output?.panel_id;
  if (typeof fromOutput === "string" && fromOutput.trim()) return fromOutput.trim();
  const fromArgs = step.args?.panel_id;
  if (typeof fromArgs === "string" && fromArgs.trim()) return fromArgs.trim();
  const ui = step.output?.ui;
  if (Array.isArray(ui)) {
    for (const msg of ui) {
      if (msg && typeof msg === "object" && "createSurface" in msg) {
        const sid = (msg as { createSurface?: { surfaceId?: unknown } }).createSurface?.surfaceId;
        if (typeof sid === "string" && sid.startsWith(PANEL_SURFACE_PREFIX) && sid.length > PANEL_SURFACE_PREFIX.length) {
          return sid.slice(PANEL_SURFACE_PREFIX.length);
        }
      }
    }
  }
  return undefined;
}

function collectDatasets(step: PanelStepLike): string[] {
  const refs: string[] = [];
  if (typeof step.output?.dataset === "string") refs.push(step.output.dataset);
  if (Array.isArray(step.output?.datasets)) {
    for (const r of step.output.datasets) {
      if (typeof r === "string") refs.push(r);
    }
  }
  return [...new Set(refs)];
}

/** Merge incremental `updateComponents` / `updateDataModel` delta messages onto an existing panel's base messages. */
export function mergeSurfaceMessages(previous: readonly unknown[], next: readonly unknown[]): unknown[] {
  const hasCreate = next.some((m) => m && typeof m === "object" && "createSurface" in m);
  if (hasCreate || previous.length === 0) return [...next];
  return [...previous, ...next];
}

function standaloneSignature(messages: readonly unknown[], datasets: readonly string[]): string | undefined {
  if (!messages.length) return undefined;
  const first = messages[0];
  if (!first || typeof first !== "object" || !("createSurface" in first)) return undefined;
  const create = (first as { createSurface?: { catalogId?: string; components?: unknown[] } }).createSurface;
  if (!create || !Array.isArray(create.components)) return undefined;
  return JSON.stringify([create.catalogId ?? "", datasets, create.components]);
}

/**
 * Project immutable `show_ui` tool steps into deduplicated visible panels.
 * Steps sharing the same `panel_id` update their original slot in place (incrementing `revisionCount`).
 */
export function projectPanels(steps: readonly PanelStepLike[]): ProjectedPanel[] {
  const seenSeq = new Set<number>();
  const panelSlots = new Map<string, number>();
  const figureSigs = new Set<string>();
  const panels: ProjectedPanel[] = [];

  const ordered = [...steps].sort((a, b) => a.seq - b.seq);
  for (const step of ordered) {
    if (seenSeq.has(step.seq)) continue;
    seenSeq.add(step.seq);
    if (step.tool && step.tool !== "show_ui") continue;
    if (step.status && step.status !== "ok") continue;
    const rawUi = step.output?.ui;
    if (!Array.isArray(rawUi) || rawUi.length === 0) continue;

    const panelId = extractPanelId(step);
    const datasets = collectDatasets(step);

    if (panelId) {
      const existingSlot = panelSlots.get(panelId);
      if (existingSlot !== undefined) {
        const prev = panels[existingSlot];
        panels[existingSlot] = {
          key: `panel:${panelId}`,
          panelId,
          stepId: step.id,
          stepSeq: step.seq,
          messages: mergeSurfaceMessages(prev.messages, rawUi),
          datasets: datasets.length ? datasets : prev.datasets,
          preview: Boolean(step.output?.preview),
          pinnableSource: step.output?.pinnable_source ?? prev.pinnableSource,
          revised: true,
          revisionCount: prev.revisionCount + 1,
        };
        continue;
      }
      panelSlots.set(panelId, panels.length);
      panels.push({
        key: `panel:${panelId}`,
        panelId,
        stepId: step.id,
        stepSeq: step.seq,
        messages: [...rawUi],
        datasets,
        preview: Boolean(step.output?.preview),
        pinnableSource: step.output?.pinnable_source,
        revised: false,
        revisionCount: 1,
      });
      continue;
    }

    const sig = standaloneSignature(rawUi, datasets);
    if (sig && figureSigs.has(sig)) continue;
    if (sig) figureSigs.add(sig);

    panels.push({
      key: `step:${step.id ?? step.seq}`,
      stepId: step.id,
      stepSeq: step.seq,
      messages: [...rawUi],
      datasets,
      preview: Boolean(step.output?.preview),
      pinnableSource: step.output?.pinnable_source,
      revised: false,
      revisionCount: 1,
    });
  }

  return panels;
}
