import type { UnitTraceItem } from "../../lib/api";
import { formatClock, formatMsAsSec } from "../../lib/format";
import styles from "./UnitSwimlane.module.css";

interface UnitSwimlaneProps {
  trace: UnitTraceItem;
  machineOrder: string[];
}

/**
 * Time-axis swimlane of one unit's journey across M1–M5,
 * clearly marking FIFO-inferred visits and inline inspection verdicts.
 */
export function UnitSwimlane({ trace, machineOrder }: UnitSwimlaneProps) {
  const visits = trace.visits;
  if (visits.length === 0) {
    return (
      <div className={styles.empty}>No recorded visits for unit {trace.unit_id}.</div>
    );
  }

  const minTs = Math.min(...visits.map((v) => v.in_ts));
  const maxTs = Math.max(...visits.map((v) => v.out_ts ?? v.in_ts + 1000));
  const span = Math.max(1000, maxTs - minTs);

  return (
    <section className={styles.wrap} aria-label={`Swimlane for ${trace.unit_id}`}>
      <div className={styles.head}>
        <div>
          <h3 className="mono">{trace.unit_id}</h3>
          <span className={styles.meta}>
            {visits.length} visit(s) · {formatClock(minTs)} → {formatClock(maxTs)} (
            {formatMsAsSec(span)})
          </span>
        </div>
        <span
          className={`${styles.verdict} ${
            trace.verdict === "ok"
              ? styles.ok
              : trace.verdict === "defect"
                ? styles.defect
                : styles.uninspected
          }`}
        >
          {trace.verdict ? trace.verdict.toUpperCase() : "UNINSPECTED"}
        </span>
      </div>

      <div className={styles.lanes}>
        {machineOrder.map((mid) => {
          const laneVisits = visits.filter((v) => v.machine_id === mid);
          return (
            <div key={mid} className={styles.lane}>
              <span className={styles.machine}>{mid}</span>
              <div className={styles.track}>
                {laneVisits.map((v, idx) => {
                  const endTs = v.out_ts ?? v.in_ts + span * 0.04;
                  const leftPct = ((v.in_ts - minTs) / span) * 100;
                  const widthPct = Math.max(2.5, ((endTs - v.in_ts) / span) * 100);
                  const durMs = v.out_ts ? Math.max(0, v.out_ts - v.in_ts) : null;
                  return (
                    <div
                      key={`${v.machine_id}-${v.in_ts}-${idx}`}
                      className={`${styles.bar} ${v.inferred ? styles.inferred : ""} ${v.verdict === "defect" ? styles.barDefect : v.verdict === "ok" ? styles.barOk : ""}`}
                      style={{ left: `${leftPct}%`, width: `${Math.min(100 - leftPct, widthPct)}%` }}
                      title={`${mid}: ${formatClock(v.in_ts)} → ${v.out_ts ? formatClock(v.out_ts) : "open"}${v.inferred ? " (inferred)" : ""}${v.verdict ? ` · ${v.verdict.toUpperCase()}` : ""}`}
                    >
                      <span className={styles.barText}>
                        {v.inferred ? "inf" : ""}
                        {v.verdict ? ` ${v.verdict.toUpperCase()}` : ""}
                        {durMs !== null ? ` ${formatMsAsSec(durMs, 1)}` : ""}
                      </span>
                    </div>
                  );
                })}
              </div>
            </div>
          );
        })}
      </div>

      <div className={styles.legend}>
        <span className={styles.legItem}>
          <i className={`${styles.swatch} ${styles.swObserved}`} /> Observed visit
        </span>
        <span className={styles.legItem}>
          <i className={`${styles.swatch} ${styles.swInferred}`} /> Inferred visit (FIFO)
        </span>
        <span className={styles.legItem}>
          <i className={`${styles.swatch} ${styles.swOk}`} /> Verdict OK
        </span>
        <span className={styles.legItem}>
          <i className={`${styles.swatch} ${styles.swDefect}`} /> Verdict DEFECT
        </span>
      </div>
    </section>
  );
}
