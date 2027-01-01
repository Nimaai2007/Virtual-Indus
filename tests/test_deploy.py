"""Tests for Render/Vercel deployment setup, security, retention pruning, and supervisor helpers."""

from __future__ import annotations

import asyncio
import threading
import tomllib
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from contracts import (
    CycleCompleteEvent,
    CycleCompletePayload,
    DataSource,
    HeartbeatEvent,
    HeartbeatPayload,
    IncidentRecord,
    IncidentStatus,
    IncidentTrigger,
    InspectionEvent,
    InspectionPayload,
    InspectionVerdict,
    MachineState,
    StateChangeEvent,
    StateChangePayload,
    load_line_config,
    load_scenario_config,
)
from core import (
    CoreIngestService,
    SqliteEventLog,
    TwinState,
    compute_bottleneck_response,
    compute_metrics_response,
    create_app,
)
from core import app as core_app_module
from deploy import sim as deploy_sim
from deploy import start as deploy_start
from edge import EdgeAgent, SqliteOutbox
from plant import PlantSimulator
from plant.telemetry import PlantTelemetrySample
from reasoner import ReasonerAuditStore, create_reasoner_app

ROOT_DIR = Path(__file__).resolve().parent.parent
LINE_YAML = ROOT_DIR / "config" / "line.yaml"


