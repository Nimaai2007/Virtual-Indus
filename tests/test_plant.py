"""Phase 2 tests for the shared DES engine, plant telemetry, and scenarios S0-S7."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

import plant.service as plant_service
from contracts import (
    FaultInjectionSpec,
    FaultType,
    MachineState,
    WhatIfChange,
    load_line_config,
    load_scenario_config,
)
from plant import DESInitialSnapshot, PlantSimulator, SerialLineDES
from plant.telemetry import TelemetryGenerator

ROOT_DIR = Path(__file__).resolve().parent.parent
LINE_YAML = ROOT_DIR / "config" / "line.yaml"
SCENARIO_FILES = sorted((ROOT_DIR / "scenarios").glob("*.yaml"))


def test_all_scenario_yaml_files_validate() -> None:
    assert len(SCENARIO_FILES) == 8
    ids = [load_scenario_config(path).scenario_id for path in SCENARIO_FILES]
    assert ids == ["S0", "S1", "S2", "S3", "S4", "S5", "S6", "S7"]


@pytest.mark.parametrize("scenario_path", SCENARIO_FILES, ids=lambda p: p.stem)
def test_same_seed_produces_identical_output_and_different_seed_differs(
    scenario_path: Path,
) -> None:
    line_cfg = load_line_config(LINE_YAML)
    scenario = load_scenario_config(scenario_path)

    # Keep determinism check crisp and fast while testing full fault horizon.
    run_a = PlantSimulator(line_cfg, scenario).run()
    run_b = PlantSimulator(line_cfg, scenario).run()

    assert run_a.des_result == run_b.des_result
    assert run_a.ticks == run_b.ticks
    assert run_a.ground_truth_faults == run_b.ground_truth_faults

    run_diff = PlantSimulator(line_cfg, scenario, seed_override=scenario.seed + 999).run()
    assert run_a.ticks != run_diff.ticks


def test_telemetry_never_exposes_cause_or_fault_labels() -> None:
    line_cfg = load_line_config(LINE_YAML)
    s1 = load_scenario_config(ROOT_DIR / "scenarios" / "s1_m2_overheat_slowdown.yaml")
    run = PlantSimulator(line_cfg, s1).run()
    for tick in run.ticks[:50]:
        for sample in tick:
            attrs = set(sample.__dict__.keys())
            assert "cause" not in attrs
            assert "fault_id" not in attrs
            assert "fault_type" not in attrs


def test_silent_inspection_sensor_never_gets_latent_defect_fallback() -> None:
    line_cfg = load_line_config(LINE_YAML)
    inspection_machine = next(m for m in line_cfg.machines if m.inspection_enabled)
    inspection_signal = inspection_machine.inspection_signal
    assert inspection_signal is not None
    fault = FaultInjectionSpec(
        fault_id="silent-inspection",
        fault_type=FaultType.SENSOR_SILENT,
        machine_id=inspection_machine.id,
        signal=inspection_machine.inspection_signal,
        start_offset_s=0,
        duration_s=60,
        description="Keep the inspection sensor silent.",
    )
    start_ts = 10_000_000
    des = SerialLineDES(line_cfg, start_ts=start_ts, seed=31, faults=[fault])
    telemetry = TelemetryGenerator(line_cfg, start_ts=start_ts, seed=31)
    inspection_samples = []

    for ts in range(start_ts, start_ts + 30_001, 500):
        des.advance_to(ts)
        samples = telemetry.sample_tick(des, ts, des.drain_new_cycles())
        for sample in samples:
            if sample.machine_id == inspection_machine.id:
                inspection_samples.append(sample)

    assert inspection_samples
    assert all(sample.sensors.get(inspection_signal) is None for sample in inspection_samples)


def test_des_supports_arbitrary_non_hardcoded_topology_and_whatif() -> None:
    raw_cfg = load_line_config(LINE_YAML).model_dump()
    # Shrink to a 3-machine custom-named serial line: X1 -> Q1 -> X2 -> Q2 -> X3.
    machines = copy.deepcopy(raw_cfg["machines"][:3])
    names = ["X1", "X2", "X3"]
    for idx, m in enumerate(machines):
        m["id"] = names[idx]
        m["stage_index"] = idx
    buffers = [
        {
            "id": "Q1",
            "upstream_machine_id": "X1",
            "downstream_machine_id": "X2",
            "capacity": 4,
            "initial_level": 1,
            "transfer_time_ms": 200,
        },
        {
            "id": "Q2",
            "upstream_machine_id": "X2",
            "downstream_machine_id": "X3",
            "capacity": 4,
            "initial_level": 1,
            "transfer_time_ms": 200,
        },
    ]
    custom_cfg = type(load_line_config(LINE_YAML)).model_validate(
        {
            **raw_cfg,
            "machines": machines,
            "buffers": buffers,
        }
    )

    des_base = SerialLineDES(custom_cfg, seed=7)
    res_base = des_base.run(des_base.now_ts + 300_000)
    assert set(res_base.final_machine_states.keys()) == {"X1", "X2", "X3"}
    assert set(res_base.final_buffer_levels.keys()) == {"Q1", "Q2"}
    assert res_base.good_units_out > 0

    # Speeding up X2 via WhatIfChange with snapshot should raise throughput deterministically.
    snap = DESInitialSnapshot(
        machine_states={"X1": MachineState.PRODUCING, "X2": MachineState.PRODUCING},
        machine_remaining_ms={"X1": 1000, "X2": 2000},
        buffer_levels={"Q1": 2, "Q2": 1},
    )
    des_fast = SerialLineDES(
        custom_cfg,
        seed=7,
        initial_snapshot=snap,
        whatif_changes=[WhatIfChange(machine_id="X2", cycle_time_scale=0.8)],
    )
    res_fast = des_fast.run(des_fast.now_ts + 300_000)
    assert res_fast.throughput_per_hour >= res_base.throughput_per_hour


def test_s1_m2_overheat_and_cycle_slowdown() -> None:
    line_cfg = load_line_config(LINE_YAML)
    s1 = load_scenario_config(ROOT_DIR / "scenarios" / "s1_m2_overheat_slowdown.yaml")
    run = PlantSimulator(line_cfg, s1).run()

    fault_win = run.ground_truth_faults[0]
    m2_temps_pre = [
        s.sensors["motor_temp_c"]
        for tick in run.ticks
        for s in tick
        if s.machine_id == "M2" and s.ts < fault_win.start_ts
    ]
    m2_temps_fault = [
        s.sensors["motor_temp_c"]
        for tick in run.ticks
        for s in tick
        if s.machine_id == "M2" and (fault_win.start_ts + 45_000) <= s.ts <= fault_win.end_ts
    ]
    assert m2_temps_pre and m2_temps_fault
    assert max(v for v in m2_temps_fault if v is not None) > 75.0
    assert (sum(v for v in m2_temps_pre if v is not None) / len(m2_temps_pre)) < 60.0

    m2_cycles_pre = [
        c.cycle_ms
        for c in run.des_result.cycles
        if c.machine_id == "M2" and c.ended_ts < fault_win.start_ts
    ]
    m2_cycles_fault = [
        c.cycle_ms
        for c in run.des_result.cycles
        if c.machine_id == "M2"
        and (fault_win.start_ts + 30_000) <= c.started_ts <= fault_win.end_ts
    ]
    assert sum(m2_cycles_fault) / len(m2_cycles_fault) > (
        sum(m2_cycles_pre) / len(m2_cycles_pre) * 1.25
    )


def test_s2_m2_pressure_drop_causes_downstream_m4_inspection_signal() -> None:
    line_cfg = load_line_config(LINE_YAML)
    s2 = load_scenario_config(ROOT_DIR / "scenarios" / "s2_m2_pressure_defect.yaml")
    run = PlantSimulator(line_cfg, s2).run()

    m2_exposed_units = {
        c.unit_id for c in run.des_result.cycles if c.machine_id == "M2" and c.latent_defect
    }
    assert len(m2_exposed_units) >= 20

    inspection_signal = next(m for m in line_cfg.machines if m.id == "M4").inspection_signal
    assert inspection_signal is not None
    inspection_values_by_unit: dict[str, list[float]] = {}
    for sample in (sample for tick in run.ticks for sample in tick if sample.machine_id == "M4"):
        value = sample.sensors.get(inspection_signal)
        if value is not None and sample.current_unit_id is not None:
            inspection_values_by_unit.setdefault(sample.current_unit_id, []).append(value)
    m4_readings = {unit_id: max(values) for unit_id, values in inspection_values_by_unit.items()}
    exposed_readings = [
        value for unit_id, value in m4_readings.items() if unit_id in m2_exposed_units
    ]
    unexposed_readings = [
        value for unit_id, value in m4_readings.items() if unit_id not in m2_exposed_units
    ]
    assert len(exposed_readings) >= 20
    assert len(unexposed_readings) >= 20
    assert (sum(exposed_readings) / len(exposed_readings)) > 18.0
    assert (sum(unexposed_readings) / len(unexposed_readings)) < 14.0


def test_s3_m3_sensors_go_silent_with_nulls() -> None:
    line_cfg = load_line_config(LINE_YAML)
    s3 = load_scenario_config(ROOT_DIR / "scenarios" / "s3_m3_sensors_silent.yaml")
    run = PlantSimulator(line_cfg, s3).run()
    win = run.ground_truth_faults[0]

    silent_samples = [
        s
        for tick in run.ticks
        for s in tick
        if s.machine_id == "M3" and win.start_ts <= s.ts < win.end_ts
    ]
    assert silent_samples
    for sample in silent_samples:
        assert all(val is None for val in sample.sensors.values())


def test_s4_m5_jam_cascades_blocking_upstream() -> None:
    line_cfg = load_line_config(LINE_YAML)
    s4 = load_scenario_config(ROOT_DIR / "scenarios" / "s4_m5_jam_blocking.yaml")
    run = PlantSimulator(line_cfg, s4).run()
    win = run.ground_truth_faults[0]

    first_blocked_ts: dict[str, int] = {}
    for tr in run.des_result.transitions:
        if (
            tr.to_state == MachineState.BLOCKED
            and win.start_ts <= tr.ts <= win.end_ts
            and tr.machine_id not in first_blocked_ts
        ):
            first_blocked_ts[tr.machine_id] = tr.ts

    assert set(first_blocked_ts.keys()) == {"M4", "M3", "M2", "M1"}
    assert (
        first_blocked_ts["M4"]
        < first_blocked_ts["M3"]
        < first_blocked_ts["M2"]
        < first_blocked_ts["M1"]
    )


def test_s6_coincident_m1_spike_has_no_exposed_defects_at_m4() -> None:
    line_cfg = load_line_config(LINE_YAML)
    s6 = load_scenario_config(ROOT_DIR / "scenarios" / "s6_coincident_non_causal.yaml")
    run = PlantSimulator(line_cfg, s6).run()

    m1_spike = next(f for f in run.ground_truth_faults if f.machine_id == "M1")
    m1_exposed_units = {
        c.unit_id
        for c in run.des_result.cycles
        if c.machine_id == "M1" and m1_spike.start_ts <= c.ended_ts <= m1_spike.end_ts
    }
    m4_cycles = [c for c in run.des_result.cycles if c.machine_id == "M4"]

    exposed_m4 = [c for c in m4_cycles if c.unit_id in m1_exposed_units]
    unexposed_m4 = [c for c in m4_cycles if c.unit_id not in m1_exposed_units]

    assert len(exposed_m4) >= 20
    assert len(unexposed_m4) >= 20
    assert sum(1 for c in exposed_m4 if c.latent_defect) == 0
    assert sum(1 for c in unexposed_m4 if c.latent_defect) >= 10


def test_s7_outage_windows_recorded_while_plant_continues() -> None:
    line_cfg = load_line_config(LINE_YAML)
    s7 = load_scenario_config(ROOT_DIR / "scenarios" / "s7_core_then_llm_offline.yaml")
    sim = PlantSimulator(line_cfg, s7)
    outages = sim.outage_windows()
    assert len(outages["core"]) == 1
    assert len(outages["llm"]) == 1
    res = sim.run()
    assert res.des_result.total_units_out > 0


def test_live_service_keeps_realtime_pacing_and_monotonic_unique_units() -> None:
    line_cfg = load_line_config(LINE_YAML)
    scenario = load_scenario_config(ROOT_DIR / "scenarios" / "s0_healthy.yaml")
    sample = next(
        sample
        for _, samples in PlantSimulator(line_cfg, scenario).iter_ticks()
        for sample in samples
        if sample.completed_cycles
    )

    assert plant_service._live_tick_interval_s(scenario.tick_ms, speed=2.0) == (
        scenario.tick_ms / 1000
    )
    next_start = plant_service._next_simulation_start(1_000_000, scenario.tick_ms)
    assert next_start == 1_000_000 + scenario.tick_ms

    first_payload = json.loads(plant_service._serialize_sample(sample, run_number=0))
    second_payload = json.loads(plant_service._serialize_sample(sample, run_number=1))
    first_ids = [cycle["unit_id"] for cycle in first_payload["completed_cycles"]]
    second_ids = [cycle["unit_id"] for cycle in second_payload["completed_cycles"]]
    assert first_ids and second_ids
    assert set(first_ids).isdisjoint(second_ids)
    assert all(unit_id.startswith("run-0-") for unit_id in first_ids)
    assert all(unit_id.startswith("run-1-") for unit_id in second_ids)
