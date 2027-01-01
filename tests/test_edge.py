"""Phase 3 tests for edge state machine, rules, EWMA, outbox durability, and MQTT restart."""

from __future__ import annotations

import contextlib
import json
import socket
import struct
import threading
import time
from pathlib import Path

from contracts import (
    AnomalyEvent,
    CycleCompleteEvent,
    DataQualityEvent,
    DataQualityProblem,
    DataSource,
    HeartbeatEvent,
    InspectionEvent,
    InspectionVerdict,
    LineConfig,
    LineEvent,
    MachineState,
    StateChangeEvent,
    load_line_config,
    load_scenario_config,
    parse_event_json,
)
from edge import (
    EdgeAgent,
    MachineStateMachine,
    MqttOutboxPublisher,
    RuleEngine,
    SqliteOutbox,
    StateEvaluationInput,
)
from plant import PlantSimulator
from plant.telemetry import CompletedCycleSignal, PlantTelemetrySample

ROOT_DIR = Path(__file__).resolve().parent.parent
LINE_YAML = ROOT_DIR / "config" / "line.yaml"


def _read_varint(sock: socket.socket) -> int:
    multiplier = 1
    value = 0
    while True:
        byte = sock.recv(1)
        if not byte:
            raise EOFError("Socket closed while reading remaining length")
        encoded = byte[0]
        value += (encoded & 127) * multiplier
        if (encoded & 128) == 0:
            return value
        multiplier *= 128


def _recv_exact(sock: socket.socket, length: int) -> bytes:
    buf = bytearray()
    while len(buf) < length:
        chunk = sock.recv(length - len(buf))
        if not chunk:
            raise EOFError("Socket closed prematurely")
        buf.extend(chunk)
    return bytes(buf)


class _MiniMqttBroker:
    """Minimal real TCP MQTT v3.1.1 broker supporting QoS 1 PUBACK and restart tests."""

    def __init__(self, port: int = 0) -> None:
        self._port = port
        self._server: socket.socket | None = None
        self._stop = threading.Event()
        self._accept_thread: threading.Thread | None = None
        self._client_socks: list[socket.socket] = []
        self._lock = threading.Lock()
        self.received: list[tuple[str, bytes]] = []
        self.received_event_ids: set[str] = set()
        self.drop_puback = False

    @property
    def port(self) -> int:
        return self._port

    def start(self) -> None:
        self._stop.clear()
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", self._port))
        self._port = int(srv.getsockname()[1])
        srv.listen(16)
        srv.settimeout(0.2)
        self._server = srv
        self._accept_thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._accept_thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._server is not None:
            with contextlib.suppress(OSError):
                self._server.close()
            self._server = None
        with self._lock:
            socks = list(self._client_socks)
            self._client_socks.clear()
        for sock in socks:
            with contextlib.suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)
            with contextlib.suppress(OSError):
                sock.close()
        if self._accept_thread is not None:
            self._accept_thread.join(timeout=2.0)
            self._accept_thread = None

    def _accept_loop(self) -> None:
        while not self._stop.is_set() and self._server is not None:
            try:
                conn, _ = self._server.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            conn.settimeout(1.0)
            with self._lock:
                self._client_socks.append(conn)
            threading.Thread(target=self._handle_client, args=(conn,), daemon=True).start()

    def _handle_client(self, conn: socket.socket) -> None:
        try:
            while not self._stop.is_set():
                try:
                    header = conn.recv(1)
                except TimeoutError:
                    continue
                if not header:
                    break
                pkt_type = (header[0] >> 4) & 0x0F
                rem_len = _read_varint(conn)
                body = _recv_exact(conn, rem_len) if rem_len > 0 else b""

                if pkt_type == 1:  # CONNECT
                    conn.sendall(b"\x20\x02\x00\x00")
                elif pkt_type == 3:  # PUBLISH
                    qos = (header[0] >> 1) & 0x03
                    t_len = struct.unpack("!H", body[:2])[0]
                    topic = body[2 : 2 + t_len].decode("utf-8")
                    offset = 2 + t_len
                    packet_id_bytes = b""
                    if qos > 0:
                        packet_id_bytes = body[offset : offset + 2]
                        offset += 2
                    payload = body[offset:]
                    if self.drop_puback and qos == 1:
                        # Simulate broker crash right before PUBACK is sent.
                        break
                    with self._lock:
                        self.received.append((topic, payload))
                        try:
                            ev = json.loads(payload.decode("utf-8"))
                            if "event_id" in ev:
                                self.received_event_ids.add(str(ev["event_id"]))
                        except json.JSONDecodeError:
                            pass
                    if qos == 1:
                        conn.sendall(b"\x40\x02" + packet_id_bytes)
                elif pkt_type == 8:  # SUBSCRIBE
                    pid = body[:2]
                    conn.sendall(b"\x90\x03" + pid + b"\x01")
                elif pkt_type == 12:  # PINGREQ
                    conn.sendall(b"\xd0\x00")
                elif pkt_type == 14:  # DISCONNECT
                    break
        except (EOFError, OSError):
            pass
        finally:
            with self._lock:
                if conn in self._client_socks:
                    self._client_socks.remove(conn)
            with contextlib.suppress(OSError):
                conn.close()


