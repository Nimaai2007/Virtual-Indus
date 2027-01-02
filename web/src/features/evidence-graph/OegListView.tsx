import type { OegGraph, OegNode } from "../../lib/buildEvidenceGraph";
import { formatProvenance, formatTime } from "../../lib/format";
import styles from "./OegListView.module.css";

interface OegListViewProps {
  graph: OegGraph;
  selectedNodeId: string | null;
  onSelectNode: (node: OegNode) => void;
}

/**
 * Accessible list view of the OEG (automatic default on narrow phone viewports).
 */
export function OegListView({ graph, selectedNodeId, onSelectNode }: OegListViewProps) {
  if (graph.nodes.length === 0) {
    return (
      <div className={styles.empty}>No graph nodes match the current filters.</div>
    );
  }

  return (
    <div className={styles.list}>
      {graph.nodes.map((node) => {
        const selected = node.id === selectedNodeId;
        const relCount = graph.edges.filter(
          (e) => e.source === node.id || e.target === node.id
        ).length;
        return (
          <button
            key={node.id}
            type="button"
            className={`${styles.row} ${node.unresolved ? "hatch-unknown" : ""} ${selected ? styles.selected : ""}`}
            onClick={() => onSelectNode(node)}
          >
            <div className={styles.top}>
              <span className={styles.type}>{node.nodeType}</span>
              {node.provenance && (
                <span className={styles.prov}>{formatProvenance(node.provenance)}</span>
              )}
              <span className={`${styles.time} mono`}>{formatTime(node.ts)}</span>
            </div>
            <strong className="mono">{node.label}</strong>
            <span className={styles.sub}>{node.subtitle}</span>
            <span className={styles.meta}>
              Machine: {node.machineId ?? "—"} · Edges: {relCount}
            </span>
          </button>
        );
      })}
    </div>
  );
}
