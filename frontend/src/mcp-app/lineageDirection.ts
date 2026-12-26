import type { LineagePayload } from "./bridge";

export type Direction = "root" | "upstream" | "downstream" | "cycle" | "unrelated";

/** Classify on the full authorized graph. Filtering a label must not change the direction. */
export function lineageDirections({ nodes, edges }: LineagePayload, rootId: string) {
  const ids = new Set(nodes.map(n => n.id));
  const incoming = new Map<string, string[]>();
  const outgoing = new Map<string, string[]>();
  const add = (graph: Map<string, string[]>, from: string, to: string) => {
    if (!graph.has(from)) graph.set(from, []);
    graph.get(from)!.push(to);
  };
  for (const { source_asset_id: from, target_asset_id: to } of edges) {
    if (!ids.has(from) || !ids.has(to)) continue;
    add(incoming, to, from);
    add(outgoing, from, to);
  }
  function reachable(graph: Map<string, string[]>) {
    const found = new Set([rootId]);
    // Set iteration visits newly added entries once, including in cyclic graphs.
    for (const id of found) for (const next of graph.get(id) ?? []) found.add(next);
    return found;
  }
  const up = reachable(incoming);
  const down = reachable(outgoing);
  const directions = new Map<string, Direction>();
  for (const id of ids) {
    if (id === rootId) directions.set(id, "root");
    else if (up.has(id)) directions.set(id, down.has(id) ? "cycle" : "upstream");
    else directions.set(id, down.has(id) ? "downstream" : "unrelated");
  }
  return directions;
}