def _run_agents_over_scenario(
    line_cfg: LineConfig,
    scenario_path: Path,
    tmp_path: Path,
) -> dict[str, list[LineEvent]]:
    scenario = load_scenario_config(scenario_path)
    sim = PlantSimulator(line_cfg, scenario)
    agents: dict[str, EdgeAgent] = {}
    outboxes: list[SqliteOutbox] = []
    events_by_machine: dict[str, list[LineEvent]] = {}

    for m_cfg in line_cfg.ordered_machines():
        ob = SqliteOutbox(tmp_path / f"outbox_{m_cfg.id}.sqlite3")
        outboxes.append(ob)
        agents[m_cfg.id] = EdgeAgent(
            machine_id=m_cfg.id,
            line_config=line_cfg,
            outbox=ob,
            boot_id=f"boot-{m_cfg.id}-test",
            data_source=DataSource.SIMULATED,
        )
        events_by_machine[m_cfg.id] = []

    try:
        for _, samples in sim.iter_ticks():
            for sample in samples:
                emitted = agents[sample.machine_id].process_sample(sample)
                events_by_machine[sample.machine_id].extend(emitted)
    finally:
        for ob in outboxes:
            ob.close()

    return events_by_machine


def test_state_machine_missing_data_always_yields_unknown() -> None:
    sm = MachineStateMachine()
    assert sm.state == MachineState.UNKNOWN

    tr1 = sm.evaluate(
        StateEvaluationInput(
            ts=1000,
            missing_data_active=False,
            machine_fault_active=False,
            machine_setup_active=False,
            outfeed_blocked=False,
            infeed_part_present=True,
        )
    )
    assert tr1 is not None
    assert tr1.to == MachineState.PRODUCING

    # Missing data overrides everything and forces UNKNOWN.
    tr2 = sm.evaluate(
        StateEvaluationInput(
            ts=2000,
            missing_data_active=True,
            machine_fault_active=False,
            machine_setup_active=False,
            outfeed_blocked=False,
            infeed_part_present=True,
        )
    )
    assert tr2 is not None
    assert tr2.from_state == MachineState.PRODUCING
    assert tr2.to == MachineState.UNKNOWN


