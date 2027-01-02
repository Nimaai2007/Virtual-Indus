import {
  Background,
  BackgroundVariant,
  Controls,
  MiniMap,
  type Node,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { memo, useCallback, useEffect, useMemo, useRef } from "react";
import type { OegGraph, OegNode } from "../../lib/buildEvidenceGraph";
import { LANE_LABELS, layoutOeg } from "./layoutOeg";
import { OEG_EDGE_TYPES } from "./OegEdge";
import { OEG_NODE_TYPES } from "./OegNodeTypes";
import styles from "./OegCanvas.module.css";

const FIT_VIEW_OPTS = { padding: 0.18, duration: 200 };

function minimapNodeColor(n: Node): string {
  const oeg = n.data?.oeg as OegNode | undefined;
  if (oeg?.unresolved) return "#dbd8c9";
  const t = oeg?.nodeType;
  if (t === "machine") return "#3d405b";
  if (t === "incident") return "#9c3d26";
  if (t === "association") return "#f2cc8f";
  if (t === "recommendation") return "#81b29a";
  if (t === "decision") return "#c99c52";
  return "#6b6e90";
}

interface OegCanvasProps {
  graph: OegGraph;
  selectedNodeId: string | null;
  highlightedNodeIds: Set<string>;
  highlightedEdgeIds: Set<string>;
  visibleNodeIds: Set<string> | null;
  fitTrigger: number;
  onSelectNode: (node: OegNode | null) => void;
}

const OegFlowInner = memo(function OegFlowInner({
  graph,
  selectedNodeId,
  highlightedNodeIds,
  highlightedEdgeIds,
  visibleNodeIds,
  fitTrigger,
  onSelectNode,
}: OegCanvasProps) {
  const { fitView } = useReactFlow();
  const prevIncidentRef = useRef<string | null>(null);

  const { nodes, edges } = useMemo(
    () =>
      layoutOeg(graph, {
        selectedNodeId,
        highlightedNodeIds,
        highlightedEdgeIds,
        visibleNodeIds,
      }),
    [graph, selectedNodeId, highlightedNodeIds, highlightedEdgeIds, visibleNodeIds]
  );

  // Fit view only when the focused incident changes or operator explicitly presses Fit to view.
  // New live evidence streaming in never resets user pan/zoom.
  useEffect(() => {
    if (prevIncidentRef.current !== graph.focusedIncidentId) {
      prevIncidentRef.current = graph.focusedIncidentId;
      window.setTimeout(() => {
        void fitView(FIT_VIEW_OPTS);
      }, 40);
    }
  }, [graph.focusedIncidentId, fitView]);

  useEffect(() => {
    if (fitTrigger > 0) {
      void fitView(FIT_VIEW_OPTS);
    }
  }, [fitTrigger, fitView]);

  const handleNodeClick = useCallback(
    (_: React.MouseEvent, rfNode: Node) => {
      const match = graph.nodes.find((n) => n.id === rfNode.id) ?? null;
      onSelectNode(match);
    },
    [graph.nodes, onSelectNode]
  );

  const handlePaneClick = useCallback(() => {
    onSelectNode(null);
  }, [onSelectNode]);

  return (
    <div className={styles.wrap} data-testid="oeg-canvas">
      <div className={styles.laneBar} aria-hidden="true">
        {LANE_LABELS.map((lane) => (
          <span key={lane.lane} className={styles.lanePill}>
            {lane.title}
          </span>
        ))}
      </div>
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={OEG_NODE_TYPES}
        edgeTypes={OEG_EDGE_TYPES}
        onNodeClick={handleNodeClick}
        onPaneClick={handlePaneClick}
        nodesDraggable={false}
        nodesConnectable={false}
        minZoom={0.25}
        maxZoom={1.75}
      >
        <Background
          variant={BackgroundVariant.Dots}
          gap={20}
          size={1}
          color="rgba(61, 64, 91, 0.22)"
        />
        <MiniMap pannable zoomable nodeColor={minimapNodeColor} />
        <Controls showInteractive={false} />
      </ReactFlow>
    </div>
  );
});

export default function OegCanvas(props: OegCanvasProps) {
  return (
    <ReactFlowProvider>
      <OegFlowInner {...props} />
    </ReactFlowProvider>
  );
}
