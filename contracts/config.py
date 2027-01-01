"""Line topology, sensor thresholds, core/edge settings, and scenario schemas."""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Literal

import yaml
from pydantic import Field, model_validator

from .common import (
    BaseContractModel,
    FiniteFloat,
    IdentifierStr,
    NonEmptyStr,
    NonNegativeFiniteFloat,
    NonNegativeInt,
    PositiveFiniteFloat,
    PositiveInt,
    UnitIntervalFloat,
)


class SensorThresholdConfig(BaseContractModel):
    """Rule thresholds with hysteresis, debounce, EWMA drift, and quality bounds."""

    high_set: FiniteFloat
    high_clear: FiniteFloat
    low_set: FiniteFloat
    low_clear: FiniteFloat
    debounce_samples: PositiveInt = 3
    ewma_alpha: float = Field(gt=0.0, le=1.0)
    ewma_z_threshold: PositiveFiniteFloat
    stuck_window_ms: PositiveInt
    missing_timeout_ms: PositiveInt
    out_of_range_min: FiniteFloat
    out_of_range_max: FiniteFloat

    @model_validator(mode="after")
    def _validate_thresholds(self) -> SensorThresholdConfig:
        if self.high_clear > self.high_set:
            raise ValueError(
                f"high_clear ({self.high_clear}) must be <= high_set ({self.high_set})."
            )
        if self.low_clear < self.low_set:
            raise ValueError(f"low_clear ({self.low_clear}) must be >= low_set ({self.low_set}).")
        if self.low_set >= self.high_set:
            raise ValueError(f"low_set ({self.low_set}) must be < high_set ({self.high_set}).")
        if self.out_of_range_min >= self.out_of_range_max:
            raise ValueError("out_of_range_min must be < out_of_range_max.")
        if self.out_of_range_min > self.low_set:
            raise ValueError("out_of_range_min must be <= low_set.")
        if self.out_of_range_max < self.high_set:
            raise ValueError("out_of_range_max must be >= high_set.")
        return self


class SensorConfig(BaseContractModel):
    """Physical sensor definition attached to a machine."""

    name: NonEmptyStr
    unit: NonEmptyStr
    sample_rate_hz: PositiveFiniteFloat
    nominal: FiniteFloat
    noise_std: NonNegativeFiniteFloat
    thresholds: SensorThresholdConfig


class MachineConfig(BaseContractModel):
    """Machine configuration in the serial production line."""

    id: IdentifierStr
    name: NonEmptyStr
    stage_index: NonNegativeInt
    ideal_cycle_ms: PositiveFiniteFloat
    nominal_cycle_ms: PositiveFiniteFloat
    cycle_jitter_ms: NonNegativeFiniteFloat
    transfer_out_ms: NonNegativeInt
    cycle_delay_ratio: float = Field(gt=1.0)
    inspection_enabled: bool = False
    inspection_signal: NonEmptyStr | None = None
    emit_unit_id: bool = True
    sensors: list[SensorConfig] = Field(min_length=1)

    @model_validator(mode="after")
    def _validate_machine(self) -> MachineConfig:
        if self.nominal_cycle_ms < self.ideal_cycle_ms:
            raise ValueError(
                f"Machine {self.id}: nominal_cycle_ms ({self.nominal_cycle_ms}) "
                f"must be >= ideal_cycle_ms ({self.ideal_cycle_ms})."
            )
        sensor_names = [sensor.name for sensor in self.sensors]
        if len(set(sensor_names)) != len(sensor_names):
            raise ValueError(f"Machine {self.id}: duplicate sensor names found.")
        if self.inspection_enabled and self.inspection_signal is None:
            raise ValueError(
                f"Machine {self.id}: inspection_signal is required when inspection_enabled is true."
            )
        return self


