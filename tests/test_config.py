"""Phase 1 tests validating config/line.yaml and LineConfig/ScenarioConfig rules."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import jsonschema
import pytest
import yaml
from pydantic import ValidationError

from contracts import LineConfig, ScenarioConfig, load_line_config
from contracts.export_schemas import SCHEMAS_DIR

ROOT_DIR = Path(__file__).resolve().parent.parent
LINE_YAML = ROOT_DIR / "config" / "line.yaml"


def test_line_yaml_is_valid_and_marked_placeholder() -> None:
    cfg = load_line_config(LINE_YAML)
    assert cfg.is_placeholder is True
    assert cfg.line_id == "1"

    ordered_machines = cfg.ordered_machines()
    assert [m.id for m in ordered_machines] == ["M1", "M2", "M3", "M4", "M5"]

    ordered_buffers = cfg.ordered_buffers()
    assert [(b.id, b.upstream_machine_id, b.downstream_machine_id) for b in ordered_buffers] == [
        ("B1", "M1", "M2"),
        ("B2", "M2", "M3"),
        ("B3", "M3", "M4"),
        ("B4", "M4", "M5"),
    ]

    # Ensure M4 uses sensor-based inline inspection without camera/images.
    m4 = next(m for m in ordered_machines if m.id == "M4")
    assert m4.inspection_enabled is True
    assert m4.inspection_signal is not None
    assert [s.name for s in m4.sensors] == [s.name for s in ordered_machines[2].sensors]

    schema = json.loads((SCHEMAS_DIR / "line_config.schema.json").read_text(encoding="utf-8"))
    raw_yaml = yaml.safe_load(LINE_YAML.read_text(encoding="utf-8"))
    jsonschema.validate(instance=raw_yaml, schema=schema)


def test_line_config_supports_non_hardcoded_machine_ids_and_rejects_bad_topology() -> None:
    raw = yaml.safe_load(LINE_YAML.read_text(encoding="utf-8"))

    # Rename machines/buffers dynamically to prove nothing in contracts hardcodes M1..M5.
    renamed = copy.deepcopy(raw)
    mapping = {"M1": "A1", "M2": "A2", "M3": "A3", "M4": "A4", "M5": "A5"}
    for machine in renamed["machines"]:
        machine["id"] = mapping[machine["id"]]
    for buf in renamed["buffers"]:
        buf["upstream_machine_id"] = mapping[buf["upstream_machine_id"]]
        buf["downstream_machine_id"] = mapping[buf["downstream_machine_id"]]

    custom_cfg = LineConfig.model_validate(renamed)
    assert [m.id for m in custom_cfg.ordered_machines()] == ["A1", "A2", "A3", "A4", "A5"]

    # Broken serial topology (skipping M2 -> M4) must fail validation.
    broken = copy.deepcopy(raw)
    broken["buffers"][1]["downstream_machine_id"] = "M4"
    with pytest.raises(ValidationError):
        LineConfig.model_validate(broken)

    # Buffer initial level exceeding capacity must fail validation.
    overflow = copy.deepcopy(raw)
    overflow["buffers"][0]["initial_level"] = overflow["buffers"][0]["capacity"] + 1
    with pytest.raises(ValidationError):
        LineConfig.model_validate(overflow)


def test_scenario_config_schema_validates_sample() -> None:
    sample_scenario = {
        "scenario_id": "S0",
        "name": "Healthy baseline",
        "description": "No faults injected; measures false positive rate.",
        "seed": 100,
        "duration_s": 300,
        "tick_ms": 100,
        "line_config_path": "config/line.yaml",
        "data_source": "simulated",
        "faults": [],
        "ground_truth": {
            "expected_anomaly_machines": [],
            "expected_bottleneck_machine": "M3",
        },
    }
    scenario = ScenarioConfig.model_validate(sample_scenario)
    assert scenario.scenario_id == "S0"

    schema = json.loads((SCHEMAS_DIR / "scenario_config.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(instance=sample_scenario, schema=schema)
