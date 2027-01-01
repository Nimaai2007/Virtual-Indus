"""Phase 4 tests: hand-computed OEE/bottleneck fixtures, lateness replay, and live==replay."""

from __future__ import annotations

import json
import random
import shutil
import socket
import subprocess
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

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
    UnitStartedEvent,
    UnitStartedPayload,
    load_line_config,
    load_scenario_config,
)
from core import CoreIngestService, SqliteEventLog, create_app
from core.twin import TwinState
from edge import EdgeAgent, SqliteOutbox
from plant import PlantSimulator, SerialLineDES
from plant.telemetry import TelemetryGenerator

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
    # The initial A2 input has the same ID used by DES for the initial buffer token.
    assert a2_visits[0].unit_id == "U-INIT-AB1-01"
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


def test_events_api_searches_old_events_with_machine_type_and_time_filters(
    tmp_path: Path,
) -> None:
    cfg = load_line_config(LINE_YAML)
    app = create_app(
        line_config=cfg,
        db_path=tmp_path / "filtered_events.db",
        lateness_window_ms=0,
    )
    with TestClient(app) as client:
        ingest: CoreIngestService = app.state.ingest
        t0 = 60_000_000
        for seq in range(1, 306):
            ingest.ingest_event(
                HeartbeatEvent(
                    machine_id="M1",
                    boot_id="event-search",
                    seq=seq,
                    ts=t0 + seq * 1000,
                    data_source=DataSource.SIMULATED,
                    detector_version="test",
                    payload=HeartbeatPayload(state=MachineState.PRODUCING, outbox_depth=0),
                ),
                flush=True,
            )
        response = client.get(
            "/events",
            params={
                "machine_id": "M1",
                "event_type": "heartbeat",
                "start_ts": t0 + 1000,
                "end_ts": t0 + 1000,
                "limit": 10,
            },
        )
        assert response.status_code == 200
        results = response.json()
        assert len(results) == 1
        assert results[0]["seq"] == 1


@pytest.mark.parametrize(
    "change",
    [
        {"machine_id": "M99", "cycle_time_scale": 0.9},
        {"buffer_id": "B99", "buffer_capacity_override": 3},
    ],
)
def test_what_if_rejects_unknown_targets_with_422(
    tmp_path: Path, change: dict[str, object]
) -> None:
    cfg = load_line_config(LINE_YAML)
    app = create_app(
        line_config=cfg,
        db_path=tmp_path / "unknown_whatif_target.db",
        lateness_window_ms=0,
    )
    with TestClient(app) as client:
        response = client.post(
            "/what-if",
            json={
                "horizon_minutes": 1.0,
                "replications": 1,
                "seed": 1,
                "changes": [change],
            },
        )
        assert response.status_code == 422


def test_unknown_machine_is_rejected_before_event_log_append(tmp_path: Path) -> None:
    line_cfg = load_line_config(LINE_YAML)
    log = SqliteEventLog(tmp_path / "unknown_machine.db")
    ingest = CoreIngestService(line_config=line_cfg, event_log=log, lateness_window_ms=0)
    event = HeartbeatEvent(
        machine_id="M99",
        boot_id="unknown-machine",
        seq=1,
        ts=1_000,
        data_source=DataSource.SIMULATED,
        detector_version="test",
        payload=HeartbeatPayload(state=MachineState.PRODUCING, outbox_depth=0),
    )

    with pytest.raises(ValueError, match="Unknown machine_id"):
        ingest.ingest_event(event, flush=True)

    assert log.count_events() == 0
    log.close()


