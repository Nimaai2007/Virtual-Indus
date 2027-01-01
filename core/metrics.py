"""Exact rolling 5-minute and shift OEE, loss breakdown, and line throughput maths."""

from __future__ import annotations

from typing import Literal

from contracts import (
    InspectionVerdict,
    LineConfig,
    LossBreakdown,
    MachineMetrics,
    MachineState,
    MetricsResponse,
    ProvenanceTag,
    WindowMetrics,
)

from .twin import TwinState


def _clip_and_merge_intervals(
    intervals: list[tuple[int, int]],
    win_start: int,
    win_end: int,
) -> list[tuple[int, int]]:
    clipped: list[tuple[int, int]] = []
    for s, e in intervals:
        cs = max(win_start, s)
        ce = min(win_end, e)
        if ce > cs:
            clipped.append((cs, ce))
    if not clipped:
        return []
    clipped.sort()
    merged: list[tuple[int, int]] = [clipped[0]]
    for s, e in clipped[1:]:
        ps, pe = merged[-1]
        if s <= pe:
            merged[-1] = (ps, max(pe, e))
        else:
            merged.append((s, e))
    return merged


def _subtract_breaks(
    seg_start: int,
    seg_end: int,
    breaks: list[tuple[int, int]],
) -> int:
    """Return duration of `[seg_start, seg_end)` excluding planned break intervals."""
    total = seg_end - seg_start
    if total <= 0 or not breaks:
        return max(0, total)
    for b_start, b_end in breaks:
        ov_s = max(seg_start, b_start)
        ov_e = min(seg_end, b_end)
        if ov_e > ov_s:
            total -= ov_e - ov_s
    return max(0, total)


