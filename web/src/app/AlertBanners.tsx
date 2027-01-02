import { RotateCcw } from "lucide-react";
import { useMemo } from "react";
import { formatTime } from "../lib/format";
import { backToLive } from "../store/twinController";
import { useTwinStore } from "../store/useTwinStore";
import styles from "./AlertBanners.module.css";

export function AlertBanners() {
  const lineState = useTwinStore((s) => s.lineState);
  const wakingUp = useTwinStore((s) => s.wakingUp);
  const apiError = useTwinStore((s) => s.apiError);
  const wsStatus = useTwinStore((s) => s.wsStatus);
  const replay = useTwinStore((s) => s.replay);

  const staleMachines = useMemo(() => {
    const src = replay.active && replay.lineState ? replay.lineState : lineState;
    if (!src) return [];
    return src.machines.filter(
      (m) => m.stale || m.state === "UNKNOWN" || (m.data_quality_issues?.length ?? 0) > 0
    );
  }, [lineState, replay]);

  return (
    <div className={styles.stack}>
      {replay.active && (
        <div className={`${styles.banner} ${styles.replayBanner}`} role="status">
          <div className={styles.copy}>
            <strong>REPLAY MODE · As of {formatTime(replay.asOfTs)}</strong>
            <span className={styles.sub}>
              {replay.loading
                ? "Loading historical /state, /metrics, and /bottleneck…"
                : replay.error
                  ? `History unavailable: ${replay.error}`
                  : "Machine states, metrics, and bottleneck reflect this timestamp. Buffer levels, unit IDs, outbox depth, and DQ flags in /state remain live-head values."}
            </span>
          </div>
          <button
            type="button"
            className="vi-btn vi-btn-indigo"
            onClick={backToLive}
          >
            <RotateCcw size={13} strokeWidth={2.2} aria-hidden="true" />
            <span>Back to live</span>
          </button>
        </div>
      )}

      {wakingUp && (
        <div className={`${styles.banner} ${styles.infoBanner}`} role="status">
          Waking up the server…
        </div>
      )}

      {apiError && (
        <div className={`${styles.banner} ${styles.errorBanner}`} role="alert">
          API unreachable: {apiError}
        </div>
      )}

      {wsStatus === "disconnected" && !wakingUp && (
        <div className={`${styles.banner} ${styles.warnBanner}`} role="alert">
          Live WebSocket stream disconnected — displayed values may be stale until reconnected.
        </div>
      )}

      {staleMachines.length > 0 && (
        <div className={`${styles.banner} ${styles.warnBanner}`} role="alert">
          <strong>Missing / Stale Telemetry Warning:</strong>{" "}
          {staleMachines
            .map(
              (m) =>
                `${m.machine_id} (${m.state}${m.stale_reason ? `: ${m.stale_reason}` : ""}${
                  m.data_quality_issues && m.data_quality_issues.length > 0
                    ? ` [${m.data_quality_issues.join(", ")}]`
                    : ""
                })`
            )
            .join(" · ")}
        </div>
      )}

      {(lineState?.clock_skew_alerts?.length ?? 0) > 0 && (
        <div className={`${styles.banner} ${styles.warnBanner}`} role="alert">
          <strong>Clock Skew Flagged (&gt;500 ms):</strong>{" "}
          {lineState?.clock_skew_alerts
            ?.slice(-3)
            .map((a) => `${a.machine_id}: ${a.skew_ms} ms (${a.event_id})`)
            .join(" · ")}
        </div>
      )}
    </div>
  );
}
