"""Method A (active period) and Method B (starvation/blocking arrows) bottleneck detection."""

from __future__ import annotations

from contracts import (
    BottleneckArrow,
    BottleneckMethodAResult,
    BottleneckMethodBResult,
    BottleneckResponse,
    BottleneckStatus,
    LineConfig,
    MachineState,
    ProvenanceTag,
)

from .metrics import compute_window_metrics
from .twin import TwinState

_ACTIVE_STATES = frozenset({MachineState.PRODUCING, MachineState.DOWN, MachineState.SETUP})
_ACTIVE_PERIOD_TIE_TOLERANCE_MS = 1000


def _state_at_time(intervals: list[tuple[int, int, MachineState]], ts: int) -> MachineState:
    for s, e, st in intervals:
        if s <= ts < e:
            return st
    return MachineState.UNKNOWN


def compute_method_a(
    twin: TwinState,
    line_config: LineConfig,
    *,
    window_start_ts: int,
    window_end_ts: int,
    shift_origin_ts: int,
) -> BottleneckMethodAResult:
    """Method A: longest uninterrupted active period (PRODUCING, DOWN, SETUP)."""
    ordered = line_config.ordered_machines()
    machine_ids = [m.id for m in ordered]

    if window_end_ts <= window_start_ts:
        return BottleneckMethodAResult(
            status=BottleneckStatus.NO_VERDICT,
            reason="empty_window",
        )

    known_at_by_machine: dict[str, int] = {}
    for mid in machine_ids:
        eff_state, _, _ = twin.effective_machine_state(mid, window_end_ts)
        if eff_state == MachineState.UNKNOWN:
            return BottleneckMethodAResult(
                status=BottleneckStatus.NO_VERDICT,
                reason=f"machine_{mid}_unknown",
            )
        track = twin.machines[mid]
        known_ts = track.first_known_ts
        if known_ts is None:
            known_times = [
                segment.start_ts
                for segment in track.segments
                if segment.state != MachineState.UNKNOWN
            ]
            if not known_times:
                return BottleneckMethodAResult(
                    status=BottleneckStatus.NO_VERDICT,
                    reason=f"machine_{mid}_unknown",
                )
            known_ts = min(known_times)
        known_at_by_machine[mid] = known_ts

    history_start = min(shift_origin_ts, window_start_ts)
    all_known_ts = max(known_at_by_machine.values())
    intervals_by_m = {
        mid: twin.effective_intervals(mid, history_start, window_end_ts) for mid in machine_ids
    }

    boundaries: set[int] = {history_start, window_start_ts, window_end_ts, all_known_ts}
    for ivs in intervals_by_m.values():
        for s, e, _ in ivs:
            boundaries.add(s)
            boundaries.add(e)
    sorted_pts = sorted(boundaries)

    active_since: dict[str, int | None] = {mid: None for mid in machine_ids}
    longest_active_ms: dict[str, int] = {
        mid: twin.machines[mid].archived_longest_active_ms for mid in machine_ids
    }
    momentary_ms: dict[str, float] = {mid: 0.0 for mid in machine_ids}
    prev_winner: str | None = None
    shift_count = 0

    for idx in range(len(sorted_pts) - 1):
        t_a = sorted_pts[idx]
        t_b = sorted_pts[idx + 1]
        if t_b <= t_a:
            continue

        for mid in machine_ids:
            st = _state_at_time(intervals_by_m[mid], t_a)
            if t_a < all_known_ts:
                active_since[mid] = None
            elif st in _ACTIVE_STATES:
                if active_since[mid] is None:
                    active_since[mid] = t_a
            elif active_since[mid] is not None:
                start_ts = active_since[mid]
                assert start_ts is not None
                longest_active_ms[mid] = max(longest_active_ms[mid], t_a - start_ts)
                active_since[mid] = None

        ov_s = max(t_a, window_start_ts)
        ov_e = min(t_b, window_end_ts)
        if ov_e <= ov_s:
            continue

        active_candidates = [
            (active_since[mid], mid) for mid in machine_ids if active_since[mid] is not None
        ]
        if not active_candidates:
            continue

        # Smallest active_since timestamp == longest uninterrupted active duration.
        # Split credit evenly among exact ties so startup ties do not bias M1.
        min_start = min(item[0] for item in active_candidates if item[0] is not None)
        tied_winners = [mid for start_t, mid in active_candidates if start_t == min_start]
        share_ms = float(ov_e - ov_s) / float(len(tied_winners))
        for w in tied_winners:
            momentary_ms[w] += share_ms
        if len(tied_winners) == 1:
            sole_winner = tied_winners[0]
            if prev_winner is not None and sole_winner != prev_winner:
                shift_count += 1
            prev_winner = sole_winner

    total_momentary = sum(momentary_ms.values())
    active_durations_ms: dict[str, int] = {}
    for mid in machine_ids:
        start_ts = active_since[mid]
        active_durations_ms[mid] = max(
            longest_active_ms[mid], window_end_ts - start_ts if start_ts is not None else 0
        )
    if total_momentary <= 0:
        return BottleneckMethodAResult(
            status=BottleneckStatus.NO_VERDICT,
            reason="no_active_time_in_window",
            active_durations_ms=active_durations_ms,
            momentary_shares={mid: 0.0 for mid in machine_ids},
            shift_count=shift_count,
        )

    momentary_shares = {mid: round(momentary_ms[mid] / total_momentary, 6) for mid in machine_ids}
    history_span = window_end_ts - history_start
    if (
        len(machine_ids) > 1
        and history_span > 0
        and all(active_durations_ms[mid] >= history_span for mid in machine_ids)
    ):
        return BottleneckMethodAResult(
            status=BottleneckStatus.NO_VERDICT,
            reason="no_blocking_or_starvation_yet",
            active_durations_ms=active_durations_ms,
            momentary_shares=momentary_shares,
            shift_count=shift_count,
        )

    longest_first = sorted(active_durations_ms.values(), reverse=True)
    momentary_first = sorted(momentary_ms.values(), reverse=True)
    if len(machine_ids) > 1 and (
        longest_first[0] - longest_first[1] <= _ACTIVE_PERIOD_TIE_TOLERANCE_MS
        or momentary_first[0] - momentary_first[1] <= _ACTIVE_PERIOD_TIE_TOLERANCE_MS
    ):
        return BottleneckMethodAResult(
            status=BottleneckStatus.NO_VERDICT,
            reason="near_equal_active_periods",
            active_durations_ms=active_durations_ms,
            momentary_shares=momentary_shares,
            shift_count=shift_count,
        )

    best_mid = max(
        machine_ids,
        key=lambda mid: (momentary_ms[mid], active_durations_ms[mid]),
    )
    return BottleneckMethodAResult(
        status=BottleneckStatus.VERDICT,
        bottleneck_machine_id=best_mid,
        active_durations_ms=active_durations_ms,
        momentary_shares=momentary_shares,
        shift_count=shift_count,
    )


