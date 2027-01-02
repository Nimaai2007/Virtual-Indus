import dagre from "@dagrejs/dagre";
import type { Edge, Node } from "@xyflow/react";
import type { CSSProperties } from "react";
import type { OegGraph } from "../../lib/buildEvidenceGraph";
import type { OegFlowEdgeData } from "./OegEdge";
import type { OegFlowNodeData } from "./OegNodeTypes";

const NODE_WIDTH = 216;
const NODE_HEIGHT = 78;
const LANE_X = [0, 310, 620, 930, 1240] as const;

export const LANE_LABELS = [
  { lane: 0, title: "Line" },
  { lane: 1, title: "Events & units" },
  { lane: 2, title: "Incident & associations" },
  { lane: 3, title: "Recommendation" },
  { lane: 4, title: "Decision" },
] as const;

const EDGE_STYLE_BASE: CSSProperties = {
  stroke: "#3d405b",
  strokeWidth: 1.5,
};
const EDGE_STYLE_DASHED: CSSProperties = {
  stroke: "#3d405b",
  strokeWidth: 1.8,
  strokeDasharray: "6 4",
};
const EDGE_STYLE_INSUFF: CSSProperties = {
  stroke: "#6b6e90",
  strokeWidth: 1.8,
  strokeDasharray: "6 4",
};
const EDGE_STYLE_DIM: CSSProperties = {
  stroke: "#3d405b",
  strokeWidth: 1.5,
  opacity: 0.2,
};
const EDGE_STYLE_DIM_DASHED: CSSProperties = {
  stroke: "#6b6e90",
  strokeWidth: 1.8,
  strokeDasharray: "6 4",
  opacity: 0.2,
};
const EDGE_STYLE_HI: CSSProperties = {
  stroke: "#9c3d26",
  strokeWidth: 2.4,
};
const EDGE_STYLE_HI_DASHED: CSSProperties = {
  stroke: "#9c3d26",
  strokeWidth: 2.4,
  strokeDasharray: "6 4",
};

function pickEdgeStyle(dashed: boolean, insufficient: boolean, hi: boolean, dim: boolean): CSSProperties {
  if (hi) return dashed ? EDGE_STYLE_HI_DASHED : EDGE_STYLE_HI;
  if (dim) return dashed ? EDGE_STYLE_DIM_DASHED : EDGE_STYLE_DIM;
  if (insufficient) return EDGE_STYLE_INSUFF;
  return dashed ? EDGE_STYLE_DASHED : EDGE_STYLE_BASE;
}

/**
 * Computes deterministic left-to-right lane coordinates using dagre for Y-ordering
 * while pinning X to semantic lane columns so the 5 lanes stay crisp.
 */
export function layoutOeg(
  graph: OegGraph,
  opts: {
    selectedNodeId: string | null;
    highlightedNodeIds: Set<string>;
    highlightedEdgeIds: Set<string>;
    visibleNodeIds?: Set<string> | null;
  }
): { nodes: Node<OegFlowNodeData>[]; edges: Edge<OegFlowEdgeData>[] } {
  const g = new dagre.graphlib.Graph();
  g.setDefaultEdgeLabel(() => ({}));
  g.setGraph({ rankdir: "LR", nodesep: 32, ranksep: 72 });

  const activeNodes = opts.visibleNodeIds
    ? graph.nodes.filter((n) => opts.visibleNodeIds!.has(n.id))
    : graph.nodes;
  const activeIdSet = new Set(activeNodes.map((n) => n.id));
  const activeEdges = graph.edges.filter(
    (e) => activeIdSet.has(e.source) && activeIdSet.has(e.target)
  );

  for (const n of activeNodes) {
    g.setNode(n.id, { width: NODE_WIDTH, height: NODE_HEIGHT });
  }
  for (const e of activeEdges) {
    g.setEdge(e.source, e.target);
  }
  dagre.layout(g);

  // Pin X strictly by semantic lane and resolve any vertical overlaps inside each lane.
  const laneBuckets = new Map<number, Array<{ id: string; rawY: number }>>();
  for (const n of activeNodes) {
    const pos = g.node(n.id) as { x: number; y: number } | undefined;
    const rawY = pos?.y ?? 0;
    const bucket = laneBuckets.get(n.lane) ?? [];
    bucket.push({ id: n.id, rawY });
    laneBuckets.set(n.lane, bucket);
  }

  const finalY = new Map<string, number>();
  for (const bucket of laneBuckets.values()) {
    bucket.sort((a, b) => a.rawY - b.rawY);
    let cursor = 56;
    for (const item of bucket) {
      const y = Math.max(cursor, item.rawY);
      finalY.set(item.id, y);
      cursor = y + NODE_HEIGHT + 28;
    }
  }

  const hasSelection = opts.selectedNodeId !== null;

  const nodes: Node<OegFlowNodeData>[] = activeNodes.map((n) => {
    const isSelected = n.id === opts.selectedNodeId;
    const isHighlighted = hasSelection && opts.highlightedNodeIds.has(n.id);
    const dimmed = hasSelection && !isHighlighted;
    return {
      id: n.id,
      type: "oegNode",
      position: {
        x: LANE_X[n.lane] ?? 0,
        y: finalY.get(n.id) ?? 56,
      },
      data: {
        oeg: n,
        selected: isSelected,
        highlighted: isHighlighted,
        dimmed,
      },
    };
  });

  const edges: Edge<OegFlowEdgeData>[] = activeEdges.map((e) => {
    const isHighlighted = hasSelection && opts.highlightedEdgeIds.has(e.id);
    const dimmed = hasSelection && !isHighlighted;
    return {
      id: e.id,
      source: e.source,
      target: e.target,
      type: "oegEdge",
      animated: isHighlighted && e.edgeType === "cited_as_evidence",
      style: pickEdgeStyle(e.dashed, Boolean(e.insufficientEvidence), isHighlighted, dimmed),
      data: {
        label: e.label,
        insufficientEvidence: e.insufficientEvidence,
        highlighted: isHighlighted,
        dimmed,
      },
    };
  });

  return { nodes, edges };
}
