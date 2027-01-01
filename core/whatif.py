"""Seeded counterfactual what-if simulation backed by the shared DES engine."""

from __future__ import annotations

from contracts import (
    LineConfig,
    MachineState,
    ProvenanceTag,
    WhatIfMetricSummary,
    WhatIfRequest,
    WhatIfResult,
)
from plant import DESInitialSnapshot, SerialLineDES
from plant.des import DEFAULT_START_TS_MS

from .twin import TwinState


def build_live_snapshot(
    twin: TwinState,
    line_config: LineConfig,
    *,
    as_of_ts: int | None = None,
) -> tuple[int, DESInitialSnapshot]:
    """Capture live machine states, remaining cycle times, and buffer levels from TwinState."""
    eval_ts = (
        as_of_ts
        if as_of_ts is not None
        else (twin.last_event_ts if twin.last_event_ts is not None else DEFAULT_START_TS_MS)
    )
    machine_states: dict[str, MachineState] = {}
    machine_remaining_ms: dict[str, int] = {}

    for m_cfg in line_config.ordered_machines():
        eff_state, _, _ = twin.effective_machine_state(m_cfg.id, eval_ts)
        machine_states[m_cfg.id] = eff_state
        if eff_state == MachineState.PRODUCING:
            track = twin.machines[m_cfg.id]
            since = track.state_since_ts or eval_ts
            elapsed_ms = max(0, eval_ts - since)
            rem = max(
                100,
                int(round(m_cfg.nominal_cycle_ms - (elapsed_ms % m_cfg.nominal_cycle_ms))),
            )
            machine_remaining_ms[m_cfg.id] = rem

    buffer_levels = {buf.buffer_id: twin.buffer_level(buf) for buf in twin.buffers}
    return eval_ts, DESInitialSnapshot(
        machine_states=machine_states,
        machine_remaining_ms=machine_remaining_ms,
        buffer_levels=buffer_levels,
    )


def _summarize_replications(
    throughputs: list[float],
    good_units: list[int],
) -> WhatIfMetricSummary:
    return WhatIfMetricSummary(
        mean_throughput_per_hour=round(sum(throughputs) / len(throughputs), 4),
        min_throughput_per_hour=round(min(throughputs), 4),
        max_throughput_per_hour=round(max(throughputs), 4),
        mean_good_units=round(sum(good_units) / len(good_units), 4),
    )


def run_what_if(
    twin: TwinState,
    line_config: LineConfig,
    request: WhatIfRequest,
    *,
    as_of_ts: int | None = None,
) -> WhatIfResult:
    """Run N seeded baseline vs. counterfactual DES replications over H minutes."""
    machine_ids = {machine.id for machine in line_config.machines}
    buffer_ids = {buffer.id for buffer in line_config.buffers}
    for change in request.changes:
        if change.machine_id is not None and change.machine_id not in machine_ids:
            raise ValueError(f"Unknown machine_id {change.machine_id!r} in what-if change.")
        if change.buffer_id is not None and change.buffer_id not in buffer_ids:
            raise ValueError(f"Unknown buffer_id {change.buffer_id!r} in what-if change.")

    start_ts, snapshot = build_live_snapshot(twin, line_config, as_of_ts=as_of_ts)
    horizon_ms = max(1000, int(round(request.horizon_minutes * 60_000.0)))
    end_ts = start_ts + horizon_ms

    base_throughputs: list[float] = []
    base_good: list[int] = []
    cf_throughputs: list[float] = []
    cf_good: list[int] = []

    for rep in range(request.replications):
        rep_seed = request.seed + rep * 1009
        des_base = SerialLineDES(
            line_config,
            start_ts=start_ts,
            seed=rep_seed,
            initial_snapshot=snapshot,
            whatif_changes=[],
        )
        res_base = des_base.run(end_ts)
        base_throughputs.append(res_base.throughput_per_hour)
        base_good.append(res_base.good_units_out)

        des_cf = SerialLineDES(
            line_config,
            start_ts=start_ts,
            seed=rep_seed,
            initial_snapshot=snapshot,
            whatif_changes=request.changes,
        )
        res_cf = des_cf.run(end_ts)
        cf_throughputs.append(res_cf.throughput_per_hour)
        cf_good.append(res_cf.good_units_out)

    baseline_summary = _summarize_replications(base_throughputs, base_good)
    cf_summary = _summarize_replications(cf_throughputs, cf_good)
    delta_tph = round(
        cf_summary.mean_throughput_per_hour - baseline_summary.mean_throughput_per_hour,
        4,
    )
    delta_pct = (
        round((delta_tph / baseline_summary.mean_throughput_per_hour) * 100.0, 4)
        if baseline_summary.mean_throughput_per_hour > 0.0
        else None
    )

    return WhatIfResult(
        seed=request.seed,
        horizon_minutes=request.horizon_minutes,
        replications=request.replications,
        baseline=baseline_summary,
        counterfactual=cf_summary,
        delta_throughput_per_hour=delta_tph,
        delta_percent=delta_pct,
        provenance=ProvenanceTag.SIMULATED_OUTCOME,
    )