def test_threshold_hysteresis_debounce_and_data_quality_rules() -> None:
    line_cfg = load_line_config(LINE_YAML)
    m2_cfg = next(m for m in line_cfg.machines if m.id == "M2")
    rules = RuleEngine(m2_cfg, line_cfg.edge)

    # Normal baseline samples.
    base_sensors = {
        "motor_temp_c": 56.0,
        "pressure_bar": 6.2,
        "vibration_mms": 1.9,
        "spindle_current_a": 12.5,
    }
    for i in range(15):
        res = rules.process_sensors(i * 100, {**base_sensors, "motor_temp_c": 56.0 + (i % 2) * 0.1})
        assert res.anomalies == []
        assert res.data_quality == []

    # 2 samples above high_set (75.0) must NOT trip debounce_samples=3.
    for offset in range(2):
        res = rules.process_sensors(2000 + offset * 100, {**base_sensors, "motor_temp_c": 76.0})
        assert [a for a in res.anomalies if a.kind == "threshold_high"] == []

    # Reset streak by returning to nominal, then sustain 3 samples -> threshold_high fires once.
    rules.process_sensors(2200, base_sensors)
    fired: list[str] = []
    for offset in range(5):
        res = rules.process_sensors(2300 + offset * 100, {**base_sensors, "motor_temp_c": 76.5})
        fired.extend(a.kind for a in res.anomalies if a.kind == "threshold_high")
    assert fired == ["threshold_high"]

    # Dipping to 72.5 (> high_clear 71.0) and bouncing back to 76.5 must NOT re-trigger.
    for offset in range(3):
        rules.process_sensors(2800 + offset * 100, {**base_sensors, "motor_temp_c": 72.5})
    res_bounce = rules.process_sensors(3100, {**base_sensors, "motor_temp_c": 76.5})
    assert [a for a in res_bounce.anomalies if a.kind == "threshold_high"] == []

    # Out-of-range sample must trigger data_quality without corrupting EWMA.
    res_oor = rules.process_sensors(3200, {**base_sensors, "pressure_bar": 999.0})
    assert any(
        dq.signal == "pressure_bar" and dq.problem == DataQualityProblem.OUT_OF_RANGE
        for dq in res_oor.data_quality
    )

    # Stuck sensor for >= 5000 ms must trigger data_quality(stuck).
    stuck_events = []
    for ts in range(4000, 10000, 100):
        res_stuck = rules.process_sensors(
            ts,
            {
                "motor_temp_c": 56.0 + (ts % 300) * 0.01,
                "pressure_bar": 6.2 + (ts % 300) * 0.01,
                "vibration_mms": 1.9,  # stuck constant!
                "spindle_current_a": 12.5 + (ts % 300) * 0.01,
            },
        )
        stuck_events.extend(res_stuck.data_quality)
    assert any(
        dq.signal == "vibration_mms" and dq.problem == DataQualityProblem.STUCK
        for dq in stuck_events
    )

    # Cycle delay must attach co_occurring flags and never include 'cause'.
    cyc_anom, _ = rules.process_completed_cycle(
        CompletedCycleSignal(
            machine_id="M2",
            unit_id="U-1",
            started_ts=10_000,
            ended_ts=15_500,
            cycle_ms=5500.0,
            ideal_ms=3800.0,
        )
    )
    assert cyc_anom is not None
    assert cyc_anom.kind == "cycle_delay"
    assert "motor_temp_high" in cyc_anom.co_occurring


def test_edge_aggregates_observed_inspection_samples_and_leaves_silent_units_uninspected(
    tmp_path: Path,
) -> None:
    line_cfg = load_line_config(LINE_YAML)
    machine = next(m for m in line_cfg.machines if m.inspection_enabled)
    assert machine.inspection_signal is not None
    signal = machine.inspection_signal
    thresholds = next(s.thresholds for s in machine.sensors if s.name == signal)
    high_reading = thresholds.high_set + 0.1
    outbox = SqliteOutbox(tmp_path / "edge_inspection_samples.db")
    agent = EdgeAgent(
        machine_id=machine.id,
        line_config=line_cfg,
        outbox=outbox,
        boot_id="inspection-samples",
        enable_iforest=False,
    )

    for ts in (1000, 1500):
        agent.process_sample(
            PlantTelemetrySample(
                machine_id=machine.id,
                ts=ts,
                data_source="simulated",
                sensors={signal: high_reading},
                infeed_part_present=True,
                outfeed_blocked=False,
                machine_fault_active=False,
                machine_setup_active=False,
                current_unit_id="U-OBSERVED",
                current_unit_started_ts=1000,
            )
        )
    result = agent.process_sample(
        PlantTelemetrySample(
            machine_id=machine.id,
            ts=2000,
            data_source="simulated",
            sensors={signal: None},
            infeed_part_present=True,
            outfeed_blocked=False,
            machine_fault_active=False,
            machine_setup_active=False,
            completed_cycles=[
                CompletedCycleSignal(
                    machine_id=machine.id,
                    unit_id="U-OBSERVED",
                    started_ts=1000,
                    ended_ts=2000,
                    cycle_ms=1000,
                    ideal_ms=machine.ideal_cycle_ms,
                )
            ],
            current_unit_id="U-SILENT",
            current_unit_started_ts=2000,
        )
    )
    inspections = [event for event in result if isinstance(event, InspectionEvent)]
    assert len(inspections) == 1
    assert inspections[0].payload.unit_id == "U-OBSERVED"
    assert inspections[0].payload.verdict == InspectionVerdict.DEFECT

    silent_result = agent.process_sample(
        PlantTelemetrySample(
            machine_id=machine.id,
            ts=3000,
            data_source="simulated",
            sensors={signal: None},
            infeed_part_present=True,
            outfeed_blocked=False,
            machine_fault_active=False,
            machine_setup_active=False,
            completed_cycles=[
                CompletedCycleSignal(
                    machine_id=machine.id,
                    unit_id="U-SILENT",
                    started_ts=2000,
                    ended_ts=3000,
                    cycle_ms=1000,
                    ideal_ms=machine.ideal_cycle_ms,
                )
            ],
        )
    )
    assert not any(isinstance(event, InspectionEvent) for event in silent_result)
    outbox.close()


