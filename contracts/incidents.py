"""Deterministic incident, exposure comparison, and operator decision contracts."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import Field

from .common import (
    BaseContractModel,
    IdentifierStr,
    NonEmptyStr,
    NonNegativeInt,
    ProvenanceTag,
    UnitIntervalFloat,
)
from .reasoner import ReasonerOutput


class IncidentTrigger(StrEnum):
    """Deterministic triggers that open a line incident."""

    MACHINE_DOWN = "machine_down"
    DEFECT_RATE_EXCEEDED = "defect_rate_exceeded"
    BOTTLENECK_CHANGED = "bottleneck_changed"
    SHARP_OEE_DROP = "sharp_oee_drop"


class IncidentStatus(StrEnum):
    """Lifecycle status of an incident."""

    OPEN = "open"
    ACKNOWLEDGED = "acknowledged"
    RESOLVED = "resolved"


class DecisionAction(StrEnum):
    """Operator decision options on a recommendation (advisory only)."""

    APPROVE = "approve"
    REJECT = "reject"
    DEFER = "defer"


class ExposureComparison(BaseContractModel):
    """Defect-rate association between an upstream anomaly and downstream units."""

    upstream_machine_id: IdentifierStr
    anomaly_kind: NonEmptyStr
    anomaly_signal: NonEmptyStr
    exposed_total: NonNegativeInt
    exposed_defects: NonNegativeInt
    exposed_defect_rate: UnitIntervalFloat | None = None
    unexposed_total: NonNegativeInt
    unexposed_defects: NonNegativeInt
    unexposed_defect_rate: UnitIntervalFloat | None = None
    insufficient_evidence: bool
    association_summary: NonEmptyStr
    supporting_event_ids: list[NonEmptyStr] = Field(default_factory=list)
    provenance: ProvenanceTag = ProvenanceTag.INFERENCE


class RecommendationDecisionRequest(BaseContractModel):
    """Request body for POST /recommendations/{id}/decision."""

    decision: DecisionAction
    note: str = ""
    decided_by: NonEmptyStr = "operator"


class RecommendationDecisionRecord(BaseContractModel):
    """Persisted operator decision record (never actuates machines)."""

    decision_id: IdentifierStr
    recommendation_id: IdentifierStr
    incident_id: IdentifierStr
    decision: DecisionAction
    note: str
    decided_by: NonEmptyStr
    decided_at_ts: NonNegativeInt


class RecommendationItem(BaseContractModel):
    """Actionable recommendation attached to an incident."""

    recommendation_id: IdentifierStr
    incident_id: IdentifierStr
    action: NonEmptyStr
    priority: Literal["low", "medium", "high"]
    what_if_effect: str | None = None
    source: Literal["deterministic", "llm"] = "deterministic"
    provenance: ProvenanceTag = ProvenanceTag.RECOMMENDATION
    latest_decision: RecommendationDecisionRecord | None = None


class IncidentRecord(BaseContractModel):
    """Full incident record generated deterministically and enriched asynchronously."""

    incident_id: IdentifierStr
    trigger: IncidentTrigger
    status: IncidentStatus = IncidentStatus.OPEN
    opened_ts: NonNegativeInt
    updated_ts: NonNegativeInt
    affected_machine_id: IdentifierStr
    title: NonEmptyStr
    summary: NonEmptyStr
    evidence_event_ids: list[NonEmptyStr] = Field(default_factory=list)
    exposure_comparisons: list[ExposureComparison] = Field(default_factory=list)
    recommendations: list[RecommendationItem] = Field(default_factory=list)
    llm_explanation: ReasonerOutput | None = None
    llm_status: Literal["pending", "completed", "fallback", "offline"] = "pending"


class IncidentListResponse(BaseContractModel):
    """Response model for GET /incidents."""

    incidents: list[IncidentRecord] = Field(default_factory=list)


class IncidentDetailResponse(BaseContractModel):
    """Response model for GET /incidents/{id}."""

    incident: IncidentRecord
