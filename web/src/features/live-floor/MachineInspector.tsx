import { useMemo } from "react";
import { LossWaterfall } from "../../components/LossWaterfall";
import { PanelState } from "../../components/PanelState";
import { StateGlyph } from "../../components/StateGlyph";
import { getPlaceholderMachine } from "../../lib/constants";
import { formatDuration, formatPct, formatTime } from "../../lib/format";
import { getStateVisual } from "../../lib/stateVisuals";
import { useTwinStore } from "../../store/useTwinStore";
import { AgentInspectorSection } from "./AgentInspectorSection";
import styles from "./MachineInspector.module.css";

export function MachineInspector() {
  const liveState = useTwinStore((s) => s.lineState);
  const liveMetrics = useTwinStore((s) => s.metrics);
  const replay = useTwinStore((s) => s.replay);
  const events = useTwinStore((s) => s.events);
  const incidents = useTwinStore((s) => s.incidents);
  const selectedMachineId = useTwinStore((s) => s.selectedMachineId);
  const setSelectedMachineId = useTwinStore((s) => s.setSelectedMachineId);
  const setSelectedIncidentId = useTwinStore((s) => s.setSelectedIncidentId);
  const setActiveTab = useTwinStore((s) => s.setActiveTab);

  const lineState = replay.active && replay.lineState ? replay.lineState : liveState;
  const metrics = replay.active && replay.metrics ? replay.metrics : liveMetrics;

  const machine = useMemo(() => {
    if (!lineState) return null;
    if (selectedMachineId) {
      return lineState.machines.find((m) => m.machine_id === selectedMachineId) ?? null;
    }
    return lineState.machines[0] ?? null;
  }, [lineState, selectedMachineId]);

  const machineMetrics = useMemo(() => {
    if (!metrics || !machine) return null;
    return metrics.rolling_5m.machines.find((mm) => mm.machine_id === machine.machine_id) ?? null;
  }, [metrics, machine]);

  const machineEvents = useMemo(() => {
    if (!machine) return [];
    return events.filter((ev) => ev.machine_id === machine.machine_id).slice(-14).reverse();
  }, [events, machine]);

  const relatedIncidents = useMemo(() => {
    if (!machine) return [];
    return incidents.filter((i) => i.affected_machine_id === machine.machine_id);
  }, [incidents, machine]);

  if (!lineState || !machine) {
    return (
      <aside className={styles.panel} aria-label="Machine inspector">
        <PanelState
          kind="loading"
          title="Machine inspector"
          detail="Waiting for twin core /state snapshot."
        />
      </aside>
    );
  }

  const isStale = Boolean(machine.stale || machine.state === "UNKNOWN");
  const vis = getStateVisual(machine.state, isStale);
  const placeholder = getPlaceholderMachine(machine.machine_id);
  const timeInStateMs =
    machine.state_since_ts !== null && machine.state_since_ts !== undefined
      ? Math.max(0, lineState.as_of_ts - machine.state_since_ts)
      : null;

  return (
    <aside className={styles.panel} aria-label={`Inspector for ${machine.machine_id}`}>
      <div className={styles.header}>
        <div>
          <h2 className={styles.title}>{machine.machine_id}</h2>
          <p className={styles.placeholder}>
            {placeholder?.placeholderName ?? "Station (placeholder)"}
          </p>
        </div>
        <span
          className={`${styles.stateBadge} ${isStale ? "hatch-unknown" : ""}`}
          style={isStale ? undefined : { backgroundColor: vis.badgeBgHex, color: vis.badgeInkHex }}
        >
          <StateGlyph state={machine.state} stale={isStale} size={12} />
          <span>{machine.state}</span>
        </span>
      </div>

      <div className={styles.quickSwitch}>
        {lineState.machines.map((m) => (
          <button
            key={m.machine_id}
            type="button"
            className={`${styles.switchBtn} ${m.machine_id === machine.machine_id ? styles.switchActive : ""}`}
            onClick={() => setSelectedMachineId(m.machine_id)}
          >
            {m.machine_id}
          </button>
        ))}
      </div>

      <section className={styles.section}>
        <div className={styles.grid2}>
          <div className={styles.statBox}>
            <span className={styles.statLabel}>Time in state</span>
            <strong className={`${styles.statVal} mono`}>{formatDuration(timeInStateMs)}</strong>
          </div>
          <div className={styles.statBox}>
            <span className={styles.statLabel}>Active unit</span>
            <strong className={`${styles.statVal} mono`}>{machine.current_unit_id ?? "—"}</strong>
          </div>
        </div>
        <div className={styles.metaLine}>
          State since: <span className="mono">{formatTime(machine.state_since_ts)}</span>
        </div>
      </section>

      <section className={styles.section}>
        <div className={styles.sectionHead}>
          <h3>Rolling 5m OEE &amp; losses</h3>
          {machineMetrics?.unknown_data_present && (
            <span className={styles.unknownPill}>UNKNOWN present</span>
          )}
        </div>
        {!machineMetrics ? (
          <div className={styles.muted}>No metrics reported for this station yet.</div>
        ) : (
          <>
            <div className={styles.oeeRow}>
              <div className={styles.oeeCell}>
                <span>OEE</span>
                <strong className="mono">{formatPct(machineMetrics.oee)}</strong>
              </div>
              <div className={styles.oeeCell}>
                <span>A</span>
                <strong className="mono">{formatPct(machineMetrics.availability)}</strong>
              </div>
              <div className={styles.oeeCell}>
                <span>P</span>
                <strong className="mono">{formatPct(machineMetrics.performance)}</strong>
              </div>
              <div className={styles.oeeCell}>
                <span>Q</span>
                <strong className="mono">{formatPct(machineMetrics.quality)}</strong>
              </div>
            </div>
            <LossWaterfall
              losses={machineMetrics.losses}
              plannedTimeMs={machineMetrics.planned_time_ms}
              mode="waterfall"
            />
          </>
        )}
      </section>

      <section className={styles.section}>
        <h3>Related incidents ({relatedIncidents.length})</h3>
        {relatedIncidents.length === 0 ? (
          <div className={styles.muted}>No incidents linked to {machine.machine_id}.</div>
        ) : (
          <div className={styles.incList}>
            {relatedIncidents.map((inc) => (
              <button
                key={inc.incident_id}
                type="button"
                className={styles.incBtn}
                onClick={() => {
                  setSelectedIncidentId(inc.incident_id);
                  setActiveTab("incidents");
                }}
              >
                <strong>{inc.title}</strong>
                <span className={styles.muted}>
                  {inc.trigger} · {inc.status ?? "open"}
                </span>
              </button>
            ))}
          </div>
        )}
      </section>

      <AgentInspectorSection machine={machine} isStale={isStale} events={machineEvents} />
    </aside>
  );
}
