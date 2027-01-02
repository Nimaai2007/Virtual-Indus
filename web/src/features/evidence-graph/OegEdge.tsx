import {
  BaseEdge,
  EdgeLabelRenderer,
  type EdgeProps,
  getSmoothStepPath,
} from "@xyflow/react";
import { memo } from "react";
import styles from "./OegEdge.module.css";

export interface OegFlowEdgeData extends Record<string, unknown> {
  label: string;
  insufficientEvidence?: boolean;
  dimmed?: boolean;
  highlighted?: boolean;
}

/**
 * Custom smoothstep edge that renders labels via HTML EdgeLabelRenderer instead of
 * React Flow's SVG EdgeText. Avoids the `getBBox()` hidden->visible flash/blink
 * whenever graph state updates or the canvas repaints.
 */
function OegEdgeInner({
  id,
  sourceX,
  sourceY,
  targetX,
  targetY,
  sourcePosition,
  targetPosition,
  style,
  data,
}: EdgeProps) {
  const [edgePath, labelX, labelY] = getSmoothStepPath({
    sourceX,
    sourceY,
    sourcePosition,
    targetX,
    targetY,
    targetPosition,
  });

  const edgeData = data as OegFlowEdgeData | undefined;
  const label = edgeData?.label;

  return (
    <>
      <BaseEdge id={id} path={edgePath} style={style} />
      {label && (
        <EdgeLabelRenderer>
          <div
            className={`${styles.label} ${edgeData?.insufficientEvidence ? styles.insufficient : ""} ${edgeData?.highlighted ? styles.highlighted : ""} ${edgeData?.dimmed ? styles.dimmed : ""}`}
            style={{
              transform: `translate(-50%, -50%) translate(${labelX}px, ${labelY}px)`,
            }}
          >
            {label}
          </div>
        </EdgeLabelRenderer>
      )}
    </>
  );
}

export const OegEdge = memo(OegEdgeInner);

export const OEG_EDGE_TYPES = {
  oegEdge: OegEdge,
};
