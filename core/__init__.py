"""Virtual-Indus v2 digital twin core package."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .bottleneck import compute_bottleneck_response, compute_method_a, compute_method_b
from .event_log import SqliteEventLog, StoredEventRecord, StoredSnapshot
from .incidents import (
    IncidentBuilder,
    collect_genealogy_linked_events,
    compare_exposure,
    trace_units,
)
from .ingest import CoreIngestService, IngestResult, line_events_wildcard_topic
from .metrics import compute_metrics_response, compute_window_metrics
from .twin import TwinState, replay_event_records
from .whatif import build_live_snapshot, run_what_if

if TYPE_CHECKING:
    from .app import create_app
    from .ingest import MqttCoreSubscriber

__all__ = [
    "CoreIngestService",
    "IncidentBuilder",
    "IngestResult",
    "MqttCoreSubscriber",
    "SqliteEventLog",
    "StoredEventRecord",
    "StoredSnapshot",
    "TwinState",
    "build_live_snapshot",
    "collect_genealogy_linked_events",
    "compare_exposure",
    "compute_bottleneck_response",
    "compute_method_a",
    "compute_method_b",
    "compute_metrics_response",
    "compute_window_metrics",
    "create_app",
    "line_events_wildcard_topic",
    "replay_event_records",
    "run_what_if",
    "trace_units",
]


def __getattr__(name: str) -> Any:
    if name == "create_app":
        from . import app

        return getattr(app, name)
    if name == "MqttCoreSubscriber":
        from . import ingest

        return getattr(ingest, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
