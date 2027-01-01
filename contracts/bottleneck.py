"""Bottleneck detection contracts for Method A (active period) and Method B (arrows)."""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field

from .common import (
    BaseContractModel,
    IdentifierStr,
    NonNegativeFiniteFloat,
    NonNegativeInt,
    PositiveInt,
    ProvenanceTag,
    UnitIntervalFloat,
)


class BottleneckStatus(StrEnum):
    """Whether bottleneck detection yielded a valid verdict."""

    VERDICT = "verdict"
    NO_VERDICT = "no_verdict"


class BottleneckMethodAResult(BaseContractModel):
    """Method A (active period) bottleneck verdict and window breakdown."""

    status: BottleneckStatus
    bottleneck_machine_id: IdentifierStr | None = None
    reason: str | None = None
    active_durations_ms: dict[str, NonNegativeInt] = Field(default_factory=dict)
    momentary_shares: dict[str, UnitIntervalFloat] = Field(default_factory=dict)
    shift_count: NonNegativeInt = 0


class BottleneckArrow(BaseContractModel):
    """Directed starvation/blocking arrow between adjacent machines."""

    from_machine_id: IdentifierStr
    to_machine_id: IdentifierStr
    from_blocked_share: UnitIntervalFloat
    to_starved_share: UnitIntervalFloat


class BottleneckMethodBResult(BaseContractModel):
    """Method B (blocking/starvation arrows) bottleneck verdict."""

    status: BottleneckStatus
    bottleneck_machine_id: IdentifierStr | None = None
    reason: str | None = None
    arrows: list[BottleneckArrow] = Field(default_factory=list)
    candidate_scores: dict[str, NonNegativeFiniteFloat] = Field(default_factory=dict)
    blocked_shares: dict[str, UnitIntervalFloat] = Field(default_factory=dict)
    starved_shares: dict[str, UnitIntervalFloat] = Field(default_factory=dict)


class BottleneckResponse(BaseContractModel):
    """Response model for GET /bottleneck."""

    as_of_ts: NonNegativeInt
    window_ms: PositiveInt
    reported_bottleneck_machine_id: IdentifierStr | None = None
    status: BottleneckStatus
    agreement: bool | None = None
    pending_candidate_machine_id: IdentifierStr | None = None
    pending_since_ts: NonNegativeInt | None = None
    persistence_ms: PositiveInt
    method_a: BottleneckMethodAResult
    method_b: BottleneckMethodBResult
    provenance: ProvenanceTag = ProvenanceTag.INFERENCE
