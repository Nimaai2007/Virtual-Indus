"""Virtual-Indus v2 edge agent package."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .features import (
    FEATURE_NAMES,
    RollingWindowFeatureBuffer,
    SignalWindowStats,
    compute_signal_features,
)
from .iforest import MachineIsolationDetector, NumpyIsolationForest
from .outbox import OutboxRecord, SqliteOutbox
from .rules import RuleEngine, RuleEvaluationResult
from .state_machine import MachineStateMachine, StateEvaluationInput

if TYPE_CHECKING:
    from .agent import EdgeAgent, event_topic
    from .transport import MqttOutboxPublisher

__all__ = [
    "EdgeAgent",
    "FEATURE_NAMES",
    "MachineIsolationDetector",
    "MachineStateMachine",
    "MqttOutboxPublisher",
    "NumpyIsolationForest",
    "OutboxRecord",
    "RollingWindowFeatureBuffer",
    "RuleEngine",
    "RuleEvaluationResult",
    "SignalWindowStats",
    "SqliteOutbox",
    "StateEvaluationInput",
    "compute_signal_features",
    "event_topic",
]


def __getattr__(name: str) -> Any:
    if name in ("EdgeAgent", "event_topic"):
        from . import agent

        return getattr(agent, name)
    if name == "MqttOutboxPublisher":
        from . import transport

        return getattr(transport, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
