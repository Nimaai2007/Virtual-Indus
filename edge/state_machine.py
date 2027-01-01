"""Explicit finite state machine for a single manufacturing machine."""

from __future__ import annotations

from dataclasses import dataclass

from contracts import MachineState, StateChangePayload


@dataclass(frozen=True)
class StateEvaluationInput:
    """Raw physical and data-quality inputs evaluated at one tick."""

    ts: int
    missing_data_active: bool
    machine_fault_active: bool
    machine_setup_active: bool
    outfeed_blocked: bool
    infeed_part_present: bool


class MachineStateMachine:
    """Deterministic state machine translating raw signals into MachineState transitions."""

    def __init__(self, initial_state: MachineState = MachineState.UNKNOWN) -> None:
        self._state = initial_state
        self._last_change_ts: int | None = None

    @property
    def state(self) -> MachineState:
        return self._state

    @property
    def last_change_ts(self) -> int | None:
        return self._last_change_ts

    def evaluate(self, inputs: StateEvaluationInput) -> StateChangePayload | None:
        """Compute target state from inputs and emit StateChangePayload if state changed."""
        target, reason = self._resolve_target(inputs)
        if target == self._state:
            return None
        prev = self._state
        self._state = target
        self._last_change_ts = inputs.ts
        return StateChangePayload(
            from_state=prev,
            to=target,
            reason_code=reason,
        )

    @staticmethod
    def _resolve_target(inputs: StateEvaluationInput) -> tuple[MachineState, str]:
        if inputs.missing_data_active:
            return MachineState.UNKNOWN, "sensor_missing"
        if inputs.machine_fault_active:
            return MachineState.DOWN, "machine_fault"
        if inputs.machine_setup_active:
            return MachineState.SETUP, "setup_mode"
        if inputs.outfeed_blocked:
            return MachineState.BLOCKED, "downstream_buffer_full"
        if not inputs.infeed_part_present:
            return MachineState.STARVED, "upstream_buffer_empty"
        return MachineState.PRODUCING, "infeed_part_arrived"
