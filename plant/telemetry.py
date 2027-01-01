"""Physical sensor sample generation and ground-truth records for the plant simulator."""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Literal

from contracts import FaultInjectionSpec, FaultType, LineConfig, MachineState

from .des import DESCycleRecord, MachineRuntimeState, SerialLineDES


@dataclass(frozen=True)
class CompletedCycleSignal:
    """Raw completion event observed at a machine without fault/cause metadata."""

    machine_id: str
    unit_id: str | None
    started_ts: int
    ended_ts: int
    cycle_ms: float
    ideal_ms: float
    inspection_signal_name: str | None = None
    inspection_signal_value: float | None = None


@dataclass(frozen=True)
class PlantTelemetrySample:
    """One tick of raw sensor values and discrete I/O observed at a single machine."""

    machine_id: str
    ts: int
    data_source: Literal["simulated"]
    sensors: dict[str, float | None]
    infeed_part_present: bool
    outfeed_blocked: bool
    machine_fault_active: bool
    machine_setup_active: bool
    completed_cycles: list[CompletedCycleSignal] = field(default_factory=list)


@dataclass(frozen=True)
class GroundTruthFaultWindow:
    """Evaluator-only fault ground truth (never sent to edge agents or core)."""

    fault_id: str
    fault_type: FaultType
    machine_id: str | None
    signal: str | None
    start_ts: int
    end_ts: int
    causal_to_defect: bool
    description: str


