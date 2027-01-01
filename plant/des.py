"""Config-driven discrete-event simulator (heap queue, finite buffers) shared with what-if."""

from __future__ import annotations

import heapq
import random
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from contracts import (
    BufferConfig,
    FaultInjectionSpec,
    FaultType,
    LineConfig,
    MachineConfig,
    MachineState,
    WhatIfChange,
)

# Priority order for simultaneous events at the exact same timestamp (ms).
_PRIO_BREAK_END = 0
_PRIO_FAULT_END = 1
_PRIO_CYCLE_DONE = 2
_PRIO_FAULT_START = 3
_PRIO_BREAK_START = 4
_PRIO_DISPATCH = 5

DEFAULT_START_TS_MS = 1767225600000  # 2026-01-01T00:00:00.000Z


@dataclass(order=True)
class _QueuedEvent:
    at_ts: int
    priority: int
    seq: int
    kind: str = field(compare=False)
    payload: dict[str, Any] = field(compare=False, default_factory=dict)


@dataclass
class UnitToken:
    """Physical part flowing through the serial line."""

    unit_id: str
    created_ts: int
    latent_defect: bool = False
    defect_origin_fault_id: str | None = None
    visited_machines: list[str] = field(default_factory=list)


@dataclass
class BufferItem:
    """Part waiting or transferring inside an inter-machine buffer."""

    unit: UnitToken
    deposited_ts: int
    ready_ts: int


@dataclass
class MachineRuntimeState:
    """Mutable runtime state for a single station in the DES."""

    config: MachineConfig
    state: MachineState = MachineState.STARVED
    current_unit: UnitToken | None = None
    cycle_started_ts: int | None = None
    last_cycle_resumed_ts: int | None = None
    remaining_cycle_ms: int | None = None
    nominal_cycle_ms_for_unit: float = 0.0
    active_attempt_id: int = 0
    held_unit: UnitToken | None = None
    held_cycle_started_ts: int | None = None
    held_cycle_ended_ts: int | None = None
    held_cycle_ms: float | None = None
    down_reasons: set[str] = field(default_factory=set)
    in_planned_break: bool = False
    cycle_scale_override: float = 1.0
    cycle_delta_override_ms: float = 0.0
    active_faults: dict[str, FaultInjectionSpec] = field(default_factory=dict)


@dataclass
class BufferRuntimeState:
    """Mutable runtime state for one finite buffer."""

    config: BufferConfig
    items: deque[BufferItem] = field(default_factory=deque)


@dataclass(frozen=True)
class DESInitialSnapshot:
    """Optional starting state used when running what-if simulations from live twin state."""

    machine_states: dict[str, MachineState] = field(default_factory=dict)
    machine_remaining_ms: dict[str, int] = field(default_factory=dict)
    buffer_levels: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class DESCycleRecord:
    """Completed machine processing cycle recorded by the DES."""

    machine_id: str
    unit_id: str
    emitted_unit_id: str | None
    started_ts: int
    ended_ts: int
    cycle_ms: float
    ideal_ms: float
    latent_defect: bool


@dataclass(frozen=True)
class DESStateTransition:
    """State machine transition recorded by the DES."""

    machine_id: str
    ts: int
    from_state: MachineState
    to_state: MachineState
    reason_code: str


@dataclass(frozen=True)
class DESResult:
    """Summary and full event traces of a completed DES run."""

    start_ts: int
    end_ts: int
    seed: int
    total_units_out: int
    good_units_out: int
    throughput_per_hour: float
    transitions: list[DESStateTransition]
    cycles: list[DESCycleRecord]
    final_buffer_levels: dict[str, int]
    final_machine_states: dict[str, MachineState]


