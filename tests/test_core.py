"""Phase 4 tests: hand-computed OEE/bottleneck fixtures, lateness replay, and live==replay."""

from __future__ import annotations

import random
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from contracts import (
    BottleneckStatus,
    CycleCompleteEvent,
    CycleCompletePayload,
    DataSource,
    HeartbeatEvent,
    HeartbeatPayload,
    InspectionEvent,
    InspectionPayload,
    InspectionVerdict,
    LineConfig,
    LineEvent,
    MachineState,
    StateChangeEvent,
    StateChangePayload,
    load_line_config,
    load_scenario_config,
)
from core import CoreIngestService, SqliteEventLog, create_app
from edge import EdgeAgent, SqliteOutbox
from plant import PlantSimulator

ROOT_DIR = Path(__file__).resolve().parent.parent
LINE_YAML = ROOT_DIR / "config" / "line.yaml"


def _make_2m_config(*, heartbeat_timeout_ms: int = 3000) -> LineConfig:
    """Build a minimal 2-machine line config for exact hand-computed math tests."""
    base = load_line_config(LINE_YAML).model_dump()
    m1 = dict(base["machines"][0])
    m2 = dict(base["machines"][3])  # M4 has inspection_enabled=True
    m1["id"] = "A1"
    m1["stage_index"] = 0
    m1["ideal_cycle_ms"] = 1000.0
    m1["nominal_cycle_ms"] = 1000.0
    m2["id"] = "A2"
    m2["stage_index"] = 1
    m2["ideal_cycle_ms"] = 2000.0
    m2["nominal_cycle_ms"] = 2000.0
    buf = {
        "id": "AB1",
        "upstream_machine_id": "A1",
        "downstream_machine_id": "A2",
        "capacity": 5,
        "initial_level": 1,
        "transfer_time_ms": 0,
    }
    base["machines"] = [m1, m2]
    base["buffers"] = [buf]
    base["planned_breaks"] = [
        {
            "id": "brk_1",
            "start_offset_s": 80,
            "duration_s": 20,
            "label": "Test break",
        }
    ]
    base["core"]["heartbeat_timeout_ms"] = heartbeat_timeout_ms
    base["core"]["rolling_window_ms"] = 100_000
    base["core"]["bottleneck_persistence_ms"] = 30_000
    return LineConfig.model_validate(base)


def _hb_seq(
    machine_id: str,
    start_ts: int,
    end_ts: int,
    state: MachineState,
    seq_start: int = 1,
    boot_id: str = "b1",
) -> list[LineEvent]:
    events: list[LineEvent] = []
    seq = seq_start
    for ts in range(start_ts, end_ts + 1, 1000):
        events.append(
            HeartbeatEvent(
                machine_id=machine_id,
                boot_id=boot_id,
                seq=seq,
                ts=ts,
                data_source=DataSource.SIMULATED,
                detector_version="test",
                payload=HeartbeatPayload(state=state, outbox_depth=0),
            )
        )
        seq += 1
    return events