class TelemetryGenerator:
    """Generates physical sensor waveforms and cycle gauge readings from DES state."""

    def __init__(
        self,
        line_config: LineConfig,
        *,
        start_ts: int,
        seed: int,
    ) -> None:
        self._line_config = line_config
        self._start_ts = start_ts
        self._rng = random.Random(seed ^ 0x9E3779B9)
        self._unit_inspection_samples: dict[tuple[str, str], list[float]] = {}
        self._last_sample_ts: dict[tuple[str, str], int] = {}

    def sample_tick(
        self,
        des: SerialLineDES,
        tick_ts: int,
        new_cycles: list[DESCycleRecord],
    ) -> list[PlantTelemetrySample]:
        """Sample all machines at tick_ts and pair any newly completed cycles."""
        cycles_by_machine: dict[str, list[DESCycleRecord]] = {}
        for cyc in new_cycles:
            cycles_by_machine.setdefault(cyc.machine_id, []).append(cyc)

        samples: list[PlantTelemetrySample] = []
        for m_rt in des.machines:
            mid = m_rt.config.id
            sensor_values: dict[str, float | None] = {}
            for sensor_cfg in m_rt.config.sensors:
                period_ms = max(1, int(round(1000.0 / sensor_cfg.sample_rate_hz)))
                last_ts = self._last_sample_ts.get((mid, sensor_cfg.name))
                if last_ts is not None and (tick_ts - last_ts) < period_ms:
                    continue
                self._last_sample_ts[(mid, sensor_cfg.name)] = tick_ts
                sensor_values[sensor_cfg.name] = self._compute_sensor_value(
                    m_rt, sensor_cfg.name, sensor_cfg.nominal, sensor_cfg.noise_std, tick_ts
                )

            # Record inline inspection sensor value for the unit currently in process.
            if (
                m_rt.config.inspection_enabled
                and m_rt.config.inspection_signal is not None
                and m_rt.current_unit is not None
                and m_rt.state == MachineState.PRODUCING
            ):
                sig_val = sensor_values.get(m_rt.config.inspection_signal)
                if sig_val is not None:
                    self._unit_inspection_samples.setdefault(
                        (mid, m_rt.current_unit.unit_id), []
                    ).append(sig_val)

            completed_signals: list[CompletedCycleSignal] = []
            for cyc in cycles_by_machine.get(mid, []):
                insp_name = (
                    m_rt.config.inspection_signal if m_rt.config.inspection_enabled else None
                )
                insp_val: float | None = None
                if insp_name is not None:
                    recorded = self._unit_inspection_samples.pop((mid, cyc.unit_id), [])
                    if recorded:
                        insp_val = round(max(recorded), 4)
                    else:
                        # Fallback if cycle started/ended between ticks.
                        sensor_cfg = next(s for s in m_rt.config.sensors if s.name == insp_name)
                        base = sensor_cfg.nominal + (8.2 if cyc.latent_defect else 0.0)
                        insp_val = round(base + self._rng.gauss(0.0, sensor_cfg.noise_std), 4)

                completed_signals.append(
                    CompletedCycleSignal(
                        machine_id=cyc.machine_id,
                        unit_id=cyc.emitted_unit_id,
                        started_ts=cyc.started_ts,
                        ended_ts=cyc.ended_ts,
                        cycle_ms=cyc.cycle_ms,
                        ideal_ms=cyc.ideal_ms,
                        inspection_signal_name=insp_name,
                        inspection_signal_value=insp_val,
                    )
                )

            infeed_present = m_rt.state != MachineState.STARVED
            outfeed_blocked = m_rt.state == MachineState.BLOCKED
            fault_active = m_rt.state == MachineState.DOWN
            setup_active = m_rt.state == MachineState.SETUP

            samples.append(
                PlantTelemetrySample(
                    machine_id=mid,
                    ts=tick_ts,
                    data_source="simulated",
                    sensors=sensor_values,
                    infeed_part_present=infeed_present,
                    outfeed_blocked=outfeed_blocked,
                    machine_fault_active=fault_active,
                    machine_setup_active=setup_active,
                    completed_cycles=completed_signals,
                )
            )
        return samples

    def _compute_sensor_value(
        self,
        m_rt: MachineRuntimeState,
        signal_name: str,
        nominal: float,
        noise_std: float,
        tick_ts: int,
    ) -> float | None:
        # Check sensor silence first (Rule 3: missing data is None, never 0).
        for fault in m_rt.active_faults.values():
            if fault.fault_type == FaultType.SENSOR_SILENT and (
                fault.signal is None or fault.signal == signal_name
            ):
                return None

        val = nominal
        if signal_name == "spindle_current_a" and m_rt.state in (
            MachineState.STARVED,
            MachineState.BLOCKED,
            MachineState.SETUP,
        ):
            # Idle holding current: below producing nominal, comfortably above low_set (2.0 A).
            val = max(3.5, nominal * 0.35)

        # Inline quality inspection physical load signature during defective part processing.
        if (
            m_rt.config.inspection_enabled
            and signal_name == m_rt.config.inspection_signal
            and m_rt.state == MachineState.PRODUCING
            and m_rt.current_unit is not None
            and m_rt.current_unit.latent_defect
        ):
            val += 8.2

        for fault in m_rt.active_faults.values():
            val += self._fault_signal_offset(fault, signal_name, nominal, tick_ts)

        noisy = val + (self._rng.gauss(0.0, noise_std) if noise_std > 0.0 else 0.0)
        sensor_cfg = next(s for s in m_rt.config.sensors if s.name == signal_name)
        clamped = max(
            sensor_cfg.thresholds.out_of_range_min,
            min(sensor_cfg.thresholds.out_of_range_max, noisy),
        )
        return round(clamped, 4)

    def _fault_signal_offset(
        self,
        fault: FaultInjectionSpec,
        signal_name: str,
        nominal: float,
        tick_ts: int,
    ) -> float:
        fault_start_ts = self._start_ts + fault.start_offset_s * 1000
        elapsed_ms = max(0, tick_ts - fault_start_ts)
        duration_ms = max(1, fault.duration_s * 1000)
        progress = min(1.0, elapsed_ms / min(duration_ms, 45_000))

        if fault.fault_type == FaultType.MOTOR_TEMP_DRIFT_AND_SLOWDOWN:
            if signal_name == "motor_temp_c":
                return 28.0 * progress
            if signal_name == "vibration_mms":
                return 1.1 * progress
            if signal_name == "spindle_current_a":
                return 2.0 * progress

        elif fault.fault_type == FaultType.PRESSURE_DROP_QUALITY_DEFECT:
            if signal_name == "pressure_bar":
                ramp = min(1.0, elapsed_ms / 5000.0)
                return -2.4 * ramp

        elif fault.fault_type == FaultType.MACHINE_JAM:
            if signal_name == "spindle_current_a":
                return 10.5
            if signal_name == "vibration_mms" and elapsed_ms <= 6000:
                return 3.4

        elif fault.fault_type == FaultType.COINCIDENT_NOISE_SPIKE:
            target_sig = fault.signal or "vibration_mms"
            if signal_name == target_sig:
                return max(3.6, abs(nominal) * 0.5) * fault.magnitude

        return 0.0
