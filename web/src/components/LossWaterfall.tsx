import type { LossBreakdown } from "../types/contracts";
import { formatMsAsSec } from "../lib/format";
import styles from "./LossWaterfall.module.css";

interface LossWaterfallProps {
  losses: LossBreakdown;
  plannedTimeMs: number;
  mode?: "stacked" | "waterfall";
}

interface LossItem {
  key: string;
  label: string;
  ms: number;
  className: string;
}

function getLossItems(losses: LossBreakdown): LossItem[] {
  return [
    { key: "producing", label: "Producing", ms: losses.producing_ms ?? 0, className: styles.producing },
    { key: "down", label: "Down", ms: losses.down_ms ?? 0, className: styles.down },
    { key: "blocked", label: "Blocked", ms: losses.blocked_ms ?? 0, className: styles.blocked },
    { key: "starved", label: "Starved", ms: losses.starved_ms ?? 0, className: styles.starved },
    { key: "setup", label: "Setup", ms: losses.setup_ms ?? 0, className: styles.setup },
    { key: "unknown", label: "Unknown", ms: losses.unknown_ms ?? 0, className: styles.unknown },
  ];
}

/**
 * Loss breakdown displayed as either a compact stacked strip or a full waterfall chart.
 */
export function LossWaterfall({ losses, plannedTimeMs, mode = "stacked" }: LossWaterfallProps) {
  const items = getLossItems(losses);
  const sumMs = items.reduce((acc, item) => acc + item.ms, 0);
  const denom = Math.max(1, plannedTimeMs, sumMs);

  if (mode === "stacked") {
    const visible = items.filter((i) => i.ms > 0);
    if (visible.length === 0) {
      return <div className={`${styles.emptyBar} hatch-unknown`} title="No recorded time in window" />;
    }
    return (
      <div
        className={styles.stackedBar}
        title={visible.map((i) => `${i.label}: ${formatMsAsSec(i.ms)}`).join(" | ")}
      >
        {visible.map((item) => (
          <div
            key={item.key}
            className={`${styles.segment} ${item.className}`}
            style={{ width: `${Math.max(1.5, (item.ms / denom) * 100)}%` }}
          />
        ))}
      </div>
    );
  }

  let runningOffset = 0;
  return (
    <div className={styles.waterfall}>
      {items.map((item) => {
        const leftPct = (runningOffset / denom) * 100;
        const widthPct = (item.ms / denom) * 100;
        runningOffset += item.ms;
        return (
          <div key={item.key} className={styles.wfRow}>
            <span className={styles.wfLabel}>{item.label}</span>
            <div className={styles.wfTrack}>
              {item.ms > 0 && (
                <div
                  className={`${styles.wfBar} ${item.className}`}
                  style={{
                    left: `${leftPct}%`,
                    width: `${Math.max(1, widthPct)}%`,
                  }}
                />
              )}
            </div>
            <span className={`${styles.wfValue} mono`}>{formatMsAsSec(item.ms)}</span>
          </div>
        );
      })}
      {(losses.planned_break_ms ?? 0) > 0 && (
        <div className={styles.wfRow}>
          <span className={styles.wfLabel}>Planned break</span>
          <div className={styles.wfTrack}>
            <span className={styles.breakNote}>excluded from planned time</span>
          </div>
          <span className={`${styles.wfValue} mono`}>
            {formatMsAsSec(losses.planned_break_ms)}
          </span>
        </div>
      )}
    </div>
  );
}
