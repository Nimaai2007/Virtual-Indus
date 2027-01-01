"""What-if discrete-event simulation request and counterfactual result contracts."""

from __future__ import annotations

from pydantic import Field, model_validator

from .common import (
    BaseContractModel,
    FiniteFloat,
    IdentifierStr,
    NonNegativeFiniteFloat,
    NonNegativeInt,
    PositiveFiniteFloat,
    PositiveInt,
    ProvenanceTag,
)


class WhatIfChange(BaseContractModel):
    """Single counterfactual modification applied to a machine or buffer."""

    machine_id: IdentifierStr | None = None
    buffer_id: IdentifierStr | None = None
    cycle_time_scale: PositiveFiniteFloat | None = None
    cycle_time_delta_ms: FiniteFloat | None = None
    additional_downtime_ms: NonNegativeInt | None = None
    buffer_capacity_override: PositiveInt | None = None

    @model_validator(mode="after")
    def _validate_target(self) -> WhatIfChange:
        if self.machine_id is None and self.buffer_id is None:
            raise ValueError("WhatIfChange must target either machine_id or buffer_id.")
        if self.buffer_capacity_override is not None and self.buffer_id is None:
            raise ValueError("buffer_capacity_override requires buffer_id.")
        return self


class WhatIfRequest(BaseContractModel):
    """Request parameters for a seeded counterfactual replication batch."""

    horizon_minutes: PositiveFiniteFloat = 30.0
    replications: PositiveInt = 10
    seed: int = 42
    changes: list[WhatIfChange] = Field(default_factory=list)


class WhatIfMetricSummary(BaseContractModel):
    """Aggregate throughput summary across N replications."""

    mean_throughput_per_hour: NonNegativeFiniteFloat
    min_throughput_per_hour: NonNegativeFiniteFloat
    max_throughput_per_hour: NonNegativeFiniteFloat
    mean_good_units: NonNegativeFiniteFloat


class WhatIfResult(BaseContractModel):
    """Baseline vs. counterfactual comparison returned by the twin simulator."""

    seed: int
    horizon_minutes: PositiveFiniteFloat
    replications: PositiveInt
    baseline: WhatIfMetricSummary
    counterfactual: WhatIfMetricSummary
    delta_throughput_per_hour: FiniteFloat
    delta_percent: FiniteFloat | None = None
    provenance: ProvenanceTag = ProvenanceTag.SIMULATED_OUTCOME