def test_hand_computed_oee_losses_breaks_and_null_denominators(tmp_path: Path) -> None:
    cfg = _make_2m_config()
    log = SqliteEventLog(tmp_path / "core.db")
    ingest = CoreIngestService(line_config=cfg, event_log=log, lateness_window_ms=0)

    t0 = 1_000_000
    # Empty twin has zero denominators -> null Availability, Performance, Quality, OEE.
    empty_metrics = ingest.get_metrics(as_of_ts=t0 + 10_000)
    assert empty_metrics.shift.machines[0].availability is None
    assert empty_metrics.shift.machines[0].performance is None
    assert empty_metrics.shift.machines[0].quality is None
    assert empty_metrics.shift.machines[0].oee is None
    assert empty_metrics.shift.line_throughput_per_hour is None

    # Construct an exact 100 s shift `[t0, t0 + 100_000]` with a 20 s planned break `[80s, 100s]`:
    # planned_time_ms = 100_000 - 20_000 = 80_000 ms.
    # A1: PRODUCING for 60 s (0..60s), DOWN for 10 s (60..70s), BLOCKED for 10 s (70..80s),
    #     SETUP during break (80..100s, excluded as planned_break_ms).
    #     A1 produces 48 cycles (ideal=1000 ms):
    #     A = 60/80 = 0.75, P = (1000*48)/60000 = 0.80, Q = 1.0, OEE = 0.75 * 0.80 * 1.0 = 0.60
    # A2: STARVED for 20 s (0..20s), PRODUCING for 60 s (20..80s), SETUP during break (80..100s).
    #     A2 produces 25 cycles (ideal=2000 ms), with 5 defects inspected:
    #     A = 60/80 = 0.75, P = (2000*25)/60000 = 0.833333, Q = 20/25 = 0.80, OEE = 0.50
    events: list[LineEvent] = [
        StateChangeEvent(
            machine_id="A1",
            boot_id="b1",
            seq=1,
            ts=t0,
            data_source=DataSource.SIMULATED,
            detector_version="t",
            payload=StateChangePayload(
                from_state=MachineState.UNKNOWN,
                to=MachineState.PRODUCING,
                reason_code="start",
            ),
        ),
        StateChangeEvent(
            machine_id="A1",
            boot_id="b1",
            seq=2,
            ts=t0 + 60_000,
            data_source=DataSource.SIMULATED,
            detector_version="t",
            payload=StateChangePayload(
                from_state=MachineState.PRODUCING,
                to=MachineState.DOWN,
                reason_code="fault",
            ),
        ),
        StateChangeEvent(
            machine_id="A1",
            boot_id="b1",
            seq=3,
            ts=t0 + 70_000,
            data_source=DataSource.SIMULATED,
            detector_version="t",
            payload=StateChangePayload(
                from_state=MachineState.DOWN,
                to=MachineState.BLOCKED,
                reason_code="blocked",
            ),
        ),
        StateChangeEvent(
            machine_id="A1",
            boot_id="b1",
            seq=4,
            ts=t0 + 80_000,
            data_source=DataSource.SIMULATED,
            detector_version="t",
            payload=StateChangePayload(
                from_state=MachineState.BLOCKED,
                to=MachineState.SETUP,
                reason_code="break",
            ),
        ),
        StateChangeEvent(
            machine_id="A2",
            boot_id="b2",
            seq=1,
            ts=t0,
            data_source=DataSource.SIMULATED,
            detector_version="t",
            payload=StateChangePayload(
                from_state=MachineState.UNKNOWN,
                to=MachineState.STARVED,
                reason_code="empty",
            ),
        ),
        StateChangeEvent(
            machine_id="A2",
            boot_id="b2",
            seq=2,
            ts=t0 + 20_000,
            data_source=DataSource.SIMULATED,
            detector_version="t",
            payload=StateChangePayload(
                from_state=MachineState.STARVED,
                to=MachineState.PRODUCING,
                reason_code="part",
            ),
        ),
        StateChangeEvent(
            machine_id="A2",
            boot_id="b2",
            seq=3,
            ts=t0 + 80_000,
            data_source=DataSource.SIMULATED,
            detector_version="t",
            payload=StateChangePayload(
                from_state=MachineState.PRODUCING,
                to=MachineState.SETUP,
                reason_code="break",
            ),
        ),
    ]
    events.extend(_hb_seq("A1", t0, t0 + 100_000, MachineState.PRODUCING, seq_start=100))
    events.extend(_hb_seq("A2", t0, t0 + 100_000, MachineState.PRODUCING, seq_start=100))

    for i in range(48):
        events.append(
            CycleCompleteEvent(
                machine_id="A1",
                boot_id="b1",
                seq=500 + i,
                ts=t0 + 1000 * (i + 1),
                data_source=DataSource.SIMULATED,
                detector_version="t",
                payload=CycleCompletePayload(
                    unit_id=f"U-{i + 1}",
                    started_ts=t0 + 1000 * i,
                    ended_ts=t0 + 1000 * (i + 1),
                    cycle_ms=1000.0,
                    ideal_ms=1000.0,
                ),
            )
        )

    for j in range(25):
        end_ts = t0 + 20_000 + 2000 * (j + 1)
        uid = f"U-{j + 1}"
        events.append(
            CycleCompleteEvent(
                machine_id="A2",
                boot_id="b2",
                seq=500 + j,
                ts=end_ts,
                data_source=DataSource.SIMULATED,
                detector_version="t",
                payload=CycleCompletePayload(
                    unit_id=uid,
                    started_ts=end_ts - 2000,
                    ended_ts=end_ts,
                    cycle_ms=2000.0,
                    ideal_ms=2000.0,
                ),
            )
        )
        events.append(
            InspectionEvent(
                machine_id="A2",
                boot_id="b2",
                seq=700 + j,
                ts=end_ts,
                data_source=DataSource.SIMULATED,
                detector_version="t",
                payload=InspectionPayload(
                    unit_id=uid,
                    verdict=InspectionVerdict.DEFECT if j < 5 else InspectionVerdict.OK,
                    score=0.9 if j < 5 else 0.1,
                    image_ref=None,
                ),
            )
        )

    for ev in events:
        ingest.ingest_event(ev, flush=True)

    metrics = ingest.get_metrics(as_of_ts=t0 + 100_000)
    m_a1 = metrics.shift.machines[0]
    m_a2 = metrics.shift.machines[1]

    assert m_a1.planned_time_ms == 80_000
    assert m_a1.losses.planned_break_ms == 20_000
    assert m_a1.losses.producing_ms == 60_000
    assert m_a1.losses.down_ms == 10_000
    assert m_a1.losses.blocked_ms == 10_000
    assert m_a1.availability == pytest.approx(0.75, abs=1e-6)
    assert m_a1.performance == pytest.approx(0.80, abs=1e-6)
    assert m_a1.quality == pytest.approx(1.0, abs=1e-6)
    assert m_a1.oee == pytest.approx(0.60, abs=1e-6)

    assert m_a2.losses.starved_ms == 20_000
    assert m_a2.losses.producing_ms == 60_000
    assert m_a2.availability == pytest.approx(0.75, abs=1e-6)
    assert m_a2.performance == pytest.approx(50_000 / 60_000, abs=1e-5)
    assert m_a2.quality == pytest.approx(0.80, abs=1e-6)
    assert m_a2.oee == pytest.approx(0.50, abs=1e-5)

    # Line throughput = 20 good units leaving final station A2 over 80 s planned time = 900.0/hr.
    assert metrics.shift.good_units_out == 20
    assert metrics.shift.line_throughput_per_hour == pytest.approx(900.0, abs=1e-3)
    log.close()