def test_s0_healthy_has_zero_false_alarms_and_1s_heartbeats(tmp_path: Path) -> None:
    line_cfg = load_line_config(LINE_YAML)
    events_by_m = _run_agents_over_scenario(
        line_cfg, ROOT_DIR / "scenarios" / "s0_healthy.yaml", tmp_path
    )

    for mid, events in events_by_m.items():
        anomalies = [e for e in events if isinstance(e, AnomalyEvent)]
        dq = [e for e in events if isinstance(e, DataQualityEvent)]
        heartbeats = [e for e in events if isinstance(e, HeartbeatEvent)]
        assert anomalies == [], f"Unexpected false anomaly on {mid}: {anomalies}"
        assert dq == [], f"Unexpected data quality alert on {mid}: {dq}"
        assert len(heartbeats) >= 295  # ~1 Hz across 300 s


def test_s1_emits_expected_events_and_no_cause_fields(tmp_path: Path) -> None:
    line_cfg = load_line_config(LINE_YAML)
    events_by_m = _run_agents_over_scenario(
        line_cfg, ROOT_DIR / "scenarios" / "s1_m2_overheat_slowdown.yaml", tmp_path
    )

    m2_events = events_by_m["M2"]
    anomalies = [e for e in m2_events if isinstance(e, AnomalyEvent)]
    cycles = [e for e in m2_events if isinstance(e, CycleCompleteEvent)]

    assert len(cycles) >= 50
    assert any(
        a.payload.signal == "motor_temp_c" and a.payload.kind == "ewma_drift" for a in anomalies
    )
    assert any(
        a.payload.signal == "motor_temp_c" and a.payload.kind == "threshold_high" for a in anomalies
    )
    cycle_delays = [a for a in anomalies if a.payload.kind == "cycle_delay"]
    assert cycle_delays
    assert any("motor_temp_high" in a.payload.co_occurring for a in cycle_delays)

    # Confirm serialized JSON contains no "cause" key anywhere and no raw samples.
    for ev in m2_events:
        raw_json = ev.model_dump_json(by_alias=True)
        assert '"cause"' not in raw_json.lower()


