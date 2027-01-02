import { Boxes, GitFork } from "lucide-react";
import { EvidenceChip } from "../../components/EvidenceChip";
import { formatPct, formatTime } from "../../lib/format";
import { showOnFloorAtTime } from "../../store/twinController";
import { useTwinStore } from "../../store/useTwinStore";
import type { DecisionAction, IncidentRecord } from "../../types/contracts";
import { RecommendationRow } from "./RecommendationRow";
import styles from "./IncidentDetail.module.css";

interface IncidentDetailProps {
  incident: IncidentRecord;
  busyRecId: string | null;
  decisionError: string | null;
  onDecide: (recommendationId: string, action: DecisionAction, note: string) => void;
}

export function IncidentDetail({
  incident,
  busyRecId,
  decisionError,
  onDecide,
}: IncidentDetailProps) {
  const setSelectedIncidentId = useTwinStore((s) => s.setSelectedIncidentId);
  const setActiveTab = useTwinStore((s) => s.setActiveTab);

  return (
    <article className={styles.detail}>
      <div className={styles.header}>
        <div>
          <div className={styles.tags}>
            <span className={`${styles.id} mono`}>{incident.incident_id}</span>
            <span className={styles.tag}>{incident.trigger}</span>
            <span className={styles.tag}>{incident.status ?? "open"}</span>
            <span className={styles.tag}>Machine: {incident.affected_machine_id}</span>
          </div>
          <h2>{incident.title}</h2>
          <p className={styles.summary}>{incident.summary}</p>
        </div>

        <div className={styles.headerBtns}>
          <button
            type="button"
            className="vi-btn"
            onClick={() => showOnFloorAtTime(incident.affected_machine_id, incident.opened_ts)}
          >
            <Boxes size={13} /> Show on 3D floor
          </button>
          <button
            type="button"
            className="vi-btn vi-btn-indigo"
            onClick={() => {
              setSelectedIncidentId(incident.incident_id);
              setActiveTab("evidence-graph");
            }}
          >
            <GitFork size={13} /> Open in graph
          </button>
        </div>
      </div>

      {/* Timeline */}
      <section className={styles.section}>
        <h3>Timeline</h3>
        <div className={styles.timeline}>
          <div>
            <span className={styles.tlLabel}>Opened:</span>{" "}
            <strong className="mono">{formatTime(incident.opened_ts)}</strong>
          </div>
          <div>
            <span className={styles.tlLabel}>Last updated:</span>{" "}
            <strong className="mono">{formatTime(incident.updated_ts)}</strong>
          </div>
        </div>
      </section>

      {/* Evidence chips */}
      <section className={styles.section}>
        <h3>Evidence events ({incident.evidence_event_ids?.length ?? 0})</h3>
        {(incident.evidence_event_ids?.length ?? 0) > 0 ? (
          <div className={styles.chips}>
            {incident.evidence_event_ids?.map((eid) => (
              <EvidenceChip key={eid} eventId={eid} />
            ))}
          </div>
        ) : (
          <div className={styles.muted}>No evidence event IDs attached.</div>
        )}
      </section>

      {/* Associations (never called causes) */}
      <section className={styles.section}>
        <h3>Exposure associations</h3>
        <p className={styles.advisory}>
          Unit-genealogy comparisons report observed associations only — never proven causes.
        </p>
        {(incident.exposure_comparisons?.length ?? 0) === 0 ? (
          <div className={styles.muted}>No upstream exposure comparisons attached.</div>
        ) : (
          <div className={styles.assocList}>
            {incident.exposure_comparisons?.map((exp, idx) => (
              <div
                key={`${exp.upstream_machine_id}-${exp.anomaly_signal}-${idx}`}
                className={`${styles.assocCard} ${exp.insufficient_evidence ? styles.assocInsufficient : ""}`}
              >
                <div className={styles.assocHead}>
                  <strong>
                    Association ({exp.upstream_machine_id} · {exp.anomaly_signal})
                  </strong>
                  {exp.insufficient_evidence && (
                    <span className={styles.insuffBadge}>insufficient evidence</span>
                  )}
                </div>
                <div>{exp.association_summary}</div>
                <div className={styles.assocStats}>
                  <span>
                    Exposed:{" "}
                    <strong className="mono">
                      {exp.exposed_total > 0 ? formatPct(exp.exposed_defect_rate, 1) : "—"} (
                      {exp.exposed_defects}/{exp.exposed_total})
                    </strong>
                  </span>
                  <span>
                    Unexposed:{" "}
                    <strong className="mono">
                      {exp.unexposed_total > 0 ? formatPct(exp.unexposed_defect_rate, 1) : "—"} (
                      {exp.unexposed_defects}/{exp.unexposed_total})
                    </strong>
                  </span>
                </div>
                {(exp.supporting_event_ids?.length ?? 0) > 0 && (
                  <div className={styles.chips}>
                    {exp.supporting_event_ids?.slice(0, 8).map((eid) => (
                      <EvidenceChip key={eid} eventId={eid} compact />
                    ))}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </section>

      {/* LLM explanation & status */}
      <section className={styles.section}>
        <div className={styles.llmHead}>
          <h3>LLM explanation</h3>
          <span className={styles.tag}>Status: {incident.llm_status ?? "pending"}</span>
        </div>
        {incident.llm_explanation ? (
          <div className={styles.llmCard}>
            <div className={styles.tags}>
              <span className={styles.tag}>Confidence: {incident.llm_explanation.confidence}</span>
              {incident.llm_explanation.insufficient_evidence && (
                <span className={styles.insuffBadge}>insufficient evidence</span>
              )}
            </div>
            <strong>{incident.llm_explanation.headline}</strong>
            {incident.llm_explanation.suspected_root_cause && (
              <div>Association: {incident.llm_explanation.suspected_root_cause}</div>
            )}
            {(incident.llm_explanation.evidence?.length ?? 0) > 0 && (
              <div className={styles.chips}>
                {incident.llm_explanation.evidence?.map((eid) => (
                  <EvidenceChip key={eid} eventId={eid} compact />
                ))}
              </div>
            )}
            {(incident.llm_explanation.unknowns?.length ?? 0) > 0 && (
              <ul className={styles.unknowns}>
                {incident.llm_explanation.unknowns?.map((u, i) => (
                  <li key={i}>{u}</li>
                ))}
              </ul>
            )}
          </div>
        ) : (
          <div className={styles.muted}>
            No LLM explanation attached yet (status: {incident.llm_status ?? "pending"}). Deterministic twin core facts remain active.
          </div>
        )}
      </section>

      {/* Advisory recommendations */}
      <section className={styles.section}>
        <h3>Recommendations &amp; operator decisions</h3>
        <p className={styles.advisory}>
          Decisions are recorded in the twin core only — nothing actuates a machine.
        </p>
        {decisionError && (
          <div className={styles.errorBox} role="alert">
            {decisionError}
          </div>
        )}
        {(incident.recommendations?.length ?? 0) === 0 ? (
          <div className={styles.muted}>No recommendations attached.</div>
        ) : (
          <div className={styles.recList}>
            {incident.recommendations?.map((rec) => (
              <RecommendationRow
                key={rec.recommendation_id}
                rec={rec}
                busy={busyRecId === rec.recommendation_id}
                onDecide={onDecide}
              />
            ))}
          </div>
        )}
      </section>
    </article>
  );
}
