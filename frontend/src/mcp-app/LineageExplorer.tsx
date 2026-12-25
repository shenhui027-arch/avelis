// Governed Lineage Explorer component for `ui://avelis/lineage-explorer`.
// Renders authorized asset nodes and column-level edges with zero external network requests.

import { useMemo, useState } from "react";

import { Select } from "../ui";
import type { LineageEdge, LineageNode, LineagePayload } from "./bridge";

interface LineageExplorerProps {
  lineage: LineagePayload;
  canExpand: boolean;
  busy: boolean;
  onExpandNode?: (assetId: string, direction: "upstream" | "downstream" | "both", depth: number) => void;
}

interface PositionedNode {
  node: LineageNode;
  column: "upstream" | "focus" | "downstream";
  x: number;
  y: number;
}

const COL_X = { upstream: 24, focus: 280, downstream: 536 } as const;
const NODE_W = 216;
const NODE_H = 54;
const ROW_GAP = 16;

function shortAssetLabel(qualified: string): { schema: string; name: string } {
  const parts = qualified.split(".");
  if (parts.length <= 1) return { schema: "", name: qualified };
  return { schema: parts.slice(0, -1).join("."), name: parts[parts.length - 1] };
}

export function LineageExplorer({ lineage, canExpand, busy, onExpandNode }: LineageExplorerProps) {
  const [filterText, setFilterText] = useState("");
  const [direction, setDirection] = useState<"both" | "upstream" | "downstream">(
    lineage.direction === "upstream" || lineage.direction === "downstream" ? lineage.direction : "both",
  );
  const [selectedId, setSelectedId] = useState<string | null>(lineage.root_asset_id ?? lineage.nodes[0]?.id ?? null);

  const rootId = lineage.root_asset_id ?? lineage.nodes[0]?.id ?? "";

  const filteredNodes = useMemo(() => {
    const q = filterText.trim().toLocaleLowerCase();
    if (!q) return lineage.nodes;
    return lineage.nodes.filter(
      (n) => n.qualified.toLocaleLowerCase().includes(q) || n.id.toLocaleLowerCase().includes(q),
    );
  }, [lineage.nodes, filterText]);

  const visibleNodeIds = useMemo(() => new Set(filteredNodes.map((n) => n.id)), [filteredNodes]);

  const visibleEdges = useMemo(
    () =>
      lineage.edges.filter(
        (e) => visibleNodeIds.has(e.source_asset_id) && visibleNodeIds.has(e.target_asset_id),
      ),
    [lineage.edges, visibleNodeIds],
  );

  const layout = useMemo(() => {
    const upstreamIds = new Set<string>();
    const downstreamIds = new Set<string>();
    for (const edge of visibleEdges) {
      if (edge.target_asset_id === rootId && edge.source_asset_id !== rootId) {
        upstreamIds.add(edge.source_asset_id);
      } else if (edge.source_asset_id === rootId && edge.target_asset_id !== rootId) {
        downstreamIds.add(edge.target_asset_id);
      }
    }

    const columns: Record<"upstream" | "focus" | "downstream", LineageNode[]> = {
      upstream: [],
      focus: [],
      downstream: [],
    };
    for (const node of filteredNodes) {
      if (node.id === rootId) {
        columns.focus.push(node);
      } else if (upstreamIds.has(node.id)) {
        columns.upstream.push(node);
      } else if (downstreamIds.has(node.id)) {
        columns.downstream.push(node);
      } else {
        // Multi-hop node: classify by whether it feeds into an upstream node or stems from downstream
        const isUp = visibleEdges.some((e) => e.source_asset_id === node.id && upstreamIds.has(e.target_asset_id));
        if (isUp) columns.upstream.push(node);
        else columns.downstream.push(node);
      }
    }

    const positioned = new Map<string, PositionedNode>();
    let maxRows = 1;
    for (const col of ["upstream", "focus", "downstream"] as const) {
      const list = columns[col];
      maxRows = Math.max(maxRows, list.length);
      list.forEach((node, idx) => {
        positioned.set(node.id, {
          node,
          column: col,
          x: COL_X[col],
          y: 28 + idx * (NODE_H + ROW_GAP),
        });
      });
    }
    const height = Math.max(180, 48 + maxRows * (NODE_H + ROW_GAP));
    return { positioned, height };
  }, [filteredNodes, visibleEdges, rootId]);

  const selectedNode = lineage.nodes.find((n) => n.id === selectedId) ?? null;
  const relatedEdges: LineageEdge[] = useMemo(() => {
    if (!selectedId) return visibleEdges;
    return visibleEdges.filter((e) => e.source_asset_id === selectedId || e.target_asset_id === selectedId);
  }, [visibleEdges, selectedId]);

  const nodeLabelMap = useMemo(() => new Map(lineage.nodes.map((n) => [n.id, n.qualified])), [lineage.nodes]);

  return (
    <div className="av-mcp-lineage">
      <div className="av-mcp-toolbar">
        <input
          className="av-mcp-input"
          type="search"
          value={filterText}
          onChange={(e) => setFilterText(e.target.value)}
          placeholder="筛选可见资产…"
          aria-label="筛选可见资产"
        />
        <div className="av-mcp-toolbar__group">
          <Select
            size="sm"
            value={direction}
            onValueChange={(value) =>
              setDirection(value === "upstream" || value === "downstream" ? value : "both")
            }
            options={[
              { value: "both", label: "上下游" },
              { value: "upstream", label: "仅上游" },
              { value: "downstream", label: "仅下游" },
            ]}
          />
          {canExpand && selectedNode ? (
            <button
              type="button"
              className="av-mcp-btn av-mcp-btn--primary"
              disabled={busy}
              onClick={() => onExpandNode?.(selectedNode.id, direction, lineage.depth ?? 1)}
            >
              {busy ? "展开中…" : "以此资产展开"}
            </button>
          ) : null}
        </div>
      </div>

      <div className="av-mcp-lineage__canvas-wrap">
        <svg
          className="av-mcp-lineage__svg"
          viewBox={`0 0 776 ${layout.height}`}
          role="img"
          aria-label="受治理血缘关系图"
        >
          <defs>
            <marker id="av-mcp-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
              <path d="M 0 1 L 10 5 L 0 9 z" fill="var(--edge-identity)" />
            </marker>
          </defs>

          <text x={COL_X.upstream} y={16} className="av-mcp-lineage__col-title">上游资产</text>
          <text x={COL_X.focus} y={16} className="av-mcp-lineage__col-title">当前资产</text>
          <text x={COL_X.downstream} y={16} className="av-mcp-lineage__col-title">下游资产</text>

          {visibleEdges.map((edge) => {
            const src = layout.positioned.get(edge.source_asset_id);
            const dst = layout.positioned.get(edge.target_asset_id);
            if (!src || !dst) return null;
            const x1 = src.x + NODE_W;
            const y1 = src.y + NODE_H / 2;
            const x2 = dst.x;
            const y2 = dst.y + NODE_H / 2;
            const midX = (x1 + x2) / 2;
            const highlighted = selectedId === edge.source_asset_id || selectedId === edge.target_asset_id;
            return (
              <path
                key={edge.id}
                d={`M ${x1} ${y1} C ${midX} ${y1}, ${midX} ${y2}, ${x2} ${y2}`}
                fill="none"
                stroke={highlighted ? "var(--accent)" : "var(--edge-default)"}
                strokeWidth={highlighted ? 2 : 1.25}
                markerEnd="url(#av-mcp-arrow)"
              />
            );
          })}

          {[...layout.positioned.values()].map(({ node, column, x, y }) => {
            const { schema, name } = shortAssetLabel(node.qualified);
            const active = selectedId === node.id;
            const isFocus = column === "focus";
            return (
              <g
                key={node.id}
                transform={`translate(${x}, ${y})`}
                className="av-mcp-lineage__node"
                role="button"
                tabIndex={0}
                onClick={() => setSelectedId(node.id)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    setSelectedId(node.id);
                  }
                }}
              >
                <rect
                  width={NODE_W}
                  height={NODE_H}
                  rx={8}
                  fill={active ? "var(--bg-active)" : "var(--bg-surface)"}
                  stroke={active || isFocus ? "var(--accent)" : "var(--line-default)"}
                  strokeWidth={active || isFocus ? 1.5 : 1}
                />
                <text x={12} y={22} className="av-mcp-lineage__node-name">
                  {name.length > 26 ? `${name.slice(0, 25)}…` : name}
                </text>
                <text x={12} y={40} className="av-mcp-lineage__node-meta">
                  {schema.length > 32 ? `${schema.slice(0, 31)}…` : schema || node.id}
                </text>
              </g>
            );
          })}
        </svg>
      </div>

      {relatedEdges.length > 0 ? (
        <div className="av-mcp-card">
          <div className="av-mcp-card__head">
            <span>字段级血缘明细（{relatedEdges.length} 条）</span>
            {selectedNode ? <span className="av-mcp-muted">{selectedNode.qualified}</span> : null}
          </div>
          <div className="av-mcp-table-wrap">
            <table className="av-mcp-table">
              <thead>
                <tr>
                  <th>上游资产</th>
                  <th>上游字段</th>
                  <th>下游资产</th>
                  <th>下游字段</th>
                  <th>关系</th>
                </tr>
              </thead>
              <tbody>
                {relatedEdges.map((edge) => (
                  <tr key={edge.id}>
                    <td>{nodeLabelMap.get(edge.source_asset_id) ?? edge.source_asset_id}</td>
                    <td>{edge.source_column ?? "—"}</td>
                    <td>{nodeLabelMap.get(edge.target_asset_id) ?? edge.target_asset_id}</td>
                    <td>{edge.target_column ?? "—"}</td>
                    <td>{edge.relation ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : (
        <div className="av-mcp-empty">当前筛选范围内没有可见血缘边。</div>
      )}
    </div>
  );
}
