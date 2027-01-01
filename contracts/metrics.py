"""OEE, loss breakdown, and throughput metrics contracts."""

from __future__ import annotations

from typing import Literal

from .common import (
    BaseContractModel,
    IdentifierStr,
    NonNegativeFiniteFloat,
    NonNegativeInt,
    PositiveInt,
    ProvenanceTag,
)


class LossBreakdown(BaseContractModel):
    """Milliseconds spent in each mutually exclusive machine state over a window."""

    producing_ms: NonNegativeInt = 0
    down_ms: NonNegativeInt = 0
    starved_ms: NonNegativeInt = 0
    blocked_ms: NonNegativeInt = 0
    setup_ms: NonNegativeInt = 0
    unknown_ms: NonNegativeInt = 0
    planned_break_ms: NonNegativeInt = 0


class MachineMetrics(BaseContractModel):
    """Per-machine OEE and loss breakdown over a time window."""

    machine_id: IdentifierStr
    window_ms: PositiveInt
    planned_time_ms: NonNegativeInt
    run_time_ms: NonNegativeInt
    total_count: NonNegativeInt
    good_count: NonNegativeInt
    defect_count: NonNegativeInt
    uninspected_count: NonNegativeInt = 0
    availability: NonNegativeFiniteFloat | None = None
    performance: NonNegativeFiniteFloat | None = None
    quality: NonNegativeFiniteFloat | None = None
    oee: NonNegativeFiniteFloat | None = None
    losses: LossBreakdown
    unknown_data_present: bool = False


class WindowMetrics(BaseContractModel):
    """Line-wide metrics computed over one time window."""

    window_name: Literal["rolling_5m", "shift"]
    window_start_ts: NonNegativeInt
    window_end_ts: NonNegativeInt
    line_throughput_per_hour: NonNegativeFiniteFloat | None = None
    good_units_out: NonNegativeInt
    uninspected_units_out: NonNegativeInt = 0
    machines: list[MachineMetrics]


class MetricsResponse(BaseContractModel):
    """Response model for GET /metrics."""

    as_of_ts: NonNegativeInt
    rolling_5m: WindowMetrics
    shift: WindowMetrics
    provenance: ProvenanceTag = ProvenanceTag.OBSERVED