class BufferConfig(BaseContractModel):
    """Finite buffer connecting two consecutive machines."""

    id: IdentifierStr
    upstream_machine_id: IdentifierStr
    downstream_machine_id: IdentifierStr
    capacity: PositiveInt
    initial_level: NonNegativeInt
    transfer_time_ms: NonNegativeInt

    @model_validator(mode="after")
    def _validate_buffer(self) -> BufferConfig:
        if self.initial_level > self.capacity:
            raise ValueError(
                f"Buffer {self.id}: initial_level ({self.initial_level}) "
                f"exceeds capacity ({self.capacity})."
            )
        if self.upstream_machine_id == self.downstream_machine_id:
            raise ValueError(
                f"Buffer {self.id}: upstream and downstream machine cannot be identical."
            )
        return self


class PlannedBreakConfig(BaseContractModel):
    """Scheduled break window excluded from planned production time."""

    id: IdentifierStr
    start_offset_s: NonNegativeInt
    duration_s: PositiveInt
    label: NonEmptyStr


class EdgeSettings(BaseContractModel):
    """Edge agent runtime and anomaly detector parameters."""

    heartbeat_interval_ms: PositiveInt = 1000
    window_ms: PositiveInt = 5000
    detector_version: NonEmptyStr = "edge-v2.0.0"
    schema_version: NonEmptyStr = "2.0.0"
    iforest_contamination: float = Field(default=0.05, gt=0.0, lt=0.5)


class CoreSettings(BaseContractModel):
    """Twin core ordering, staleness, and bottleneck timing thresholds."""

    lateness_window_ms: PositiveInt = 2000
    heartbeat_timeout_ms: PositiveInt = 3000
    clock_skew_threshold_ms: PositiveInt = 500
    rolling_window_ms: PositiveInt = 300000
    bottleneck_persistence_ms: PositiveInt = 30000
    snapshot_interval_events: PositiveInt = 200


class IncidentSettings(BaseContractModel):
    """Deterministic incident builder thresholds."""

    defect_rate_limit: UnitIntervalFloat = 0.05
    oee_drop_threshold: UnitIntervalFloat = 0.15
    min_exposure_samples: PositiveInt = 20
    incident_lookback_ms: PositiveInt = 300000


class LineConfig(BaseContractModel):
    """Complete serial line topology and runtime configuration."""

    schema_version: NonEmptyStr = "2.0.0"
    line_id: IdentifierStr = "1"
    is_placeholder: bool = True
    shift_duration_s: PositiveInt = 28800
    machines: list[MachineConfig] = Field(min_length=2)
    buffers: list[BufferConfig] = Field(min_length=1)
    planned_breaks: list[PlannedBreakConfig] = Field(default_factory=list)
    edge: EdgeSettings = Field(default_factory=EdgeSettings)
    core: CoreSettings = Field(default_factory=CoreSettings)
    incidents: IncidentSettings = Field(default_factory=IncidentSettings)

    @model_validator(mode="after")
    def _validate_serial_topology(self) -> LineConfig:
        machine_ids = [m.id for m in self.machines]
        if len(set(machine_ids)) != len(machine_ids):
            raise ValueError("Duplicate machine IDs in line configuration.")

        stage_indices = [m.stage_index for m in self.machines]
        expected_indices = list(range(len(self.machines)))
        if sorted(stage_indices) != expected_indices:
            raise ValueError(
                f"Machine stage_index values must be 0..{len(self.machines) - 1}, got {stage_indices}."
            )

        ordered_machines = sorted(self.machines, key=lambda m: m.stage_index)
        buffer_ids = [b.id for b in self.buffers]
        if len(set(buffer_ids)) != len(buffer_ids):
            raise ValueError("Duplicate buffer IDs in line configuration.")

        if len(self.buffers) != len(ordered_machines) - 1:
            raise ValueError(
                f"Serial line with {len(ordered_machines)} machines requires "
                f"{len(ordered_machines) - 1} buffers, got {len(self.buffers)}."
            )

        expected_pairs = {
            (ordered_machines[i].id, ordered_machines[i + 1].id)
            for i in range(len(ordered_machines) - 1)
        }
        actual_pairs = {(b.upstream_machine_id, b.downstream_machine_id) for b in self.buffers}
        if actual_pairs != expected_pairs:
            raise ValueError(
                f"Buffers must connect consecutive serial machines {sorted(expected_pairs)}, "
                f"got {sorted(actual_pairs)}."
            )

        break_ids = [brk.id for brk in self.planned_breaks]
        if len(set(break_ids)) != len(break_ids):
            raise ValueError("Duplicate planned break IDs.")
        return self

    def ordered_machines(self) -> list[MachineConfig]:
        """Return machines ordered from upstream to downstream."""
        return sorted(self.machines, key=lambda m: m.stage_index)

    def ordered_buffers(self) -> list[BufferConfig]:
        """Return buffers ordered from upstream to downstream."""
        stage_by_id = {m.id: m.stage_index for m in self.machines}
        return sorted(self.buffers, key=lambda b: stage_by_id[b.upstream_machine_id])