def test_requirements_render_matches_pyproject_runtime_dependencies() -> None:
    pyproject = tomllib.loads((ROOT_DIR / "pyproject.toml").read_text(encoding="utf-8"))
    expected = sorted(str(dep) for dep in pyproject["project"]["dependencies"])
    actual_lines = [
        line.strip()
        for line in (ROOT_DIR / "requirements-render.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert sorted(actual_lines) == expected


def test_core_main_reads_cors_origins_and_keeps_localhost_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: list[list[str] | None] = []

    def fake_create_app(**kwargs: Any) -> Any:
        captured.append(kwargs.get("cors_origins"))
        return object()

    monkeypatch.setattr(core_app_module, "create_app", fake_create_app)
    monkeypatch.setattr("uvicorn.run", lambda *a, **kw: None)

    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    assert core_app_module.main(["--db-path", str(tmp_path / "a.db")]) == 0
    assert captured[-1] is None

    monkeypatch.setenv("CORS_ORIGINS", "https://vi.vercel.app/, https://preview.vercel.app ")
    assert core_app_module.main(["--db-path", str(tmp_path / "b.db")]) == 0
    assert captured[-1] == ["https://vi.vercel.app", "https://preview.vercel.app"]


def test_admin_token_protection_and_ask_rate_limit(tmp_path: Path) -> None:
    cfg = load_line_config(LINE_YAML)
    app = create_app(
        line_config=cfg,
        db_path=tmp_path / "sec.db",
        lateness_window_ms=0,
        admin_token="top-secret-token",
    )
    event_log: SqliteEventLog = app.state.event_log
    event_log.upsert_incident(
        IncidentRecord(
            incident_id="INC-SEC-1",
            trigger=IncidentTrigger.MACHINE_DOWN,
            status=IncidentStatus.OPEN,
            opened_ts=1_000_000,
            updated_ts=1_000_000,
            affected_machine_id="M5",
            title="M5 jam",
            summary="M5 entered DOWN state.",
            llm_status="pending",
        )
    )
    hb = {
        "schema_version": "2.0.0",
        "machine_id": "M1",
        "boot_id": "b1",
        "seq": 1,
        "ts": 1_000_000,
        "type": "heartbeat",
        "payload": {"state": "PRODUCING", "outbox_depth": 0},
        "data_source": "simulated",
        "detector_version": "edge-v2.0.0",
    }

    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert client.post("/events?flush=true", json=hb).status_code == 401
        assert (
            client.post(
                "/events?flush=true", json=hb, headers={"X-Admin-Token": "wrong"}
            ).status_code
            == 401
        )
        assert (
            client.post(
                "/events?flush=true",
                json=hb,
                headers={"X-Admin-Token": "top-secret-token"},
            ).status_code
            == 200
        )

        assert client.post("/flush").status_code == 401
        assert (
            client.post("/flush", headers={"X-Admin-Token": "top-secret-token"}).status_code == 200
        )

        exp_body = {"llm_status": "offline", "llm_explanation": None}
        assert client.post("/incidents/INC-SEC-1/explanation", json=exp_body).status_code == 401
        assert (
            client.post(
                "/incidents/INC-SEC-1/explanation",
                json=exp_body,
                headers={"X-Admin-Token": "top-secret-token"},
            ).status_code
            == 200
        )

        for _ in range(10):
            assert client.post("/ask", json={"question": "Status?"}).status_code == 200
        r_limited = client.post("/ask", json={"question": "Status?"})
        assert r_limited.status_code == 429


def test_reasoner_sends_admin_token_to_core_explanation_endpoint(tmp_path: Path) -> None:
    cfg = load_line_config(LINE_YAML)
    core_app = create_app(
        line_config=cfg,
        db_path=tmp_path / "core_auth.db",
        lateness_window_ms=0,
        admin_token="shared-secret",
    )
    event_log: SqliteEventLog = core_app.state.event_log
    event_log.upsert_incident(
        IncidentRecord(
            incident_id="INC-AUTH-1",
            trigger=IncidentTrigger.MACHINE_DOWN,
            status=IncidentStatus.OPEN,
            opened_ts=1_000_000,
            updated_ts=1_000_000,
            affected_machine_id="M5",
            title="M5 jam",
            summary="M5 entered DOWN state.",
            llm_status="pending",
        )
    )

    reasoner_app = create_reasoner_app(
        core_url="http://core.local",
        provider=None,
        audit_db_path=tmp_path / "reasoner_auth.db",
        poll_interval_s=None,
        admin_token="shared-secret",
    )

    with TestClient(core_app) as core_client, TestClient(reasoner_app) as r_client:
        inc_json = core_client.get("/incidents/INC-AUTH-1").json()["incident"]
        explained = r_client.post("/explain/INC-AUTH-1", json=inc_json)
        assert explained.status_code == 200
        payload = explained.json()

        # Confirm posting with the token succeeds and without fails.
        bad = core_client.post(
            "/incidents/INC-AUTH-1/explanation",
            json={"llm_status": payload["status"], "llm_explanation": payload["output"]},
        )
        assert bad.status_code == 401
        good = core_client.post(
            "/incidents/INC-AUTH-1/explanation",
            json={"llm_status": payload["status"], "llm_explanation": payload["output"]},
            headers={"X-Admin-Token": "shared-secret"},
        )
        assert good.status_code == 200
        assert good.json()["incident"]["llm_status"] == "offline"


def test_reasoner_poller_includes_x_admin_token_header(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen_headers: list[dict[str, str]] = []
    inc_payload = IncidentRecord(
        incident_id="INC-POLL-1",
        trigger=IncidentTrigger.MACHINE_DOWN,
        status=IncidentStatus.OPEN,
        opened_ts=1_000_000,
        updated_ts=1_000_000,
        affected_machine_id="M5",
        title="M5 jam",
        summary="M5 entered DOWN state.",
        llm_status="pending",
    ).model_dump(mode="json")

    class _FakeAsyncClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            del args, kwargs

        async def __aenter__(self) -> _FakeAsyncClient:
            return self

        async def __aexit__(self, *args: Any) -> None:
            del args

        async def get(self, url: str) -> httpx.Response:
            return httpx.Response(
                200,
                json={"incidents": [inc_payload]},
                request=httpx.Request("GET", url),
            )

        async def post(
            self,
            url: str,
            *,
            json: dict[str, Any],
            headers: dict[str, str] | None = None,
        ) -> httpx.Response:
            del json
            seen_headers.append(dict(headers or {}))
            return httpx.Response(200, json={}, request=httpx.Request("POST", url))

    monkeypatch.setattr("reasoner.app.httpx.AsyncClient", _FakeAsyncClient)

    async def _exercise() -> None:
        app = create_reasoner_app(
            core_url="http://127.0.0.1:8000",
            provider=None,
            audit_db_path=tmp_path / "poll_auth.db",
            poll_interval_s=0.05,
            admin_token="poller-secret",
        )
        async with app.router.lifespan_context(app):
            for _ in range(20):
                if seen_headers:
                    break
                await asyncio.sleep(0.02)

    asyncio.run(_exercise())
    assert seen_headers
    assert seen_headers[0].get("X-Admin-Token") == "poller-secret"


def test_twin_compaction_preserves_exact_shift_and_rolling_metrics(tmp_path: Path) -> None:
    cfg = load_line_config(LINE_YAML)
    sc = load_scenario_config(ROOT_DIR / "scenarios" / "s2_m2_pressure_defect.yaml")
    sim = PlantSimulator(cfg, sc)

    obs = [SqliteOutbox(tmp_path / f"ob_{m.id}.db") for m in cfg.ordered_machines()]
    agents = {
        m.id: EdgeAgent(
            machine_id=m.id,
            line_config=cfg,
            outbox=ob,
            boot_id=f"boot-{m.id}",
            enable_iforest=False,
        )
        for m, ob in zip(cfg.ordered_machines(), obs, strict=True)
    }

    twin_full = TwinState(cfg, retention_ms=0)
    twin_compacted = TwinState(cfg, retention_ms=360_000)

    # Stream two consecutive scenario iterations (840 s > 360 s retention) so compaction runs.
    try:
        for run_idx in range(2):
            run_sim = PlantSimulator(
                cfg,
                sc,
                start_ts=sim.start_ts + run_idx * (sc.duration_s * 1000 + sc.tick_ms),
            )
            for _, samples in run_sim.iter_ticks():
                for sample in samples:
                    for ev in agents[sample.machine_id].process_sample(sample):
                        twin_full.apply(ev)
                        twin_compacted.apply(ev)
    finally:
        for ob in obs:
            ob.close()

    assert twin_compacted.compacted_before_ts is not None
    assert len(twin_compacted.machines["M1"].heartbeat_timestamps) < len(
        twin_full.machines["M1"].heartbeat_timestamps
    )
    assert len(twin_compacted.machines["M1"].cycles) < len(twin_full.machines["M1"].cycles)

    # Snapshot round-trip must preserve archived compaction state cleanly.
    restored = TwinState.from_snapshot_dict(cfg, twin_compacted.to_snapshot_dict())

    eval_ts = twin_full.last_event_ts
    assert eval_ts is not None
    m_full = compute_metrics_response(twin_full, cfg, as_of_ts=eval_ts)
    m_comp = compute_metrics_response(twin_compacted, cfg, as_of_ts=eval_ts)
    m_restored = compute_metrics_response(restored, cfg, as_of_ts=eval_ts)
    assert m_comp == m_full
    assert m_restored == m_full

    bn_full = compute_bottleneck_response(twin_full, cfg, as_of_ts=eval_ts)
    bn_comp = compute_bottleneck_response(twin_compacted, cfg, as_of_ts=eval_ts)
    assert bn_comp.reported_bottleneck_machine_id == bn_full.reported_bottleneck_machine_id
    assert bn_comp.method_a == bn_full.method_a
    assert bn_comp.method_b == bn_full.method_b


def test_restart_safe_sqlite_pruning_and_snapshot_startup_replay(tmp_path: Path) -> None:
    cfg = load_line_config(LINE_YAML).model_copy(
        update={
            "core": load_line_config(LINE_YAML).core.model_copy(
                update={"snapshot_interval_events": 50}
            )
        }
    )
    db_path = tmp_path / "pruned_core.db"
    log = SqliteEventLog(db_path)
    ingest = CoreIngestService(line_config=cfg, event_log=log, lateness_window_ms=0)

    t0 = 10_000_000
    m4_seq = 0
    for seq in range(1, 351):
        ts = t0 + seq * 1000
        ingest.ingest_event(
            HeartbeatEvent(
                machine_id="M1",
                boot_id="prune-boot",
                seq=seq,
                ts=ts,
                data_source=DataSource.SIMULATED,
                detector_version="t",
                payload=HeartbeatPayload(state=MachineState.PRODUCING, outbox_depth=0),
            ),
            flush=True,
        )
        if seq % 10 == 0:
            m4_seq += 1
            ingest.ingest_event(
                CycleCompleteEvent(
                    machine_id="M4",
                    boot_id="prune-boot",
                    seq=m4_seq,
                    ts=ts,
                    data_source=DataSource.SIMULATED,
                    detector_version="t",
                    payload=CycleCompletePayload(
                        unit_id=f"U-{seq}",
                        started_ts=ts - 1000,
                        ended_ts=ts,
                        cycle_ms=1000.0,
                        ideal_ms=3800.0,
                    ),
                ),
                flush=True,
            )
            m4_seq += 1
            ingest.ingest_event(
                InspectionEvent(
                    machine_id="M4",
                    boot_id="prune-boot",
                    seq=m4_seq,
                    ts=ts,
                    data_source=DataSource.SIMULATED,
                    detector_version="t",
                    payload=InspectionPayload(
                        unit_id=f"U-{seq}",
                        verdict=InspectionVerdict.OK,
                        score=0.1,
                    ),
                ),
                flush=True,
            )

    # Seed resolved & open incidents plus rejected messages to confirm retention bounds.
    for idx in range(5):
        log.upsert_incident(
            IncidentRecord(
                incident_id=f"INC-RES-{idx}",
                trigger=IncidentTrigger.MACHINE_DOWN,
                status=IncidentStatus.RESOLVED,
                opened_ts=t0 + idx,
                updated_ts=t0 + idx,
                affected_machine_id="M5",
                title="Resolved jam",
                summary="Resolved",
            )
        )
    log.upsert_incident(
        IncidentRecord(
            incident_id="INC-OPEN-1",
            trigger=IncidentTrigger.MACHINE_DOWN,
            status=IncidentStatus.OPEN,
            opened_ts=t0 + 999,
            updated_ts=t0 + 999,
            affected_machine_id="M5",
            title="Open jam",
            summary="Open",
        )
    )
    for idx in range(10):
        log.record_rejected_message(f"bad-{idx}".encode(), "err")

    pruned = log.prune_old_records(
        max_events=120,
        keep_events=80,
        keep_resolved_incidents=2,
        max_rejected=3,
    )
    assert pruned > 0
    assert log.count_events() <= 350
    assert log.sequence_gaps() == []
    assert len(log.list_rejected_messages()) == 3
    remaining_incs = log.list_incidents()
    assert any(i.incident_id == "INC-OPEN-1" for i in remaining_incs)
    assert sum(1 for i in remaining_incs if i.status == IncidentStatus.RESOLVED) == 2

    # Inject a genuine sequence gap after pruning and verify it is still detected.
    ingest.ingest_event(
        HeartbeatEvent(
            machine_id="M1",
            boot_id="prune-boot",
            seq=353,
            ts=t0 + 353_000,
            data_source=DataSource.SIMULATED,
            detector_version="t",
            payload=HeartbeatPayload(state=MachineState.PRODUCING, outbox_depth=0),
        ),
        flush=True,
    )
    gaps = log.sequence_gaps()
    assert gaps == [
        {"machine_id": "M1", "boot_id": "prune-boot", "missing_from": 351, "missing_to": 352}
    ]

    pre_restart_metrics = ingest.get_metrics()
    pre_visit_count = len(log.query_unit_visits())
    log.close()

    # Restarting CoreIngestService must use snapshot + tail and not duplicate unit_visits.
    log2 = SqliteEventLog(db_path)
    ingest2 = CoreIngestService(line_config=cfg, event_log=log2, lateness_window_ms=0)
    assert ingest2.get_metrics() == pre_restart_metrics
    assert len(log2.query_unit_visits()) == pre_visit_count
    assert log2.sequence_gaps() == gaps
    log2.close()


def test_edge_and_reasoner_long_run_bounds(tmp_path: Path) -> None:
    cfg = load_line_config(LINE_YAML)
    ob = SqliteOutbox(tmp_path / "edge_bounds.db")
    agent = EdgeAgent(
        machine_id="M4",
        line_config=cfg,
        outbox=ob,
        enable_iforest=False,
    )
    try:
        for idx in range(40):
            agent.process_sample(
                PlantTelemetrySample(
                    machine_id="M4",
                    ts=1_000_000 + idx * 1000,
                    data_source="simulated",
                    sensors={"spindle_current_a": 12.0},
                    infeed_part_present=True,
                    outfeed_blocked=False,
                    machine_fault_active=False,
                    machine_setup_active=False,
                    current_unit_id=f"U-ORPHAN-{idx}",
                    current_unit_started_ts=1_000_000 + idx * 1000,
                )
            )
        # Advance > 600s and ensure stale orphaned inspection readings are evicted.
        agent.process_sample(
            PlantTelemetrySample(
                machine_id="M4",
                ts=2_000_000,
                data_source="simulated",
                sensors={"spindle_current_a": 12.0},
                infeed_part_present=True,
                outfeed_blocked=False,
                machine_fault_active=False,
                machine_setup_active=False,
                current_unit_id="U-CURRENT",
                current_unit_started_ts=2_000_000,
            )
        )
        assert len(agent._inspection_readings) == 1
    finally:
        ob.close()

    audit = ReasonerAuditStore(tmp_path / "audit_bounds.db")
    try:
        for i in range(55):
            audit.log_audit(
                incident_id=f"INC-{i}",
                question="q",
                cache_hit=False,
                status="offline",
                prompts=[],
                tool_calls=[],
                output=None,
                rejected_reasons=[],
                latency_ms=1.0,
            )
        assert len(audit.list_audits(limit=2000)) <= 1000
    finally:
        audit.close()


def test_deploy_sim_runs_all_machines_and_exits_nonzero_on_thread_death(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started_machines: list[str] = []
    plant_loops: list[bool] = []
    stop_event = threading.Event()

    def fake_edge(**kwargs: Any) -> None:
        mid = str(kwargs["machine_id"])
        started_machines.append(mid)
        evt: threading.Event = kwargs["stop_event"]
        evt.wait(5.0)

    def fake_plant(**kwargs: Any) -> None:
        plant_loops.append(bool(kwargs["loop"]))
        evt: threading.Event = kwargs["stop_event"]
        evt.wait(5.0)

    monkeypatch.setattr(deploy_sim, "run_edge_service", fake_edge)
    monkeypatch.setattr(deploy_sim, "run_plant_mqtt_service", fake_plant)

    def _stop_soon() -> None:
        threading.Event().wait(0.2)
        stop_event.set()

    stopper = threading.Thread(target=_stop_soon, daemon=True)
    stopper.start()
    rc_clean = deploy_sim.run_sim_threads(
        line_config_path=LINE_YAML,
        scenario_path=ROOT_DIR / "scenarios" / "s4_m5_jam_blocking.yaml",
        mqtt_host="127.0.0.1",
        mqtt_port=1883,
        outbox_dir=tmp_path / "sim_clean",
        loop=True,
        stop_event=stop_event,
        shutdown_flag=stop_event.is_set,
        startup_delay_s=0.05,
    )
    stopper.join(timeout=2.0)
    assert rc_clean == 0
    assert sorted(started_machines) == ["M1", "M2", "M3", "M4", "M5"]
    assert plant_loops == [True]

    # Now simulate one thread dying unexpectedly -> must exit non-zero!
    def crashing_edge(**kwargs: Any) -> None:
        if kwargs["machine_id"] == "M3":
            raise RuntimeError("boom")
        kwargs["stop_event"].wait(5.0)

    monkeypatch.setattr(deploy_sim, "run_edge_service", crashing_edge)
    crash_stop = threading.Event()
    rc_fail = deploy_sim.run_sim_threads(
        line_config_path=LINE_YAML,
        scenario_path=ROOT_DIR / "scenarios" / "s4_m5_jam_blocking.yaml",
        mqtt_host="127.0.0.1",
        mqtt_port=1883,
        outbox_dir=tmp_path / "sim_crash",
        loop=True,
        stop_event=crash_stop,
        shutdown_flag=lambda: False,
        startup_delay_s=0.05,
    )
    assert rc_fail == 1


def test_deploy_start_cleanup_and_mosquitto_config(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    stale_files = [
        data_dir / "core_twin.sqlite3",
        data_dir / "core_twin.sqlite3-wal",
        data_dir / "core_twin.sqlite3-shm",
        data_dir / "outbox_M1.sqlite3",
        data_dir / "keep.txt",
    ]
    for f in stale_files:
        f.write_text("x", encoding="utf-8")

    removed = deploy_start.cleanup_sqlite_files(data_dir)
    assert removed == 4
    assert not (data_dir / "core_twin.sqlite3").exists()
    assert not (data_dir / "core_twin.sqlite3-wal").exists()
    assert (data_dir / "keep.txt").exists()

    conf = deploy_start.write_mosquitto_config(data_dir / "mosquitto.conf")
    text = conf.read_text(encoding="utf-8")
    assert "listener 1883 127.0.0.1" in text
    assert "persistence false" in text
    assert "log_dest stdout" in text
    assert "connection_messages false" in text


def test_core_state_change_still_works_when_admin_token_unset(tmp_path: Path) -> None:
    cfg = load_line_config(LINE_YAML)
    app = create_app(line_config=cfg, db_path=tmp_path / "no_token.db", lateness_window_ms=0)
    with TestClient(app) as client:
        r = client.post(
            "/events?flush=true",
            json=StateChangeEvent(
                machine_id="M1",
                boot_id="b1",
                seq=1,
                ts=1_000,
                data_source=DataSource.SIMULATED,
                detector_version="t",
                payload=StateChangePayload(
                    from_state=MachineState.UNKNOWN,
                    to=MachineState.PRODUCING,
                    reason_code="init",
                ),
            ).model_dump(mode="json", by_alias=True),
        )
        assert r.status_code == 200
        assert client.post("/flush").status_code == 200


def test_with_run_prefix_matches_serialize_sample_unit_ids() -> None:
    import json

    from plant import service as plant_service

    cfg = load_line_config(LINE_YAML)
    sc = load_scenario_config(ROOT_DIR / "scenarios" / "s0_healthy.yaml")
    sample = next(
        s
        for _, samples in PlantSimulator(cfg, sc).iter_ticks()
        for s in samples
        if s.completed_cycles
    )
    prefixed = plant_service._with_run_prefix(sample, run_number=3)
    serialized = json.loads(plant_service._serialize_sample(sample, run_number=3))
    assert prefixed.current_unit_id == serialized["current_unit_id"]
    assert [c.unit_id for c in prefixed.completed_cycles] == [
        c["unit_id"] for c in serialized["completed_cycles"]
    ]
    assert [u.unit_id for u in prefixed.unit_starts] == [
        u["unit_id"] for u in serialized["unit_starts"]
    ]
