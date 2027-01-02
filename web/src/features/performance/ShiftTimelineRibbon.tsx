import { PLACEHOLDER_LINE_CONFIG } from "../../lib/constants";
import { formatDuration } from "../../lib/format";
import styles from "./ShiftTimelineRibbon.module.css";

interface ShiftTimelineRibbonProps {
  shiftStartTs: number | null;
  asOfTs: number | null;
}

/**
 * Shift timeline ribbon showing elapsed shift time and the planned mid-shift break
 * (explicitly marked as placeholder from config/line.yaml since core has no GET /config).
 */
export function ShiftTimelineRibbon({ shiftStartTs, asOfTs }: ShiftTimelineRibbonProps) {
  const totalMs = PLACEHOLDER_LINE_CONFIG.shiftDurationMs;
  const elapsedMs =
    shiftStartTs !== null && asOfTs !== null ? Math.max(0, Math.min(totalMs, asOfTs - shiftStartTs)) : 0;
  const elapsedPct = (elapsedMs / totalMs) * 100;

  return (
    <section className={styles.wrap} aria-label="Shift timeline ribbon">
      <div className={styles.header}>
        <h3>Shift timeline ribbon</h3>
        <span className={styles.note}>
          8h shift &amp; break schedule are placeholders from config/line.yaml (no GET /config API)
        </span>
      </div>

      <div className={styles.track}>
        {/* Elapsed bar */}
        <div className={styles.elapsed} style={{ width: `${elapsedPct}%` }} />

        {/* Planned breaks */}
        {PLACEHOLDER_LINE_CONFIG.plannedBreaks.map((brk) => {
          const left = (brk.startOffsetMs / totalMs) * 100;
          const width = Math.max(1.2, (brk.durationMs / totalMs) * 100);
          return (
            <div
              key={brk.id}
              className={styles.breakSeg}
              style={{ left: `${left}%`, width: `${width}%` }}
              title={`${brk.label}: ${formatDuration(brk.durationMs)} at +${formatDuration(brk.startOffsetMs)}`}
            />
          );
        })}

        {/* Current marker */}
        {elapsedMs > 0 && (
          <div className={styles.cursor} style={{ left: `${elapsedPct}%` }} />
        )}
      </div>

      <div className={styles.axis}>
        <span>0h</span>
        <span>2h</span>
        <span>4h (planned break)</span>
        <span>6h</span>
        <span>8h · elapsed {formatDuration(elapsedMs)}</span>
      </div>
    </section>
  );
}
