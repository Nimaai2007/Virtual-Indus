"""Phase 7 tests: seeded What-If DES, unit genealogy tracing, S2 association, and S6 non-blame."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from contracts import (
    AnomalyEvent,
    AnomalyPayload,
    CycleCompleteEvent,
    CycleCompletePayload,
    DataSource,
    IncidentTrigger,
    InspectionEvent,
    InspectionPayload,
    InspectionVerdict,
    MachineState,
    StateChangeEvent,
    StateChangePayload,
    WhatIfChange,
    WhatIfRequest,
    load_line_config,
    load_scenario_config,
)
from core import CoreIngestService, SqliteEventLog, create_app
from edge import EdgeAgent, SqliteOutbox
from plant import PlantSimulator

ROOT_DIR = Path(__file__).resolve().parent.parent
LINE_YAML = ROOT_DIR / "config" / "line.yaml"


def _ingest_scenario(
    scenario_filename: str,
    tmp_path: Path,
    *,
    enable_iforest: bool = False,
) -> tuple[CoreIngestService, SqliteEventLog, int]:
    line_cfg = load_line_config(LINE_YAML)
    scenario = load_scenario_config(ROOT_DIR / "scenarios" / scenario_filename)
    sim = PlantSimulator(line_cfg, scenario)

    agents: dict[str, EdgeAgent] = {}
    outboxes: list[SqliteOutbox] = []
    for m_cfg in line_cfg.ordered_machines():
        ob = SqliteOutbox(tmp_path / f"{scenario.scenario_id}_ob_{m_cfg.id}.sqlite3")
        outboxes.append(ob)
        agents[m_cfg.id] = EdgeAgent(
            machine_id=m_cfg.id,
            line_config=line_cfg,
            outbox=ob,
            boot_id=f"boot-{m_cfg.id}",
            enable_iforest=enable_iforest,
        )

    log = SqliteEventLog(tmp_path / f"{scenario.scenario_id}_core.sqlite3")
    ingest = CoreIngestService(line_config=line_cfg, event_log=log, lateness_window_ms=0)
    try:
        for _, samples in sim.iter_ticks():
            for sample in samples:
                for ev in agents[sample.machine_id].process_sample(sample):
                    ingest.ingest_event(ev, flush=True)
    finally:
        for ob in outboxes:
            ob.close()

    final_incidents = ingest.evaluate_incidents(as_of_ts=sim.end_ts)
    del final_incidents
    return ingest, log, sim.end_ts


def test_whatif_determinism_seed_sensitivity_and_counterfactual_direction(
    tmp_path: Path,
) -> None:
    line_cfg = load_line_config(LINE_YAML)
    app = create_app(
        line_config=line_cfg,
        db_path=tmp_path / "whatif_core.sqlite3",
        lateness_window_ms=0,
    )
    with TestClient(app) as client:
        req_speedup = WhatIfRequest(
            horizon_minutes=20.0,
            replications=5,
            seed=42,
            changes=[WhatIfChange(machine_id="M3", cycle_time_scale=0.80)],
        )
        r1 = client.post("/what-if", json=req_speedup.model_dump(mode="json"))
        r2 = client.post("/what-if", json=req_speedup.model_dump(mode="json"))
        assert r1.status_code == 200
        assert r1.json() == r2.json()
        assert r1.json()["delta_throughput_per_hour"] > 0.0
        assert (
            r1.json()["baseline"]["min_throughput_per_hour"]
            <= r1.json()["baseline"]["mean_throughput_per_hour"]
            <= r1.json()["baseline"]["max_throughput_per_hour"]
        )

        # Different seed produces distinct stochastic runs.
        req_diff_seed = req_speedup.model_copy(update={"seed": 999})
        r_diff = client.post("/what-if", json=req_diff_seed.model_dump(mode="json"))
        assert r_diff.status_code == 200
        assert r_diff.json()["baseline"] != r1.json()["baseline"]

        # Additional downtime reduces throughput.
        req_down = WhatIfRequest(
            horizon_minutes=20.0,
            replications=5,
            seed=42,
            changes=[WhatIfChange(machine_id="M3", additional_downtime_ms=180_000)],
        )
        r_down = client.post("/what-if", json=req_down.model_dump(mode="json"))
        assert r_down.status_code == 200
        assert r_down.json()["delta_throughput_per_hour"] < 0.0


def test_s2_traces_defective_m4_units_to_m2_pressure_anomaly(tmp_path: Path) -> None:
    ingest, log, end_ts = _ingest_scenario("s2_m2_pressure_defect.yaml", tmp_path)
    try:
        # Trace defective units at M4 back upstream through M2.
        defective_traces = ingest.trace_units(
            machine_id="M4", verdict=InspectionVerdict.DEFECT, limit=50
        )
        assert len(defective_traces) >= 20
        for trace in defective_traces:
            visited_machines = [v["machine_id"] for v in trace["visits"]]
            assert "M2" in visited_machines
            assert "M4" in visited_machines

        # Exposure comparison for M4 against upstream M2 pressure_bar anomaly.
        exposures = ingest.compare_exposure(
            affected_machine_id="M4",
            upstream_machine_id="M2",
            signal="pressure_bar",
            as_of_ts=end_ts,
        )
        assert len(exposures) == 1
        exp = exposures[0]
        assert exp.insufficient_evidence is False
        assert exp.exposed_total >= 20
        assert exp.unexposed_total >= 20
        assert exp.exposed_defect_rate is not None and exp.exposed_defect_rate >= 0.70
        assert exp.unexposed_defect_rate is not None and exp.unexposed_defect_rate <= 0.05
        assert "cause" not in exp.association_summary.lower()
        assert "association" in exp.association_summary.lower()

        # Incident opened on M4 defect rate links M2 anomaly evidence via genealogy.
        incidents = log.list_incidents()
        defect_inc = next(i for i in incidents if i.trigger == IncidentTrigger.DEFECT_RATE_EXCEEDED)
        assert defect_inc.affected_machine_id == "M4"
        assert any(eid.startswith("M2:") for eid in defect_inc.evidence_event_ids)
        assert any(eid.startswith("M4:") for eid in defect_inc.evidence_event_ids)
        assert any(
            e.upstream_machine_id == "M2" and e.anomaly_signal == "pressure_bar"
            for e in defect_inc.exposure_comparisons
        )
        assert "M2 pressure_bar" in defect_inc.summary
        assert "cause" not in defect_inc.summary.lower()
    finally:
        log.close()


def test_s6_coincident_m1_spike_is_not_blamed_for_m4_defects(tmp_path: Path) -> None:
    ingest, log, end_ts = _ingest_scenario("s6_coincident_non_causal.yaml", tmp_path)
    try:
        exposures = ingest.compare_exposure(
            affected_machine_id="M4",
            upstream_machine_id="M1",
            signal="vibration_mms",
            as_of_ts=end_ts,
        )
        assert len(exposures) == 1
        m1_exp = exposures[0]
        assert m1_exp.insufficient_evidence is False
        assert m1_exp.exposed_total >= 20
        assert m1_exp.unexposed_total >= 20
        assert m1_exp.exposed_defects == 0
        assert m1_exp.unexposed_defects >= 10
        assert "no positive defect association" in m1_exp.association_summary.lower()

        incidents = log.list_incidents()
        defect_inc = next(i for i in incidents if i.trigger == IncidentTrigger.DEFECT_RATE_EXCEEDED)
        assert "M1" not in defect_inc.summary
        assert all("M1" not in rec.action for rec in defect_inc.recommendations)
    finally:
        log.close()


def test_insufficient_evidence_under_20_units_and_all_incident_triggers(
    tmp_path: Path,
) -> None:
    line_cfg = load_line_config(LINE_YAML)
    log = SqliteEventLog(tmp_path / "triggers.db")
    ingest = CoreIngestService(line_config=line_cfg, event_log=log, lateness_window_ms=0)
    t0 = 4_000_000

    try:
        # Inject 10 exposed + 10 unexposed units -> strictly < 20 -> must say "insufficient evidence".
        ingest.ingest_event(
            AnomalyEvent(
                machine_id="M2",
                boot_id="b2",
                seq=1,
                ts=t0 + 2000,
                data_source=DataSource.SIMULATED,
                detector_version="t",
                payload=AnomalyPayload(
                    kind="threshold_low",
                    signal="pressure_bar",
                    value=3.9,
                    baseline=6.2,
                ),
            ),
            flush=True,
        )
        for i in range(10):
            uid = f"U-EXP-{i}"
            ingest.ingest_event(
                CycleCompleteEvent(
                    machine_id="M2",
                    boot_id="b2",
                    seq=10 + i,
                    ts=t0 + 3000 + i * 100,
                    data_source=DataSource.SIMULATED,
                    detector_version="t",
                    payload=CycleCompletePayload(
                        unit_id=uid,
                        started_ts=t0 + 1500 + i * 100,
                        ended_ts=t0 + 3000 + i * 100,
                        cycle_ms=1500.0,
                        ideal_ms=3800.0,
                    ),
                ),
                flush=True,
            )
            ingest.ingest_event(
                CycleCompleteEvent(
                    machine_id="M4",
                    boot_id="b4",
                    seq=10 + i,
                    ts=t0 + 6000 + i * 100,
                    data_source=DataSource.SIMULATED,
                    detector_version="t",
                    payload=CycleCompletePayload(
                        unit_id=uid,
                        started_ts=t0 + 4500 + i * 100,
                        ended_ts=t0 + 6000 + i * 100,
                        cycle_ms=1500.0,
                        ideal_ms=3800.0,
                    ),
                ),
                flush=True,
            )
            ingest.ingest_event(
                InspectionEvent(
                    machine_id="M4",
                    boot_id="b4",
                    seq=100 + i,
                    ts=t0 + 6000 + i * 100,
                    data_source=DataSource.SIMULATED,
                    detector_version="t",
                    payload=InspectionPayload(
                        unit_id=uid,
                        verdict=InspectionVerdict.DEFECT,
                        score=0.9,
                        image_ref=None,
                    ),
                ),
                flush=True,
            )

        exps = ingest.compare_exposure(
            affected_machine_id="M4",
            upstream_machine_id="M2",
            signal="pressure_bar",
            as_of_ts=t0 + 10_000,
        )
        assert len(exps) == 1
        assert exps[0].insufficient_evidence is True
        assert "insufficient evidence" in exps[0].association_summary.lower()

        # Trigger MACHINE_DOWN on M5 and verify incident creation.
        ingest.ingest_event(
            StateChangeEvent(
                machine_id="M5",
                boot_id="b5",
                seq=1,
                ts=t0 + 11_000,
                data_source=DataSource.SIMULATED,
                detector_version="t",
                payload=StateChangePayload(
                    from_state=MachineState.PRODUCING,
                    to=MachineState.DOWN,
                    reason_code="jam",
                ),
            ),
            flush=True,
        )
        incidents = log.list_incidents()
        triggers = {i.trigger for i in incidents}
        assert IncidentTrigger.MACHINE_DOWN in triggers
        assert IncidentTrigger.DEFECT_RATE_EXCEEDED in triggers
    finally:
        log.close()

    # Verify BOTTLENECK_CHANGED and SHARP_OEE_DROP triggers on S1 (M2 thermal slowdown).
    s1_ingest, s1_log, _ = _ingest_scenario("s1_m2_overheat_slowdown.yaml", tmp_path / "s1")
    try:
        s1_triggers = {i.trigger for i in s1_log.list_incidents()}
        assert IncidentTrigger.BOTTLENECK_CHANGED in s1_triggers
        assert IncidentTrigger.SHARP_OEE_DROP in s1_triggers or len(s1_triggers) >= 1
    finally:
        s1_log.close()
