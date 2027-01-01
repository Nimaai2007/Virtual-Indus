"""Shared base types, validators, and provenance tags for all v2 contracts."""

from __future__ import annotations

import math
from enum import StrEnum
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, ConfigDict, Field


class ProvenanceTag(StrEnum):
    """Epistemic provenance labels distinguishing observations from inferences."""

    OBSERVED = "observed"
    MODEL_OUTPUT = "model_output"
    ASSUMPTION = "assumption"
    INFERENCE = "inference"
    RECOMMENDATION = "recommendation"
    SIMULATED_OUTCOME = "simulated_outcome"


def _ensure_finite(value: float) -> float:
    if not math.isfinite(value):
        raise ValueError(f"Numeric value must be finite, got {value!r}.")
    return value


def _ensure_non_empty(value: str) -> str:
    stripped = value.strip()
    if not stripped:
        raise ValueError("String value must not be empty or whitespace.")
    return stripped


def _ensure_identifier(value: str) -> str:
    cleaned = _ensure_non_empty(value)
    if ":" in cleaned:
        raise ValueError(f"Identifier must not contain ':', got {cleaned!r}.")
    return cleaned


def forbid_cause_keys(value: Any) -> None:
    """Recursively ensure no observation dict contains a forbidden 'cause' field."""
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(key, str) and key.strip().lower() == "cause":
                raise ValueError(
                    "Edge events report observations only and must not include a 'cause' field."
                )
            forbid_cause_keys(item)
    elif isinstance(value, list):
        for item in value:
            forbid_cause_keys(item)


FiniteFloat = Annotated[float, AfterValidator(_ensure_finite)]
PositiveFiniteFloat = Annotated[float, Field(gt=0.0), AfterValidator(_ensure_finite)]
NonNegativeFiniteFloat = Annotated[float, Field(ge=0.0), AfterValidator(_ensure_finite)]
UnitIntervalFloat = Annotated[float, Field(ge=0.0, le=1.0), AfterValidator(_ensure_finite)]
NonNegativeInt = Annotated[int, Field(ge=0, strict=True)]
PositiveInt = Annotated[int, Field(gt=0, strict=True)]
NonEmptyStr = Annotated[str, AfterValidator(_ensure_non_empty)]
IdentifierStr = Annotated[str, AfterValidator(_ensure_identifier)]


class BaseContractModel(BaseModel):
    """Strict base model used across all service and wire contracts."""

    model_config = ConfigDict(
        extra="forbid",
        populate_by_name=True,
        str_strip_whitespace=True,
        use_enum_values=False,
    )