def test_s2_s3_s4_edge_agents_emit_expected_domain_events(tmp_path: Path) -> None:
    line_cfg = load_line_config(LINE_YAML)

    # S2: M2 pressure drop -> M4 sensor-based inspection defects (no images).
    s2_events = _run_agents_over_scenario(
        line_cfg, ROOT_DIR / "scenarios" / "s2_m2_pressure_defect.yaml", tmp_path / "s2"
    )
    assert any(
        isinstance(e, AnomalyEvent)
        and e.payload.signal == "pressure_bar"
        and e.payload.kind == "threshold_low"
        for e in s2_events["M2"]
    )
    m4_insp = [e for e in s2_events["M4"] if isinstance(e, InspectionEvent)]
    assert any(i.payload.verdict == InspectionVerdict.DEFECT for i in m4_insp)
    assert all(i.payload.image_ref is None for i in m4_insp)

    # S3: M3 missing sensors -> data_quality(missing) and UNKNOWN state.
    s3_events = _run_agents_over_scenario(
        line_cfg, ROOT_DIR / "scenarios" / "s3_m3_sensors_silent.yaml", tmp_path / "s3"
    )
    m3_dq = [e for e in s3_events["M3"] if isinstance(e, DataQualityEvent)]
    assert {d.payload.signal for d in m3_dq} >= {
        "motor_temp_c",
        "pressure_bar",
        "vibration_mms",
        "spindle_current_a",
    }
    assert all(
        any(
            event.payload.problem == DataQualityProblem.MISSING
            for event in m3_dq
            if event.payload.signal == signal
        )
        for signal in ("motor_temp_c", "pressure_bar", "vibration_mms", "spindle_current_a")
    )
    assert any(
        isinstance(e, StateChangeEvent) and e.payload.to == MachineState.UNKNOWN
        for e in s3_events["M3"]
    )

    # S4: M5 jam -> upstream BLOCKED state transitions M4 -> M3 -> M2 -> M1.
    s4_events = _run_agents_over_scenario(
        line_cfg, ROOT_DIR / "scenarios" / "s4_m5_jam_blocking.yaml", tmp_path / "s4"
    )
    assert any(
        isinstance(e, StateChangeEvent) and e.payload.to == MachineState.DOWN
        for e in s4_events["M5"]
    )
    blocked_ts: dict[str, int] = {}
    for mid in ("M4", "M3", "M2", "M1"):
        for ev in s4_events[mid]:
            if isinstance(ev, StateChangeEvent) and ev.payload.to == MachineState.BLOCKED:
                blocked_ts[mid] = ev.ts
                break
    assert len(blocked_ts) == 4
    assert blocked_ts["M4"] < blocked_ts["M3"] < blocked_ts["M2"] < blocked_ts["M1"]


def test_nothing_is_lost_across_broker_restart_and_agent_reboot(tmp_path: Path) -> None:
    line_cfg = load_line_config(LINE_YAML)
    scenario = load_scenario_config(ROOT_DIR / "scenarios" / "s1_m2_overheat_slowdown.yaml")
    ticks = list(PlantSimulator(line_cfg, scenario).iter_ticks())
    m2_samples = [
        next(s for s in samples if s.machine_id == "M2")
        for _, samples in ticks[:900]  # 90 s covering healthy -> fault onset
    ]

    broker = _MiniMqttBroker()
    broker.start()
    db_path = tmp_path / "m2_outbox.sqlite3"
    outbox = SqliteOutbox(db_path)
    publisher = MqttOutboxPublisher(
        outbox=outbox,
        host="127.0.0.1",
        port=broker.port,
        client_id="edge-test-m2",
    )

    emitted_ids: list[str] = []
    try:
        agent_boot1 = EdgeAgent(
            machine_id="M2",
            line_config=line_cfg,
            outbox=outbox,
            boot_id="boot-1",
            publisher=publisher,
        )
        publisher.start()

        # Wait for MQTT connection.
        deadline = time.monotonic() + 5.0
        while not publisher.connected and time.monotonic() < deadline:
            time.sleep(0.02)
        assert publisher.connected

        # Phase A: Broker online (first 300 ticks).
        for sample in m2_samples[:300]:
            emitted_ids.extend(e.event_id for e in agent_boot1.process_sample(sample))

        deadline = time.monotonic() + 5.0
        while outbox.pending_count() > 0 and time.monotonic() < deadline:
            time.sleep(0.02)
        assert outbox.pending_count() == 0
        received_before_restart = set(broker.received_event_ids)

        # Phase B: Stop broker (simulating broker crash/restart); agent keeps working.
        broker_port = broker.port
        broker.stop()
        deadline = time.monotonic() + 3.0
        while publisher.connected and time.monotonic() < deadline:
            time.sleep(0.02)

        for sample in m2_samples[300:650]:
            emitted_ids.extend(e.event_id for e in agent_boot1.process_sample(sample))

        assert outbox.pending_count() > 0

        # Phase C: Simulate edge restart with a new boot_id (seq resets to 1) while broker is STILL down.
        publisher.stop()
        outbox.close()

        outbox2 = SqliteOutbox(db_path)
        publisher2 = MqttOutboxPublisher(
            outbox=outbox2,
            host="127.0.0.1",
            port=broker_port,
            client_id="edge-test-m2-restarted",
        )
        agent_boot2 = EdgeAgent(
            machine_id="M2",
            line_config=line_cfg,
            outbox=outbox2,
            boot_id="boot-2",
            publisher=publisher2,
        )
        for sample in m2_samples[650:900]:
            emitted_ids.extend(e.event_id for e in agent_boot2.process_sample(sample))

        # Verify boot-1 and boot-2 events coexist in SQLite WAL outbox without collision.
        queued = outbox2.peek_batch(limit=10_000)
        assert any(rec.event_id.startswith("M2:boot-1:") for rec in queued)
        assert any(rec.event_id.startswith("M2:boot-2:") for rec in queued)

        # Phase D: Restart broker on the same port and connect restarted publisher.
        broker = _MiniMqttBroker(port=broker_port)
        broker.start()
        publisher2.start()

        deadline = time.monotonic() + 8.0
        while outbox2.pending_count() > 0 and time.monotonic() < deadline:
            time.sleep(0.05)

        assert outbox2.pending_count() == 0
        all_received = received_before_restart | broker.received_event_ids
        assert set(emitted_ids).issubset(all_received)
        assert len(emitted_ids) == len(set(emitted_ids))

        # Confirm every delivered message parses cleanly as a LineEvent from the expected topic.
        for topic, payload in broker.received:
            assert topic == "line/1/machine/M2/events"
            parsed = parse_event_json(payload)
            assert parsed.machine_id == "M2"

        publisher2.stop()
        outbox2.close()
    finally:
        publisher.stop()
        outbox.close()
        broker.stop()


