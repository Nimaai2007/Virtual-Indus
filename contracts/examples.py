"""Reference example payloads for schema and TypeScript contract validation."""

from __future__ import annotations

from typing import Any

EXAMPLE_EVENTS: dict[str, dict[str, Any]] = {
    "state_change": {
        "schema_version": "2.0.0",
        "machine_id": "M2",
        "boot_id": "boot-m2-001",
        "seq": 1,
        "ts": 1767225600000,
        "type": "state_change",
        "payload": {
            "from": "STARVED",
            "to": "PRODUCING",
            "reason_code": "infeed_part_arrived",
        },
        "data_source": "simulated",
        "detector_version": "edge-v2.0.0",
    },
    "cycle_complete": {
        "schema_version": "2.0.0",
        "machine_id": "M2",
        "boot_id": "boot-m2-001",
        "seq": 2,
        "ts": 1767225604420,
        "type": "cycle_complete",
        "payload": {
            "unit_id": "U-0001",
            "started_ts": 1767225600000,
            "ended_ts": 1767225604420,
            "cycle_ms": 4420,
            "ideal_ms": 4000,
        },
        "data_source": "simulated",
        "detector_version": "edge-v2.0.0",
    },
    "unit_started": {
        "schema_version": "2.0.0",
        "machine_id": "M2",
        "boot_id": "boot-m2-001",
        "seq": 3,
        "ts": 1767225600000,
        "type": "unit_started",
        "payload": {"unit_id": "U-0001", "started_ts": 1767225600000},
        "data_source": "simulated",
        "detector_version": "edge-v2.0.0",
    },
    "anomaly": {
        "schema_version": "2.0.0",
        "machine_id": "M2",
        "boot_id": "boot-m2-001",
        "seq": 4,
        "ts": 1767225604425,
        "type": "anomaly",
        "payload": {
            "kind": "cycle_delay",
            "signal": "cycle_ms",
            "value": 4420,
            "baseline": 4000,
            "co_occurring": ["motor_temp_high"],
        },
        "data_source": "simulated",
        "detector_version": "edge-v2.0.0",
    },
    "inspection": {
        "schema_version": "2.0.0",
        "machine_id": "M4",
        "boot_id": "boot-m4-001",
        "seq": 11,
        "ts": 1767225615000,
        "type": "inspection",
        "payload": {
            "unit_id": "U-0001",
            "verdict": "ok",
            "score": 0.08,
            "image_ref": None,
        },
        "data_source": "simulated",
        "detector_version": "edge-v2.0.0",
    },
    "heartbeat": {
        "schema_version": "2.0.0",
        "machine_id": "M1",
        "boot_id": "boot-m1-001",
        "seq": 4,
        "ts": 1767225605000,
        "type": "heartbeat",
        "payload": {
            "state": "PRODUCING",
            "outbox_depth": 0,
        },
        "data_source": "simulated",
        "detector_version": "edge-v2.0.0",
    },
    "data_quality": {
        "schema_version": "2.0.0",
        "machine_id": "M3",
        "boot_id": "boot-m3-001",
        "seq": 7,
        "ts": 1767225608000,
        "type": "data_quality",
        "payload": {
            "signal": "motor_temp_c",
            "problem": "missing",
        },
        "data_source": "simulated",
        "detector_version": "edge-v2.0.0",
    },
}

EXAMPLE_LINE_STATE: dict[str, Any] = {
    "line_id": "1",
    "as_of_ts": 1767225615000,
    "last_applied_event_id": "M4:boot-m4-001:10",
    "total_events_applied": 14,
    "data_source": "simulated",
    "machines": [
        {
            "machine_id": "M1",
            "state": "PRODUCING",
            "last_event_ts": 1767225605000,
            "last_heartbeat_ts": 1767225605000,
            "state_since_ts": 1767225600000,
            "current_unit_id": "U-0002",
            "outbox_depth": 0,
            "data_quality_issues": [],
            "stale": False,
            "stale_reason": None,
            "clock_skew_ms": 12,
            "clock_skew_flagged": False,
        }
    ],
    "buffers": [
        {
            "buffer_id": "B1",
            "upstream_machine_id": "M1",
            "downstream_machine_id": "M2",
            "level": 2,
            "capacity": 8,
            "fill_ratio": 0.25,
        }
    ],
    "clock_skew_alerts": [],
    "provenance": "observed",
}

EXAMPLE_REASONER_OUTPUT: dict[str, Any] = {
    "headline": "M2 cycle delay associated with elevated motor temperature",
    "suspected_root_cause": "M2 thermal drift slowing cycle time",
    "confidence": "medium",
    "evidence": ["M2:boot-m2-001:3"],
    "metrics": [
        {
            "name": "M2_cycle_ms",
            "value": 4420.0,
            "tool_call_id": "tc_1",
        }
    ],
    "actions": [
        {
            "action": "Inspect M2 cooling fan and motor temperature sensor",
            "priority": "high",
            "what_if_effect": "+4.2 units/hr if nominal cycle restored",
        }
    ],
    "unknowns": ["No physical inspection performed yet"],
    "insufficient_evidence": False,
    "provenance": "model_output",
}
