"""Pure deterministic digital twin state reconstructed from the ordered event log."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any

from contracts import (
    AnomalyEvent,
    BottleneckMethodAResult,
    BottleneckResponse,
    BufferSnapshot,
    ClockSkewAlert,
    CycleCompleteEvent,
    DataQualityEvent,
    DataQualityProblem,
    DataSource,
    HeartbeatEvent,
    InspectionEvent,
    InspectionVerdict,
    LineConfig,
    LineEvent,
    LineStateResponse,
    MachineSnapshot,
    MachineState,
    ProvenanceTag,
    StateChangeEvent,
    UnitStartedEvent,
    UnitVisitRecord,
)

from .event_log import OrderKey, StoredEventRecord

_MAX_TWIN_HISTORY_RECORDS = 20_000
_MAX_RECENT_EVENT_IDS = 10_000
_DEFAULT_RETENTION_MS = 420_000
_COMPACTION_STEP_MS = 60_000
_MAX_SEGMENTS_BEFORE_COLLAPSE = 2_000


def clip_and_merge_intervals(
    intervals: list[tuple[int, int]],
    win_start: int,
    win_end: int,
) -> list[tuple[int, int]]:
    """Clip intervals to `[win_start, win_end)` and merge overlaps."""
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


def subtract_breaks(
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


@dataclass
class StateSegment:
    """State held by a machine starting at `start_ts`."""

    start_ts: int
    state: MachineState


@dataclass
class CycleRecord:
    """Completed processing record tracked in twin memory."""

    unit_id: str
    machine_id: str
    started_ts: int
    ended_ts: int
    cycle_ms: float
    ideal_ms: float
    inferred_unit: bool


@dataclass
class InspectionRecord:
    """Quality inspection record tracked in twin memory."""

    unit_id: str
    machine_id: str
    ts: int
    verdict: InspectionVerdict
    score: float
    inferred_unit: bool
    event_id: str


@dataclass
class AnomalyRecord:
    """Anomaly observation recorded in twin memory."""

    event_id: str
    machine_id: str
    ts: int
    kind: str
    signal: str
    value: float
    baseline: float
    co_occurring: list[str]


@dataclass
class MachineTwinTrack:
    """Per-machine state, heartbeat, cycle, and data-quality tracking."""

    machine_id: str
    state: MachineState = MachineState.UNKNOWN
    last_event_ts: int | None = None
    last_heartbeat_ts: int | None = None
    state_since_ts: int | None = None
    outbox_depth: int | None = None
    active_data_quality: dict[str, DataQualityProblem] = field(default_factory=dict)
    clock_skew_ms: int | None = None
    clock_skew_flagged: bool = False
    units_in_count: int = 0
    units_out_count: int = 0
    pending_output_units: deque[str] = field(default_factory=deque)
    active_unit_id: str | None = None
    active_unit_inferred: bool = False
    segments: list[StateSegment] = field(default_factory=list)
    heartbeat_timestamps: list[int] = field(default_factory=list)
    hb_archived_start_ts: int | None = None
    hb_archived_until_ts: int | None = None
    archived_hb_gaps: list[tuple[int, int]] = field(default_factory=list)
    cycles: list[CycleRecord] = field(default_factory=list)
    inspections: list[InspectionRecord] = field(default_factory=list)
    anomalies: list[AnomalyRecord] = field(default_factory=list)
    state_change_events: list[tuple[int, str]] = field(default_factory=list)
    first_known_ts: int | None = None
    archived_producing_ms: int = 0
    archived_down_ms: int = 0
    archived_starved_ms: int = 0
    archived_blocked_ms: int = 0
    archived_setup_ms: int = 0
    archived_unknown_ms: int = 0
    archived_total_count: int = 0
    archived_good_count: int = 0
    archived_defect_count: int = 0
    archived_uninspected_count: int = 0
    archived_longest_active_ms: int = 0


@dataclass
class BufferTwinTrack:
    """Per-buffer level and FIFO queue used when physical unit_id is omitted."""

    buffer_id: str
    upstream_machine_id: str
    downstream_machine_id: str
    capacity: int
    initial_level: int
    fifo_units: deque[str] = field(default_factory=deque)


class TwinState:
    """Pure state representation computed solely from an ordered event stream."""

    def __init__(
        self,
        line_config: LineConfig,
        *,
        retention_ms: int = _DEFAULT_RETENTION_MS,
    ) -> None:
        self._line_config = line_config
        min_safe_retention = max(
            line_config.core.rolling_window_ms + 60_000,
            line_config.incidents.incident_lookback_ms + 60_000,
        )
        self._retention_ms = max(retention_ms, min_safe_retention) if retention_ms > 0 else 0
        self._ordered_machines = line_config.ordered_machines()
        self._ordered_buffers = line_config.ordered_buffers()
        self._machine_index = {m.id: idx for idx, m in enumerate(self._ordered_machines)}

        self.machines: dict[str, MachineTwinTrack] = {
            m.id: MachineTwinTrack(machine_id=m.id) for m in self._ordered_machines
        }
        self.buffers: list[BufferTwinTrack] = []
        self._buffer_by_upstream: dict[str, BufferTwinTrack] = {}
        self._buffer_by_downstream: dict[str, BufferTwinTrack] = {}

        for buf_cfg in self._ordered_buffers:
            initial_fifo = deque(
                f"U-INIT-{buf_cfg.id}-{k + 1:02d}" for k in range(buf_cfg.initial_level)
            )
            b_track = BufferTwinTrack(
                buffer_id=buf_cfg.id,
                upstream_machine_id=buf_cfg.upstream_machine_id,
                downstream_machine_id=buf_cfg.downstream_machine_id,
                capacity=buf_cfg.capacity,
                initial_level=buf_cfg.initial_level,
                fifo_units=initial_fifo,
            )
            self.buffers.append(b_track)
            self._buffer_by_upstream[buf_cfg.upstream_machine_id] = b_track
            self._buffer_by_downstream[buf_cfg.downstream_machine_id] = b_track

        self.unit_visits: list[UnitVisitRecord] = []
        self.unit_verdicts: dict[str, InspectionVerdict] = {}
        self.clock_skew_alerts: list[ClockSkewAlert] = []
        self.seen_event_ids: set[str] = set()
        self._recent_event_ids: deque[str] = deque()

        self.first_event_ts: int | None = None
        self.last_event_ts: int | None = None
        self.last_applied_event_id: str | None = None
        self.last_applied_order_key: OrderKey | None = None
        self.total_events_applied: int = 0
        self._seen_sources: set[DataSource] = set()
        self._inferred_seq: int = 0
        self._last_history_prune_ts: int | None = None
        self.compacted_before_ts: int | None = None
        self.archived_planned_break_ms: int = 0
        self.archived_good_units_out: int = 0
        self.archived_uninspected_units_out: int = 0
        self._pending_db_visits: list[UnitVisitRecord] = []
        self._pending_db_verdicts: list[tuple[str, str, InspectionVerdict]] = []
        self.bottleneck_cache_config: tuple[Any, ...] | None = None
        self.bottleneck_cache_shift_start: int | None = None
        self.bottleneck_cache_base_ts: int | None = None
        self.bottleneck_checkpoint_results: dict[int, BottleneckMethodAResult] = {}
        self.bottleneck_persistence_states: dict[
            int, tuple[str | None, str | None, int | None]
        ] = {}
        self.bottleneck_response_cache: tuple[tuple[Any, ...], BottleneckResponse] | None = None

    @property
    def line_config(self) -> LineConfig:
        return self._line_config

    def apply(
        self,
        event: LineEvent,
        *,
        ingest_ts: int | None = None,
    ) -> None:
        """Apply one validated event in deterministic order."""
        if event.event_id in self.seen_event_ids:
            return
        if event.machine_id not in self.machines:
            raise ValueError(
                f"Unknown machine_id {event.machine_id!r} for line {self._line_config.line_id!r}."
            )

        if self.first_event_ts is not None and event.ts < self.first_event_ts:
            self.bottleneck_checkpoint_results.clear()
            self.bottleneck_persistence_states.clear()
            self.bottleneck_cache_shift_start = None
            self.bottleneck_cache_base_ts = None
        elif (
            self.bottleneck_cache_base_ts is not None and event.ts <= self.bottleneck_cache_base_ts
        ):
            self.bottleneck_checkpoint_results.clear()
            self.bottleneck_persistence_states.clear()
            self.bottleneck_cache_base_ts = None
        else:
            for checkpoint in [ts for ts in self.bottleneck_checkpoint_results if ts >= event.ts]:
                self.bottleneck_checkpoint_results.pop(checkpoint, None)
                self.bottleneck_persistence_states.pop(checkpoint, None)
        self.bottleneck_response_cache = None

        self.seen_event_ids.add(event.event_id)
        self._recent_event_ids.append(event.event_id)
        if len(self._recent_event_ids) > _MAX_RECENT_EVENT_IDS:
            self.seen_event_ids.discard(self._recent_event_ids.popleft())
        self.total_events_applied += 1
        self.last_applied_event_id = event.event_id
        self.last_applied_order_key = (event.ts, event.machine_id, event.seq)
        self._seen_sources.add(event.data_source)

        if self.first_event_ts is None or event.ts < self.first_event_ts:
            self.first_event_ts = event.ts
        if self.last_event_ts is None or event.ts > self.last_event_ts:
            self.last_event_ts = event.ts

        track = self.machines[event.machine_id]
        track.last_event_ts = event.ts

        # Check clock skew against ingest_ts when live timestamps are supplied.
        if ingest_ts is not None:
            skew_threshold = self._line_config.core.clock_skew_threshold_ms
            skew = event.ts - ingest_ts
            is_live_hb = isinstance(event, HeartbeatEvent) and event.payload.outbox_depth == 0
            if skew > skew_threshold or (is_live_hb and abs(skew) > skew_threshold):
                track.clock_skew_ms = skew
                track.clock_skew_flagged = True
                self.clock_skew_alerts.append(
                    ClockSkewAlert(
                        machine_id=event.machine_id,
                        event_id=event.event_id,
                        machine_ts=event.ts,
                        ingest_ts=ingest_ts,
                        skew_ms=skew,
                    )
                )
                if len(self.clock_skew_alerts) > 100:
                    del self.clock_skew_alerts[:-100]
            elif is_live_hb:
                track.clock_skew_ms = skew
                track.clock_skew_flagged = False

        if isinstance(event, StateChangeEvent):
            self._apply_state_change(track, event)
        elif isinstance(event, HeartbeatEvent):
            self._apply_heartbeat(track, event)
        elif isinstance(event, UnitStartedEvent):
            self._apply_unit_started(track, event)
        elif isinstance(event, CycleCompleteEvent):
            self._apply_cycle_complete(track, event)
        elif isinstance(event, InspectionEvent):
            self._apply_inspection(track, event)
        elif isinstance(event, AnomalyEvent):
            self._apply_anomaly(track, event)
        elif isinstance(event, DataQualityEvent):
            self._apply_data_quality(track, event)

        if (
            self._last_history_prune_ts is None
            or (self.last_event_ts or event.ts) - self._last_history_prune_ts >= 10_000
        ):
            self._prune_histories()
            self._maybe_compact()

    def drain_pending_db_visits(self) -> list[UnitVisitRecord]:
        """Return and clear unit_visits created since the previous drain."""
        visits = self._pending_db_visits
        self._pending_db_visits = []
        return visits

    def drain_pending_db_verdicts(self) -> list[tuple[str, str, InspectionVerdict]]:
        """Return and clear unit inspection verdict updates since the previous drain."""
        verdicts = self._pending_db_verdicts
        self._pending_db_verdicts = []
        return verdicts

    def clear_pending_db_updates(self) -> None:
        """Discard pending SQLite visit/verdict delta buffers."""
        self._pending_db_visits.clear()
        self._pending_db_verdicts.clear()

    def _maybe_compact(self) -> None:
        """Compact history strictly older than `retention_ms` while preserving exact shift metrics."""
        if self._retention_ms <= 0 or self.first_event_ts is None or self.last_event_ts is None:
            return
        cutoff_ts = self.last_event_ts - self._retention_ms
        if cutoff_ts <= self.first_event_ts:
            return
        prev_cutoff = (
            self.compacted_before_ts
            if self.compacted_before_ts is not None
            else self.first_event_ts
        )
        if cutoff_ts - prev_cutoff < _COMPACTION_STEP_MS:
            return
        self._compact_before(cutoff_ts)

    def _compact_before(self, cutoff_ts: int) -> None:
        """Archive prefix `[prev_cutoff, cutoff_ts)` into shift aggregates and bound memory."""
        if self.first_event_ts is None:
            return
        prev_start = (
            self.compacted_before_ts
            if self.compacted_before_ts is not None
            else self.first_event_ts
        )
        if cutoff_ts <= prev_start:
            return

        raw_breaks = [
            (
                self.first_event_ts + brk.start_offset_s * 1000,
                self.first_event_ts + (brk.start_offset_s + brk.duration_s) * 1000,
            )
            for brk in self._line_config.planned_breaks
        ]
        merged_breaks = clip_and_merge_intervals(raw_breaks, prev_start, cutoff_ts)
        self.archived_planned_break_ms += sum(e - s for s, e in merged_breaks)

        timeout_ms = self._line_config.core.heartbeat_timeout_ms
        last_machine = self._ordered_machines[-1]

        for m_cfg in self._ordered_machines:
            track = self.machines[m_cfg.id]
            if track.first_known_ts is None:
                known_times = [
                    s.start_ts for s in track.segments if s.state != MachineState.UNKNOWN
                ]
                if known_times:
                    track.first_known_ts = min(known_times)

            ivs = self.effective_intervals(m_cfg.id, prev_start, cutoff_ts)
            for seg_s, seg_e, state in ivs:
                dur = subtract_breaks(seg_s, seg_e, merged_breaks)
                if dur <= 0:
                    continue
                if state == MachineState.PRODUCING:
                    track.archived_producing_ms += dur
                elif state == MachineState.DOWN:
                    track.archived_down_ms += dur
                elif state == MachineState.STARVED:
                    track.archived_starved_ms += dur
                elif state == MachineState.BLOCKED:
                    track.archived_blocked_ms += dur
                elif state == MachineState.SETUP:
                    track.archived_setup_ms += dur
                else:
                    track.archived_unknown_ms += dur

            arch_cycles = [c for c in track.cycles if c.ended_ts <= cutoff_ts]
            if arch_cycles:
                if m_cfg.inspection_enabled:
                    arch_ins = [ins for ins in track.inspections if ins.ts <= cutoff_ts]
                    verdicts_by_unit = {ins.unit_id: ins.verdict for ins in arch_ins}
                    good_c = sum(
                        1
                        for c in arch_cycles
                        if verdicts_by_unit.get(c.unit_id) == InspectionVerdict.OK
                    )
                    def_c = sum(
                        1
                        for c in arch_cycles
                        if verdicts_by_unit.get(c.unit_id) == InspectionVerdict.DEFECT
                    )
                    uninsp_c = max(0, len(arch_cycles) - good_c - def_c)
                else:
                    def_c = 0
                    good_c = len(arch_cycles)
                    uninsp_c = 0
                track.archived_total_count += len(arch_cycles)
                track.archived_good_count += good_c
                track.archived_defect_count += def_c
                track.archived_uninspected_count += uninsp_c

                if m_cfg.id == last_machine.id:
                    arch_good_out = sum(
                        1
                        for c in arch_cycles
                        if (
                            self.unit_verdicts.get(c.unit_id) == InspectionVerdict.OK
                            if m_cfg.inspection_enabled
                            else self.unit_verdicts.get(c.unit_id) != InspectionVerdict.DEFECT
                        )
                    )
                    arch_ins_uids = {
                        ins.unit_id for ins in track.inspections if ins.ts <= cutoff_ts
                    }
                    arch_uninsp_out = (
                        sum(1 for c in arch_cycles if c.unit_id not in arch_ins_uids)
                        if m_cfg.inspection_enabled
                        else 0
                    )
                    self.archived_good_units_out += arch_good_out
                    self.archived_uninspected_units_out += arch_uninsp_out

            track.cycles = [c for c in track.cycles if c.ended_ts > cutoff_ts]
            track.inspections = [ins for ins in track.inspections if ins.ts > cutoff_ts]
            track.anomalies = [a for a in track.anomalies if a.ts > cutoff_ts]
            track.state_change_events = [
                (ts_val, eid) for ts_val, eid in track.state_change_events if ts_val > cutoff_ts
            ]

            # Archive heartbeat coverage up to anchor_hb while preserving any > timeout_ms gaps.
            hb_limit = cutoff_ts - timeout_ms
            anchor_candidates = [t for t in track.heartbeat_timestamps if t <= hb_limit]
            if anchor_candidates:
                anchor_hb = anchor_candidates[-1]
                hb_prefix = [t for t in track.heartbeat_timestamps if t <= anchor_hb]
                if track.hb_archived_start_ts is None and hb_prefix:
                    track.hb_archived_start_ts = hb_prefix[0]
                prev_hb = track.hb_archived_until_ts
                for hb in hb_prefix:
                    if prev_hb is not None and (hb - prev_hb) > timeout_ms:
                        track.archived_hb_gaps.append((prev_hb, hb))
                    prev_hb = hb
                if len(track.archived_hb_gaps) > 1000:
                    del track.archived_hb_gaps[:-1000]
                track.hb_archived_until_ts = anchor_hb
                track.heartbeat_timestamps = [
                    t for t in track.heartbeat_timestamps if t >= anchor_hb
                ]

            if len(track.segments) > _MAX_SEGMENTS_BEFORE_COLLAPSE:
                segs_before_cut = [s for s in track.segments if s.start_ts <= cutoff_ts]
                segs_after_cut = [s for s in track.segments if s.start_ts > cutoff_ts]
                if len(segs_before_cut) > 1:
                    active_states = {
                        MachineState.PRODUCING,
                        MachineState.DOWN,
                        MachineState.SETUP,
                    }
                    active_since: int | None = None
                    for idx, seg in enumerate(segs_before_cut):
                        seg_end = (
                            segs_before_cut[idx + 1].start_ts
                            if idx + 1 < len(segs_before_cut)
                            else cutoff_ts
                        )
                        if seg.state in active_states:
                            if active_since is None:
                                active_since = seg.start_ts
                            track.archived_longest_active_ms = max(
                                track.archived_longest_active_ms, seg_end - active_since
                            )
                        else:
                            active_since = None
                    anchor_seg = segs_before_cut[-1]
                    if anchor_seg.state in active_states and active_since is not None:
                        anchor_seg = StateSegment(start_ts=active_since, state=anchor_seg.state)
                    track.segments = [anchor_seg, *segs_after_cut]

        retained_units: set[str] = set()
        for track in self.machines.values():
            if track.active_unit_id is not None:
                retained_units.add(track.active_unit_id)
            retained_units.update(track.pending_output_units)
        for buf in self.buffers:
            retained_units.update(buf.fifo_units)

        kept_visits: list[UnitVisitRecord] = []
        for visit in self.unit_visits:
            if (
                visit.unit_id in retained_units
                or visit.in_ts > cutoff_ts
                or (visit.out_ts is None and visit.in_ts > cutoff_ts - 60_000)
                or (visit.out_ts is not None and visit.out_ts > cutoff_ts)
            ):
                kept_visits.append(visit)
        self.unit_visits = kept_visits

        retained_units.update(visit.unit_id for visit in self.unit_visits)
        for track in self.machines.values():
            retained_units.update(c.unit_id for c in track.cycles)
            retained_units.update(ins.unit_id for ins in track.inspections)
        self.unit_verdicts = {
            uid: verdict for uid, verdict in self.unit_verdicts.items() if uid in retained_units
        }
        self.compacted_before_ts = cutoff_ts

    def _prune_histories(self) -> None:
        """Apply hard bounds to retained twin history; the SQLite log remains authoritative."""
        for track in self.machines.values():
            for history in (
                track.segments,
                track.heartbeat_timestamps,
                track.cycles,
                track.inspections,
                track.anomalies,
                track.state_change_events,
            ):
                if len(history) > _MAX_TWIN_HISTORY_RECORDS:
                    del history[: len(history) - _MAX_TWIN_HISTORY_RECORDS]

        if len(self.unit_visits) > _MAX_TWIN_HISTORY_RECORDS:
            del self.unit_visits[: len(self.unit_visits) - _MAX_TWIN_HISTORY_RECORDS]
        retained_units = {visit.unit_id for visit in self.unit_visits}
        retained_units.update(
            track.active_unit_id
            for track in self.machines.values()
            if track.active_unit_id is not None
        )
        self.unit_verdicts = {
            unit_id: verdict
            for unit_id, verdict in self.unit_verdicts.items()
            if unit_id in retained_units
        }
        if len(self.clock_skew_alerts) > 100:
            del self.clock_skew_alerts[:-100]
        self._last_history_prune_ts = self.last_event_ts

    def _record_segment(self, track: MachineTwinTrack, ts: int, state: MachineState) -> None:
        if state != MachineState.UNKNOWN and (
            track.first_known_ts is None or ts < track.first_known_ts
        ):
            track.first_known_ts = ts
        if track.segments and track.segments[-1].state == state:
            return
        if track.segments and track.segments[-1].start_ts == ts:
            track.segments[-1] = StateSegment(start_ts=ts, state=state)
        else:
            track.segments.append(StateSegment(start_ts=ts, state=state))
        track.state = state
        track.state_since_ts = ts

    def _apply_state_change(self, track: MachineTwinTrack, event: StateChangeEvent) -> None:
        track.state_change_events.append((event.ts, event.event_id))
        self._record_segment(track, event.ts, event.payload.to)

    def _apply_heartbeat(self, track: MachineTwinTrack, event: HeartbeatEvent) -> None:
        track.last_heartbeat_ts = event.ts
        track.outbox_depth = event.payload.outbox_depth
        track.heartbeat_timestamps.append(event.ts)
        if not track.segments:
            self._record_segment(track, event.ts, event.payload.state)
        elif track.state == MachineState.UNKNOWN and event.payload.state != MachineState.UNKNOWN:
            # Recovering from an earlier heartbeat-timeout gap if heartbeat reports active state.
            self._record_segment(track, event.ts, event.payload.state)

    def _resolve_started_unit(
        self, track: MachineTwinTrack, unit_id: str | None
    ) -> tuple[str, bool]:
        inferred = unit_id is None
        up_buf = self._buffer_by_downstream.get(track.machine_id)
        if unit_id is None:
            if up_buf is not None and up_buf.fifo_units:
                unit_id = up_buf.fifo_units.popleft()
                self._release_pending_output(up_buf)
            else:
                self._inferred_seq += 1
                unit_id = f"U-INF-{self._line_config.line_id}-{self._inferred_seq:06d}"
        elif up_buf is not None and up_buf.fifo_units and unit_id in up_buf.fifo_units:
            up_buf.fifo_units.remove(unit_id)
            self._release_pending_output(up_buf)
        return unit_id, inferred

    def _release_pending_output(self, buffer_track: BufferTwinTrack) -> None:
        upstream = self.machines[buffer_track.upstream_machine_id]
        if upstream.pending_output_units and len(buffer_track.fifo_units) < buffer_track.capacity:
            unit_id = upstream.pending_output_units.popleft()
            buffer_track.fifo_units.append(unit_id)
            upstream.units_out_count += 1

    def _apply_unit_started(self, track: MachineTwinTrack, event: UnitStartedEvent) -> None:
        unit_id, inferred = self._resolve_started_unit(track, event.payload.unit_id)
        track.units_in_count += 1
        track.active_unit_id = unit_id
        track.active_unit_inferred = inferred
        visit = UnitVisitRecord(
            unit_id=unit_id,
            machine_id=track.machine_id,
            in_ts=event.payload.started_ts,
            inferred=inferred,
            verdict=self.unit_verdicts.get(unit_id),
        )
        self.unit_visits.append(visit)
        self._pending_db_visits.append(visit)

    def _apply_cycle_complete(self, track: MachineTwinTrack, event: CycleCompleteEvent) -> None:
        payload = event.payload
        if track.active_unit_id is None:
            unit_id, inferred = self._resolve_started_unit(track, payload.unit_id)
            track.units_in_count += 1
            visit = UnitVisitRecord(
                unit_id=unit_id,
                machine_id=track.machine_id,
                in_ts=payload.started_ts,
                inferred=inferred,
                verdict=self.unit_verdicts.get(unit_id),
            )
            self.unit_visits.append(visit)
            self._pending_db_visits.append(visit)
        else:
            unit_id = track.active_unit_id
            inferred = track.active_unit_inferred
        track.active_unit_id = None
        track.active_unit_inferred = False
        track.cycles.append(
            CycleRecord(
                unit_id=unit_id,
                machine_id=track.machine_id,
                started_ts=payload.started_ts,
                ended_ts=payload.ended_ts,
                cycle_ms=payload.cycle_ms,
                ideal_ms=payload.ideal_ms,
                inferred_unit=inferred,
            )
        )
        out_buf = self._buffer_by_upstream.get(track.machine_id)
        if out_buf is None:
            track.units_out_count += 1
        elif len(out_buf.fifo_units) < out_buf.capacity:
            out_buf.fifo_units.append(unit_id)
            track.units_out_count += 1
        else:
            track.pending_output_units.append(unit_id)
        for idx in range(len(self.unit_visits) - 1, -1, -1):
            visit = self.unit_visits[idx]
            if (
                visit.unit_id == unit_id
                and visit.machine_id == track.machine_id
                and visit.out_ts is None
            ):
                self.unit_visits[idx] = visit.model_copy(update={"out_ts": payload.ended_ts})
                break

    def _apply_inspection(self, track: MachineTwinTrack, event: InspectionEvent) -> None:
        payload = event.payload
        inferred = payload.unit_id is None
        unit_id = payload.unit_id
        if unit_id is None:
            # Match to the most recent unit visit on this machine without a verdict.
            for visit in reversed(self.unit_visits):
                if visit.machine_id == track.machine_id and visit.verdict is None:
                    unit_id = visit.unit_id
                    break
            if unit_id is None:
                self._inferred_seq += 1
                unit_id = f"U-INF-{self._line_config.line_id}-{self._inferred_seq:06d}"

        self.unit_verdicts[unit_id] = payload.verdict
        for idx in range(len(self.unit_visits) - 1, -1, -1):
            visit = self.unit_visits[idx]
            if visit.unit_id == unit_id and visit.machine_id == track.machine_id:
                self.unit_visits[idx] = visit.model_copy(update={"verdict": payload.verdict})
                self._pending_db_verdicts.append((visit.unit_id, visit.machine_id, payload.verdict))
                break

        track.inspections.append(
            InspectionRecord(
                unit_id=unit_id,
                machine_id=track.machine_id,
                ts=event.ts,
                verdict=payload.verdict,
                score=payload.score,
                inferred_unit=inferred,
                event_id=event.event_id,
            )
        )

    def _apply_anomaly(self, track: MachineTwinTrack, event: AnomalyEvent) -> None:
        p = event.payload
        track.anomalies.append(
            AnomalyRecord(
                event_id=event.event_id,
                machine_id=track.machine_id,
                ts=event.ts,
                kind=p.kind,
                signal=p.signal,
                value=p.value,
                baseline=p.baseline,
                co_occurring=list(p.co_occurring),
            )
        )

    def _apply_data_quality(self, track: MachineTwinTrack, event: DataQualityEvent) -> None:
        if event.payload.problem == DataQualityProblem.RECOVERED:
            if track.active_data_quality.get(event.payload.signal) == DataQualityProblem.MISSING:
                track.active_data_quality.pop(event.payload.signal)
        else:
            track.active_data_quality[event.payload.signal] = event.payload.problem

    def effective_intervals(
        self,
        machine_id: str,
        window_start_ts: int,
        window_end_ts: int,
    ) -> list[tuple[int, int, MachineState]]:
        """Compute exact `[start, end, state]` intervals over `[window_start_ts, window_end_ts]`
        purely from state_change events and 3-missed-heartbeat UNKNOWN timeouts.
        """
        if window_end_ts <= window_start_ts:
            return []

        track = self.machines[machine_id]
        timeout_ms = self._line_config.core.heartbeat_timeout_ms

        # Build timeline events: raw state changes + synthetic UNKNOWN after heartbeat silence.
        raw_segs = [s for s in track.segments if s.start_ts < window_end_ts]
        if not raw_segs:
            return [(window_start_ts, window_end_ts, MachineState.UNKNOWN)]

        # Merge heartbeats in chronological order to locate any gaps > timeout_ms.
        hb_ts = [t for t in track.heartbeat_timestamps if t < window_end_ts]
        timeline: list[tuple[int, MachineState]] = []

        if raw_segs[0].start_ts > window_start_ts:
            timeline.append((window_start_ts, MachineState.UNKNOWN))

        hb_idx = 0
        for seg_idx, seg in enumerate(raw_segs):
            timeline.append((seg.start_ts, seg.state))
            next_seg_ts = (
                raw_segs[seg_idx + 1].start_ts if seg_idx + 1 < len(raw_segs) else window_end_ts
            )
            # Advance heartbeat pointer to >= seg.start_ts.
            while hb_idx < len(hb_ts) and hb_ts[hb_idx] < seg.start_ts:
                hb_idx += 1

            last_hb = seg.start_ts if seg.start_ts in hb_ts else None
            # Check prior heartbeat before seg.start_ts if available.
            if last_hb is None and hb_idx > 0:
                last_hb = hb_ts[hb_idx - 1]

            cur_state = seg.state
            if (
                track.hb_archived_start_ts is not None
                and track.hb_archived_until_ts is not None
                and seg.start_ts < track.hb_archived_until_ts
                and cur_state != MachineState.UNKNOWN
            ):
                # Apply any archived heartbeat-timeout gaps overlapping [seg.start_ts, next_seg_ts).
                for gap_prev, gap_next in track.archived_hb_gaps:
                    if gap_next <= seg.start_ts:
                        continue
                    if gap_prev >= next_seg_ts:
                        break
                    timeout_at = max(seg.start_ts, gap_prev + timeout_ms)
                    if timeout_at < min(next_seg_ts, gap_next):
                        timeline.append((timeout_at, MachineState.UNKNOWN))
                        if gap_next < next_seg_ts:
                            timeline.append((gap_next, seg.state))
                # If no archived gap spans across min(next_seg_ts, hb_archived_until_ts),
                # heartbeat coverage held continuously up to that boundary.
                cov_end = min(next_seg_ts, track.hb_archived_until_ts)
                if cov_end >= track.hb_archived_start_ts:
                    covering_gap_prev: int | None = None
                    for gap_prev, gap_next in track.archived_hb_gaps:
                        if gap_prev < cov_end <= gap_next:
                            covering_gap_prev = gap_prev
                            break
                    last_hb = covering_gap_prev if covering_gap_prev is not None else cov_end

            while hb_idx < len(hb_ts) and hb_ts[hb_idx] < next_seg_ts:
                hb = hb_ts[hb_idx]
                if (
                    last_hb is not None
                    and (hb - last_hb) > timeout_ms
                    and cur_state != MachineState.UNKNOWN
                ):
                    timeout_at = max(seg.start_ts, last_hb + timeout_ms)
                    if timeout_at < hb:
                        timeline.append((timeout_at, MachineState.UNKNOWN))
                        timeline.append((hb, seg.state))
                last_hb = hb
                hb_idx += 1

            # Check tail silence between last heartbeat (or seg start) and next_seg_ts.
            ref_ts = max(seg.start_ts, last_hb) if last_hb is not None else seg.start_ts
            if (next_seg_ts - ref_ts) > timeout_ms and cur_state != MachineState.UNKNOWN:
                timeout_at = max(seg.start_ts, ref_ts + timeout_ms)
                if timeout_at < next_seg_ts:
                    timeline.append((timeout_at, MachineState.UNKNOWN))

        timeline.sort(key=lambda item: item[0])

        # Collapse identical timestamps (keeping latest state) and clip to [window_start_ts, window_end_ts].
        collapsed: list[tuple[int, MachineState]] = []
        for t, st in timeline:
            if collapsed and collapsed[-1][0] == t:
                collapsed[-1] = (t, st)
            else:
                collapsed.append((t, st))

        result: list[tuple[int, int, MachineState]] = []
        for idx, (t_start, st) in enumerate(collapsed):
            t_end = collapsed[idx + 1][0] if idx + 1 < len(collapsed) else window_end_ts
            c_start = max(window_start_ts, t_start)
            c_end = min(window_end_ts, t_end)
            if c_end > c_start:
                if result and result[-1][2] == st and result[-1][1] == c_start:
                    prev_s, _, _ = result[-1]
                    result[-1] = (prev_s, c_end, st)
                else:
                    result.append((c_start, c_end, st))
        return result

    def effective_machine_state(
        self, machine_id: str, as_of_ts: int
    ) -> tuple[MachineState, bool, str | None]:
        """Return `(state, stale, stale_reason)` at `as_of_ts` including heartbeat timeout."""
        track = self.machines[machine_id]
        timeout_ms = self._line_config.core.heartbeat_timeout_ms

        # Historical query before the latest applied event: resolve from timeline.
        if self.last_event_ts is not None and as_of_ts < self.last_event_ts:
            origin = self.first_event_ts if self.first_event_ts is not None else as_of_ts
            if as_of_ts < origin or not track.segments:
                return MachineState.UNKNOWN, True, "no_events_received"
            ivs = self.effective_intervals(machine_id, origin, as_of_ts + 1)
            eff_state = ivs[-1][2] if ivs else MachineState.UNKNOWN
            if eff_state != MachineState.UNKNOWN:
                return eff_state, False, None
            hb_before = [t for t in track.heartbeat_timestamps if t <= as_of_ts]
            if hb_before and (as_of_ts - hb_before[-1]) <= timeout_ms:
                return MachineState.UNKNOWN, True, "sensor_missing"
            if (
                track.hb_archived_start_ts is not None
                and track.hb_archived_until_ts is not None
                and track.hb_archived_start_ts <= as_of_ts <= track.hb_archived_until_ts
            ):
                in_gap = any(
                    (gap_prev + timeout_ms) < as_of_ts < gap_next
                    for gap_prev, gap_next in track.archived_hb_gaps
                )
                if not in_gap:
                    return MachineState.UNKNOWN, True, "sensor_missing"
            return MachineState.UNKNOWN, True, "missed_3_heartbeats"

        if track.last_heartbeat_ts is None:
            if track.last_event_ts is None:
                return MachineState.UNKNOWN, True, "no_events_received"
            if (as_of_ts - track.last_event_ts) > timeout_ms:
                return MachineState.UNKNOWN, True, "heartbeat_timeout"
            return (
                track.state,
                track.state == MachineState.UNKNOWN,
                ("sensor_missing" if track.state == MachineState.UNKNOWN else None),
            )

        if (as_of_ts - track.last_heartbeat_ts) > timeout_ms:
            return MachineState.UNKNOWN, True, "missed_3_heartbeats"

        if track.state == MachineState.UNKNOWN:
            return MachineState.UNKNOWN, True, "sensor_missing"

        return track.state, False, None

    def _raw_buffer_level(self, buffer_track: BufferTwinTrack) -> int:
        up = self.machines[buffer_track.upstream_machine_id]
        down = self.machines[buffer_track.downstream_machine_id]
        return buffer_track.initial_level + up.units_out_count - down.units_in_count

    def buffer_level(self, buffer_track: BufferTwinTrack) -> int:
        """Return a displayable bounded buffer level; inconsistency is exposed separately."""
        raw = self._raw_buffer_level(buffer_track)
        return max(0, min(buffer_track.capacity, raw))

    def build_line_state_response(self, *, as_of_ts: int | None = None) -> LineStateResponse:
        """Render the current or historical LineStateResponse at `as_of_ts`."""
        eval_ts = (
            as_of_ts
            if as_of_ts is not None
            else (self.last_event_ts if self.last_event_ts is not None else 0)
        )
        machine_snaps: list[MachineSnapshot] = []
        for m_cfg in self._ordered_machines:
            track = self.machines[m_cfg.id]
            eff_state, stale, stale_reason = self.effective_machine_state(m_cfg.id, eval_ts)
            dq_list = [
                f"{sig}:{prob.value}" for sig, prob in sorted(track.active_data_quality.items())
            ]
            machine_snaps.append(
                MachineSnapshot(
                    machine_id=m_cfg.id,
                    state=eff_state,
                    last_event_ts=track.last_event_ts,
                    last_heartbeat_ts=track.last_heartbeat_ts,
                    state_since_ts=track.state_since_ts,
                    current_unit_id=track.active_unit_id,
                    outbox_depth=track.outbox_depth,
                    data_quality_issues=dq_list,
                    stale=stale,
                    stale_reason=stale_reason,
                    clock_skew_ms=track.clock_skew_ms,
                    clock_skew_flagged=track.clock_skew_flagged,
                )
            )

        buffer_snaps: list[BufferSnapshot] = []
        for buf in self.buffers:
            lvl = self.buffer_level(buf)
            buffer_snaps.append(
                BufferSnapshot(
                    buffer_id=buf.buffer_id,
                    upstream_machine_id=buf.upstream_machine_id,
                    downstream_machine_id=buf.downstream_machine_id,
                    level=lvl,
                    capacity=buf.capacity,
                    fill_ratio=round(lvl / buf.capacity, 4),
                    inconsistent=(
                        not 0 <= self._raw_buffer_level(buf) <= buf.capacity
                        or len(self.machines[buf.upstream_machine_id].pending_output_units) > 1
                    ),
                )
            )

        if not self._seen_sources:
            source_label: DataSource | str = "unknown"
        elif len(self._seen_sources) == 1:
            source_label = next(iter(self._seen_sources))
        else:
            source_label = "mixed"

        return LineStateResponse(
            line_id=self._line_config.line_id,
            as_of_ts=eval_ts,
            last_applied_event_id=self.last_applied_event_id,
            total_events_applied=self.total_events_applied,
            data_source=source_label,  # type: ignore[arg-type]
            machines=machine_snaps,
            buffers=buffer_snaps,
            clock_skew_alerts=list(self.clock_skew_alerts),
            provenance=ProvenanceTag.OBSERVED,
        )

    def to_snapshot_dict(self) -> dict[str, Any]:
        """Serialize twin state into a JSON-safe snapshot dict for checkpointing."""
        return {
            "first_event_ts": self.first_event_ts,
            "last_event_ts": self.last_event_ts,
            "last_applied_event_id": self.last_applied_event_id,
            "last_applied_order_key": (
                list(self.last_applied_order_key)
                if self.last_applied_order_key is not None
                else None
            ),
            "total_events_applied": self.total_events_applied,
            "seen_sources": sorted(s.value for s in self._seen_sources),
            "inferred_seq": self._inferred_seq,
            "compacted_before_ts": self.compacted_before_ts,
            "archived_planned_break_ms": self.archived_planned_break_ms,
            "archived_good_units_out": self.archived_good_units_out,
            "archived_uninspected_units_out": self.archived_uninspected_units_out,
            "event_ids": list(self._recent_event_ids),
            "unit_verdicts": {k: v.value for k, v in self.unit_verdicts.items()},
            "unit_visits": [
                {
                    "unit_id": v.unit_id,
                    "machine_id": v.machine_id,
                    "in_ts": v.in_ts,
                    "out_ts": v.out_ts,
                    "inferred": v.inferred,
                    "verdict": v.verdict.value if v.verdict is not None else None,
                }
                for v in self.unit_visits
            ],
            "clock_skew_alerts": [
                {
                    "machine_id": a.machine_id,
                    "event_id": a.event_id,
                    "machine_ts": a.machine_ts,
                    "ingest_ts": a.ingest_ts,
                    "skew_ms": a.skew_ms,
                }
                for a in self.clock_skew_alerts
            ],
            "buffers": {b.buffer_id: list(b.fifo_units) for b in self.buffers},
            "machines": {
                mid: {
                    "state": t.state.value,
                    "last_event_ts": t.last_event_ts,
                    "last_heartbeat_ts": t.last_heartbeat_ts,
                    "state_since_ts": t.state_since_ts,
                    "outbox_depth": t.outbox_depth,
                    "active_data_quality": {k: v.value for k, v in t.active_data_quality.items()},
                    "clock_skew_ms": t.clock_skew_ms,
                    "clock_skew_flagged": t.clock_skew_flagged,
                    "units_in_count": t.units_in_count,
                    "units_out_count": t.units_out_count,
                    "first_known_ts": t.first_known_ts,
                    "archived_producing_ms": t.archived_producing_ms,
                    "archived_down_ms": t.archived_down_ms,
                    "archived_starved_ms": t.archived_starved_ms,
                    "archived_blocked_ms": t.archived_blocked_ms,
                    "archived_setup_ms": t.archived_setup_ms,
                    "archived_unknown_ms": t.archived_unknown_ms,
                    "archived_total_count": t.archived_total_count,
                    "archived_good_count": t.archived_good_count,
                    "archived_defect_count": t.archived_defect_count,
                    "archived_uninspected_count": t.archived_uninspected_count,
                    "archived_longest_active_ms": t.archived_longest_active_ms,
                    "pending_output_units": list(t.pending_output_units),
                    "active_unit_id": t.active_unit_id,
                    "active_unit_inferred": t.active_unit_inferred,
                    "segments": [[s.start_ts, s.state.value] for s in t.segments],
                    "heartbeat_timestamps": list(t.heartbeat_timestamps),
                    "hb_archived_start_ts": t.hb_archived_start_ts,
                    "hb_archived_until_ts": t.hb_archived_until_ts,
                    "archived_hb_gaps": [list(g) for g in t.archived_hb_gaps],
                    "cycles": [
                        {
                            "unit_id": c.unit_id,
                            "machine_id": c.machine_id,
                            "started_ts": c.started_ts,
                            "ended_ts": c.ended_ts,
                            "cycle_ms": c.cycle_ms,
                            "ideal_ms": c.ideal_ms,
                            "inferred_unit": c.inferred_unit,
                        }
                        for c in t.cycles
                    ],
                    "inspections": [
                        {
                            "unit_id": ins.unit_id,
                            "machine_id": ins.machine_id,
                            "ts": ins.ts,
                            "verdict": ins.verdict.value,
                            "score": ins.score,
                            "inferred_unit": ins.inferred_unit,
                            "event_id": ins.event_id,
                        }
                        for ins in t.inspections
                    ],
                    "anomalies": [
                        {
                            "event_id": a.event_id,
                            "machine_id": a.machine_id,
                            "ts": a.ts,
                            "kind": a.kind,
                            "signal": a.signal,
                            "value": a.value,
                            "baseline": a.baseline,
                            "co_occurring": a.co_occurring,
                        }
                        for a in t.anomalies
                    ],
                    "state_change_events": [[ts_val, eid] for ts_val, eid in t.state_change_events],
                }
                for mid, t in self.machines.items()
            },
        }

    @classmethod
    def from_snapshot_dict(cls, line_config: LineConfig, data: dict[str, Any]) -> TwinState:
        """Restore TwinState from a persisted snapshot dictionary."""
        state = cls(line_config)
        state.first_event_ts = data["first_event_ts"]
        state.last_event_ts = data["last_event_ts"]
        state.last_applied_event_id = data["last_applied_event_id"]
        raw_key = data["last_applied_order_key"]
        state.last_applied_order_key = (
            (int(raw_key[0]), str(raw_key[1]), int(raw_key[2])) if raw_key is not None else None
        )
        state.total_events_applied = int(data["total_events_applied"])
        state._seen_sources = {DataSource(s) for s in data["seen_sources"]}
        state._inferred_seq = int(data["inferred_seq"])
        state.compacted_before_ts = data.get("compacted_before_ts")
        state.archived_planned_break_ms = int(data.get("archived_planned_break_ms", 0))
        state.archived_good_units_out = int(data.get("archived_good_units_out", 0))
        state.archived_uninspected_units_out = int(data.get("archived_uninspected_units_out", 0))
        state.unit_verdicts = {k: InspectionVerdict(v) for k, v in data["unit_verdicts"].items()}
        state.unit_visits = [
            UnitVisitRecord.model_construct(
                unit_id=str(item["unit_id"]),
                machine_id=str(item["machine_id"]),
                in_ts=int(item["in_ts"]),
                out_ts=int(item["out_ts"]) if item.get("out_ts") is not None else None,
                inferred=bool(item.get("inferred", False)),
                verdict=(
                    InspectionVerdict(item["verdict"]) if item.get("verdict") is not None else None
                ),
            )
            for item in data["unit_visits"]
        ]
        state.clock_skew_alerts = [
            ClockSkewAlert.model_construct(
                machine_id=str(item["machine_id"]),
                event_id=str(item["event_id"]),
                machine_ts=int(item["machine_ts"]),
                ingest_ts=int(item["ingest_ts"]),
                skew_ms=int(item["skew_ms"]),
            )
            for item in data["clock_skew_alerts"]
        ]
        state._recent_event_ids = deque(str(eid) for eid in data["event_ids"])
        state.seen_event_ids = set(state._recent_event_ids)

        for buf in state.buffers:
            buf.fifo_units = deque(data["buffers"][buf.buffer_id])

        for mid, m_data in data["machines"].items():
            t = state.machines[mid]
            t.state = MachineState(m_data["state"])
            t.last_event_ts = m_data["last_event_ts"]
            t.last_heartbeat_ts = m_data["last_heartbeat_ts"]
            t.state_since_ts = m_data["state_since_ts"]
            t.outbox_depth = m_data["outbox_depth"]
            t.active_data_quality = {
                k: DataQualityProblem(v) for k, v in m_data["active_data_quality"].items()
            }
            t.clock_skew_ms = m_data["clock_skew_ms"]
            t.clock_skew_flagged = bool(m_data["clock_skew_flagged"])
            t.units_in_count = int(m_data["units_in_count"])
            t.units_out_count = int(m_data["units_out_count"])
            t.first_known_ts = m_data.get("first_known_ts")
            t.archived_producing_ms = int(m_data.get("archived_producing_ms", 0))
            t.archived_down_ms = int(m_data.get("archived_down_ms", 0))
            t.archived_starved_ms = int(m_data.get("archived_starved_ms", 0))
            t.archived_blocked_ms = int(m_data.get("archived_blocked_ms", 0))
            t.archived_setup_ms = int(m_data.get("archived_setup_ms", 0))
            t.archived_unknown_ms = int(m_data.get("archived_unknown_ms", 0))
            t.archived_total_count = int(m_data.get("archived_total_count", 0))
            t.archived_good_count = int(m_data.get("archived_good_count", 0))
            t.archived_defect_count = int(m_data.get("archived_defect_count", 0))
            t.archived_uninspected_count = int(m_data.get("archived_uninspected_count", 0))
            t.archived_longest_active_ms = int(m_data.get("archived_longest_active_ms", 0))
            t.pending_output_units = deque(m_data.get("pending_output_units", []))
            t.active_unit_id = m_data.get("active_unit_id")
            t.active_unit_inferred = bool(m_data.get("active_unit_inferred", False))
            t.segments = [
                StateSegment(start_ts=int(s[0]), state=MachineState(s[1]))
                for s in m_data["segments"]
            ]
            t.heartbeat_timestamps = [int(x) for x in m_data["heartbeat_timestamps"]]
            t.hb_archived_start_ts = m_data.get("hb_archived_start_ts")
            t.hb_archived_until_ts = m_data.get("hb_archived_until_ts")
            t.archived_hb_gaps = [
                (int(g[0]), int(g[1])) for g in m_data.get("archived_hb_gaps", [])
            ]
            t.cycles = [
                CycleRecord(
                    unit_id=str(c["unit_id"]),
                    machine_id=str(c["machine_id"]),
                    started_ts=int(c["started_ts"]),
                    ended_ts=int(c["ended_ts"]),
                    cycle_ms=float(c["cycle_ms"]),
                    ideal_ms=float(c["ideal_ms"]),
                    inferred_unit=bool(c["inferred_unit"]),
                )
                for c in m_data["cycles"]
            ]
            t.inspections = [
                InspectionRecord(
                    unit_id=str(ins["unit_id"]),
                    machine_id=str(ins["machine_id"]),
                    ts=int(ins["ts"]),
                    verdict=InspectionVerdict(ins["verdict"]),
                    score=float(ins["score"]),
                    inferred_unit=bool(ins["inferred_unit"]),
                    event_id=str(ins["event_id"]),
                )
                for ins in m_data["inspections"]
            ]
            t.anomalies = [
                AnomalyRecord(
                    event_id=str(a["event_id"]),
                    machine_id=str(a["machine_id"]),
                    ts=int(a["ts"]),
                    kind=str(a["kind"]),
                    signal=str(a["signal"]),
                    value=float(a["value"]),
                    baseline=float(a["baseline"]),
                    co_occurring=[str(x) for x in a["co_occurring"]],
                )
                for a in m_data["anomalies"]
            ]
            t.state_change_events = [
                (int(item[0]), str(item[1])) for item in m_data.get("state_change_events", [])
            ]
        return state


def replay_event_records(
    line_config: LineConfig,
    records: list[StoredEventRecord],
) -> TwinState:
    """Pure function reconstructing TwinState from ordered event log records."""
    ordered = sorted(records, key=lambda r: (r.ts, r.machine_id, r.seq))
    state = TwinState(line_config)
    for rec in ordered:
        state.apply(rec.event, ingest_ts=rec.ingest_ts)
    return state