def test_buffer_level_formula_and_fifo_inferred_unit_visits(tmp_path: Path) -> None:
    cfg = _make_2m_config()
    cfg = cfg.model_copy(update={"planned_breaks": []})
    log = SqliteEventLog(tmp_path / "fifo.db")
    ingest = CoreIngestService(line_config=cfg, event_log=log, lateness_window_ms=0)

    t0 = 2_000_000
    # AB1 has initial_level=1, capacity=5.
    # A1 completes 3 cycles with unit_id=None -> AB1 gets U-INF-..., level = 1 + 3 - 0 = 4.
    # A2 completes 2 cycles with unit_id=None -> pops initial AB1 token + first A1 inferred token -> level = 1 + 3 - 2 = 2.
    for i in range(3):
        ingest.ingest_event(
            CycleCompleteEvent(
                machine_id="A1",
                boot_id="b1",
                seq=i + 1,
                ts=t0 + 1000 * (i + 1),
                data_source=DataSource.SIMULATED,
                detector_version="t",
                payload=CycleCompletePayload(
                    unit_id=None,
                    started_ts=t0 + 1000 * i,
                    ended_ts=t0 + 1000 * (i + 1),
                    cycle_ms=1000.0,
                    ideal_ms=1000.0,
                ),
            ),
            flush=True,
        )
    for j in range(2):
        ingest.ingest_event(
            CycleCompleteEvent(
                machine_id="A2",
                boot_id="b2",
                seq=j + 1,
                ts=t0 + 4000 + 2000 * j,
                data_source=DataSource.SIMULATED,
                detector_version="t",
                payload=CycleCompletePayload(
                    unit_id=None,
                    started_ts=t0 + 2000 + 2000 * j,
                    ended_ts=t0 + 4000 + 2000 * j,
                    cycle_ms=2000.0,
                    ideal_ms=2000.0,
                ),
            ),
            flush=True,
        )

    state = ingest.get_state(as_of_ts=t0 + 6000)
    assert state.buffers[0].level == 2
    assert state.buffers[0].fill_ratio == pytest.approx(0.4)

    visits = log.query_unit_visits()
    assert len(visits) == 5
    assert all(v.inferred is True for v in visits)
    a1_visits = [v for v in visits if v.machine_id == "A1"]
    a2_visits = [v for v in visits if v.machine_id == "A2"]
    # Second A2 visit must match the first A1 inferred unit (after popping AB1's 1 initial unit).
    assert a2_visits[0].unit_id == "U-INF-INIT-AB1-01"
    assert a2_visits[1].unit_id == a1_visits[0].unit_id
    log.close()


