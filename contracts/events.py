"""Event contracts emitted by edge agents and consumed by the twin core."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import Field, TypeAdapter, computed_field, model_validator

from .common import (
    BaseContractModel,
    FiniteFloat,
    IdentifierStr,
    NonEmptyStr,
    NonNegativeInt,
    PositiveFiniteFloat,
    PositiveInt,
    UnitIntervalFloat,
    forbid_cause_keys,
)

CURRENT_EVENT_SCHEMA_VERSION = "2.0.0"


class MachineState(StrEnum):
    """Allowed states for a machine in the serial line."""

    PRODUCING = "PRODUCING"
    STARVED = "STARVED"
    BLOCKED = "BLOCKED"
    DOWN = "DOWN"
    SETUP = "SETUP"
    UNKNOWN = "UNKNOWN"


class DataSource(StrEnum):
    """Origin of telemetry events."""

    SIMULATED = "simulated"
    REAL = "real"


class EventType(StrEnum):
    """Supported edge event types."""

    STATE_CHANGE = "state_change"
    CYCLE_COMPLETE = "cycle_complete"
    ANOMALY = "anomaly"
    INSPECTION = "inspection"
    HEARTBEAT = "heartbeat"
    DATA_QUALITY = "data_quality"
    UNIT_STARTED = "unit_started"


class InspectionVerdict(StrEnum):
    """Part quality verdict from an inspection station."""

    OK = "ok"
    DEFECT = "defect"


class DataQualityProblem(StrEnum):
    """Edge sensor health issues."""

    MISSING = "missing"
    STUCK = "stuck"
    OUT_OF_RANGE = "out_of_range"
    RECOVERED = "recovered"


class StateChangePayload(BaseContractModel):
    """Transition between two machine states."""

    from_state: MachineState = Field(alias="from")
    to: MachineState
    reason_code: NonEmptyStr


class CycleCompletePayload(BaseContractModel):
    """Completion of one unit at a machine."""

    unit_id: IdentifierStr | None = None
    started_ts: NonNegativeInt
    ended_ts: NonNegativeInt
    cycle_ms: PositiveFiniteFloat
    ideal_ms: PositiveFiniteFloat

    @model_validator(mode="after")
    def _validate_timestamps(self) -> CycleCompletePayload:
        if self.ended_ts < self.started_ts:
            raise ValueError(
                f"ended_ts ({self.ended_ts}) must be >= started_ts ({self.started_ts})."
            )
        return self


class UnitStartedPayload(BaseContractModel):
    """Identity of a unit beginning processing at a machine."""

    unit_id: IdentifierStr | None = None
    started_ts: NonNegativeInt


class AnomalyPayload(BaseContractModel):
    """Statistical or rule-based sensor/cycle anomaly observation."""

    kind: NonEmptyStr
    signal: NonEmptyStr
    value: FiniteFloat
    baseline: FiniteFloat
    score: FiniteFloat | None = None
    threshold: FiniteFloat | None = None
    window_ms: PositiveInt | None = None
    co_occurring: list[NonEmptyStr] = Field(default_factory=list)


class InspectionPayload(BaseContractModel):
    """Quality check observation for a unit (sensor-based; image_ref optional)."""

    unit_id: IdentifierStr | None = None
    verdict: InspectionVerdict
    score: UnitIntervalFloat
    image_ref: NonEmptyStr | None = None


class HeartbeatPayload(BaseContractModel):
    """Periodic 1 Hz liveness event emitted by an edge agent."""

    state: MachineState
    outbox_depth: NonNegativeInt


class DataQualityPayload(BaseContractModel):
    """Sensor data quality degradation observation."""

    signal: NonEmptyStr
    problem: DataQualityProblem


class _EventEnvelopeBase(BaseContractModel):
    """Common envelope shared across all edge events."""

    schema_version: NonEmptyStr = CURRENT_EVENT_SCHEMA_VERSION
    machine_id: IdentifierStr
    boot_id: IdentifierStr
    seq: NonNegativeInt
    ts: NonNegativeInt
    data_source: DataSource
    detector_version: NonEmptyStr

    @computed_field(return_type=str)  # type: ignore[prop-decorator]
    @property
    def event_id(self) -> str:
        """Stable unique event identifier scoped by machine and boot session."""
        return f"{self.machine_id}:{self.boot_id}:{self.seq}"

    @model_validator(mode="before")
    @classmethod
    def _validate_raw_envelope(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        forbid_cause_keys(data)
        copied = dict(data)
        supplied_event_id = copied.pop("event_id", None)
        if supplied_event_id is not None:
            expected = f"{copied.get('machine_id')}:{copied.get('boot_id')}:{copied.get('seq')}"
            if supplied_event_id != expected:
                raise ValueError(
                    f"event_id {supplied_event_id!r} does not match expected {expected!r}."
                )
        return copied


class StateChangeEvent(_EventEnvelopeBase):
    """Event emitted when a machine state machine transitions."""

    type: Literal[EventType.STATE_CHANGE] = EventType.STATE_CHANGE
    payload: StateChangePayload


class CycleCompleteEvent(_EventEnvelopeBase):
    """Event emitted when a unit finishes processing on a machine."""

    type: Literal[EventType.CYCLE_COMPLETE] = EventType.CYCLE_COMPLETE
    payload: CycleCompletePayload


class UnitStartedEvent(_EventEnvelopeBase):
    """Event emitted when an identified or inferred unit begins processing."""

    type: Literal[EventType.UNIT_STARTED] = EventType.UNIT_STARTED
    payload: UnitStartedPayload


class AnomalyEvent(_EventEnvelopeBase):
    """Event emitted when a threshold, EWMA drift, or ML anomaly fires."""

    type: Literal[EventType.ANOMALY] = EventType.ANOMALY
    payload: AnomalyPayload


class InspectionEvent(_EventEnvelopeBase):
    """Event emitted for a quality verdict on a produced unit."""

    type: Literal[EventType.INSPECTION] = EventType.INSPECTION
    payload: InspectionPayload


class HeartbeatEvent(_EventEnvelopeBase):
    """Periodic 1 s health heartbeat emitted by each edge agent."""

    type: Literal[EventType.HEARTBEAT] = EventType.HEARTBEAT
    payload: HeartbeatPayload


class DataQualityEvent(_EventEnvelopeBase):
    """Event emitted when a machine sensor signal is missing, stuck, or out of range."""

    type: Literal[EventType.DATA_QUALITY] = EventType.DATA_QUALITY
    payload: DataQualityPayload


LineEvent = Annotated[
    StateChangeEvent
    | CycleCompleteEvent
    | UnitStartedEvent
    | AnomalyEvent
    | InspectionEvent
    | HeartbeatEvent
    | DataQualityEvent,
    Field(discriminator="type"),
]

LINE_EVENT_ADAPTER: TypeAdapter[LineEvent] = TypeAdapter(LineEvent)


def parse_event(data: Any) -> LineEvent:
    """Validate an arbitrary mapping into a strongly typed LineEvent."""
    return LINE_EVENT_ADAPTER.validate_python(data)


def parse_event_json(raw_json: str | bytes) -> LineEvent:
    """Validate a raw JSON payload into a strongly typed LineEvent."""
    return LINE_EVENT_ADAPTER.validate_json(raw_json)