def compute_method_b(
    twin: TwinState,
    line_config: LineConfig,
    *,
    window_start_ts: int,
    window_end_ts: int,
    shift_origin_ts: int,
) -> BottleneckMethodBResult:
    """Method B: blockage/starvation arrows for a serial line without rework loops."""
    ordered = line_config.ordered_machines()
    machine_ids = [m.id for m in ordered]

    if window_end_ts <= window_start_ts:
        return BottleneckMethodBResult(
            status=BottleneckStatus.NO_VERDICT,
            reason="empty_window",
        )

    for mid in machine_ids:
        eff_state, _, _ = twin.effective_machine_state(mid, window_end_ts)
        if eff_state == MachineState.UNKNOWN:
            return BottleneckMethodBResult(
                status=BottleneckStatus.NO_VERDICT,
                reason=f"machine_{mid}_unknown",
            )

    win_metrics = compute_window_metrics(
        twin,
        line_config,
        window_name="rolling_5m",
        window_start_ts=window_start_ts,
        window_end_ts=window_end_ts,
        shift_origin_ts=shift_origin_ts,
    )
    bl: list[float] = []
    st: list[float] = []
    for mm in win_metrics.machines:
        denom = mm.planned_time_ms if mm.planned_time_ms > 0 else mm.window_ms
        bl.append(round(mm.losses.blocked_ms / denom, 6) if denom > 0 else 0.0)
        st.append(round(mm.losses.starved_ms / denom, 6) if denom > 0 else 0.0)

    blocked_shares = dict(zip(machine_ids, bl, strict=True))
    starved_shares = dict(zip(machine_ids, st, strict=True))

    if all(b == 0.0 and s == 0.0 for b, s in zip(bl, st, strict=True)):
        return BottleneckMethodBResult(
            status=BottleneckStatus.NO_VERDICT,
            reason="no_blocking_or_starvation",
            blocked_shares=blocked_shares,
            starved_shares=starved_shares,
        )

    arrows: list[BottleneckArrow] = []
    has_outgoing = [False] * len(machine_ids)
    for i in range(len(machine_ids) - 1):
        # User rule A5: skip drawing an arrow when BL[i] == ST[i+1].
        if bl[i] > st[i + 1]:
            arrows.append(
                BottleneckArrow(
                    from_machine_id=machine_ids[i],
                    to_machine_id=machine_ids[i + 1],
                    from_blocked_share=bl[i],
                    to_starved_share=st[i + 1],
                )
            )
            has_outgoing[i] = True
        elif st[i + 1] > bl[i]:
            arrows.append(
                BottleneckArrow(
                    from_machine_id=machine_ids[i + 1],
                    to_machine_id=machine_ids[i],
                    from_blocked_share=bl[i],
                    to_starved_share=st[i + 1],
                )
            )
            has_outgoing[i + 1] = True

    if not arrows:
        return BottleneckMethodBResult(
            status=BottleneckStatus.NO_VERDICT,
            reason="balanced_blocking_and_starvation",
            blocked_shares=blocked_shares,
            starved_shares=starved_shares,
        )

    candidate_scores: dict[str, float] = {}
    for i, mid in enumerate(machine_ids):
        if not has_outgoing[i]:
            score = 0.0
            if i < len(machine_ids) - 1:
                score += abs(st[i + 1] - bl[i])
            if i > 0:
                score += abs(st[i] - bl[i - 1])
            candidate_scores[mid] = round(score, 6)

    if not candidate_scores:
        return BottleneckMethodBResult(
            status=BottleneckStatus.NO_VERDICT,
            reason="no_sink_candidate",
            arrows=arrows,
            blocked_shares=blocked_shares,
            starved_shares=starved_shares,
        )

    winner = max(
        candidate_scores.items(),
        key=lambda item: (item[1], -machine_ids.index(item[0])),
    )[0]
    return BottleneckMethodBResult(
        status=BottleneckStatus.VERDICT,
        bottleneck_machine_id=winner,
        arrows=arrows,
        candidate_scores=candidate_scores,
        blocked_shares=blocked_shares,
        starved_shares=starved_shares,
    )


