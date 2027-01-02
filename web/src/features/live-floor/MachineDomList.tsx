import { BufferTank } from "../../components/BufferTank";
import { StateGlyph } from "../../components/StateGlyph";
import { getPlaceholderMachine } from "../../lib/constants";
import { formatTime } from "../../lib/format";
import { getStateVisual } from "../../lib/stateVisuals";
import { useTwinStore } from "../../store/useTwinStore";
import styles from "./MachineDomList.module.css";

/**
 * Accessible real-DOM production line summary mounted beside the 3D canvas
 * (and reused as the fallback when WebGL is unavailable).
 * Preserves test IDs `machine-card-M*` and `buffer-card-B*`.
 */
export function MachineDomList() {
  const liveState = useTwinStore((s) => s.lineState);
  const replay = useTwinStore((s) => s.replay);
  const selectedMachineId = useTwinStore((s) => s.selectedMachineId);
  const setSelectedMachineId = useTwinStore((s) => s.setSelectedMachineId);

  const lineState = replay.active && replay.lineState ? replay.lineState : liveState;

  if (!lineState) {
    return (
      <div className={styles.empty}>Waiting for twin core /state response...</div>
    );
  }

  const bufferByUpstream = new Map(
    lineState.buffers.map((b) => [b.upstream_machine_id, b])
  );

  return (
    <section className={styles.strip} aria-label="Production Line Machines and Buffers">
      {lineState.machines.map((machine) => {
        const buf = bufferByUpstream.get(machine.machine_id);
        const isStale = Boolean(machine.stale || machine.state === "UNKNOWN");
        const vis = getStateVisual(machine.state, isStale);
        const isSelected = selectedMachineId === machine.machine_id;
        const placeholder = getPlaceholderMachine(machine.machine_id);

        return (
          <div key={machine.machine_id} className={styles.pair}>
            <article
              data-testid={`machine-card-${machine.machine_id}`}
              className={`${styles.card} ${isStale ? "hatch-unknown" : ""} ${isSelected ? styles.selected : ""} ${machine.state === "STARVED" && !isStale ? styles.starved : ""}`}
              style={isStale ? undefined : { backgroundColor: vis.tintHex }}
              onClick={() => setSelectedMachineId(machine.machine_id)}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  setSelectedMachineId(machine.machine_id);
                }
              }}
              tabIndex={0}
              role="button"
              aria-pressed={isSelected}
            >
              <div className={styles.head}>
                <div>
                  <span className={styles.id}>{machine.machine_id}</span>
                  {placeholder && (
                    <span className={styles.role}>{placeholder.shortRole}</span>
                  )}
                </div>
                <span
                  className={`${styles.badge} ${machine.state === "DOWN" && !isStale ? styles.downBeacon : ""}`}
                  style={{
                    backgroundColor: vis.badgeBgHex,
                    color: vis.badgeInkHex,
                  }}
                >
                  <StateGlyph state={machine.state} stale={isStale} size={11} />
                  <span>{machine.state}</span>
                </span>
              </div>

              <div className={styles.kv}>
                <span>Unit</span>
                <strong className="mono">{machine.current_unit_id ?? "—"}</strong>
              </div>
              <div className={styles.kv}>
                <span>Outbox</span>
                <strong className="mono">{machine.outbox_depth ?? "—"}</strong>
              </div>
              <div className={styles.kv}>
                <span>Since</span>
                <span className="mono">{formatTime(machine.state_since_ts)}</span>
              </div>

              {isStale && (
                <div className={styles.note}>
                  Stale: {machine.stale_reason ?? "UNKNOWN"}
                </div>
              )}
              {(machine.data_quality_issues?.length ?? 0) > 0 && (
                <div className={styles.note}>
                  DQ: {machine.data_quality_issues?.join(", ")}
                </div>
              )}
              {machine.clock_skew_flagged && (
                <div className={styles.note}>
                  Clock skew: {machine.clock_skew_ms} ms
                </div>
              )}
            </article>

            {buf && (
              <BufferTank
                buffer={buf}
                testId={`buffer-card-${buf.buffer_id}`}
              />
            )}
          </div>
        );
      })}
    </section>
  );
}
