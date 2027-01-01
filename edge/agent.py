"""Local edge agent turning raw machine telemetry into structured events."""

from __future__ import annotations

import uuid

from contracts import (
    AnomalyEvent,
    AnomalyPayload,
    CycleCompleteEvent,
    CycleCompletePayload,
    DataQualityEvent,
    DataQualityPayload,
    DataSource,
    HeartbeatEvent,
    HeartbeatPayload,
    InspectionEvent,
    InspectionPayload,
    LineConfig,
    LineEvent,
    MachineConfig,
    MachineState,
    StateChangeEvent,
    StateChangePayload,
    UnitStartedEvent,
    UnitStartedPayload,
)
from plant.telemetry import PlantTelemetrySample

from .iforest import MachineIsolationDetector
from .outbox import SqliteOutbox
from .rules import RuleEngine
from .state_machine import MachineStateMachine, StateEvaluationInput
from .transport import OutboxPublisher


def event_topic(line_id: str, machine_id: str) -> str:
    """Return canonical MQTT topic for a machine's structured events."""
    return f"line/{line_id}/machine/{machine_id}/events"


class EdgeAgent:
    """Single-machine edge agent managing state, rules, outbox, and heartbeats."""

    def __init__(
        self,
        *,
        machine_id: str,
        line_config: LineConfig,
        outbox: SqliteOutbox,
        boot_id: str | None = None,
        data_source: DataSource = DataSource.SIMULATED,
        publisher: OutboxPublisher | None = None,
        enable_iforest: bool = True,
    ) -> None:
        self._machine_cfg: MachineConfig = self._find_machine_config(line_config, machine_id)
        self._line_config = line_config
        self._outbox = outbox
        self._boot_id = boot_id or f"boot-{machine_id.lower()}-{uuid.uuid4().hex[:8]}"
        self._data_source = data_source
        self._publisher = publisher
        self._topic = event_topic(line_config.line_id, machine_id)

        self._seq = 0
        self._last_heartbeat_ts: int | None = None
        self._state_machine = MachineStateMachine(initial_state=MachineState.UNKNOWN)
        self._rules = RuleEngine(self._machine_cfg, line_config.edge)
        self._inspection_readings: dict[tuple[str | None, int], list[float]] = {}
        self._iforest: MachineIsolationDetector | None = (
            MachineIsolationDetector(self._machine_cfg, line_config.edge)
            if enable_iforest
            else None
        )

    @property
    def machine_id(self) -> str:
        return self._machine_cfg.id

    @property
    def boot_id(self) -> str:
        return self._boot_id

    @property
    def topic(self) -> str:
        return self._topic

    @property
    def state(self) -> MachineState:
        return self._state_machine.state

    @property
    def seq(self) -> int:
        return self._seq

    @staticmethod
    def _find_machine_config(line_config: LineConfig, machine_id: str) -> MachineConfig:
        for m_cfg in line_config.machines:
            if m_cfg.id == machine_id:
                return m_cfg
        raise ValueError(
            f"Machine {machine_id!r} not found in LineConfig {[m.id for m in line_config.machines]}."
        )

    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def _record_event(self, event: LineEvent, emitted: list[LineEvent]) -> None:
        self._outbox.enqueue(self._topic, event)
        emitted.append(event)

    def _emit_state_change(
        self, ts: int, payload: StateChangePayload, emitted: list[LineEvent]
    ) -> None:
        ev = StateChangeEvent(
            schema_version=self._line_config.edge.schema_version,
            machine_id=self.machine_id,
            boot_id=self._boot_id,
            seq=self._next_seq(),
            ts=ts,
            data_source=self._data_source,
            detector_version=self._line_config.edge.detector_version,
            payload=payload,
        )
        self._record_event(ev, emitted)

    def _emit_data_quality(
        self, ts: int, payload: DataQualityPayload, emitted: list[LineEvent]
    ) -> None:
        ev = DataQualityEvent(
            schema_version=self._line_config.edge.schema_version,
            machine_id=self.machine_id,
            boot_id=self._boot_id,
            seq=self._next_seq(),
            ts=ts,
            data_source=self._data_source,
            detector_version=self._line_config.edge.detector_version,
            payload=payload,
        )
        self._record_event(ev, emitted)

    def _emit_anomaly(self, ts: int, payload: AnomalyPayload, emitted: list[LineEvent]) -> None:
        ev = AnomalyEvent(
            schema_version=self._line_config.edge.schema_version,
            machine_id=self.machine_id,
            boot_id=self._boot_id,
            seq=self._next_seq(),
            ts=ts,
            data_source=self._data_source,
            detector_version=self._line_config.edge.detector_version,
            payload=payload,
        )
        self._record_event(ev, emitted)

    def _emit_cycle_complete(
        self, ts: int, payload: CycleCompletePayload, emitted: list[LineEvent]
    ) -> None:
        ev = CycleCompleteEvent(
            schema_version=self._line_config.edge.schema_version,
            machine_id=self.machine_id,
            boot_id=self._boot_id,
            seq=self._next_seq(),
            ts=ts,
            data_source=self._data_source,
            detector_version=self._line_config.edge.detector_version,
            payload=payload,
        )
        self._record_event(ev, emitted)

    def _emit_unit_started(
        self, ts: int, payload: UnitStartedPayload, emitted: list[LineEvent]
    ) -> None:
        ev = UnitStartedEvent(
            schema_version=self._line_config.edge.schema_version,
            machine_id=self.machine_id,
            boot_id=self._boot_id,
            seq=self._next_seq(),
            ts=ts,
            data_source=self._data_source,
            detector_version=self._line_config.edge.detector_version,
            payload=payload,
        )
        self._record_event(ev, emitted)

    def _emit_inspection(
        self, ts: int, payload: InspectionPayload, emitted: list[LineEvent]
    ) -> None:
        ev = InspectionEvent(
            schema_version=self._line_config.edge.schema_version,
            machine_id=self.machine_id,
            boot_id=self._boot_id,
            seq=self._next_seq(),
            ts=ts,
            data_source=self._data_source,
            detector_version=self._line_config.edge.detector_version,
            payload=payload,
        )
        self._record_event(ev, emitted)

    def _maybe_emit_heartbeat(self, ts: int, emitted: list[LineEvent]) -> None:
        interval_ms = self._line_config.edge.heartbeat_interval_ms
        if (
            self._last_heartbeat_ts is not None
            and ts >= self._last_heartbeat_ts
            and (ts - self._last_heartbeat_ts) < interval_ms
        ):
            return
        self._last_heartbeat_ts = ts
        ev = HeartbeatEvent(
            schema_version=self._line_config.edge.schema_version,
            machine_id=self.machine_id,
            boot_id=self._boot_id,
            seq=self._next_seq(),
            ts=ts,
            data_source=self._data_source,
            detector_version=self._line_config.edge.detector_version,
            payload=HeartbeatPayload(
                state=self._state_machine.state,
                outbox_depth=self._outbox.pending_count(),
            ),
        )
        self._record_event(ev, emitted)

    def process_sample(self, sample: PlantTelemetrySample) -> list[LineEvent]:
        """Process one raw telemetry sample tick and persist/queue emitted events."""
        if sample.machine_id != self.machine_id:
            raise ValueError(
                f"Sample machine_id {sample.machine_id!r} does not match agent {self.machine_id!r}."
            )

        emitted: list[LineEvent] = []
        if self._inspection_readings and len(self._inspection_readings) > 32:
            stale_cutoff = sample.ts - 600_000
            stale_keys = [k for k in self._inspection_readings if k[1] < stale_cutoff]
            for k in stale_keys:
                self._inspection_readings.pop(k, None)
        if (
            self._machine_cfg.inspection_enabled
            and self._machine_cfg.inspection_signal is not None
            and sample.current_unit_started_ts is not None
        ):
            inspection_value = sample.sensors.get(self._machine_cfg.inspection_signal)
            if inspection_value is not None:
                key = (sample.current_unit_id, sample.current_unit_started_ts)
                self._inspection_readings.setdefault(key, []).append(inspection_value)

        rule_res = self._rules.process_sensors(sample.ts, sample.sensors)

        for dq_payload in rule_res.data_quality:
            self._emit_data_quality(sample.ts, dq_payload, emitted)

        for anomaly_payload in rule_res.anomalies:
            self._emit_anomaly(sample.ts, anomaly_payload, emitted)

        state_change = self._state_machine.evaluate(
            StateEvaluationInput(
                ts=sample.ts,
                missing_data_active=rule_res.critical_sensors_missing,
                machine_fault_active=sample.machine_fault_active,
                machine_setup_active=sample.machine_setup_active,
                outfeed_blocked=sample.outfeed_blocked,
                infeed_part_present=sample.infeed_part_present,
            )
        )
        if state_change is not None:
            self._emit_state_change(sample.ts, state_change, emitted)

        if self._iforest is not None:
            iforest_res = self._iforest.observe(
                ts=sample.ts,
                sensors=sample.sensors,
                is_producing=(
                    self._state_machine.state == MachineState.PRODUCING
                    and not rule_res.critical_sensors_missing
                ),
            )
            if iforest_res is not None and iforest_res[0]:
                _, score, threshold = iforest_res
                self._emit_anomaly(
                    sample.ts,
                    AnomalyPayload(
                        kind="isolation_forest",
                        signal="window_features",
                        value=round(score, 4),
                        baseline=round(self._iforest.forest.baseline_score_, 4),
                        score=round(score, 4),
                        threshold=round(threshold, 4),
                        window_ms=self._line_config.edge.window_ms,
                        co_occurring=self._rules.active_co_occurring_flags(),
                    ),
                    emitted,
                )

        for cyc in sample.completed_cycles:
            self._emit_cycle_complete(
                cyc.ended_ts,
                CycleCompletePayload(
                    unit_id=cyc.unit_id,
                    started_ts=cyc.started_ts,
                    ended_ts=cyc.ended_ts,
                    cycle_ms=cyc.cycle_ms,
                    ideal_ms=cyc.ideal_ms,
                ),
                emitted,
            )
            readings = self._inspection_readings.pop((cyc.unit_id, cyc.started_ts), [])
            cyc_anomaly, insp = self._rules.process_completed_cycle(
                cyc,
                inspection_value=max(readings) if readings else None,
            )
            if cyc_anomaly is not None:
                self._emit_anomaly(cyc.ended_ts, cyc_anomaly, emitted)
            if insp is not None:
                self._emit_inspection(cyc.ended_ts, insp, emitted)

        for unit_start in sample.unit_starts:
            self._emit_unit_started(
                unit_start.started_ts,
                UnitStartedPayload(
                    unit_id=unit_start.unit_id,
                    started_ts=unit_start.started_ts,
                ),
                emitted,
            )

        self._maybe_emit_heartbeat(sample.ts, emitted)

        if emitted and self._publisher is not None:
            self._publisher.notify()

        return emitted

    def tick_clock(self, now_ts: int) -> list[LineEvent]:
        """Advance missing-data timers and periodic heartbeat when no raw tick arrived."""
        emitted: list[LineEvent] = []
        rule_res = self._rules.process_sensors(now_ts, {})
        for dq_payload in rule_res.data_quality:
            self._emit_data_quality(now_ts, dq_payload, emitted)

        if rule_res.critical_sensors_missing:
            state_change = self._state_machine.evaluate(
                StateEvaluationInput(
                    ts=now_ts,
                    missing_data_active=True,
                    machine_fault_active=False,
                    machine_setup_active=False,
                    outfeed_blocked=False,
                    infeed_part_present=False,
                )
            )
            if state_change is not None:
                self._emit_state_change(now_ts, state_change, emitted)

        self._maybe_emit_heartbeat(now_ts, emitted)
        if emitted and self._publisher is not None:
            self._publisher.notify()
        return emitted