class SerialLineDES:
    """Deterministic, config-driven discrete-event simulator for a serial manufacturing line."""

    def __init__(
        self,
        line_config: LineConfig,
        *,
        start_ts: int = DEFAULT_START_TS_MS,
        seed: int = 42,
        faults: list[FaultInjectionSpec] | None = None,
        initial_snapshot: DESInitialSnapshot | None = None,
        whatif_changes: list[WhatIfChange] | None = None,
    ) -> None:
        self._line_config = line_config
        self._start_ts = start_ts
        self._now_ts = start_ts
        self._seed = seed
        self._rng = random.Random(seed)

        self._ordered_machines = line_config.ordered_machines()
        self._machine_index: dict[str, int] = {
            m.id: idx for idx, m in enumerate(self._ordered_machines)
        }
        self._machines: list[MachineRuntimeState] = [
            MachineRuntimeState(config=m) for m in self._ordered_machines
        ]

        ordered_buf_configs = line_config.ordered_buffers()
        self._buffers: list[BufferRuntimeState] = []
        self._buffer_by_id: dict[str, BufferRuntimeState] = {}
        for buf_cfg in ordered_buf_configs:
            override_cap = self._resolve_buffer_capacity_override(buf_cfg.id, whatif_changes)
            effective_cfg = (
                buf_cfg.model_copy(
                    update={
                        "capacity": override_cap,
                        "initial_level": min(buf_cfg.initial_level, override_cap),
                    }
                )
                if override_cap is not None
                else buf_cfg
            )
            buf_rt = BufferRuntimeState(config=effective_cfg)
            self._buffers.append(buf_rt)
            self._buffer_by_id[effective_cfg.id] = buf_rt

        self._queue: list[_QueuedEvent] = []
        self._seq_counter = 0
        self._unit_counter = 0
        self._scheduled_dispatch: set[tuple[int, int]] = set()

        self._transitions: list[DESStateTransition] = []
        self._cycles: list[DESCycleRecord] = []
        self._cursor_transition = 0
        self._cursor_cycle = 0

        self._total_units_out = 0
        self._good_units_out = 0

        self._apply_whatif_changes(whatif_changes or [])
        self._initialize_buffers_and_machines(initial_snapshot)
        self._schedule_planned_breaks()
        self._schedule_faults(faults or [])

        # Initial dispatch check at t = start_ts for all machines.
        for idx in range(len(self._machines)):
            self._push_event(start_ts, _PRIO_DISPATCH, "DISPATCH", {"machine_idx": idx})

        # Advance t=start_ts events immediately so initial state reflects t=start_ts.
        self.advance_to(start_ts)

    @property
    def now_ts(self) -> int:
        return self._now_ts

    @property
    def machines(self) -> list[MachineRuntimeState]:
        return self._machines

    @property
    def buffers(self) -> list[BufferRuntimeState]:
        return self._buffers

    def machine_state(self, machine_id: str) -> MachineRuntimeState:
        return self._machines[self._machine_index[machine_id]]

    def drain_new_transitions(self) -> list[DESStateTransition]:
        """Return transitions emitted since the previous drain call."""
        items = self._transitions[self._cursor_transition :]
        self._cursor_transition = len(self._transitions)
        return items

    def drain_new_cycles(self) -> list[DESCycleRecord]:
        """Return cycle records completed since the previous drain call."""
        items = self._cycles[self._cursor_cycle :]
        self._cursor_cycle = len(self._cycles)
        return items

    def advance_to(self, target_ts: int) -> None:
        """Advance discrete-event simulation through all events with timestamp <= target_ts."""
        if target_ts < self._now_ts:
            raise ValueError(
                f"target_ts ({target_ts}) cannot precede current DES clock ({self._now_ts})."
            )
        while self._queue and self._queue[0].at_ts <= target_ts:
            ev = heapq.heappop(self._queue)
            self._now_ts = ev.at_ts
            self._handle_event(ev)
        self._now_ts = target_ts

    def run(self, end_ts: int) -> DESResult:
        """Run the simulation to end_ts and return aggregate metrics and traces."""
        self.advance_to(end_ts)
        elapsed_hours = (end_ts - self._start_ts) / 3_600_000.0
        throughput = self._good_units_out / elapsed_hours if elapsed_hours > 0.0 else 0.0
        return DESResult(
            start_ts=self._start_ts,
            end_ts=end_ts,
            seed=self._seed,
            total_units_out=self._total_units_out,
            good_units_out=self._good_units_out,
            throughput_per_hour=throughput,
            transitions=list(self._transitions),
            cycles=list(self._cycles),
            final_buffer_levels={b.config.id: len(b.items) for b in self._buffers},
            final_machine_states={m.config.id: m.state for m in self._machines},
        )

    @staticmethod
    def _resolve_buffer_capacity_override(
        buffer_id: str, changes: list[WhatIfChange] | None
    ) -> int | None:
        for ch in changes or []:
            if ch.buffer_id == buffer_id and ch.buffer_capacity_override is not None:
                return ch.buffer_capacity_override
        return None

    def _apply_whatif_changes(self, changes: list[WhatIfChange]) -> None:
        for idx, ch in enumerate(changes):
            if ch.machine_id is None or ch.machine_id not in self._machine_index:
                continue
            m_rt = self._machines[self._machine_index[ch.machine_id]]
            if ch.cycle_time_scale is not None:
                m_rt.cycle_scale_override *= ch.cycle_time_scale
            if ch.cycle_time_delta_ms is not None:
                m_rt.cycle_delta_override_ms += ch.cycle_time_delta_ms
            if ch.additional_downtime_ms and ch.additional_downtime_ms > 0:
                reason = f"whatif_downtime_{idx}"
                self._push_event(
                    self._start_ts,
                    _PRIO_FAULT_START,
                    "DOWN_START",
                    {"machine_idx": self._machine_index[ch.machine_id], "reason": reason},
                )
                self._push_event(
                    self._start_ts + ch.additional_downtime_ms,
                    _PRIO_FAULT_END,
                    "DOWN_END",
                    {"machine_idx": self._machine_index[ch.machine_id], "reason": reason},
                )

    def _initialize_buffers_and_machines(self, snapshot: DESInitialSnapshot | None) -> None:
        for buf_rt in self._buffers:
            init_level = (
                snapshot.buffer_levels.get(buf_rt.config.id, buf_rt.config.initial_level)
                if snapshot is not None
                else buf_rt.config.initial_level
            )
            clamped = max(0, min(init_level, buf_rt.config.capacity))
            for k in range(clamped):
                token = UnitToken(
                    unit_id=f"U-INIT-{buf_rt.config.id}-{k + 1:02d}",
                    created_ts=self._start_ts,
                )
                buf_rt.items.append(
                    BufferItem(
                        unit=token,
                        deposited_ts=self._start_ts,
                        ready_ts=self._start_ts,
                    )
                )

        if snapshot is None:
            return

        for m_rt in self._machines:
            mid = m_rt.config.id
            snap_state = snapshot.machine_states.get(mid)
            if snap_state == MachineState.DOWN:
                m_rt.state = MachineState.DOWN
                m_rt.down_reasons.add("snapshot_down")
            elif snap_state == MachineState.PRODUCING:
                rem = max(
                    100,
                    snapshot.machine_remaining_ms.get(
                        mid, int(round(m_rt.config.nominal_cycle_ms))
                    ),
                )
                self._unit_counter += 1
                unit = UnitToken(
                    unit_id=f"U-SNAP-{self._unit_counter:06d}",
                    created_ts=self._start_ts,
                )
                m_rt.state = MachineState.PRODUCING
                m_rt.current_unit = unit
                m_rt.cycle_started_ts = self._start_ts
                m_rt.last_cycle_resumed_ts = self._start_ts
                m_rt.remaining_cycle_ms = rem
                m_rt.nominal_cycle_ms_for_unit = float(rem)
                m_rt.active_attempt_id += 1
                self._push_event(
                    self._start_ts + rem,
                    _PRIO_CYCLE_DONE,
                    "CYCLE_DONE",
                    {"machine_idx": m_rt.config.stage_index, "attempt": m_rt.active_attempt_id},
                )
            elif snap_state == MachineState.BLOCKED:
                self._unit_counter += 1
                m_rt.state = MachineState.BLOCKED
                m_rt.held_unit = UnitToken(
                    unit_id=f"U-SNAP-{self._unit_counter:06d}",
                    created_ts=self._start_ts,
                )
                m_rt.held_cycle_started_ts = self._start_ts
                m_rt.held_cycle_ended_ts = self._start_ts
                m_rt.held_cycle_ms = m_rt.config.nominal_cycle_ms

    def _schedule_planned_breaks(self) -> None:
        for brk in self._line_config.planned_breaks:
            brk_start = self._start_ts + brk.start_offset_s * 1000
            brk_end = brk_start + brk.duration_s * 1000
            self._push_event(brk_start, _PRIO_BREAK_START, "BREAK_START", {"break_id": brk.id})
            self._push_event(brk_end, _PRIO_BREAK_END, "BREAK_END", {"break_id": brk.id})

    def _schedule_faults(self, faults: list[FaultInjectionSpec]) -> None:
        for fault in faults:
            if fault.machine_id is None or fault.machine_id not in self._machine_index:
                continue
            f_start = self._start_ts + fault.start_offset_s * 1000
            f_end = f_start + fault.duration_s * 1000
            idx = self._machine_index[fault.machine_id]
            self._push_event(
                f_start,
                _PRIO_FAULT_START,
                "FAULT_START",
                {"machine_idx": idx, "fault": fault},
            )
            self._push_event(
                f_end,
                _PRIO_FAULT_END,
                "FAULT_END",
                {"machine_idx": idx, "fault": fault},
            )

    def _push_event(self, at_ts: int, priority: int, kind: str, payload: dict[str, Any]) -> None:
        self._seq_counter += 1
        heapq.heappush(
            self._queue,
            _QueuedEvent(
                at_ts=at_ts,
                priority=priority,
                seq=self._seq_counter,
                kind=kind,
                payload=payload,
            ),
        )

    def _schedule_dispatch(self, machine_idx: int, at_ts: int) -> None:
        key = (machine_idx, at_ts)
        if key not in self._scheduled_dispatch:
            self._scheduled_dispatch.add(key)
            self._push_event(at_ts, _PRIO_DISPATCH, "DISPATCH", {"machine_idx": machine_idx})

    def _set_state(
        self,
        m_rt: MachineRuntimeState,
        new_state: MachineState,
        reason_code: str,
    ) -> None:
        if m_rt.state == new_state:
            return
        prev = m_rt.state
        m_rt.state = new_state
        self._transitions.append(
            DESStateTransition(
                machine_id=m_rt.config.id,
                ts=self._now_ts,
                from_state=prev,
                to_state=new_state,
                reason_code=reason_code,
            )
        )

    def _handle_event(self, ev: _QueuedEvent) -> None:
        kind = ev.kind
        if kind == "DISPATCH":
            idx = int(ev.payload["machine_idx"])
            self._scheduled_dispatch.discard((idx, ev.at_ts))
            self._dispatch_machine(idx)
        elif kind == "CYCLE_DONE":
            idx = int(ev.payload["machine_idx"])
            attempt = int(ev.payload["attempt"])
            self._on_cycle_done(idx, attempt)
        elif kind == "FAULT_START":
            idx = int(ev.payload["machine_idx"])
            fault: FaultInjectionSpec = ev.payload["fault"]
            self._on_fault_start(idx, fault)
        elif kind == "FAULT_END":
            idx = int(ev.payload["machine_idx"])
            fault = ev.payload["fault"]
            self._on_fault_end(idx, fault)
        elif kind == "DOWN_START":
            idx = int(ev.payload["machine_idx"])
            self._enter_down(idx, str(ev.payload["reason"]))
        elif kind == "DOWN_END":
            idx = int(ev.payload["machine_idx"])
            self._exit_down(idx, str(ev.payload["reason"]))
        elif kind == "BREAK_START":
            for idx in range(len(self._machines)):
                self._machines[idx].in_planned_break = True
                self._interrupt_machine(idx, MachineState.SETUP, "planned_break")
        elif kind == "BREAK_END":
            for idx in range(len(self._machines)):
                self._machines[idx].in_planned_break = False
                self._resume_or_dispatch(idx)

    def _interrupt_machine(
        self, machine_idx: int, target_state: MachineState, reason_code: str
    ) -> None:
        m_rt = self._machines[machine_idx]
        if (
            m_rt.state == MachineState.PRODUCING
            and m_rt.current_unit is not None
            and m_rt.last_cycle_resumed_ts is not None
            and m_rt.remaining_cycle_ms is not None
        ):
            elapsed = max(0, self._now_ts - m_rt.last_cycle_resumed_ts)
            m_rt.remaining_cycle_ms = max(1, m_rt.remaining_cycle_ms - elapsed)
            m_rt.active_attempt_id += 1
        self._set_state(m_rt, target_state, reason_code)

    def _enter_down(self, machine_idx: int, reason: str) -> None:
        m_rt = self._machines[machine_idx]
        m_rt.down_reasons.add(reason)
        self._interrupt_machine(machine_idx, MachineState.DOWN, reason)

    def _exit_down(self, machine_idx: int, reason: str) -> None:
        m_rt = self._machines[machine_idx]
        m_rt.down_reasons.discard(reason)
        if m_rt.down_reasons:
            return
        if m_rt.in_planned_break:
            self._set_state(m_rt, MachineState.SETUP, "planned_break")
            return
        self._resume_or_dispatch(machine_idx)

    def _resume_or_dispatch(self, machine_idx: int) -> None:
        m_rt = self._machines[machine_idx]
        if m_rt.down_reasons or m_rt.in_planned_break:
            return
        if m_rt.held_unit is not None and not self._try_release_held_unit(machine_idx):
            return
        if m_rt.current_unit is not None and m_rt.remaining_cycle_ms is not None:
            m_rt.last_cycle_resumed_ts = self._now_ts
            m_rt.active_attempt_id += 1
            self._set_state(m_rt, MachineState.PRODUCING, "cycle_resumed")
            self._push_event(
                self._now_ts + m_rt.remaining_cycle_ms,
                _PRIO_CYCLE_DONE,
                "CYCLE_DONE",
                {"machine_idx": machine_idx, "attempt": m_rt.active_attempt_id},
            )
            return
        self._dispatch_machine(machine_idx)

    def _on_fault_start(self, machine_idx: int, fault: FaultInjectionSpec) -> None:
        m_rt = self._machines[machine_idx]
        m_rt.active_faults[fault.fault_id] = fault
        if fault.fault_type == FaultType.MACHINE_JAM:
            self._enter_down(machine_idx, fault.fault_id)

    def _on_fault_end(self, machine_idx: int, fault: FaultInjectionSpec) -> None:
        m_rt = self._machines[machine_idx]
        m_rt.active_faults.pop(fault.fault_id, None)
        if fault.fault_type == FaultType.MACHINE_JAM:
            self._exit_down(machine_idx, fault.fault_id)

    def _sample_cycle_ms(self, m_rt: MachineRuntimeState) -> float:
        jitter = (
            self._rng.gauss(0.0, m_rt.config.cycle_jitter_ms)
            if m_rt.config.cycle_jitter_ms > 0.0
            else 0.0
        )
        base_ms = m_rt.config.nominal_cycle_ms + jitter
        scale = m_rt.cycle_scale_override
        for fault in m_rt.active_faults.values():
            if fault.fault_type == FaultType.MOTOR_TEMP_DRIFT_AND_SLOWDOWN:
                fault_start_ts = self._start_ts + fault.start_offset_s * 1000
                elapsed_ms = max(0, self._now_ts - fault_start_ts)
                ramp = min(1.0, elapsed_ms / 25_000.0)
                target_scale = max(1.0, fault.magnitude)
                scale *= 1.0 + (target_scale - 1.0) * ramp
        scaled_ms = base_ms * scale + m_rt.cycle_delta_override_ms
        min_floor = max(100.0, m_rt.config.ideal_cycle_ms * 0.85)
        return max(min_floor, scaled_ms)

    def _maybe_mark_unit_defect(self, m_rt: MachineRuntimeState, unit: UnitToken) -> None:
        for fault in m_rt.active_faults.values():
            if (
                fault.fault_type
                in (FaultType.PRESSURE_DROP_QUALITY_DEFECT, FaultType.LOCAL_DEFECT_BURST)
                and self._rng.random() < 0.90
            ):
                unit.latent_defect = True
                unit.defect_origin_fault_id = fault.fault_id

    def _on_cycle_done(self, machine_idx: int, attempt: int) -> None:
        m_rt = self._machines[machine_idx]
        if attempt != m_rt.active_attempt_id or m_rt.current_unit is None:
            return
        if m_rt.down_reasons or m_rt.in_planned_break:
            return

        unit = m_rt.current_unit
        started_ts = m_rt.cycle_started_ts if m_rt.cycle_started_ts is not None else self._now_ts
        ended_ts = self._now_ts
        cycle_ms = round(m_rt.nominal_cycle_ms_for_unit, 3)

        m_rt.current_unit = None
        m_rt.cycle_started_ts = None
        m_rt.last_cycle_resumed_ts = None
        m_rt.remaining_cycle_ms = None

        emitted_uid = unit.unit_id if m_rt.config.emit_unit_id else None
        self._cycles.append(
            DESCycleRecord(
                machine_id=m_rt.config.id,
                unit_id=unit.unit_id,
                emitted_unit_id=emitted_uid,
                started_ts=started_ts,
                ended_ts=ended_ts,
                cycle_ms=cycle_ms,
                ideal_ms=m_rt.config.ideal_cycle_ms,
                latent_defect=unit.latent_defect,
            )
        )

        m_rt.held_unit = unit
        m_rt.held_cycle_started_ts = started_ts
        m_rt.held_cycle_ended_ts = ended_ts
        m_rt.held_cycle_ms = cycle_ms

        if self._try_release_held_unit(machine_idx):
            self._dispatch_machine(machine_idx)

    def _try_release_held_unit(self, machine_idx: int) -> bool:
        m_rt = self._machines[machine_idx]
        if m_rt.held_unit is None:
            return True
        if m_rt.down_reasons or m_rt.in_planned_break:
            return False

        unit = m_rt.held_unit
        if machine_idx == len(self._machines) - 1:
            self._total_units_out += 1
            if not unit.latent_defect:
                self._good_units_out += 1
            m_rt.held_unit = None
            m_rt.held_cycle_started_ts = None
            m_rt.held_cycle_ended_ts = None
            m_rt.held_cycle_ms = None
            return True

        down_buf = self._buffers[machine_idx]
        if len(down_buf.items) >= down_buf.config.capacity:
            self._set_state(m_rt, MachineState.BLOCKED, "downstream_buffer_full")
            return False

        ready_ts = self._now_ts + down_buf.config.transfer_time_ms
        down_buf.items.append(BufferItem(unit=unit, deposited_ts=self._now_ts, ready_ts=ready_ts))
        m_rt.held_unit = None
        m_rt.held_cycle_started_ts = None
        m_rt.held_cycle_ended_ts = None
        m_rt.held_cycle_ms = None

        self._schedule_dispatch(machine_idx + 1, ready_ts)
        return True

    def _dispatch_machine(self, machine_idx: int) -> None:
        m_rt = self._machines[machine_idx]
        if m_rt.down_reasons or m_rt.in_planned_break:
            return
        if m_rt.held_unit is not None and not self._try_release_held_unit(machine_idx):
            return
        if m_rt.current_unit is not None:
            return

        if machine_idx == 0:
            self._unit_counter += 1
            unit = UnitToken(
                unit_id=f"U-{self._unit_counter:06d}",
                created_ts=self._now_ts,
            )
        else:
            up_buf = self._buffers[machine_idx - 1]
            if not up_buf.items:
                self._set_state(m_rt, MachineState.STARVED, "upstream_buffer_empty")
                return
            next_item = up_buf.items[0]
            if next_item.ready_ts > self._now_ts:
                self._set_state(m_rt, MachineState.STARVED, "upstream_transfer_pending")
                self._schedule_dispatch(machine_idx, next_item.ready_ts)
                return
            unit = up_buf.items.popleft().unit
            # Freeing an upstream buffer slot may unblock the upstream machine.
            if self._machines[
                machine_idx - 1
            ].held_unit is not None and self._try_release_held_unit(machine_idx - 1):
                self._schedule_dispatch(machine_idx - 1, self._now_ts)

        unit.visited_machines.append(m_rt.config.id)
        self._maybe_mark_unit_defect(m_rt, unit)
        cycle_ms = self._sample_cycle_ms(m_rt)
        duration_ms = max(100, int(round(cycle_ms)))

        m_rt.current_unit = unit
        m_rt.cycle_started_ts = self._now_ts
        m_rt.last_cycle_resumed_ts = self._now_ts
        m_rt.remaining_cycle_ms = duration_ms
        m_rt.nominal_cycle_ms_for_unit = cycle_ms
        m_rt.active_attempt_id += 1

        self._set_state(m_rt, MachineState.PRODUCING, "infeed_part_arrived")
        self._push_event(
            self._now_ts + duration_ms,
            _PRIO_CYCLE_DONE,
            "CYCLE_DONE",
            {"machine_idx": machine_idx, "attempt": m_rt.active_attempt_id},
        )
