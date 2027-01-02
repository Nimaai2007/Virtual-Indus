import dagre from "@dagrejs/dagre";
import type { Edge, Node } from "@xyflow/react";
import type { OegGraph } from "../../lib/buildEvidenceGraph";
import type { OegFlowNodeData } from "./OegNodeTypes";

const NODE_WIDTH = 216;
const NODE_HEIGHT = 78;
const LANE_X = [0, 290, 580, 870, 1160] as const;

export const LANE_LABELS = [
  { lane: 0, title: "Line" },
  { lane: 1, title: "Events & units" },
  { lane: 2, title: "Incident & associations" },
  { lane: 3, title: "Recommendation" },
  { lane: 4, title: "Decision" },
] as const;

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
): { nodes: Node<OegFlowNodeData>[]; edges: Edge[] } {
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

  const edges: Edge[] = activeEdges.map((e) => {
    const isHighlighted = hasSelection && opts.highlightedEdgeIds.has(e.id);
    const dimmed = hasSelection && !isHighlighted;
    return {
      id: e.id,
      source: e.source,
      target: e.target,
      label: e.label,
      type: "smoothstep",
      animated: isHighlighted && e.edgeType === "cited_as_evidence",
      style: {
        stroke: isHighlighted
          ? "#9c3d26"
          : e.insufficientEvidence
            ? "#6b6e90"
            : "#3d405b",
        strokeWidth: isHighlighted ? 2.4 : e.dashed ? 1.8 : 1.5,
        strokeDasharray: e.dashed ? "6 4" : undefined,
        opacity: dimmed ? 0.2 : 1,
      },
      labelStyle: {
        fill: "#3d405b",
        fontSize: 10,
        fontWeight: 600,
        opacity: dimmed ? 0.25 : 1,
      },
      labelBgStyle: {
        fill: e.insufficientEvidence ? "#f8ebd1" : "#f4f1de",
        stroke: "#3d405b",
        strokeWidth: 0.75,
        fillOpacity: 0.96,
      },
      labelBgPadding: [4, 2] as [number, number],
    };
  });

  return { nodes, edges };
}
