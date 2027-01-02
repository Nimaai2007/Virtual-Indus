import { FlaskConical } from "lucide-react";
import { type FormEvent, useState } from "react";
import { PanelState } from "../../components/PanelState";
import { postWhatIf } from "../../lib/api";
import { formatNum, formatProvenance } from "../../lib/format";
import { useTwinStore } from "../../store/useTwinStore";
import type { WhatIfChange, WhatIfResult } from "../../types/contracts";
import { WhatIfControls } from "./WhatIfControls";
import { WhatIfRace } from "./WhatIfRace";
import styles from "./WhatIfTab.module.css";

export function WhatIfTab() {
  const lineState = useTwinStore((s) => s.lineState);
  const selectedMachineId = useTwinStore((s) => s.selectedMachineId);

  const machines = lineState?.machines.map((m) => m.machine_id) ?? ["M1", "M2", "M3", "M4", "M5"];
  const buffers = lineState?.buffers.map((b) => b.buffer_id) ?? ["B1", "B2", "B3", "B4"];

  const [machineId, setMachineId] = useState(selectedMachineId ?? "M3");
  const [cycleScale, setCycleScale] = useState(0.9);
  const [addedDowntimeSec, setAddedDowntimeSec] = useState(0);
  const [bufferId, setBufferId] = useState("B2");
  const [overrideBuffer, setOverrideBuffer] = useState(false);
  const [bufferCapacity, setBufferCapacity] = useState(8);
  const [horizonMin, setHorizonMin] = useState(15);
  const [replications, setReplications] = useState(3);
  const [seed, setSeed] = useState(42);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<WhatIfResult | null>(null);

  async function handleRun(e: FormEvent) {
    e.preventDefault();
    setLoading(true);
    setError(null);
    const changes: WhatIfChange[] = [];
    if (cycleScale !== 1 || addedDowntimeSec > 0) {
      changes.push({
        machine_id: machineId,
        cycle_time_scale: cycleScale,
        additional_downtime_ms: Math.round(addedDowntimeSec * 1000),
      });
    }
    if (overrideBuffer) {
      changes.push({ buffer_id: bufferId, buffer_capacity_override: bufferCapacity });
    }
    try {
      const resp = await postWhatIf({
        changes,
        horizon_minutes: horizonMin,
        replications,
        seed,
      });
      setResult(resp);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className={styles.page}>
      <div className={styles.head}>
        <div>
          <h2>What-if lab</h2>
          <span className={styles.sub}>
            On-demand counterfactuals via <code className="mono">POST /what-if</code>. Replications are kept low for the free Render tier.
          </span>
        </div>
        <span className={styles.provBadge}>Simulated outcome</span>
      </div>

      <div className={styles.grid}>
        <WhatIfControls
          machines={machines}
          buffers={buffers}
          machineId={machineId}
          onMachineId={setMachineId}
          cycleScale={cycleScale}
          onCycleScale={setCycleScale}
          addedDowntimeSec={addedDowntimeSec}
          onAddedDowntimeSec={setAddedDowntimeSec}
          overrideBuffer={overrideBuffer}
          onOverrideBuffer={setOverrideBuffer}
          bufferId={bufferId}
          onBufferId={setBufferId}
          bufferCapacity={bufferCapacity}
          onBufferCapacity={setBufferCapacity}
          horizonMin={horizonMin}
          onHorizonMin={setHorizonMin}
          replications={replications}
          onReplications={setReplications}
          seed={seed}
          onSeed={setSeed}
          loading={loading}
          onSubmit={(e) => void handleRun(e)}
        />

        <section className={styles.results} aria-label="Simulation results">
          {error && <PanelState kind="error" title="Simulation failed" detail={error} />}
          {!result && !loading && !error && (
            <PanelState
              kind="empty"
              title="No simulation run yet"
              detail="Adjust parameters on the left and click Run what-if simulation. Simulations never execute automatically."
            />
          )}
          {loading && (
            <PanelState
              kind="loading"
              title="Running discrete-event replications…"
              detail={`Executing ${replications} replication(s) over ${horizonMin} minutes on twin core.`}
            />
          )}
          {result && !loading && (
            <>
              <div className={styles.summaryBand}>
                <div>
                  <span className={styles.deltaLabel}>
                    <FlaskConical size={13} /> Delta throughput (
                    {formatProvenance(result.provenance ?? "simulated_outcome")})
                  </span>
                  <div className={styles.deltaVal}>
                    <span className="mono">
                      {result.delta_throughput_per_hour >= 0 ? "+" : ""}
                      {formatNum(result.delta_throughput_per_hour, 1)} u/hr
                    </span>
                    {result.delta_percent !== null && result.delta_percent !== undefined && (
                      <span className={styles.deltaPct}>
                        ({result.delta_percent >= 0 ? "+" : ""}
                        {formatNum(result.delta_percent, 1)}%)
                      </span>
                    )}
                  </div>
                </div>
                <span className={styles.simTag}>
                  {result.replications} runs · {result.horizon_minutes} min · seed {result.seed}
                </span>
              </div>

              <div className={styles.compareGrid}>
                {(
                  [
                    { label: "Baseline", data: result.baseline, cls: "" },
                    { label: "Counterfactual", data: result.counterfactual, cls: styles.cfCard },
                  ] as const
                ).map(({ label, data, cls }) => (
                  <div key={label} className={`${styles.statCard} ${cls}`}>
                    <h3>{label}</h3>
                    <dl className={styles.dl}>
                      <div>
                        <dt>Mean</dt>
                        <dd className="mono">{formatNum(data.mean_throughput_per_hour, 1)} u/hr</dd>
                      </div>
                      <div>
                        <dt>Min</dt>
                        <dd className="mono">{formatNum(data.min_throughput_per_hour, 1)} u/hr</dd>
                      </div>
                      <div>
                        <dt>Max</dt>
                        <dd className="mono">{formatNum(data.max_throughput_per_hour, 1)} u/hr</dd>
                      </div>
                      <div>
                        <dt>Mean good units</dt>
                        <dd className="mono">{formatNum(data.mean_good_units, 1)}</dd>
                      </div>
                    </dl>
                  </div>
                ))}
              </div>
              <WhatIfRace result={result} />
            </>
          )}
        </section>
      </div>
    </div>
  );
}