def test_bottleneck_method_a_method_b_unknown_and_30s_persistence(tmp_path: Path) -> None:
    cfg = _make_2m_config()
    cfg = cfg.model_copy(update={"planned_breaks": []})
    log = SqliteEventLog(tmp_path / "bn.db")
    ingest = CoreIngestService(line_config=cfg, event_log=log, lateness_window_ms=0)

    t0 = 3_000_000
    # 0..40s: A2 active continuously (PRODUCING), A1 BLOCKED for 20s (0..20s), then PRODUCING (20..40s).
    # Both Method A and Method B must pick A2.
    # 40..60s (only 20 s < 30 s): A2 STARVED, A1 PRODUCING -> reported stays A2 (30 s persistence!).
    # 60..80s (total 40 s >= 30 s): A1 continues active while A2 starved -> reported flips to A1!
    evs: list[LineEvent] = [
        StateChangeEvent(
            machine_id="A1",
            boot_id="b1",
            seq=1,
            ts=t0,
            data_source=DataSource.SIMULATED,
            detector_version="t",
            payload=StateChangePayload(
                from_state=MachineState.UNKNOWN, to=MachineState.BLOCKED, reason_code="b"
            ),
        ),
        StateChangeEvent(
            machine_id="A1",
            boot_id="b1",
            seq=2,
            ts=t0 + 20_000,
            data_source=DataSource.SIMULATED,
            detector_version="t",
            payload=StateChangePayload(
                from_state=MachineState.BLOCKED, to=MachineState.PRODUCING, reason_code="p"
            ),
        ),
        StateChangeEvent(
            machine_id="A2",
            boot_id="b2",
            seq=1,
            ts=t0,
            data_source=DataSource.SIMULATED,
            detector_version="t",
            payload=StateChangePayload(
                from_state=MachineState.UNKNOWN, to=MachineState.PRODUCING, reason_code="p"
            ),
        ),
        StateChangeEvent(
            machine_id="A2",
            boot_id="b2",
            seq=2,
            ts=t0 + 40_000,
            data_source=DataSource.SIMULATED,
            detector_version="t",
            payload=StateChangePayload(
                from_state=MachineState.PRODUCING, to=MachineState.STARVED, reason_code="s"
            ),
        ),
    ]
    evs.extend(_hb_seq("A1", t0, t0 + 140_000, MachineState.PRODUCING, seq_start=100))
    evs.extend(_hb_seq("A2", t0, t0 + 140_000, MachineState.STARVED, seq_start=100))
    for ev in evs:
        ingest.ingest_event(ev, flush=True)

    bn_40 = ingest.get_bottleneck(as_of_ts=t0 + 40_000)
    assert bn_40.status == BottleneckStatus.VERDICT
    assert bn_40.method_a.bottleneck_machine_id == "A2"
    assert bn_40.method_b.bottleneck_machine_id == "A2"
    assert bn_40.agreement is True
    assert bn_40.reported_bottleneck_machine_id == "A2"

    # At t0 + 100s: rolling window `[0, 100s]` has A1 active 80s vs A2 40s,
    # while A1 has been Method A winner starting around t0+85s (<30s yet at 105s) -> check persistence!
    bn_105 = ingest.get_bottleneck(as_of_ts=t0 + 105_000)
    assert bn_105.method_a.bottleneck_machine_id == "A1"
    assert bn_105.reported_bottleneck_machine_id == "A2"
    assert bn_105.pending_candidate_machine_id == "A1"

    bn_135 = ingest.get_bottleneck(as_of_ts=t0 + 135_000)
    assert bn_135.reported_bottleneck_machine_id == "A1"

    # No blocking or starvation -> Method B returns no_verdict.
    # Also test 3 missed heartbeats (> 3000 ms) sets UNKNOWN and yields no_verdict!
    bn_unknown = ingest.get_bottleneck(as_of_ts=t0 + 145_000)
    assert bn_unknown.status == BottleneckStatus.NO_VERDICT
    assert bn_unknown.method_a.status == BottleneckStatus.NO_VERDICT
    assert bn_unknown.method_b.status == BottleneckStatus.NO_VERDICT

    state_unknown = ingest.get_state(as_of_ts=t0 + 145_000)
    assert all(m.state == MachineState.UNKNOWN and m.stale for m in state_unknown.machines)
    log.close()