def test_mqtt_subscriber_stores_malformed_messages_and_keeps_processing(
    tmp_path: Path,
) -> None:
    line_cfg = load_line_config(LINE_YAML)
    log = SqliteEventLog(tmp_path / "malformed_mqtt.db")
    ingest = CoreIngestService(line_config=line_cfg, event_log=log, lateness_window_ms=0)
    from core.ingest import MqttCoreSubscriber

    subscriber = MqttCoreSubscriber(ingest_service=ingest, host="localhost", flush_on_receive=True)

    class Message:
        payload = b"{not json"

    subscriber._on_message(None, None, Message())  # type: ignore[arg-type]
    valid = HeartbeatEvent(
        machine_id="M1",
        boot_id="mqtt-valid",
        seq=1,
        ts=2_000,
        data_source=DataSource.SIMULATED,
        detector_version="test",
        payload=HeartbeatPayload(state=MachineState.PRODUCING, outbox_depth=0),
    )

    class ValidMessage:
        payload = valid.model_dump_json(by_alias=True).encode()

    subscriber._on_message(None, None, ValidMessage())  # type: ignore[arg-type]

    assert log.count_events() == 1
    rejected = log.list_rejected_messages()
    assert len(rejected) == 1
    assert rejected[0]["payload"] == "{not json"
    log.close()


def test_health_degrades_when_mqtt_subscriber_is_disconnected(tmp_path: Path) -> None:
    line_cfg = load_line_config(LINE_YAML)
    app = create_app(
        line_config=line_cfg,
        db_path=tmp_path / "health_mqtt.db",
        mqtt_host="localhost",
    )
    with TestClient(app) as client:
        app.state.subscriber._connected = False
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json()["status"] == "degraded"


def test_health_degrades_when_mqtt_loop_thread_is_dead(tmp_path: Path) -> None:
    line_cfg = load_line_config(LINE_YAML)
    app = create_app(
        line_config=line_cfg,
        db_path=tmp_path / "health_thread.db",
        mqtt_host="localhost",
    )
    with TestClient(app) as client:
        app.state.subscriber._client._thread = None
        response = client.get("/health")
        assert response.json()["status"] == "degraded"


def test_sequence_gaps_are_reported_per_machine_boot(tmp_path: Path) -> None:
    line_cfg = load_line_config(LINE_YAML)
    log = SqliteEventLog(tmp_path / "sequence_gaps.db")
    ingest = CoreIngestService(line_config=line_cfg, event_log=log, lateness_window_ms=0)
    for seq in (1, 2, 5):
        ingest.ingest_event(
            HeartbeatEvent(
                machine_id="M1",
                boot_id="gap-boot",
                seq=seq,
                ts=seq * 1000,
                data_source=DataSource.SIMULATED,
                detector_version="test",
                payload=HeartbeatPayload(state=MachineState.PRODUCING, outbox_depth=0),
            ),
            flush=True,
        )

    assert log.sequence_gaps() == [
        {"machine_id": "M1", "boot_id": "gap-boot", "missing_from": 3, "missing_to": 4}
    ]
    log.close()
    app = create_app(line_config=line_cfg, db_path=tmp_path / "sequence_gaps.db")
    with TestClient(app) as client:
        health = client.get("/health").json()
        assert health["status"] == "degraded"
        assert health["sequence_gaps"] == [
            {
                "machine_id": "M1",
                "boot_id": "gap-boot",
                "missing_from": 3,
                "missing_to": 4,
            }
        ]


def test_mosquitto_queue_covers_a_shift() -> None:
    config_path = ROOT_DIR / "mosquitto" / "mosquitto.conf"
    assert "max_queued_messages 250000" in config_path.read_text(encoding="utf-8")