class FaultType(StrEnum):
    """Supported simulator fault injection mechanisms."""

    MOTOR_TEMP_DRIFT_AND_SLOWDOWN = "motor_temp_drift_and_slowdown"
    PRESSURE_DROP_QUALITY_DEFECT = "pressure_drop_quality_defect"
    LOCAL_DEFECT_BURST = "local_defect_burst"
    SENSOR_SILENT = "sensor_silent"
    MACHINE_JAM = "machine_jam"
    COINCIDENT_NOISE_SPIKE = "coincident_noise_spike"
    CORE_OFFLINE = "core_offline"
    LLM_OFFLINE = "llm_offline"


class FaultInjectionSpec(BaseContractModel):
    """Fault schedule item visible ONLY to the plant simulator and evaluator."""

    fault_id: IdentifierStr
    fault_type: FaultType
    machine_id: IdentifierStr | None = None
    signal: NonEmptyStr | None = None
    start_offset_s: NonNegativeInt
    duration_s: PositiveInt
    magnitude: FiniteFloat = 1.0
    downstream_effect_machine_id: IdentifierStr | None = None
    causal_to_defect: bool = False
    description: NonEmptyStr


class ScenarioGroundTruth(BaseContractModel):
    """Ground-truth expectations used exclusively by the evaluator."""

    expected_anomaly_machines: list[IdentifierStr] = Field(default_factory=list)
    expected_root_cause_machine: IdentifierStr | None = None
    expected_root_cause_signal: NonEmptyStr | None = None
    non_causal_coincident_machines: list[IdentifierStr] = Field(default_factory=list)
    expected_missing_data_machines: list[IdentifierStr] = Field(default_factory=list)
    expected_bottleneck_machine: IdentifierStr | None = None
    notes: str = ""


class ScenarioConfig(BaseContractModel):
    """Scenario definition consumed by plant simulator and evaluator."""

    scenario_id: IdentifierStr
    name: NonEmptyStr
    description: NonEmptyStr
    seed: int
    duration_s: PositiveInt
    tick_ms: PositiveInt = 100
    line_config_path: NonEmptyStr = "config/line.yaml"
    data_source: Literal["simulated"] = "simulated"
    faults: list[FaultInjectionSpec] = Field(default_factory=list)
    ground_truth: ScenarioGroundTruth


def load_line_config(path: str | Path) -> LineConfig:
    """Load and validate a YAML line configuration file."""
    with Path(path).open("r", encoding="utf-8") as handle:
        raw = yaml.safe_load(handle)
    return LineConfig.model_validate(raw)


def load_scenario_config(path: str | Path) -> ScenarioConfig:
    """Load and validate a YAML scenario configuration file."""
    with Path(path).open("r", encoding="utf-8") as handle:
        raw = yaml.safe_load(handle)
    return ScenarioConfig.model_validate(raw)
