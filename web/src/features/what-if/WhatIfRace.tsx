import { Pause, Play, RotateCcw } from "lucide-react";
import { useEffect, useState } from "react";
import { formatNum } from "../../lib/format";
import type { WhatIfResult } from "../../types/contracts";
import styles from "./WhatIfRace.module.css";

interface WhatIfRaceProps {
  result: WhatIfResult;
}

/**
 * Before-and-after throughput race animation driven strictly by the
 * returned baseline vs counterfactual mean_throughput_per_hour figures.
 */
export function WhatIfRace({ result }: WhatIfRaceProps) {
  const [playing, setPlaying] = useState(false);
  const [progress, setProgress] = useState(0); // 0..1 of the faster lane

  const baseMean = Math.max(0, result.baseline.mean_throughput_per_hour);
  const cfMean = Math.max(0, result.counterfactual.mean_throughput_per_hour);
  const peak = Math.max(1, baseMean, cfMean);

  const baseTargetPct = (baseMean / peak) * 100;
  const cfTargetPct = (cfMean / peak) * 100;

  useEffect(() => {
    setPlaying(false);
    setProgress(1);
  }, [result.seed, baseMean, cfMean]);

  useEffect(() => {
    if (!playing) return;
    let raf = 0;
    const start = performance.now();
    const durationMs = 2600;
    function tick(now: number) {
      const p = Math.min(1, (now - start) / durationMs);
      setProgress(p);
      if (p < 1) {
        raf = requestAnimationFrame(tick);
      } else {
        setPlaying(false);
      }
    }
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [playing]);

  function replay() {
    const reduced =
      typeof window !== "undefined" &&
      (window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches ?? false);
    if (reduced) {
      setProgress(1);
      setPlaying(false);
      return;
    }
    setProgress(0);
    setPlaying(true);
  }

  return (
    <div className={styles.wrap}>
      <div className={styles.head}>
        <h4>Throughput race (baseline vs counterfactual)</h4>
        <div className={styles.btns}>
          <button
            type="button"
            className="vi-btn"
            onClick={() => (playing ? setPlaying(false) : replay())}
          >
            {playing ? <Pause size={12} /> : <Play size={12} />}
            <span>{playing ? "Pause" : "Animate"}</span>
          </button>
          <button
            type="button"
            className="vi-btn"
            onClick={() => {
              setPlaying(false);
              setProgress(0);
            }}
          >
            <RotateCcw size={12} />
            <span>Reset</span>
          </button>
        </div>
      </div>

      <div className={styles.lanes}>
        <div className={styles.lane}>
          <div className={styles.laneMeta}>
            <strong>Baseline</strong>
            <span className="mono">{formatNum(baseMean, 1)} u/hr</span>
          </div>
          <div className={styles.track}>
            <div
              className={`${styles.runner} ${styles.baseRunner}`}
              style={{ width: `${baseTargetPct * progress}%` }}
            />
          </div>
        </div>

        <div className={styles.lane}>
          <div className={styles.laneMeta}>
            <strong>Counterfactual</strong>
            <span className="mono">{formatNum(cfMean, 1)} u/hr</span>
          </div>
          <div className={styles.track}>
            <div
              className={`${styles.runner} ${cfMean >= baseMean ? styles.gainRunner : styles.lossRunner}`}
              style={{ width: `${cfTargetPct * progress}%` }}
            />
          </div>
        </div>
      </div>
    </div>
  );
}
