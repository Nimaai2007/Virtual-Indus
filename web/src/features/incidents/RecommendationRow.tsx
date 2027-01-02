import { useState } from "react";
import { formatProvenance, formatTime } from "../../lib/format";
import type { DecisionAction, RecommendationItem } from "../../types/contracts";
import styles from "./RecommendationRow.module.css";

interface RecommendationRowProps {
  rec: RecommendationItem;
  busy: boolean;
  onDecide: (recommendationId: string, action: DecisionAction, note: string) => void;
}

export function RecommendationRow({ rec, busy, onDecide }: RecommendationRowProps) {
  const [note, setNote] = useState("");

  return (
    <div className={styles.card}>
      <div className={styles.top}>
        <span className={`${styles.priority} ${styles[`p_${rec.priority}`]}`}>
          {rec.priority}
        </span>
        <span className={styles.prov}>
          {formatProvenance(rec.provenance ?? "recommendation")}
        </span>
        {rec.source && <span className={styles.source}>{rec.source}</span>}
      </div>

      <div className={styles.action}>{rec.action}</div>
      {rec.what_if_effect && (
        <div className={styles.effect}>Estimated what-if effect: {rec.what_if_effect}</div>
      )}

      {rec.latest_decision ? (
        <div className={styles.recorded}>
          Recorded: <strong>{rec.latest_decision.decision.toUpperCase()}</strong>
          {rec.latest_decision.note ? ` — "${rec.latest_decision.note}"` : ""} (
          {formatTime(rec.latest_decision.decided_at_ts)})
        </div>
      ) : (
        <div className={styles.controls}>
          <input
            type="text"
            className="vi-input"
            placeholder="Operator note (optional)"
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
          <div className={styles.btnRow}>
            <button
              type="button"
              className="vi-btn vi-btn-approve"
              disabled={busy}
              onClick={() => onDecide(rec.recommendation_id, "approve", note)}
            >
              Approve
            </button>
            <button
              type="button"
              className="vi-btn vi-btn-reject"
              disabled={busy}
              onClick={() => onDecide(rec.recommendation_id, "reject", note)}
            >
              Reject
            </button>
            <button
              type="button"
              className="vi-btn vi-btn-defer"
              disabled={busy}
              onClick={() => onDecide(rec.recommendation_id, "defer", note)}
            >
              Defer
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
