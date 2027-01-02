import { useMemo } from "react";
import { getStateVisual } from "../lib/stateVisuals";
import { useTwinStore } from "../store/useTwinStore";
import { BufferTank } from "./BufferTank";
import { StateGlyph } from "./StateGlyph";
import styles from "./LineRibbon.module.css";

/**
 * Persistent five-node serial line ribbon pinned below the top status strip.
 * Clicking any machine selects it across every tab.
 */
export function LineRibbon() {
  const liveState = useTwinStore((s) => s.lineState);
  const replay = useTwinStore((s) => s.replay);
  const bottleneck = useTwinStore((s) =>
    s.replay.active && s.replay.bottleneck ? s.replay.bottleneck : s.bottleneck
  );
  const selectedMachineId = useTwinStore((s) => s.selectedMachineId);
  const setSelectedMachineId = useTwinStore((s) => s.setSelectedMachineId);

  const lineState = replay.active && replay.lineState ? replay.lineState : liveState;

  const bufferByUpstream = useMemo(() => {
    const map = new Map<string, NonNullable<typeof lineState>["buffers"][number]>();
    for (const b of lineState?.buffers ?? []) {
      map.set(b.upstream_machine_id, b);
    }
    return map;
  }, [lineState]);

  const reportedBn =
    bottleneck?.status === "verdict" ? bottleneck.reported_bottleneck_machine_id : null;
  const pendingBn = bottleneck?.pending_candidate_machine_id ?? null;

  if (!lineState) {
    return (
      <div className={styles.ribbon} aria-label="Line ribbon loading">
        <span className={styles.empty}>Waiting for twin core /state response…</span>
      </div>
    );
  }

  return (
    <nav className={styles.ribbon} aria-label="Serial line station selector">
      <div className={styles.track}>
        {lineState.machines.map((machine, idx) => {
          const buf = bufferByUpstream.get(machine.machine_id);
          const isStale = Boolean(machine.stale || machine.state === "UNKNOWN");
          const vis = getStateVisual(machine.state, isStale);
          const isSelected = selectedMachineId === machine.machine_id;
          const isBn = reportedBn === machine.machine_id;
          const isPending = pendingBn === machine.machine_id && !isBn;

          return (
            <div key={machine.machine_id} className={styles.pair}>
              <button
                type="button"
                className={`${styles.node} ${isStale ? "hatch-unknown" : ""} ${isSelected ? styles.selected : ""} ${isBn ? styles.bottleneck : ""} ${isPending ? styles.pendingBn : ""} ${machine.state === "STARVED" && !isStale ? styles.starvedPulse : ""}`}
                style={
                  isStale
                    ? undefined
                    : {
                        backgroundColor: vis.tintHex,
                      }
                }
                onClick={() =>
                  setSelectedMachineId(isSelected ? null : machine.machine_id)
                }
                aria-pressed={isSelected}
                title={`${machine.machine_id}: ${machine.state}${machine.stale_reason ? ` (${machine.stale_reason})` : ""}${isBn ? " · Reported bottleneck" : ""}${isPending ? " · Pending bottleneck candidate" : ""}`}
              >
                <span
                  className={`${styles.dot} ${machine.state === "DOWN" && !isStale ? styles.downBeacon : ""}`}
                  style={{
                    backgroundColor: vis.badgeBgHex,
                    color: vis.badgeInkHex,
                  }}
                >
                  <StateGlyph state={machine.state} stale={isStale} size={11} />
                </span>
                <span className={styles.id}>{machine.machine_id}</span>
                <span className={styles.stateLabel}>{machine.state}</span>
                {isBn && <span className={styles.bnTag}>BN</span>}
                {isPending && <span className={styles.pendingTag}>?</span>}
              </button>
              {buf && (
                <div className={styles.bufferWrap}>
                  <span className={styles.pipe} aria-hidden="true" />
                  <BufferTank buffer={buf} compact />
                  <span className={styles.pipe} aria-hidden="true" />
                </div>
              )}
              {!buf && idx < lineState.machines.length - 1 && (
                <span className={styles.pipe} aria-hidden="true" />
              )}
            </div>
          );
        })}
      </div>
    </nav>
  );
}