def test_lateness_dedup_clock_skew_and_snapshot_replay_equals_live(tmp_path: Path) -> None:
    line_cfg = load_line_config(LINE_YAML)
    line_cfg = line_cfg.model_copy(
        update={"core": line_cfg.core.model_copy(update={"snapshot_interval_events": 40})}
    )
    scenario = load_scenario_config(ROOT_DIR / "scenarios" / "s4_m5_jam_blocking.yaml")
    sim = PlantSimulator(line_cfg, scenario)

    all_events: list[LineEvent] = []
    agents: dict[str, EdgeAgent] = {}
    outboxes: list[SqliteOutbox] = []
    for m_cfg in line_cfg.ordered_machines():
        ob = SqliteOutbox(tmp_path / f"ob_{m_cfg.id}.db")
        outboxes.append(ob)
        agents[m_cfg.id] = EdgeAgent(
            machine_id=m_cfg.id,
            line_config=line_cfg,
            outbox=ob,
            boot_id=f"boot-{m_cfg.id}",
        )
    try:
        for _, samples in sim.iter_ticks():
            for sample in samples:
                all_events.extend(agents[sample.machine_id].process_sample(sample))
    finally:
        for ob in outboxes:
            ob.close()

    # Keep first 120 s (~650 events), shuffle out-of-order within +/- 5 s, duplicate 20 events,
    # and hold back an early outage slice `[40s..55s]` to arrive AFTER `[55s..120s]` is applied!
    subset = [e for e in all_events if e.ts <= sim.start_ts + 120_000]
    early_outage = [e for e in subset if (sim.start_ts + 40_000) <= e.ts < (sim.start_ts + 55_000)]
    main_stream = [e for e in subset if e not in early_outage]
    rng = random.Random(123)
    rng.shuffle(main_stream)
    duplicates = main_stream[:20]

    log = SqliteEventLog(tmp_path / "core_replay.db")
    ingest = CoreIngestService(line_config=line_cfg, event_log=log, lateness_window_ms=2000)

    for ev in main_stream + duplicates:
        ingest.ingest_event(ev)
    ingest.flush()

    # Now inject the post-outage older events (simulating outage recovery well past 2 s lateness!).
    saw_recompute = False
    for ev in early_outage:
        res = ingest.ingest_event(ev, flush=True)
        if res.recomputed_from_snapshot:
            saw_recompute = True
    assert saw_recompute

    eval_ts = sim.start_ts + 120_000
    live_state = ingest.get_state(as_of_ts=eval_ts)
    live_metrics = ingest.get_metrics(as_of_ts=eval_ts)
    live_bn = ingest.get_bottleneck(as_of_ts=eval_ts)

    replayed_state, replayed_metrics, replayed_bn = ingest.replay_from_log(as_of_ts=eval_ts)
    assert live_state == replayed_state
    assert live_metrics == replayed_metrics
    assert live_bn == replayed_bn
    assert live_state.total_events_applied == len(subset)

    # Clock skew > 500 ms flagged on live heartbeat with outbox_depth == 0.
    skew_hb = HeartbeatEvent(
        machine_id="M1",
        boot_id="boot-skew",
        seq=1,
        ts=eval_ts + 10_000,
        data_source=DataSource.SIMULATED,
        detector_version="t",
        payload=HeartbeatPayload(state=MachineState.PRODUCING, outbox_depth=0),
    )
    ingest.ingest_event(skew_hb, ingest_ts=eval_ts + 9_200, flush=True)
    skewed_state = ingest.get_state(as_of_ts=eval_ts + 10_000)
    assert skewed_state.clock_skew_alerts
    assert skewed_state.clock_skew_alerts[-1].skew_ms == 800
    log.close()


