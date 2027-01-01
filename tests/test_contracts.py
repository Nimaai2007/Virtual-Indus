"""Phase 1 tests for event, twin, metrics, bottleneck, incident, and reasoner contracts."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from pydantic import ValidationError

from contracts import (
    AnomalyPayload,
    ConfidenceLevel,
    CycleCompletePayload,
    LineStateResponse,
    MachineState,
    ReasonerOutput,
    StateChangeEvent,
    parse_event,
    parse_event_json,
)
from contracts.examples import (
    EXAMPLE_EVENTS,
    EXAMPLE_LINE_STATE,
    EXAMPLE_REASONER_OUTPUT,
)
from contracts.export_schemas import SCHEMAS_DIR, TS_OUTPUT_PATH, build_schema_bundle
from contracts.generate_ts import generate_typescript_from_bundle


def test_prompt_anomaly_example_validates() -> None:
    prompt_payload = {
        "kind": "cycle_delay",
        "signal": "cycle_ms",
        "value": 4420,
        "baseline": 4000,
        "co_occurring": ["motor_temp_high"],
    }
    payload = AnomalyPayload.model_validate(prompt_payload)
    assert payload.kind == "cycle_delay"
    assert payload.score is None
    assert payload.threshold is None
    assert payload.window_ms is None
    assert payload.co_occurring == ["motor_temp_high"]


@pytest.mark.parametrize("event_type", list(EXAMPLE_EVENTS.keys()))
def test_example_events_validate_pydantic_and_json_schema(event_type: str) -> None:
    raw = copy.deepcopy(EXAMPLE_EVENTS[event_type])
    parsed = parse_event(raw)
    dumped = parsed.model_dump(by_alias=True)
    assert dumped["event_id"] == f"{raw['machine_id']}:{raw['boot_id']}:{raw['seq']}"

    # Round-trip JSON serialization and deserialization must preserve event_id and fields.
    reparsed = parse_event_json(parsed.model_dump_json(by_alias=True))
    assert reparsed == parsed

    schema = json.loads((SCHEMAS_DIR / "line_event.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(instance=dumped, schema=schema)


def test_state_change_from_alias_and_json_roundtrip() -> None:
    ev = parse_event(EXAMPLE_EVENTS["state_change"])
    assert isinstance(ev, StateChangeEvent)
    assert ev.payload.from_state == MachineState.STARVED
    dumped = ev.model_dump(by_alias=True)
    assert dumped["payload"]["from"] == "STARVED"
    assert "from_state" not in dumped["payload"]


def test_cause_field_is_strictly_forbidden() -> None:
    bad_top = copy.deepcopy(EXAMPLE_EVENTS["anomaly"])
    bad_top["cause"] = "motor_temp_high"
    with pytest.raises(ValidationError):
        parse_event(bad_top)

    bad_payload = copy.deepcopy(EXAMPLE_EVENTS["anomaly"])
    bad_payload["payload"]["cause"] = "motor_temp_high"
    with pytest.raises(ValidationError):
        parse_event(bad_payload)


def test_mismatched_event_id_or_invalid_machine_state_rejected() -> None:
    bad_id = copy.deepcopy(EXAMPLE_EVENTS["heartbeat"])
    bad_id["event_id"] = "M1:wrong-boot:4"
    with pytest.raises(ValidationError):
        parse_event(bad_id)

    bad_state = copy.deepcopy(EXAMPLE_EVENTS["heartbeat"])
    bad_state["payload"]["state"] = "HEALTHY"
    with pytest.raises(ValidationError):
        parse_event(bad_state)


def test_missing_and_non_finite_values_rejected() -> None:
    bad_nan = copy.deepcopy(EXAMPLE_EVENTS["anomaly"])
    bad_nan["payload"]["value"] = float("nan")
    with pytest.raises(ValidationError):
        parse_event(bad_nan)

    with pytest.raises(ValidationError):
        CycleCompletePayload(
            unit_id=None,
            started_ts=2000,
            ended_ts=1000,
            cycle_ms=1000.0,
            ideal_ms=900.0,
        )

    # Nullable unit_id is allowed for FIFO inference mode.
    inferred_cycle = CycleCompletePayload(
        unit_id=None,
        started_ts=1000,
        ended_ts=5000,
        cycle_ms=4000.0,
        ideal_ms=3800.0,
    )
    assert inferred_cycle.unit_id is None


def test_reasoner_confidence_cannot_be_high_without_evidence() -> None:
    with pytest.raises(ValidationError):
        ReasonerOutput(
            headline="Uncertain event",
            suspected_root_cause=None,
            confidence=ConfidenceLevel.HIGH,
            evidence=[],
            metrics=[],
            actions=[],
            unknowns=["Missing data"],
            insufficient_evidence=False,
        )

    with pytest.raises(ValidationError):
        ReasonerOutput(
            headline="Insufficient exposure",
            suspected_root_cause="M2 drift",
            confidence=ConfidenceLevel.HIGH,
            evidence=["M2:boot-m2-001:3"],
            metrics=[],
            actions=[],
            unknowns=["Fewer than 20 units"],
            insufficient_evidence=True,
        )

    valid = ReasonerOutput.model_validate(EXAMPLE_REASONER_OUTPUT)
    schema = json.loads((SCHEMAS_DIR / "reasoner_output.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(instance=valid.model_dump(mode="json"), schema=schema)


def test_line_state_example_validates_schema() -> None:
    state = LineStateResponse.model_validate(EXAMPLE_LINE_STATE)
    schema = json.loads(
        (SCHEMAS_DIR / "line_state_response.schema.json").read_text(encoding="utf-8")
    )
    jsonschema.validate(instance=state.model_dump(mode="json"), schema=schema)


def test_exported_schemas_and_typescript_stay_in_sync() -> None:
    bundle_path = SCHEMAS_DIR / "contracts.bundle.json"
    assert bundle_path.exists()
    assert TS_OUTPUT_PATH.exists()

    expected_bundle = build_schema_bundle()
    actual_bundle: dict[str, Any] = json.loads(bundle_path.read_text(encoding="utf-8"))
    assert actual_bundle == expected_bundle

    expected_ts = generate_typescript_from_bundle(expected_bundle)
    actual_ts = Path(TS_OUTPUT_PATH).read_text(encoding="utf-8")
    assert actual_ts == expected_ts
    assert 'type?: "anomaly"' not in actual_ts
    assert 'type: "anomaly"' in actual_ts
    assert "export type LineEvent =" in actual_ts
    assert "from: MachineState;" in actual_ts
