"""LLM reasoner output, tool-citation, and operator Q&A contracts."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import Field, model_validator

from .common import (
    BaseContractModel,
    FiniteFloat,
    NonEmptyStr,
    NonNegativeFiniteFloat,
    ProvenanceTag,
)


class ConfidenceLevel(StrEnum):
    """Reasoner confidence levels."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class ReasonerMetricRef(BaseContractModel):
    """Metric value cited by the reasoner and tied to a specific tool call."""

    name: NonEmptyStr
    value: FiniteFloat | str | None = None
    tool_call_id: NonEmptyStr


class ReasonerAction(BaseContractModel):
    """Recommended operator action with optional what-if effect summary."""

    action: NonEmptyStr
    priority: Literal["low", "medium", "high"]
    what_if_effect: str | None = None


class ReasonerOutput(BaseContractModel):
    """Structured explanation produced by the LLM reasoner from tool outputs only."""

    headline: NonEmptyStr
    suspected_root_cause: NonEmptyStr | None = None
    confidence: ConfidenceLevel
    evidence: list[NonEmptyStr] = Field(default_factory=list)
    metrics: list[ReasonerMetricRef] = Field(default_factory=list)
    actions: list[ReasonerAction] = Field(default_factory=list)
    unknowns: list[NonEmptyStr] = Field(default_factory=list)
    insufficient_evidence: bool = False
    provenance: ProvenanceTag = ProvenanceTag.MODEL_OUTPUT

    @model_validator(mode="after")
    def _validate_confidence_against_evidence(self) -> ReasonerOutput:
        if (self.insufficient_evidence or not self.evidence) and (
            self.confidence == ConfidenceLevel.HIGH
        ):
            raise ValueError("confidence cannot be 'high' when evidence is empty or insufficient.")
        return self


class AskRequest(BaseContractModel):
    """Request body for POST /ask."""

    question: NonEmptyStr
    incident_id: str | None = None


class AskResponse(BaseContractModel):
    """Response body for POST /ask."""

    question: NonEmptyStr
    status: Literal["answered", "fallback", "offline"]
    answer: ReasonerOutput | None = None
    template_summary: str | None = None
    rejected_reasons: list[str] = Field(default_factory=list)
    latency_ms: NonNegativeFiniteFloat | None = None
