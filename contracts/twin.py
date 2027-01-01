"""Twin state, unit visit, and WebSocket stream contracts."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from .common import (
    BaseContractModel,
    IdentifierStr,
    NonEmptyStr,
    NonNegativeInt,
    ProvenanceTag,
    UnitIntervalFloat,
)
from .events import DataSource, InspectionVerdict, MachineState


class MachineSnapshot(BaseContractModel):
    """Current twin view of a single machine."""

    machine_id: IdentifierStr
    state: MachineState
    last_event_ts: NonNegativeInt | None = None
    last_heartbeat_ts: NonNegativeInt | None = None
    state_since_ts: NonNegativeInt | None = None
    current_unit_id: str | None = None
    outbox_depth: NonNegativeInt | None = None
    data_quality_issues: list[NonEmptyStr] = Field(default_factory=list)
    stale: bool = True
    stale_reason: str | None = None
    clock_skew_ms: int | None = None
    clock_skew_flagged: bool = False


class BufferSnapshot(BaseContractModel):
    """Current twin view of a finite inter-machine buffer."""

    buffer_id: IdentifierStr
    upstream_machine_id: IdentifierStr
    downstream_machine_id: IdentifierStr
    level: NonNegativeInt
    capacity: NonNegativeInt
    fill_ratio: UnitIntervalFloat
    inconsistent: bool = False


class UnitVisitRecord(BaseContractModel):
    """Record of one unit passing through one machine."""

    unit_id: NonEmptyStr
    machine_id: IdentifierStr
    in_ts: NonNegativeInt
    out_ts: NonNegativeInt | None = None
    inferred: bool = False
    verdict: InspectionVerdict | None = None


class ClockSkewAlert(BaseContractModel):
    """Flagged clock skew exceeding the configured threshold."""

    machine_id: IdentifierStr
    event_id: NonEmptyStr
    machine_ts: NonNegativeInt
    ingest_ts: NonNegativeInt
    skew_ms: int


class LineStateResponse(BaseContractModel):
    """Response model for GET /state."""

    line_id: IdentifierStr
    as_of_ts: NonNegativeInt
    last_applied_event_id: str | None = None
    total_events_applied: NonNegativeInt
    data_source: DataSource | Literal["mixed", "unknown"] = "unknown"
    machines: list[MachineSnapshot]
    buffers: list[BufferSnapshot]
    clock_skew_alerts: list[ClockSkewAlert] = Field(default_factory=list)
    provenance: ProvenanceTag = ProvenanceTag.OBSERVED


class StreamMessage(BaseContractModel):
    """WebSocket payload emitted over WS /stream."""

    type: Literal["state", "metrics", "bottleneck", "incident", "event"]
    ts: NonNegativeInt
    data: dict[str, Any]
