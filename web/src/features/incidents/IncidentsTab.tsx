import { useState } from "react";
import { PanelState } from "../../components/PanelState";
import { postDecision } from "../../lib/api";
import { formatTime, sanitizeDecisionNote } from "../../lib/format";
import { useTwinStore } from "../../store/useTwinStore";
import type { DecisionAction } from "../../types/contracts";
import { IncidentDetail } from "./IncidentDetail";
import styles from "./IncidentsTab.module.css";

export function IncidentsTab() {
  const incidents = useTwinStore((s) => s.incidents);
  const selectedIncidentId = useTwinStore((s) => s.selectedIncidentId);
  const setSelectedIncidentId = useTwinStore((s) => s.setSelectedIncidentId);
  const upsertIncident = useTwinStore((s) => s.upsertIncident);

  const [busyRecId, setBusyRecId] = useState<string | null>(null);
  const [decisionError, setDecisionError] = useState<string | null>(null);

  const activeIncident =
    incidents.find((i) => i.incident_id === selectedIncidentId) ?? incidents[0] ?? null;

  async function handleDecide(recommendationId: string, action: DecisionAction, note: string) {
    setBusyRecId(recommendationId);
    setDecisionError(null);
    try {
      const record = await postDecision(recommendationId, {
        decision: action,
        note: sanitizeDecisionNote(note),
        decided_by: "operator",
      });
      const current = incidents.find((i) => i.incident_id === record.incident_id);
      if (current) {
        upsertIncident({
          ...current,
          recommendations: (current.recommendations ?? []).map((rec) =>
            rec.recommendation_id === recommendationId
              ? { ...rec, latest_decision: record }
              : rec
          ),
        });
      }
    } catch (err) {
      setDecisionError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusyRecId(null);
    }
  }

  return (
    <div className={styles.page}>
      <div className={styles.head}>
        <h2>Incidents &amp; advisory decisions</h2>
        <span className={styles.sub}>
          Approve, reject, or defer records an operator decision in the twin core only — nothing actuates a machine.
        </span>
      </div>

      {incidents.length === 0 ? (
        <PanelState
          kind="empty"
          title="No incidents reported by API."
          detail="Incidents open automatically when machines enter DOWN, defect rate exceeds limit, bottleneck shifts, or OEE drops."
        />
      ) : (
        <div className={styles.grid}>
          <aside className={styles.list} aria-label="Incident list">
            {incidents.map((inc) => {
              const selected = activeIncident?.incident_id === inc.incident_id;
              return (
                <button
                  key={inc.incident_id}
                  type="button"
                  className={`${styles.item} ${selected ? styles.itemActive : ""}`}
                  onClick={() => setSelectedIncidentId(inc.incident_id)}
                >
                  <div className={styles.itemTop}>
                    <span className="mono">{inc.incident_id}</span>
                    <span className={styles.trigger}>{inc.trigger}</span>
                  </div>
                  <strong>{inc.title}</strong>
                  <span className={styles.itemMeta}>
                    {inc.affected_machine_id} · {inc.status ?? "open"} · {formatTime(inc.opened_ts)}
                  </span>
                </button>
              );
            })}
          </aside>

          {activeIncident && (
            <IncidentDetail
              incident={activeIncident}
              busyRecId={busyRecId}
              decisionError={decisionError}
              onDecide={(rid, action, note) => void handleDecide(rid, action, note)}
            />
          )}
        </div>
      )}
    </div>
  );
}