def compute_window_metrics(
    twin: TwinState,
    line_config: LineConfig,
    *,
    window_name: Literal["rolling_5m", "shift"],
    window_start_ts: int,
    window_end_ts: int,
    shift_origin_ts: int,
) -> WindowMetrics:
    """Compute per-machine OEE + loss breakdown and line throughput over `[start, end]`."""
    ordered_machines = line_config.ordered_machines()
    raw_span_ms = window_end_ts - window_start_ts
    effective_end = max(window_start_ts + 1, window_end_ts)
    window_ms = effective_end - window_start_ts

    if raw_span_ms <= 0:
        planned_break_ms = 0
        planned_time_ms = 0
        merged_breaks: list[tuple[int, int]] = []
    else:
        raw_breaks = [
            (
                shift_origin_ts + brk.start_offset_s * 1000,
                shift_origin_ts + (brk.start_offset_s + brk.duration_s) * 1000,
            )
            for brk in line_config.planned_breaks
        ]
        merged_breaks = _clip_and_merge_intervals(raw_breaks, window_start_ts, effective_end)
        planned_break_ms = sum(e - s for s, e in merged_breaks)
        planned_time_ms = max(0, window_ms - planned_break_ms)

    machine_metrics_list: list[MachineMetrics] = []
    include_start = window_start_ts == shift_origin_ts

    for m_cfg in ordered_machines:
        track = twin.machines[m_cfg.id]
        intervals = twin.effective_intervals(m_cfg.id, window_start_ts, effective_end)

        producing_ms = 0
        down_ms = 0
        starved_ms = 0
        blocked_ms = 0
        setup_ms = 0
        unknown_ms = 0

        for seg_s, seg_e, state in intervals:
            dur = _subtract_breaks(seg_s, seg_e, merged_breaks)
            if dur <= 0:
                continue
            if state == MachineState.PRODUCING:
                producing_ms += dur
            elif state == MachineState.DOWN:
                down_ms += dur
            elif state == MachineState.STARVED:
                starved_ms += dur
            elif state == MachineState.BLOCKED:
                blocked_ms += dur
            elif state == MachineState.SETUP:
                setup_ms += dur
            else:
                unknown_ms += dur

        cycles_in_win = [
            c
            for c in track.cycles
            if (
                window_start_ts <= c.ended_ts <= effective_end
                if include_start
                else window_start_ts < c.ended_ts <= effective_end
            )
        ]
        total_count = len(cycles_in_win)

        if m_cfg.inspection_enabled:
            inspections_in_win = [
                ins
                for ins in track.inspections
                if (
                    window_start_ts <= ins.ts <= effective_end
                    if include_start
                    else window_start_ts < ins.ts <= effective_end
                )
            ]
            verdicts_by_unit = {ins.unit_id: ins.verdict for ins in inspections_in_win}
            good_count = sum(
                1
                for cycle in cycles_in_win
                if verdicts_by_unit.get(cycle.unit_id) == InspectionVerdict.OK
            )
            defect_count = sum(
                1
                for cycle in cycles_in_win
                if verdicts_by_unit.get(cycle.unit_id) == InspectionVerdict.DEFECT
            )
            uninspected_count = max(0, total_count - good_count - defect_count)
        else:
            # Per specification A3: non-inspection machines default to Quality = 1.0.
            defect_count = 0
            good_count = total_count
            uninspected_count = 0

        run_time_ms = producing_ms
        all_unknown = planned_time_ms > 0 and unknown_ms >= planned_time_ms
        availability = (
            round(run_time_ms / planned_time_ms, 6)
            if planned_time_ms > 0 and not all_unknown
            else None
        )
        performance = (
            round((m_cfg.ideal_cycle_ms * total_count) / run_time_ms, 6)
            if run_time_ms > 0
            else None
        )
        quality = round(good_count / total_count, 6) if total_count > 0 else None
        oee = (
            round(availability * performance * quality, 6)
            if availability is not None and performance is not None and quality is not None
            else None
        )

        unknown_present = unknown_ms > 0 or bool(track.active_data_quality)
        machine_metrics_list.append(
            MachineMetrics(
                machine_id=m_cfg.id,
                window_ms=window_ms,
                planned_time_ms=planned_time_ms,
                run_time_ms=run_time_ms,
                total_count=total_count,
                good_count=good_count,
                defect_count=defect_count,
                uninspected_count=uninspected_count,
                availability=availability,
                performance=performance,
                quality=quality,
                oee=oee,
                losses=LossBreakdown(
                    producing_ms=producing_ms,
                    down_ms=down_ms,
                    starved_ms=starved_ms,
                    blocked_ms=blocked_ms,
                    setup_ms=setup_ms,
                    unknown_ms=unknown_ms,
                    planned_break_ms=planned_break_ms,
                ),
                unknown_data_present=unknown_present,
            )
        )

    # Line throughput = good units leaving the final configured station per hour.
    last_machine = ordered_machines[-1]
    last_cycles = [
        c
        for c in twin.machines[last_machine.id].cycles
        if (
            window_start_ts <= c.ended_ts <= effective_end
            if include_start
            else window_start_ts < c.ended_ts <= effective_end
        )
    ]
    good_units_out = sum(
        1
        for c in last_cycles
        if (
            twin.unit_verdicts.get(c.unit_id) == InspectionVerdict.OK
            if last_machine.inspection_enabled
            else twin.unit_verdicts.get(c.unit_id) != InspectionVerdict.DEFECT
        )
    )
    inspected_unit_ids = {
        ins.unit_id
        for ins in twin.machines[last_machine.id].inspections
        if (
            window_start_ts <= ins.ts <= effective_end
            if include_start
            else window_start_ts < ins.ts <= effective_end
        )
    }
    uninspected_units_out = (
        sum(1 for cycle in last_cycles if cycle.unit_id not in inspected_unit_ids)
        if last_machine.inspection_enabled
        else 0
    )
    line_throughput_per_hour = (
        round((good_units_out * 3_600_000.0) / planned_time_ms, 4) if planned_time_ms > 0 else None
    )

    return WindowMetrics(
        window_name=window_name,
        window_start_ts=window_start_ts,
        window_end_ts=effective_end,
        line_throughput_per_hour=line_throughput_per_hour,
        good_units_out=good_units_out,
        uninspected_units_out=uninspected_units_out,
        machines=machine_metrics_list,
    )


def compute_metrics_response(
    twin: TwinState,
    line_config: LineConfig,
    *,
    as_of_ts: int | None = None,
) -> MetricsResponse:
    """Compute both rolling 5-minute and full-shift metrics purely from TwinState."""
    eval_ts = (
        as_of_ts
        if as_of_ts is not None
        else (twin.last_event_ts if twin.last_event_ts is not None else 0)
    )
    shift_start = twin.first_event_ts if twin.first_event_ts is not None else eval_ts
    rolling_window_ms = line_config.core.rolling_window_ms
    rolling_start = max(shift_start, eval_ts - rolling_window_ms)

    rolling = compute_window_metrics(
        twin,
        line_config,
        window_name="rolling_5m",
        window_start_ts=rolling_start,
        window_end_ts=eval_ts,
        shift_origin_ts=shift_start,
    )
    shift = compute_window_metrics(
        twin,
        line_config,
        window_name="shift",
        window_start_ts=shift_start,
        window_end_ts=eval_ts,
        shift_origin_ts=shift_start,
    )
    return MetricsResponse(
        as_of_ts=eval_ts,
        rolling_5m=rolling,
        shift=shift,
        provenance=ProvenanceTag.OBSERVED,
    )
