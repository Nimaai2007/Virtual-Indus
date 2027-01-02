import { Fragment, useMemo, useState } from "react";
import { LossWaterfall } from "../../components/LossWaterfall";
import { PanelState } from "../../components/PanelState";
import { formatNum, formatPct } from "../../lib/format";
import { useTwinStore } from "../../store/useTwinStore";
import type { MachineMetrics, WindowMetrics } from "../../types/contracts";
import { BottleneckCompare } from "./BottleneckCompare";
import { ShiftTimelineRibbon } from "./ShiftTimelineRibbon";
import styles from "./PerformanceTab.module.css";

export function PerformanceTab() {
  const liveMetrics = useTwinStore((s) => s.metrics);
  const liveBottleneck = useTwinStore((s) => s.bottleneck);
  const liveState = useTwinStore((s) => s.lineState);
  const replay = useTwinStore((s) => s.replay);
  const selectedMachineId = useTwinStore((s) => s.selectedMachineId);
  const setSelectedMachineId = useTwinStore((s) => s.setSelectedMachineId);

  const [windowTab, setWindowTab] = useState<"rolling_5m" | "shift">("rolling_5m");
  const [expandedMachine, setExpandedMachine] = useState<string | null>(null);

  const metrics = replay.active && replay.metrics ? replay.metrics : liveMetrics;
  const bottleneck = replay.active && replay.bottleneck ? replay.bottleneck : liveBottleneck;
  const lineState = replay.active && replay.lineState ? replay.lineState : liveState;

  const activeWindow: WindowMetrics | null = useMemo(() => {
    if (!metrics) return null;
    return windowTab === "rolling_5m" ? metrics.rolling_5m : metrics.shift;
  }, [metrics, windowTab]);

  const machineIds = (lineState?.machines ?? []).map((m) => m.machine_id);

  return (
    <div className={styles.page}>
      {/* Dominant KPI band */}
      <section className={styles.hero} aria-label="Line throughput summary">
        <div>
          <span className={styles.heroLabel}>Line throughput ({windowTab === "rolling_5m" ? "rolling 5 min" : "shift"})</span>
          <div className={styles.heroValue}>
            {activeWindow &&
            activeWindow.line_throughput_per_hour !== null &&
            activeWindow.line_throughput_per_hour !== undefined ? (
              <>
                <span className="mono">{formatNum(activeWindow.line_throughput_per_hour, 1)}</span>
                <span className={styles.unit}>good units/hr</span>
              </>
            ) : (
              <span className="mono">—</span>
            )}
          </div>
          <div className={styles.heroSub}>
            {activeWindow
              ? `${activeWindow.good_units_out} good units out${
                  (activeWindow.uninspected_units_out ?? 0) > 0
                    ? ` · ${activeWindow.uninspected_units_out} uninspected`
                    : ""
                }`
              : "Waiting for /metrics response"}
          </div>
        </div>

        <div className={styles.windowToggle} role="tablist" aria-label="Metrics window">
          <button
            type="button"
            role="tab"
            aria-selected={windowTab === "rolling_5m"}
            className={`${styles.tabBtn} ${windowTab === "rolling_5m" ? styles.active : ""}`}
            onClick={() => setWindowTab("rolling_5m")}
          >
            Rolling 5m
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={windowTab === "shift"}
            className={`${styles.tabBtn} ${windowTab === "shift" ? styles.active : ""}`}
            onClick={() => setWindowTab("shift")}
          >
            Shift
          </button>
        </div>
      </section>

      <BottleneckCompare bottleneck={bottleneck} machineIds={machineIds} />

      <section className={styles.panel} aria-label="OEE and Loss Breakdown">
        <div className={styles.panelHead}>
          <h2>OEE &amp; loss breakdown per machine</h2>
          <span className={styles.muted}>
            Missing or unknown data renders as “—”, never 0%. Values reported by twin core only.
          </span>
        </div>

        {!activeWindow ? (
          <PanelState
            kind="loading"
            title="Waiting for /metrics response from API…"
          />
        ) : activeWindow.machines.length === 0 ? (
          <PanelState
            kind="empty"
            title="No machine metrics in this window yet."
          />
        ) : (
          <div className={styles.tableWrap}>
            <table className={styles.table}>
              <thead>
                <tr>
                  <th>Machine</th>
                  <th>OEE</th>
                  <th>A</th>
                  <th>P</th>
                  <th>Q</th>
                  <th>Good / Total</th>
                  <th>Loss stack (click row for waterfall)</th>
                </tr>
              </thead>
              <tbody>
                {activeWindow.machines.map((mm: MachineMetrics) => {
                  const isExp =
                    expandedMachine === mm.machine_id || selectedMachineId === mm.machine_id;
                  return (
                    <Fragment key={mm.machine_id}>
                      <tr
                        className={`${styles.row} ${isExp ? styles.rowSelected : ""}`}
                        onClick={() => {
                          setSelectedMachineId(mm.machine_id);
                          setExpandedMachine((prev) =>
                            prev === mm.machine_id ? null : mm.machine_id
                          );
                        }}
                      >
                        <td>
                          <strong>{mm.machine_id}</strong>
                          {mm.unknown_data_present && (
                            <span className={styles.unkBadge}>UNKNOWN</span>
                          )}
                        </td>
                        <td className="mono"><strong>{formatPct(mm.oee)}</strong></td>
                        <td className="mono">{formatPct(mm.availability)}</td>
                        <td className="mono">{formatPct(mm.performance)}</td>
                        <td className="mono">{formatPct(mm.quality)}</td>
                        <td className="mono">
                          {mm.good_count}/{mm.total_count}
                        </td>
                        <td className={styles.lossCol}>
                          <LossWaterfall
                            losses={mm.losses}
                            plannedTimeMs={mm.planned_time_ms}
                            mode="stacked"
                          />
                        </td>
                      </tr>
                      {isExp && (
                        <tr className={styles.detailRow}>
                          <td colSpan={7}>
                            <div className={styles.waterfallWrap}>
                              <strong className={styles.wfTitle}>
                                {mm.machine_id} loss waterfall (planned {Math.round(mm.planned_time_ms / 1000)}s)
                              </strong>
                              <LossWaterfall
                                losses={mm.losses}
                                plannedTimeMs={mm.planned_time_ms}
                                mode="waterfall"
                              />
                            </div>
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <ShiftTimelineRibbon
        shiftStartTs={metrics?.shift?.window_start_ts ?? null}
        asOfTs={metrics?.as_of_ts ?? null}
      />
    </div>
  );
}
