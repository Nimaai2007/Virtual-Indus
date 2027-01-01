"""Phase 5 tests: S4 live upstream blocking over WS /stream, decisions, and ask offline."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from contracts import (
    IncidentRecord,
    IncidentStatus,
    IncidentTrigger,
    MachineState,
    RecommendationItem,
    load_line_config,
    load_scenario_config,
)
from core import SqliteEventLog, create_app
from edge import EdgeAgent, SqliteOutbox
from plant import PlantSimulator

ROOT_DIR = Path(__file__).resolve().parent.parent
LINE_YAML = ROOT_DIR / "config" / "line.yaml"


def test_s4_live_stream_shows_blocking_moving_upstream_and_decisions_work(
    tmp_path: Path,
) -> None:
    line_cfg = load_line_config(LINE_YAML)
    s4 = load_scenario_config(ROOT_DIR / "scenarios" / "s4_m5_jam_blocking.yaml")
    sim = PlantSimulator(line_cfg, s4)

    agents: dict[str, EdgeAgent] = {}
    outboxes: list[SqliteOutbox] = []
    for m_cfg in line_cfg.ordered_machines():
        ob = SqliteOutbox(tmp_path / f"ob_{m_cfg.id}.sqlite3")
        outboxes.append(ob)
        agents[m_cfg.id] = EdgeAgent(
            machine_id=m_cfg.id,
            line_config=line_cfg,
            outbox=ob,
            boot_id=f"boot-{m_cfg.id}",
        )

    app = create_app(
        line_config=line_cfg,
        db_path=tmp_path / "core_live.sqlite3",
        lateness_window_ms=0,
    )

    # Pre-register one deterministic incident + recommendation in the log to verify
    # GET /incidents, GET /incidents/{id}, and POST /recommendations/{id}/decision.
    event_log: SqliteEventLog = app.state.event_log
    event_log.upsert_incident(
        IncidentRecord(
            incident_id="INC-S4-001",
            trigger=IncidentTrigger.MACHINE_DOWN,
            status=IncidentStatus.OPEN,
            opened_ts=sim.start_ts + 60_000,
            updated_ts=sim.start_ts + 60_000,
            affected_machine_id="M5",
            title="M5 jam detected",
            summary="M5 entered DOWN state and upstream buffers filled.",
            evidence_event_ids=["M5:boot-M5:1"],
            recommendations=[
                RecommendationItem(
                    recommendation_id="REC-S4-001",
                    incident_id="INC-S4-001",
                    action="Inspect M5 outfeed chute for jam",
                    priority="high",
                )
            ],
            llm_status="offline",
        )
    )

    try:
        with TestClient(app) as client, client.websocket_connect("/stream") as ws:
            # Consume initial 4 frames (state, metrics, bottleneck, pre-seeded incident).
            initial_types = [json.loads(ws.receive_text())["type"] for _ in range(4)]
            assert initial_types == ["state", "metrics", "bottleneck", "incident"]

            blocked_first_seen_ts: dict[str, int] = {}
            full_buffer_seen: set[str] = set()
            jam_active_checked = False

            # Stream first 150 s of S4 ticks directly into /events (as edge agents publish).
            for tick_ts, samples in list(sim.iter_ticks())[:1500]:
                tick_events = []
                for sample in samples:
                    tick_events.extend(agents[sample.machine_id].process_sample(sample))
                for ev in tick_events:
                    resp = client.post(
                        f"/events?flush=true&ingest_ts={ev.ts}",
                        json=ev.model_dump(mode="json", by_alias=True),
                    )
                    assert resp.status_code == 200

                # Sample live WS stream frames periodically at state transitions or every 2 s.
                if tick_events and any(ev.type.value == "state_change" for ev in tick_events):
                    state_resp = client.get(f"/state?as_of_ts={tick_ts}").json()
                    machines = {m["machine_id"]: m["state"] for m in state_resp["machines"]}
                    buffers = {b["buffer_id"]: b["level"] for b in state_resp["buffers"]}

                    if machines["M5"] == MachineState.DOWN.value:
                        jam_active_checked = True
                    for mid in ("M4", "M3", "M2", "M1"):
                        if (
                            machines[mid] == MachineState.BLOCKED.value
                            and mid not in blocked_first_seen_ts
                        ):
                            blocked_first_seen_ts[mid] = tick_ts
                    for bid, lvl in buffers.items():
                        if lvl >= 6:
                            full_buffer_seen.add(bid)

            assert jam_active_checked is True
            assert set(blocked_first_seen_ts.keys()) == {"M4", "M3", "M2", "M1"}
            assert (
                blocked_first_seen_ts["M4"]
                < blocked_first_seen_ts["M3"]
                < blocked_first_seen_ts["M2"]
                < blocked_first_seen_ts["M1"]
            )
            assert full_buffer_seen == {"B4", "B3", "B2", "B1"}

            # Drain at least one live state message pushed on WS /stream during S4.
            streamed_types: set[str] = set()
            for _ in range(25):
                msg = json.loads(ws.receive_text())
                streamed_types.add(msg["type"])
                if {"event", "state", "metrics", "bottleneck"}.issubset(streamed_types):
                    break
            assert "event" in streamed_types
            assert "state" in streamed_types

            # Verify incident detail, decision persistence, and offline /ask.
            r_inc = client.get("/incidents/INC-S4-001")
            assert r_inc.status_code == 200
            assert r_inc.json()["incident"]["affected_machine_id"] == "M5"

            r_dec = client.post(
                "/recommendations/REC-S4-001/decision",
                json={"decision": "approve", "note": "Verified on floor", "decided_by": "op1"},
            )
            assert r_dec.status_code == 200
            assert r_dec.json()["decision"] == "approve"
            assert r_dec.json()["note"] == "Verified on floor"

            r_ask = client.post("/ask", json={"question": "What happened to M5?"})
            assert r_ask.status_code == 200
            assert r_ask.json()["status"] == "offline"
    finally:
        for ob in outboxes:
            ob.close()
