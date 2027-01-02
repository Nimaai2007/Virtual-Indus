import {
  Background,
  BackgroundVariant,
  Controls,
  MiniMap,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { useEffect, useMemo, useRef } from "react";
import type { OegGraph, OegNode } from "../../lib/buildEvidenceGraph";
import { LANE_LABELS, layoutOeg } from "./layoutOeg";
import { OEG_NODE_TYPES } from "./OegNodeTypes";
import styles from "./OegCanvas.module.css";

interface OegCanvasProps {
  graph: OegGraph;
  selectedNodeId: string | null;
  highlightedNodeIds: Set<string>;
  highlightedEdgeIds: Set<string>;
  visibleNodeIds: Set<string> | null;
  fitTrigger: number;
  onSelectNode: (node: OegNode | null) => void;
}

function OegFlowInner({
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
        void fitView({ padding: 0.18, duration: 200 });
      }, 40);
    }
  }, [graph.focusedIncidentId, fitView]);

  useEffect(() => {
    if (fitTrigger > 0) {
      void fitView({ padding: 0.18, duration: 200 });
    }
  }, [fitTrigger, fitView]);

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
        onNodeClick={(_, rfNode) => {
          const match = graph.nodes.find((n) => n.id === rfNode.id) ?? null;
          onSelectNode(match);
        }}
        onPaneClick={() => onSelectNode(null)}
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
        <MiniMap
          pannable
          zoomable
          nodeColor={(n) => {
            if (n.data?.oeg && (n.data.oeg as OegNode).unresolved) return "#dbd8c9";
            const t = (n.data?.oeg as OegNode | undefined)?.nodeType;
            if (t === "machine") return "#3d405b";
            if (t === "incident") return "#9c3d26";
            if (t === "association") return "#f2cc8f";
            if (t === "recommendation") return "#81b29a";
            if (t === "decision") return "#c99c52";
            return "#6b6e90";
          }}
        />
        <Controls showInteractive={false} />
      </ReactFlow>
    </div>
  );
}

export default function OegCanvas(props: OegCanvasProps) {
  return (
    <ReactFlowProvider>
      <OegFlowInner {...props} />
    </ReactFlowProvider>
  );
}
