"""Virtual-Indus v2 plant simulator and shared discrete-event simulation engine."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .des import (
    BufferRuntimeState,
    DESCycleRecord,
    DESInitialSnapshot,
    DESResult,
    DESStateTransition,
    MachineRuntimeState,
    SerialLineDES,
    UnitToken,
)
from .telemetry import CompletedCycleSignal, GroundTruthFaultWindow, PlantTelemetrySample

if TYPE_CHECKING:
    from .simulator import PlantRunResult, PlantSimulator

__all__ = [
    "BufferRuntimeState",
    "CompletedCycleSignal",
    "DESCycleRecord",
    "DESInitialSnapshot",
    "DESResult",
    "DESStateTransition",
    "GroundTruthFaultWindow",
    "MachineRuntimeState",
    "PlantRunResult",
    "PlantSimulator",
    "PlantTelemetrySample",
    "SerialLineDES",
    "UnitToken",
]


def __getattr__(name: str) -> Any:
    if name in ("PlantRunResult", "PlantSimulator"):
        from . import simulator

        return getattr(simulator, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