def compute_bottleneck_response(
    twin: TwinState,
    line_config: LineConfig,
    *,
    as_of_ts: int | None = None,
    persistence_step_ms: int = 5000,
) -> BottleneckResponse:
    """Compute Method A, Method B, agreement, and 30 s persisted bottleneck purely from TwinState."""
    eval_ts = (
        as_of_ts
        if as_of_ts is not None
        else (twin.last_event_ts if twin.last_event_ts is not None else 0)
    )
    shift_start = twin.first_event_ts if twin.first_event_ts is not None else eval_ts
    window_ms = line_config.core.rolling_window_ms
    persistence_ms = line_config.core.bottleneck_persistence_ms

    cache_config = (
        line_config.line_id,
        tuple(m.id for m in line_config.ordered_machines()),
        window_ms,
        persistence_ms,
        persistence_step_ms,
    )
    response_key = (
        cache_config,
        twin.last_applied_order_key,
        twin.total_events_applied,
        eval_ts,
    )
    cached_response = twin.bottleneck_response_cache
    if cached_response is not None and cached_response[0] == response_key:
        return cached_response[1]

    if (
        twin.bottleneck_cache_config != cache_config
        or twin.bottleneck_cache_shift_start != shift_start
    ):
        twin.bottleneck_checkpoint_results.clear()
        twin.bottleneck_persistence_states.clear()
        twin.bottleneck_cache_base_ts = None
        twin.bottleneck_cache_config = cache_config
        twin.bottleneck_cache_shift_start = shift_start
    if twin.bottleneck_cache_base_ts is not None and eval_ts < twin.bottleneck_cache_base_ts:
        twin.bottleneck_checkpoint_results.clear()
        twin.bottleneck_persistence_states.clear()
        twin.bottleneck_cache_base_ts = None
    twin.bottleneck_persistence_states.setdefault(shift_start, (None, None, None))

    if eval_ts <= shift_start:
        method_a = BottleneckMethodAResult(
            status=BottleneckStatus.NO_VERDICT, reason="insufficient_history"
        )
        method_b = BottleneckMethodBResult(
            status=BottleneckStatus.NO_VERDICT, reason="insufficient_history"
        )
        response = BottleneckResponse(
            as_of_ts=eval_ts,
            window_ms=window_ms,
            reported_bottleneck_machine_id=None,
            status=BottleneckStatus.NO_VERDICT,
            agreement=None,
            persistence_ms=persistence_ms,
            method_a=method_a,
            method_b=method_b,
            provenance=ProvenanceTag.INFERENCE,
        )
        twin.bottleneck_response_cache = (response_key, response)
        return response

    def _checkpoint_result(cp: int) -> BottleneckMethodAResult:
        result = twin.bottleneck_checkpoint_results.get(cp)
        if result is None:
            win_start = max(shift_start, cp - window_ms)
            result = compute_method_a(
                twin,
                line_config,
                window_start_ts=win_start,
                window_end_ts=cp,
                shift_origin_ts=shift_start,
            )
            twin.bottleneck_checkpoint_results[cp] = result
        return result

    def _advance_persistence(
        cp: int,
        previous: tuple[str | None, str | None, int | None],
        result: BottleneckMethodAResult,
    ) -> tuple[str | None, str | None, int | None]:
        reported, pending, pending_since = previous
        if result.status == BottleneckStatus.NO_VERDICT or result.bottleneck_machine_id is None:
            if result.reason == "near_equal_active_periods":
                return reported, None, None
            return None, None, None
        candidate = result.bottleneck_machine_id
        if candidate == reported:
            return reported, None, None
        if pending != candidate:
            return reported, candidate, cp
        if pending_since is not None and cp - pending_since >= persistence_ms:
            return candidate, None, None
        return reported, pending, pending_since

    regular_checkpoint_count = (eval_ts - shift_start) // persistence_step_ms
    start_index = (
        (twin.bottleneck_cache_base_ts - shift_start) // persistence_step_ms + 1
        if twin.bottleneck_cache_base_ts is not None
        else 1
    )
    for index in range(start_index, regular_checkpoint_count + 1):
        cp = shift_start + index * persistence_step_ms
        if cp in twin.bottleneck_persistence_states:
            continue
        previous_cp = cp - persistence_step_ms
        previous = twin.bottleneck_persistence_states.get(previous_cp)
        if previous is None:
            earlier = [
                cached_cp for cached_cp in twin.bottleneck_persistence_states if cached_cp < cp
            ]
            previous = twin.bottleneck_persistence_states[max(earlier)]
        twin.bottleneck_persistence_states[cp] = _advance_persistence(
            cp, previous, _checkpoint_result(cp)
        )

    final_a: BottleneckMethodAResult
    if eval_ts in twin.bottleneck_persistence_states:
        reported, pending, pending_since = twin.bottleneck_persistence_states[eval_ts]
        final_a = _checkpoint_result(eval_ts)
    else:
        final_a = _checkpoint_result(eval_ts)
        previous_cp = max(twin.bottleneck_persistence_states)
        reported, pending, pending_since = _advance_persistence(
            eval_ts,
            twin.bottleneck_persistence_states[previous_cp],
            final_a,
        )

    win_start = max(shift_start, eval_ts - window_ms)
    final_b = compute_method_b(
        twin,
        line_config,
        window_start_ts=win_start,
        window_end_ts=eval_ts,
        shift_origin_ts=shift_start,
    )

    if final_a.status == BottleneckStatus.VERDICT and final_b.status == BottleneckStatus.VERDICT:
        agreement: bool | None = final_a.bottleneck_machine_id == final_b.bottleneck_machine_id
    else:
        agreement = None

    a_tied = final_a.reason == "near_equal_active_periods"
    if a_tied:
        reported = (
            final_b.bottleneck_machine_id if final_b.status == BottleneckStatus.VERDICT else None
        )
    overall_status = (
        BottleneckStatus.VERDICT if reported is not None else BottleneckStatus.NO_VERDICT
    )

    response = BottleneckResponse(
        as_of_ts=eval_ts,
        window_ms=window_ms,
        reported_bottleneck_machine_id=reported,
        status=overall_status,
        agreement=agreement,
        pending_candidate_machine_id=pending,
        pending_since_ts=pending_since,
        persistence_ms=persistence_ms,
        method_a=final_a,
        method_b=final_b,
        provenance=ProvenanceTag.INFERENCE,
    )
    regular_states = sorted(ts for ts in twin.bottleneck_persistence_states if ts > shift_start)
    if len(regular_states) > 1_200:
        base_ts = regular_states[-1_200]
        base_state = twin.bottleneck_persistence_states[base_ts]
        twin.bottleneck_persistence_states = {
            ts: state for ts, state in twin.bottleneck_persistence_states.items() if ts >= base_ts
        }
        twin.bottleneck_persistence_states[base_ts] = base_state
        twin.bottleneck_checkpoint_results = {
            ts: result for ts, result in twin.bottleneck_checkpoint_results.items() if ts >= base_ts
        }
        twin.bottleneck_cache_base_ts = base_ts
    twin.bottleneck_response_cache = (response_key, response)
    return response
