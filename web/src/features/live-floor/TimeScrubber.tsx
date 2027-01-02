import { History, Radio, RotateCcw } from "lucide-react";
import { useEffect, useState } from "react";
import { formatClock, formatTime } from "../../lib/format";
import { backToLive, loadReplaySnapshot } from "../../store/twinController";
import { useTwinStore } from "../../store/useTwinStore";
import styles from "./TimeScrubber.module.css";

export function TimeScrubber() {
  const liveState = useTwinStore((s) => s.lineState);
  const liveMetrics = useTwinStore((s) => s.metrics);
  const replay = useTwinStore((s) => s.replay);

  const minTs = liveMetrics?.shift?.window_start_ts ?? null;
  const maxTs = liveState?.as_of_ts ?? null;
  const hasRange = minTs !== null && maxTs !== null && maxTs > minTs;

  const [draftTs, setDraftTs] = useState<number | null>(null);

  useEffect(() => {
    if (!replay.active) {
      setDraftTs(null);
    } else if (replay.asOfTs !== null) {
      setDraftTs(replay.asOfTs);
    }
  }, [replay.active, replay.asOfTs]);

  if (!hasRange) {
    return (
      <div className={styles.bar}>
        <span className={styles.liveTag}>
          <Radio size={12} strokeWidth={2.4} aria-hidden="true" />
          LIVE
        </span>
        <span className={styles.unavailable}>
          History unavailable — waiting for shift window timestamps from the twin core.
        </span>
      </div>
    );
  }

  const sliderVal = Math.max(minTs, Math.min(maxTs, draftTs ?? (replay.active && replay.asOfTs ? replay.asOfTs : maxTs)));

  function commitTs(val: number) {
    if (maxTs === null) return;
    if (val >= maxTs - 500) {
      backToLive();
    } else {
      void loadReplaySnapshot(val);
    }
  }

  return (
    <div className={`${styles.bar} ${replay.active ? styles.replayBar : ""}`}>
      <div className={styles.modeBadge}>
        {replay.active ? (
          <span className={styles.replayTag}>
            <History size={12} strokeWidth={2.4} aria-hidden="true" />
            REPLAY
          </span>
        ) : (
          <span className={styles.liveTag}>
            <Radio size={12} strokeWidth={2.4} aria-hidden="true" />
            LIVE
          </span>
        )}
      </div>

      <div className={styles.trackWrap}>
        <span className={`${styles.bound} mono`}>{formatClock(minTs)}</span>
        <input
          type="range"
          aria-label="Replay timeline scrubber"
          className={styles.slider}
          min={minTs}
          max={maxTs}
          step={1000}
          value={sliderVal}
          onChange={(e) => setDraftTs(Number(e.target.value))}
          onMouseUp={(e) => commitTs(Number((e.target as HTMLInputElement).value))}
          onTouchEnd={(e) => commitTs(Number((e.target as HTMLInputElement).value))}
          onKeyUp={(e) => commitTs(Number((e.target as HTMLInputElement).value))}
        />
        <span className={`${styles.bound} mono`}>{formatClock(maxTs)}</span>
      </div>

      <div className={styles.right}>
        <span className={`${styles.current} mono`}>{formatTime(sliderVal)}</span>
        {replay.active && (
          <button type="button" className="vi-btn vi-btn-indigo" onClick={backToLive}>
            <RotateCcw size={12} strokeWidth={2.2} aria-hidden="true" />
            <span>Back to live</span>
          </button>
        )}
      </div>
    </div>
  );
}
