import { MessageSquareCode, Radio } from "lucide-react";
import { useMemo } from "react";
import { formatDataSource, formatTime } from "../lib/format";
import { useTwinStore } from "../store/useTwinStore";
import styles from "./StatusStrip.module.css";

export function StatusStrip() {
  const liveState = useTwinStore((s) => s.lineState);
  const replay = useTwinStore((s) => s.replay);
  const wsStatus = useTwinStore((s) => s.wsStatus);
  const incidents = useTwinStore((s) => s.incidents);
  const toggleAskDrawer = useTwinStore((s) => s.toggleAskDrawer);

  const lineState = replay.active && replay.lineState ? replay.lineState : liveState;

  const staleCount = useMemo(() => {
    if (!lineState) return 0;
    return lineState.machines.filter(
      (m) => m.stale || m.state === "UNKNOWN" || (m.data_quality_issues?.length ?? 0) > 0
    ).length;
  }, [lineState]);

  const openIncidentCount = useMemo(
    () => incidents.filter((i) => !i.status || i.status !== "resolved").length,
    [incidents]
  );

  const isMac =
    typeof navigator !== "undefined" && /Mac|iPhone|iPad/i.test(navigator.platform ?? "");

  return (
    <header className={styles.strip}>
      <div className={styles.primary}>
        <div className={styles.brand}>
          <span className={styles.lineTag}>Line {lineState?.line_id ?? "—"}</span>
          <span className={styles.sourceBadge} data-testid="data-source-badge">
            {formatDataSource(lineState?.data_source)}
          </span>
          {replay.active && <span className={styles.replayTag}>REPLAY</span>}
        </div>
        <div className={styles.metrics}>
          <div className={styles.item}>
            <span className={styles.label}>As of</span>
            <span className={`${styles.val} mono`}>{formatTime(lineState?.as_of_ts)}</span>
          </div>
          <div className={styles.item}>
            <span className={styles.label}>Events</span>
            <span className={`${styles.val} mono`}>{lineState?.total_events_applied ?? "—"}</span>
          </div>
          <div className={`${styles.item} ${staleCount > 0 ? styles.warnItem : ""}`}>
            <span className={styles.label}>Stale</span>
            <span className={`${styles.val} mono`}>{lineState ? staleCount : "—"}</span>
          </div>
          <div className={`${styles.item} ${openIncidentCount > 0 ? styles.alertItem : ""}`}>
            <span className={styles.label}>Open incidents</span>
            <span className={`${styles.val} mono`}>{openIncidentCount}</span>
          </div>
        </div>
      </div>

      <div className={styles.actions}>
        <span
          className={`${styles.streamPill} ${wsStatus === "connected" ? styles.connected : styles.disconnected}`}
        >
          <Radio size={12} strokeWidth={2.4} aria-hidden="true" />
          <span>Stream: {wsStatus}</span>
        </span>
        <button
          type="button"
          className={`vi-btn vi-btn-indigo ${styles.askBtn}`}
          onClick={toggleAskDrawer}
          aria-label="Ask the twin"
        >
          <MessageSquareCode size={14} strokeWidth={2} aria-hidden="true" />
          <span>Ask the twin</span>
          <kbd className={styles.kbd}>{isMac ? "⌘K" : "Ctrl+K"}</kbd>
        </button>
      </div>
    </header>
  );
}
