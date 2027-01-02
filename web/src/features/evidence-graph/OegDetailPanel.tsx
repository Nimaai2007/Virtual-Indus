import { Boxes, X } from "lucide-react";
import type { OegNode } from "../../lib/buildEvidenceGraph";
import { formatProvenance, formatTime } from "../../lib/format";
import { showOnFloorAtTime } from "../../store/twinController";
import styles from "./OegDetailPanel.module.css";

interface OegDetailPanelProps {
  node: OegNode | null;
  connectedCount: number;
  onClose: () => void;
}

export function OegDetailPanel({ node, connectedCount, onClose }: OegDetailPanelProps) {
  if (!node) {
    return (
      <aside className={styles.panel} aria-label="Node detail">
        <div className={styles.empty}>
          Click any node to inspect its payload, provenance, and upstream/downstream path.
        </div>
      </aside>
    );
  }

  const anomalyPayload =
    node.nodeType === "event" && node.meta.type === "anomaly"
      ? (node.meta.payload as Record<string, unknown> | undefined)
      : undefined;

  return (
    <aside className={styles.panel} aria-label={`Details for ${node.label}`}>
      <div className={styles.head}>
        <div>
          <span className={styles.kind}>{node.nodeType}</span>
          <h3 className={`${styles.title} mono`}>{node.label}</h3>
        </div>
        <button type="button" className="vi-btn" onClick={onClose} aria-label="Close detail">
          <X size={13} strokeWidth={2.4} />
        </button>
      </div>

      <p className={styles.sub}>{node.subtitle}</p>

      <dl className={styles.dl}>
        <div>
          <dt>Provenance</dt>
          <dd>{node.unresolved ? "UNKNOWN (not retained or not loaded)" : formatProvenance(node.provenance)}</dd>
        </div>
        <div>
          <dt>Machine</dt>
          <dd className="mono">{node.machineId ?? "—"}</dd>
        </div>
        <div>
          <dt>Timestamp</dt>
          <dd className="mono">{formatTime(node.ts)}</dd>
        </div>
        <div>
          <dt>Connected path</dt>
          <dd className="mono">{connectedCount} node(s)</dd>
        </div>
      </dl>

      {anomalyPayload && (
        <div className={styles.sensorBox}>
          <strong>Anomaly reading (from event payload)</strong>
          <div className="mono">
            {String(anomalyPayload.signal ?? "signal")}: value{" "}
            {typeof anomalyPayload.value === "number" ? anomalyPayload.value.toFixed(2) : "—"} ·
            baseline{" "}
            {typeof anomalyPayload.baseline === "number" ? anomalyPayload.baseline.toFixed(2) : "—"}
            {typeof anomalyPayload.threshold === "number"
              ? ` · threshold ${anomalyPayload.threshold.toFixed(2)}`
              : ""}
          </div>
        </div>
      )}

      {node.machineId && (
        <button
          type="button"
          className="vi-btn vi-btn-indigo"
          onClick={() => showOnFloorAtTime(node.machineId!, node.ts)}
        >
          <Boxes size={14} strokeWidth={2} aria-hidden="true" />
          <span>Show on 3D floor</span>
        </button>
      )}
    </aside>
  );
}
