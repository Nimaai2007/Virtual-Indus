import { Handle, type NodeProps, Position } from "@xyflow/react";
import type { OegNode } from "../../lib/buildEvidenceGraph";
import { formatProvenance } from "../../lib/format";
import styles from "./OegNodeTypes.module.css";

export interface OegFlowNodeData extends Record<string, unknown> {
  oeg: OegNode;
  highlighted: boolean;
  dimmed: boolean;
  selected: boolean;
}

/**
 * Custom React Flow node renderer giving each of the 8 OEG node types
 * a distinct geometric silhouette, border style, and provenance tag.
 */
export function OegCustomNode({ data }: NodeProps) {
  const { oeg, highlighted, dimmed, selected } = data as OegFlowNodeData;
  const unresolved = Boolean(oeg.unresolved);

  const shapeClass = styles[`shape_${oeg.nodeType}`] ?? "";
  const stateClass = [
    styles.node,
    shapeClass,
    unresolved ? `${styles.unresolved} hatch-unknown` : "",
    highlighted ? styles.highlighted : "",
    dimmed ? styles.dimmed : "",
    selected ? styles.selected : "",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <div className={stateClass} data-testid={`oeg-node-${oeg.id}`}>
      <Handle type="target" position={Position.Left} className={styles.handle} />
      <div className={styles.topRow}>
        <span className={styles.typeLabel}>{oeg.nodeType}</span>
        {oeg.provenance && !unresolved && (
          <span className={styles.provTag}>{formatProvenance(oeg.provenance)}</span>
        )}
      </div>
      <div className={`${styles.title} mono`}>{oeg.label}</div>
      <div className={styles.sub}>{oeg.subtitle}</div>
      <Handle type="source" position={Position.Right} className={styles.handle} />
    </div>
  );
}

export const OEG_NODE_TYPES = {
  oegNode: OegCustomNode,
};
