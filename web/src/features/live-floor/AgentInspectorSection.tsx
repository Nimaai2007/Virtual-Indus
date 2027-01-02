import { Cpu, Radio } from "lucide-react";
import { EvidenceChip } from "../../components/EvidenceChip";
import { formatEventSummary, formatTime } from "../../lib/format";
import type { LineEvent, MachineSnapshot } from "../../types/contracts";
import styles from "./MachineInspector.module.css";

interface AgentInspectorSectionProps {
  machine: MachineSnapshot;
  isStale: boolean;
  events: LineEvent[];
}

export function AgentInspectorSection({
  machine,
  isStale,
  events,
}: AgentInspectorSectionProps) {
  const outboxCount = machine.outbox_depth ?? 0;

  return (
    <>
      <section className={styles.section}>
        <div className={styles.sectionHead}>
          <h3>
            <Cpu size={13} strokeWidth={2.2} aria-hidden="true" /> Edge agent box
          </h3>
          <span className={isStale ? styles.agentDark : styles.agentLive}>
            <Radio size={11} strokeWidth={2.4} aria-hidden="true" />
            {isStale ? "Stale / offline" : "Online"}
          </span>
        </div>
        <div className={styles.agentCard}>
          <div className={styles.metaLine}>
            Last heartbeat:{" "}
            <span className="mono">{formatTime(machine.last_heartbeat_ts)}</span>
          </div>
          <div className={styles.metaLine}>
            Last event: <span className="mono">{formatTime(machine.last_event_ts)}</span>
          </div>
          <div className={styles.outboxRow}>
            <span>Outbox depth:</span>
            <strong className="mono">{machine.outbox_depth ?? "—"}</strong>
            <div className={styles.chipStack} aria-hidden="true">
              {Array.from({ length: Math.min(10, outboxCount) }, (_, idx) => (
                <span
                  key={idx}
                  className={`${styles.outboxChip} ${outboxCount >= 5 ? styles.outboxWarn : ""}`}
                />
              ))}
            </div>
          </div>
          {machine.stale_reason && (
            <div className={styles.warnText}>Stale reason: {machine.stale_reason}</div>
          )}
          {machine.clock_skew_flagged && (
            <div className={styles.warnText}>
              Clock skew: {machine.clock_skew_ms} ms (&gt;500 ms)
            </div>
          )}
          {(machine.data_quality_issues?.length ?? 0) > 0 && (
            <div className={styles.warnText}>
              DQ issues: {machine.data_quality_issues?.join(", ")}
            </div>
          )}
        </div>
      </section>

      <section className={styles.section}>
        <h3>Recent events ({events.length})</h3>
        {events.length === 0 ? (
          <div className={styles.muted}>No events received for {machine.machine_id} yet.</div>
        ) : (
          <div className={styles.ticker}>
            {events.map((ev) => (
              <div key={ev.event_id} className={styles.tickerRow}>
                <div className={styles.tickerTop}>
                  <EvidenceChip eventId={ev.event_id} compact />
                  <span className={styles.evType}>{ev.type}</span>
                </div>
                <div className={styles.tickerSummary}>
                  {formatEventSummary(
                    ev as unknown as { type: string; payload: Record<string, unknown> }
                  )}
                </div>
                {ev.type === "anomaly" && (
                  <div className={styles.anomalyMeta}>
                    val <strong className="mono">{ev.payload.value.toFixed(2)}</strong> · base{" "}
                    <strong className="mono">{ev.payload.baseline.toFixed(2)}</strong>
                    {ev.payload.threshold !== null && ev.payload.threshold !== undefined && (
                      <>
                        {" "}
                        · thr <strong className="mono">{ev.payload.threshold.toFixed(2)}</strong>
                      </>
                    )}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </section>
    </>
  );
}