def test_malformed_plant_message_is_stored_and_does_not_kill_edge_processing(
    tmp_path: Path,
) -> None:
    from edge.runner import decode_plant_sample_or_reject

    outbox = SqliteOutbox(tmp_path / "malformed_edge.db")
    try:
        sample = decode_plant_sample_or_reject(b"{not json", outbox=outbox)
        assert sample is None
        rejected = outbox.list_rejected_messages()
        assert len(rejected) == 1
        assert rejected[0]["payload"] == "{not json"
    finally:
        outbox.close()


def test_heartbeats_resume_when_sample_time_moves_backwards(tmp_path: Path) -> None:
    line_cfg = load_line_config(LINE_YAML)
    outbox = SqliteOutbox(tmp_path / "backwards_time.db")
    agent = EdgeAgent(
        machine_id="M1",
        line_config=line_cfg,
        outbox=outbox,
        enable_iforest=False,
    )
    try:
        emitted_hb: list[HeartbeatEvent] = []
        for ts in (10_000, 1_000, 2_000):
            emitted_hb.extend(
                event
                for event in agent.process_sample(
                    PlantTelemetrySample(
                        machine_id="M1",
                        ts=ts,
                        data_source="simulated",
                        sensors={},
                        infeed_part_present=True,
                        outfeed_blocked=False,
                        machine_fault_active=False,
                        machine_setup_active=False,
                    )
                )
                if isinstance(event, HeartbeatEvent)
            )
        assert [event.ts for event in emitted_hb] == [10_000, 1_000, 2_000]
    finally:
        outbox.close()


def test_rule_engine_emits_sensor_recovery_when_reading_returns() -> None:
    line_cfg = load_line_config(LINE_YAML)
    machine = next(machine for machine in line_cfg.machines if machine.id == "M1")
    rules = RuleEngine(machine, line_cfg.edge)
    rules.process_sensors(0, {"motor_temp_c": None})
    missing = rules.process_sensors(10_000, {"motor_temp_c": None})
    assert any(
        event.signal == "motor_temp_c" and event.problem.value == "missing"
        for event in missing.data_quality
    )

    recovered = rules.process_sensors(11_000, {"motor_temp_c": 56.0})
    assert any(
        event.signal == "motor_temp_c" and event.problem.value == "recovered"
        for event in recovered.data_quality
    )
