import dagre from "@dagrejs/dagre";
import type { Graph } from "../../api/hooks";
import { shortName } from "../../components/ui";
import { TRACE_RELATION } from "./trace";

export type NodeColumns = { name: string; relation: string | null; influence: boolean }[];
export type NodeDensity = "overview" | "columns";

export const MAX_COLS = 6;
export const VALUE = new Set(["value_direct", "value_computed", "value_aggregated", "table", TRACE_RELATION]);

function nodeHeight(cols: number, hasLink: boolean, hasGrain: boolean, density: NodeDensity): number {
  if (density === "overview") return 54;
  return 54 + (cols ? Math.min(cols, MAX_COLS) * 27 + 9 : 0) + (cols > MAX_COLS ? 36 : 0) + (hasGrain ? 27 : 0) + (hasLink ? 31 : 0);
}

export function graphColumns(graph: Graph): Map<string, NodeColumns> {
  const columns = new Map<string, Map<string, { relation: string | null; influence: boolean }>>();
  const touch = (nodeId: string, name: string | null | undefined, relation: string | null, influence: boolean) => {
    if (!name) return;
    const cols = columns.get(nodeId) ?? new Map();
    const prev = cols.get(name);
    cols.set(name, { relation: prev?.relation ?? relation, influence: (prev?.influence ?? false) || influence });
    columns.set(nodeId, cols);
  };
  for (const edge of graph.edges) {
    for (const col of edge.columns) {
      touch(edge.target, col.target_column, VALUE.has(col.relation) ? col.relation : null, false);
      touch(edge.source, col.source_column, null, !VALUE.has(col.relation));
    }
  }
  return new Map([...columns].map(([id, cols]) => [id, [...cols].map(([name, detail]) => ({ name, ...detail })).sort((a, b) => Number(!!b.relation) - Number(!!a.relation))]));
}

/** Selection, hover and path highlights have no effect on these coordinates. */
export function graphLayout(shown: Graph | undefined, density: NodeDensity, nodeWidth: number) {
  if (!shown) return null;
  const g = shown;
  const columnsByNode = graphColumns(g);
  const linkOf = new Map(g.identity_links.filter((l) => l.target).map((l) => [l.source, l]));
  const layout = new dagre.graphlib.Graph();
  layout.setGraph({ rankdir: "LR", nodesep: density === "overview" ? 16 : 28, ranksep: 96, marginx: 40, marginy: 40 });
  layout.setDefaultEdgeLabel(() => ({}));
  const heights = new Map<string, number>();
  const links = new Map<string, { status: string; target: string } | null>();
  for (const n of g.nodes) {
    const cols = columnsByNode.get(n.id) ?? [];
    const l = linkOf.get(n.qualified);
    const link = l ? { status: l.status, target: shortName(l.target?.qualified) } : null;
    links.set(n.id, link);
    const height = nodeHeight(cols.length, !!link, n.grains.length > 0, density);
    heights.set(n.id, height);
    layout.setNode(n.id, { width: nodeWidth, height });
  }
  const linked = new Set<string>();
  for (const e of g.edges) {
    layout.setEdge(e.source, e.target);
    linked.add(e.source);
    linked.add(e.target);
  }
  const idNodes = new Set(g.nodes.map((n) => n.id));
  const qualifiedNode = new Map(g.nodes.map((n) => [n.qualified, n]));
  for (const l of g.identity_links) {
    const src = qualifiedNode.get(l.source);
    if (!src || !l.target || !idNodes.has(l.target.id)) continue;
    layout.setEdge(l.target.id, src.id);
    linked.add(l.target.id);
    linked.add(src.id);
  }
  // 没有任何连线的表从主画布分离，收进左下角可折叠孤立表托盘（对齐 Picus FlowOrphanTray）
  const lonely = g.nodes.filter((n) => !linked.has(n.id));
  lonely.forEach((n) => layout.removeNode(n.id));
  dagre.layout(layout);
  const positions = new Map<string, { x: number; y: number }>();
  for (const n of g.nodes) {
    if (!linked.has(n.id)) continue;
    const p = layout.node(n.id);
    const h = heights.get(n.id) ?? 0;
    positions.set(n.id, { x: p.x - nodeWidth / 2, y: p.y - h / 2 });
  }
  return { columnsByNode, links, heights, positions, qualifiedNode, idNodes, lonely };
}