def test_five_minute_core_outage_survives_broker_restart(tmp_path: Path) -> None:
    docker = shutil.which("docker")
    if docker is None:
        pytest.skip("Docker is required for the real Mosquitto outage test")
    daemon = subprocess.run(
        [docker, "info"],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    if daemon.returncode != 0:
        pytest.skip("Docker daemon is unavailable")

    import paho.mqtt.client as mqtt
    from paho.mqtt.enums import CallbackAPIVersion

    from core.ingest import MqttCoreSubscriber, line_events_wildcard_topic

    container_name = f"vi-outage-{uuid.uuid4().hex[:10]}"
    config_path = ROOT_DIR / "mosquitto" / "mosquitto.conf"
    log = SqliteEventLog(tmp_path / "five_minute_outage.db")
    line_cfg = load_line_config(LINE_YAML)
    ingest = CoreIngestService(line_config=line_cfg, event_log=log, lateness_window_ms=0)
    subscriber = MqttCoreSubscriber(
        ingest_service=ingest,
        host="127.0.0.1",
        port=1883,
        client_id=container_name,
        flush_on_receive=True,
    )
    producer: mqtt.Client | None = None
    container_started = False
    with socket.socket() as port_probe:
        port_probe.bind(("127.0.0.1", 0))
        broker_port = int(port_probe.getsockname()[1])

    def wait_until(check: Callable[[], bool], timeout_s: float) -> bool:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if check():
                return True
            time.sleep(0.05)
        return False

    try:
        started = subprocess.run(
            [
                docker,
                "run",
                "--rm",
                "-d",
                "--name",
                container_name,
                "-p",
                f"127.0.0.1:{broker_port}:1883",
                "-v",
                f"{config_path}:/mosquitto/config/mosquitto.conf:ro",
                "eclipse-mosquitto:2.0.20",
            ],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert started.returncode == 0, started.stderr
        container_started = True
        assert wait_until(lambda: _tcp_port_open("127.0.0.1", broker_port), timeout_s=30)

        subscriber._port = broker_port
        subscriber.start()
        assert wait_until(lambda: subscriber.healthy, timeout_s=15)
        subscriber.stop()

        producer = mqtt.Client(
            callback_api_version=CallbackAPIVersion.VERSION2,
            client_id=f"{container_name}-publisher",
            protocol=mqtt.MQTTv311,
        )
        producer.connect("127.0.0.1", broker_port, keepalive=30)
        producer.loop_start()
        assert wait_until(producer.is_connected, timeout_s=10)

        message_count = 2101  # Seven events/second over a simulated five-minute outage.
        start_ts = 1_800_000_000_000
        topic = line_events_wildcard_topic(line_cfg.line_id).replace("/+/", "/M1/")
        for index in range(message_count):
            event = HeartbeatEvent(
                machine_id="M1",
                boot_id="five-minute-outage",
                seq=index + 1,
                ts=start_ts + (index * 300_000) // (message_count - 1),
                data_source=DataSource.SIMULATED,
                detector_version="test",
                payload=HeartbeatPayload(state=MachineState.PRODUCING, outbox_depth=0),
            )
            info = producer.publish(
                topic,
                payload=event.model_dump_json(by_alias=True),
                qos=1,
            )
            assert info.rc == mqtt.MQTT_ERR_SUCCESS
            info.wait_for_publish(timeout=10)
            assert info.is_published()

        restarted = subprocess.run(
            [docker, "restart", "-t", "10", container_name],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert restarted.returncode == 0, restarted.stderr
        assert wait_until(lambda: _tcp_port_open("127.0.0.1", broker_port), timeout_s=30)

        subscriber.start()
        assert wait_until(lambda: log.count_events() == message_count, timeout_s=60)
        assert log.sequence_gaps() == []
    finally:
        subscriber.stop()
        if producer is not None:
            producer.disconnect()
            producer.loop_stop()
        if container_started:
            subprocess.run(
                [docker, "rm", "-f", container_name],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
        log.close()


def _tcp_port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.25):
            return True
    except OSError:
        return False


def test_unit_started_event_decrements_buffer_before_cycle_completes(tmp_path: Path) -> None:
    cfg = _make_2m_config().model_copy(update={"planned_breaks": []})
    log = SqliteEventLog(tmp_path / "unit_started.db")
    ingest = CoreIngestService(line_config=cfg, event_log=log, lateness_window_ms=0)
    t0 = 5_000_000
    upstream_cycle = CycleCompleteEvent(
        machine_id="A1",
        boot_id="start-test",
        seq=1,
        ts=t0 + 1000,
        data_source=DataSource.SIMULATED,
        detector_version="test",
        payload=CycleCompletePayload(
            unit_id="U-1",
            started_ts=t0,
            ended_ts=t0 + 1000,
            cycle_ms=1000,
            ideal_ms=1000,
        ),
    )
    ingest.ingest_event(upstream_cycle, flush=True)
    assert ingest.get_state(as_of_ts=t0 + 1000).buffers[0].level == 2

    ingest.ingest_raw_json(
        json.dumps(
            {
                "machine_id": "A2",
                "boot_id": "start-test",
                "seq": 1,
                "ts": t0 + 1200,
                "type": "unit_started",
                "payload": {"unit_id": "U-1", "started_ts": t0 + 1200},
                "data_source": "simulated",
                "detector_version": "test",
            }
        ),
        flush=True,
    )
    started_state = ingest.get_state(as_of_ts=t0 + 1200)
    assert started_state.buffers[0].level == 1
    assert ingest._twin.machines["A2"].units_in_count == 1

    ingest.ingest_event(
        CycleCompleteEvent(
            machine_id="A2",
            boot_id="start-test",
            seq=2,
            ts=t0 + 3200,
            data_source=DataSource.SIMULATED,
            detector_version="test",
            payload=CycleCompletePayload(
                unit_id="U-1",
                started_ts=t0 + 1200,
                ended_ts=t0 + 3200,
                cycle_ms=2000,
                ideal_ms=2000,
            ),
        ),
        flush=True,
    )
    assert ingest.get_state(as_of_ts=t0 + 3200).buffers[0].level == 1
    assert ingest._twin.machines["A2"].units_in_count == 1
    log.close()


def test_impossible_buffer_level_is_marked_inconsistent(tmp_path: Path) -> None:
    cfg = _make_2m_config().model_copy(update={"planned_breaks": []})
    log = SqliteEventLog(tmp_path / "inconsistent_buffer.db")
    ingest = CoreIngestService(line_config=cfg, event_log=log, lateness_window_ms=0)
    t0 = 6_000_000
    for seq in range(1, cfg.buffers[0].capacity + 2):
        ingest.ingest_event(
            CycleCompleteEvent(
                machine_id="A1",
                boot_id="overfill",
                seq=seq,
                ts=t0 + seq * 1000,
                data_source=DataSource.SIMULATED,
                detector_version="test",
                payload=CycleCompletePayload(
                    unit_id=f"U-{seq}",
                    started_ts=t0 + (seq - 1) * 1000,
                    ended_ts=t0 + seq * 1000,
                    cycle_ms=1000,
                    ideal_ms=1000,
                ),
            ),
            flush=True,
        )

    buffer = ingest.get_state(as_of_ts=t0 + 10_000).buffers[0]
    assert buffer.level == buffer.capacity
    assert buffer.inconsistent is True
    log.close()


def test_twin_history_and_snapshot_rows_are_bounded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import core.twin as twin_module
    from core.twin import TwinState

    monkeypatch.setattr(twin_module, "_MAX_TWIN_HISTORY_RECORDS", 2)
    monkeypatch.setattr(twin_module, "_MAX_RECENT_EVENT_IDS", 2)
    cfg = load_line_config(LINE_YAML)
    twin = TwinState(cfg)
    for seq in range(1, 5):
        twin.apply(
            HeartbeatEvent(
                machine_id="M1",
                boot_id="bounded-history",
                seq=seq,
                ts=seq * 10_000,
                data_source=DataSource.SIMULATED,
                detector_version="test",
                payload=HeartbeatPayload(state=MachineState.PRODUCING, outbox_depth=0),
            )
        )
    assert len(twin.machines["M1"].heartbeat_timestamps) == 2
    assert len(twin.seen_event_ids) == 2

    log = SqliteEventLog(tmp_path / "bounded_snapshots.db")
    for seq in range(1, 12):
        log.save_snapshot(
            order_key=(seq, "M1", seq),
            events_applied=seq,
            state_payload={"checkpoint": seq},
        )
    count = log._conn.execute("SELECT COUNT(*) FROM twin_snapshots;").fetchone()[0]
    assert count == 10
    log.close()


def test_completed_part_waits_outside_a_full_buffer_until_downstream_start(
    tmp_path: Path,
) -> None:
    cfg = _make_2m_config().model_copy(
        update={
            "planned_breaks": [],
            "buffers": [
                _make_2m_config().buffers[0].model_copy(update={"capacity": 1, "initial_level": 1})
            ],
        }
    )
    log = SqliteEventLog(tmp_path / "held_output.db")
    ingest = CoreIngestService(line_config=cfg, event_log=log, lateness_window_ms=0)
    t0 = 6_000_000

    ingest.ingest_event(
        CycleCompleteEvent(
            machine_id="A1",
            boot_id="held-output",
            seq=1,
            ts=t0 + 1000,
            data_source=DataSource.SIMULATED,
            detector_version="test",
            payload=CycleCompletePayload(
                unit_id="U-2",
                started_ts=t0,
                ended_ts=t0 + 1000,
                cycle_ms=1000,
                ideal_ms=1000,
            ),
        ),
        flush=True,
    )

    full_buffer = ingest.get_state(as_of_ts=t0 + 1000).buffers[0]
    assert full_buffer.level == 1
    assert full_buffer.inconsistent is False
    assert ingest._twin.machines["A1"].units_out_count == 0
    restored_twin = TwinState.from_snapshot_dict(cfg, ingest._twin.to_snapshot_dict())
    assert list(restored_twin.machines["A1"].pending_output_units) == ["U-2"]

    ingest.ingest_event(
        UnitStartedEvent(
            machine_id="A2",
            boot_id="held-output",
            seq=1,
            ts=t0 + 1200,
            data_source=DataSource.SIMULATED,
            detector_version="test",
            payload=UnitStartedPayload(
                unit_id="U-INIT-AB1-01",
                started_ts=t0 + 1200,
            ),
        ),
        flush=True,
    )

    released_buffer = ingest.get_state(as_of_ts=t0 + 1200).buffers[0]
    assert released_buffer.level == 1
    assert released_buffer.inconsistent is False
    assert ingest._twin.machines["A1"].units_out_count == 1
    assert ingest._twin.machines["A2"].units_in_count == 1
    log.close()


def test_twin_buffer_levels_match_des_over_time(tmp_path: Path) -> None:
    cfg = _make_2m_config().model_copy(update={"planned_breaks": []})
    machines = [machine.model_copy() for machine in cfg.machines]
    machines[0] = machines[0].model_copy(
        update={"ideal_cycle_ms": 3200.0, "nominal_cycle_ms": 3200.0}
    )
    machines[1] = machines[1].model_copy(
        update={"ideal_cycle_ms": 1200.0, "nominal_cycle_ms": 1200.0}
    )
    cfg = cfg.model_copy(update={"machines": machines})

    t0 = 20_000_000
    des = SerialLineDES(cfg, start_ts=t0, seed=17)
    telemetry = TelemetryGenerator(cfg, start_ts=t0, seed=17)
    agents = {
        machine.id: EdgeAgent(
            machine_id=machine.id,
            line_config=cfg,
            outbox=SqliteOutbox(tmp_path / f"buffer_{machine.id}.db"),
            boot_id=f"buffer-{machine.id}",
            enable_iforest=False,
        )
        for machine in cfg.machines
    }
    log = SqliteEventLog(tmp_path / "des_twin_buffers.db")
    ingest = CoreIngestService(line_config=cfg, event_log=log, lateness_window_ms=0)

    for ts in range(t0, t0 + 30_001, 500):
        des.advance_to(ts)
        samples = telemetry.sample_tick(des, ts, des.drain_new_cycles())
        emitted = [
            event
            for sample in samples
            for event in agents[sample.machine_id].process_sample(sample)
        ]
        for event in sorted(emitted, key=lambda item: (item.ts, item.machine_id, item.seq)):
            ingest.ingest_event(event, flush=True)

        expected = {buf.config.id: len(buf.items) for buf in des.buffers}
        actual = {buf.buffer_id: buf.level for buf in ingest.get_state(as_of_ts=ts).buffers}
        assert actual == expected
        assert all(not buf.inconsistent for buf in ingest.get_state(as_of_ts=ts).buffers)

    for agent in agents.values():
        agent._outbox.close()
    log.close()


def test_missing_sensor_flag_survives_state_change_until_recovery_event(
    tmp_path: Path,
) -> None:
    cfg = load_line_config(LINE_YAML)
    log = SqliteEventLog(tmp_path / "sensor_recovery.db")
    ingest = CoreIngestService(line_config=cfg, event_log=log, lateness_window_ms=0)
    common = {
        "machine_id": "M1",
        "boot_id": "recovery-test",
        "data_source": "simulated",
        "detector_version": "test",
    }
    ingest.ingest_raw_json(
        json.dumps(
            {
                **common,
                "seq": 1,
                "ts": 1000,
                "type": "data_quality",
                "payload": {"signal": "motor_temp_c", "problem": "missing"},
            }
        ),
        flush=True,
    )
    ingest.ingest_event(
        StateChangeEvent(
            machine_id="M1",
            boot_id="recovery-test",
            seq=2,
            ts=2000,
            data_source=DataSource.SIMULATED,
            detector_version="test",
            payload=StateChangePayload(
                from_state=MachineState.UNKNOWN,
                to=MachineState.PRODUCING,
                reason_code="sample_returned",
            ),
        ),
        flush=True,
    )
    assert "motor_temp_c:missing" in ingest.get_state(as_of_ts=2000).machines[0].data_quality_issues

    ingest.ingest_raw_json(
        json.dumps(
            {
                **common,
                "seq": 3,
                "ts": 3000,
                "type": "data_quality",
                "payload": {"signal": "motor_temp_c", "problem": "recovered"},
            }
        ),
        flush=True,
    )
    assert ingest.get_state(as_of_ts=3000).machines[0].data_quality_issues == []
    log.close()


def test_uninspected_units_are_not_counted_as_good(tmp_path: Path) -> None:
    cfg = _make_2m_config().model_copy(update={"planned_breaks": []})
    log = SqliteEventLog(tmp_path / "uninspected.db")
    ingest = CoreIngestService(line_config=cfg, event_log=log, lateness_window_ms=0)
    t0 = 7_000_000
    ingest.ingest_event(
        CycleCompleteEvent(
            machine_id="A2",
            boot_id="uninspected",
            seq=1,
            ts=t0 + 2000,
            data_source=DataSource.SIMULATED,
            detector_version="test",
            payload=CycleCompletePayload(
                unit_id="U-1",
                started_ts=t0,
                ended_ts=t0 + 2000,
                cycle_ms=2000,
                ideal_ms=2000,
            ),
        ),
        flush=True,
    )

    metrics = ingest.get_metrics(as_of_ts=t0 + 3000).shift
    inspected_station = metrics.machines[1]
    assert inspected_station.good_count == 0
    assert inspected_station.uninspected_count == 1
    assert metrics.uninspected_units_out == 1
    log.close()


def test_method_a_ignores_startup_unknown_blips_and_treats_equal_activity_as_tie() -> None:
    from core.bottleneck import compute_method_a
    from core.twin import TwinState

    cfg = _make_2m_config()
    twin = TwinState(cfg)
    t0 = 8_000_000
    transitions = [
        ("A1", 100, MachineState.UNKNOWN, MachineState.STARVED),
        ("A2", 200, MachineState.UNKNOWN, MachineState.STARVED),
        ("A1", 1000, MachineState.STARVED, MachineState.PRODUCING),
        ("A2", 1000, MachineState.STARVED, MachineState.PRODUCING),
        ("A1", 5000, MachineState.PRODUCING, MachineState.DOWN),
        ("A2", 5000, MachineState.PRODUCING, MachineState.DOWN),
    ]
    seqs = {"A1": 0, "A2": 0}
    for machine_id, offset, previous, current in transitions:
        seqs[machine_id] += 1
        twin.apply(
            StateChangeEvent(
                machine_id=machine_id,
                boot_id="startup",
                seq=seqs[machine_id],
                ts=t0 + offset,
                data_source=DataSource.SIMULATED,
                detector_version="test",
                payload=StateChangePayload(
                    from_state=previous,
                    to=current,
                    reason_code="test",
                ),
            )
        )
    for machine_id, state in (("A1", MachineState.DOWN), ("A2", MachineState.DOWN)):
        twin.apply(
            HeartbeatEvent(
                machine_id=machine_id,
                boot_id="startup",
                seq=seqs[machine_id] + 1,
                ts=t0 + 30_000,
                data_source=DataSource.SIMULATED,
                detector_version="test",
                payload=HeartbeatPayload(state=state, outbox_depth=0),
            )
        )

    result = compute_method_a(
        twin,
        cfg,
        window_start_ts=t0,
        window_end_ts=t0 + 30_000,
        shift_origin_ts=t0,
    )
    assert result.status == BottleneckStatus.NO_VERDICT
    assert result.bottleneck_machine_id is None
    assert result.reason == "near_equal_active_periods"


def test_bottleneck_response_uses_method_b_when_method_a_is_tied(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import core.bottleneck as bottleneck
    from contracts import BottleneckMethodAResult, BottleneckMethodBResult
    from core.twin import TwinState

    cfg = _make_2m_config()
    twin = TwinState(cfg)
    twin.first_event_ts = 1_000
    twin.last_event_ts = 40_000
    monkeypatch.setattr(
        bottleneck,
        "compute_method_a",
        lambda *args, **kwargs: BottleneckMethodAResult(
            status=BottleneckStatus.NO_VERDICT,
            reason="near_equal_active_periods",
        ),
    )
    monkeypatch.setattr(
        bottleneck,
        "compute_method_b",
        lambda *args, **kwargs: BottleneckMethodBResult(
            status=BottleneckStatus.VERDICT,
            bottleneck_machine_id="A2",
        ),
    )

    response = bottleneck.compute_bottleneck_response(twin, cfg, as_of_ts=40_000)
    assert response.reported_bottleneck_machine_id == "A2"
    assert response.method_a.bottleneck_machine_id is None
    assert response.method_b.bottleneck_machine_id == "A2"


def test_bottleneck_persistence_reuses_exact_evaluation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import core.bottleneck as bottleneck
    from contracts import BottleneckMethodAResult, BottleneckMethodBResult
    from core.twin import TwinState

    cfg = _make_2m_config()
    twin = TwinState(cfg)
    twin.first_event_ts = 1_000
    twin.last_event_ts = 40_000
    calls = 0

    def method_a(*args: Any, **kwargs: Any) -> BottleneckMethodAResult:
        nonlocal calls
        calls += 1
        return BottleneckMethodAResult(
            status=BottleneckStatus.VERDICT,
            bottleneck_machine_id="A1",
        )

    monkeypatch.setattr(bottleneck, "compute_method_a", method_a)
    monkeypatch.setattr(
        bottleneck,
        "compute_method_b",
        lambda *args, **kwargs: BottleneckMethodBResult(status=BottleneckStatus.NO_VERDICT),
    )
    bottleneck.compute_bottleneck_response(twin, cfg, as_of_ts=40_000)
    first_call_count = calls
    bottleneck.compute_bottleneck_response(twin, cfg, as_of_ts=40_000)
    assert calls == first_call_count


def test_incident_builder_restores_ids_and_resolves_cleared_incidents(tmp_path: Path) -> None:
    from contracts import IncidentRecord, IncidentStatus, IncidentTrigger
    from core.incidents import IncidentBuilder
    from core.twin import TwinState

    cfg = load_line_config(LINE_YAML)
    log = SqliteEventLog(tmp_path / "incident_restore.db")
    log.upsert_incident(
        IncidentRecord(
            incident_id="INC-000042",
            trigger=IncidentTrigger.MACHINE_DOWN,
            status=IncidentStatus.OPEN,
            opened_ts=1000,
            updated_ts=1000,
            affected_machine_id="M1",
            title="M1 down",
            summary="M1 entered DOWN.",
            llm_status="offline",
        )
    )
    builder = IncidentBuilder(cfg)
    builder.restore(log)
    twin = TwinState(cfg)
    twin.apply(
        StateChangeEvent(
            machine_id="M1",
            boot_id="incident-restart",
            seq=1,
            ts=2000,
            data_source=DataSource.SIMULATED,
            detector_version="test",
            payload=StateChangePayload(
                from_state=MachineState.UNKNOWN,
                to=MachineState.PRODUCING,
                reason_code="recovered",
            ),
        )
    )
    builder.evaluate(twin, log, as_of_ts=2000)
    resolved = log.get_incident("INC-000042")
    assert resolved is not None
    assert resolved.status == IncidentStatus.RESOLVED

    twin.apply(
        StateChangeEvent(
            machine_id="M1",
            boot_id="incident-restart",
            seq=2,
            ts=3000,
            data_source=DataSource.SIMULATED,
            detector_version="test",
            payload=StateChangePayload(
                from_state=MachineState.PRODUCING,
                to=MachineState.DOWN,
                reason_code="down_again",
            ),
        )
    )
    new_incident = builder.evaluate(twin, log, as_of_ts=3000)
    assert any(incident.incident_id == "INC-000043" for incident in new_incident)
    resolved = log.get_incident("INC-000042")
    assert resolved is not None
    assert resolved.status == IncidentStatus.RESOLVED
    log.close()


def test_downstream_jam_groups_upstream_blockage_into_one_incident(tmp_path: Path) -> None:
    from contracts import IncidentTrigger

    cfg = load_line_config(LINE_YAML)
    log = SqliteEventLog(tmp_path / "grouped_jam.db")
    ingest = CoreIngestService(
        line_config=cfg,
        event_log=log,
        lateness_window_ms=0,
        auto_incidents=False,
    )
    t0 = 50_000_000
    seqs = {machine.id: 0 for machine in cfg.machines}

    def add_state(
        machine_id: str,
        ts: int,
        state: MachineState,
        previous: MachineState,
    ) -> None:
        seqs[machine_id] += 1
        ingest.ingest_event(
            StateChangeEvent(
                machine_id=machine_id,
                boot_id="jam",
                seq=seqs[machine_id],
                ts=ts,
                data_source=DataSource.SIMULATED,
                detector_version="test",
                payload=StateChangePayload(from_state=previous, to=state, reason_code="jam_test"),
            ),
            flush=True,
        )

    for machine in cfg.machines:
        add_state(machine.id, t0, MachineState.PRODUCING, MachineState.UNKNOWN)
        seqs[machine.id] += 1
        ingest.ingest_event(
            CycleCompleteEvent(
                machine_id=machine.id,
                boot_id="jam",
                seq=seqs[machine.id],
                ts=t0 + 10_000,
                data_source=DataSource.SIMULATED,
                detector_version="test",
                payload=CycleCompletePayload(
                    unit_id=f"JAM-{machine.id}",
                    started_ts=t0 + 6_000,
                    ended_ts=t0 + 10_000,
                    cycle_ms=4_000,
                    ideal_ms=machine.ideal_cycle_ms,
                ),
            ),
            flush=True,
        )
        seqs[machine.id] += 1
        ingest.ingest_event(
            HeartbeatEvent(
                machine_id=machine.id,
                boot_id="jam",
                seq=seqs[machine.id],
                ts=t0 + 20_000,
                data_source=DataSource.SIMULATED,
                detector_version="test",
                payload=HeartbeatPayload(state=MachineState.PRODUCING, outbox_depth=0),
            ),
            flush=True,
        )

    ingest.evaluate_incidents(as_of_ts=t0 + 20_000)
    for machine in cfg.machines[:-1]:
        add_state(machine.id, t0 + 21_000, MachineState.BLOCKED, MachineState.PRODUCING)
    add_state(cfg.machines[-1].id, t0 + 21_000, MachineState.DOWN, MachineState.PRODUCING)
    for machine in cfg.machines:
        seqs[machine.id] += 1
        status = MachineState.DOWN if machine.id == cfg.machines[-1].id else MachineState.BLOCKED
        ingest.ingest_event(
            HeartbeatEvent(
                machine_id=machine.id,
                boot_id="jam",
                seq=seqs[machine.id],
                ts=t0 + 40_000,
                data_source=DataSource.SIMULATED,
                detector_version="test",
                payload=HeartbeatPayload(state=status, outbox_depth=0),
            ),
            flush=True,
        )

    ingest.evaluate_incidents(as_of_ts=t0 + 40_000)
    incidents = log.list_incidents()
    assert len(incidents) == 1
    assert incidents[0].trigger == IncidentTrigger.MACHINE_DOWN
    assert all(machine.id in incidents[0].summary for machine in cfg.machines[:-1])
    log.close()
