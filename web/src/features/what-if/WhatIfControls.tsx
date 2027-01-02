import { Play } from "lucide-react";
import type { FormEvent } from "react";
import styles from "./WhatIfTab.module.css";

interface WhatIfControlsProps {
  machines: string[];
  buffers: string[];
  machineId: string;
  onMachineId: (v: string) => void;
  cycleScale: number;
  onCycleScale: (v: number) => void;
  addedDowntimeSec: number;
  onAddedDowntimeSec: (v: number) => void;
  overrideBuffer: boolean;
  onOverrideBuffer: (v: boolean) => void;
  bufferId: string;
  onBufferId: (v: string) => void;
  bufferCapacity: number;
  onBufferCapacity: (v: number) => void;
  horizonMin: number;
  onHorizonMin: (v: number) => void;
  replications: number;
  onReplications: (v: number) => void;
  seed: number;
  onSeed: (v: number) => void;
  loading: boolean;
  onSubmit: (e: FormEvent) => void;
}

export function WhatIfControls(props: WhatIfControlsProps) {
  return (
    <form className={styles.controls} onSubmit={props.onSubmit}>
      <h3>Interventions (WhatIfRequest)</h3>

      <label className={styles.field}>
        <span className={styles.label}>Target machine (<code className="mono">machine_id</code>)</span>
        <select
          className="vi-input"
          value={props.machineId}
          onChange={(e) => props.onMachineId(e.target.value)}
        >
          {props.machines.map((mid) => (
            <option key={mid} value={mid}>
              {mid}
            </option>
          ))}
        </select>
      </label>

      <label className={styles.field}>
        <div className={styles.labelRow}>
          <span>Cycle time scale (multiplier)</span>
          <strong className="mono">{props.cycleScale.toFixed(2)}×</strong>
        </div>
        <input
          type="range"
          min={0.5}
          max={2.0}
          step={0.05}
          value={props.cycleScale}
          onChange={(e) => props.onCycleScale(Number(e.target.value))}
          className={styles.slider}
        />
      </label>

      <label className={styles.field}>
        <div className={styles.labelRow}>
          <span>Added downtime (seconds → ms)</span>
          <strong className="mono">
            {props.addedDowntimeSec}s ({Math.round(props.addedDowntimeSec * 1000)} ms)
          </strong>
        </div>
        <input
          type="range"
          min={0}
          max={300}
          step={5}
          value={props.addedDowntimeSec}
          onChange={(e) => props.onAddedDowntimeSec(Number(e.target.value))}
          className={styles.slider}
        />
      </label>

      <div className={styles.divider} />

      <label className={styles.checkRow}>
        <input
          type="checkbox"
          checked={props.overrideBuffer}
          onChange={(e) => props.onOverrideBuffer(e.target.checked)}
        />
        <span>Override buffer capacity (units)</span>
      </label>

      {props.overrideBuffer && (
        <>
          <label className={styles.field}>
            <span className={styles.label}>Buffer (<code className="mono">buffer_id</code>)</span>
            <select
              className="vi-input"
              value={props.bufferId}
              onChange={(e) => props.onBufferId(e.target.value)}
            >
              {props.buffers.map((bid) => (
                <option key={bid} value={bid}>
                  {bid}
                </option>
              ))}
            </select>
          </label>

          <label className={styles.field}>
            <div className={styles.labelRow}>
              <span>Buffer capacity</span>
              <strong className="mono">{props.bufferCapacity} units</strong>
            </div>
            <input
              type="range"
              min={1}
              max={20}
              step={1}
              value={props.bufferCapacity}
              onChange={(e) => props.onBufferCapacity(Number(e.target.value))}
              className={styles.slider}
            />
          </label>
        </>
      )}

      <div className={styles.divider} />

      <label className={styles.field}>
        <div className={styles.labelRow}>
          <span>Horizon (minutes)</span>
          <strong className="mono">{props.horizonMin} min</strong>
        </div>
        <input
          type="range"
          min={5}
          max={60}
          step={5}
          value={props.horizonMin}
          onChange={(e) => props.onHorizonMin(Number(e.target.value))}
          className={styles.slider}
        />
      </label>

      <label className={styles.field}>
        <div className={styles.labelRow}>
          <span>Replications (low for free Render tier)</span>
          <strong className="mono">{props.replications} runs</strong>
        </div>
        <input
          type="range"
          min={1}
          max={10}
          step={1}
          value={props.replications}
          onChange={(e) => props.onReplications(Number(e.target.value))}
          className={styles.slider}
        />
      </label>

      <label className={styles.field}>
        <span className={styles.label}>RNG seed (<code className="mono">seed</code>)</span>
        <input
          type="number"
          className="vi-input mono"
          value={props.seed}
          onChange={(e) => props.onSeed(Number(e.target.value) || 0)}
        />
      </label>

      <button type="submit" className="vi-btn vi-btn-indigo" disabled={props.loading}>
        <Play size={14} />
        <span>{props.loading ? "Running simulation…" : "Run what-if simulation"}</span>
      </button>
    </form>
  );
}