def test_core_fastapi_endpoints(tmp_path: Path) -> None:
    line_cfg = load_line_config(LINE_YAML)
    app = create_app(
        line_config=line_cfg,
        db_path=tmp_path / "api_core.db",
        lateness_window_ms=0,
    )
    with TestClient(app) as client:
        r_health = client.get("/health")
        assert r_health.status_code == 200
        assert r_health.json()["events_logged"] == 0

        t0 = 1_767_225_600_000
        hb = {
            "schema_version": "2.0.0",
            "machine_id": "M1",
            "boot_id": "b1",
            "seq": 1,
            "ts": t0,
            "type": "heartbeat",
            "payload": {"state": "PRODUCING", "outbox_depth": 0},
            "data_source": "simulated",
            "detector_version": "edge-v2.0.0",
        }
        r_post = client.post(
            f"/events?flush=true&ingest_ts={t0}",
            json=hb,
        )
        assert r_post.status_code == 200
        assert r_post.json()["accepted"] is True
        assert r_post.json()["duplicate"] is False

        # Duplicate event_id must be ignored cleanly.
        r_dup = client.post(f"/events?flush=true&ingest_ts={t0}", json=hb)
        assert r_dup.status_code == 200
        assert r_dup.json()["duplicate"] is True

        r_state = client.get(f"/state?as_of_ts={t0}")
        assert r_state.status_code == 200
        assert r_state.json()["machines"][0]["state"] == "PRODUCING"

        r_metrics = client.get(f"/metrics?as_of_ts={t0 + 1000}")
        assert r_metrics.status_code == 200
        m2_metrics = next(
            m for m in r_metrics.json()["shift"]["machines"] if m["machine_id"] == "M2"
        )
        assert m2_metrics["unknown_data_present"] is True
        assert m2_metrics["availability"] is None
        assert m2_metrics["oee"] is None

        r_bn = client.get(f"/bottleneck?as_of_ts={t0 + 1000}")
        assert r_bn.status_code == 200
        assert r_bn.json()["status"] == "no_verdict"
