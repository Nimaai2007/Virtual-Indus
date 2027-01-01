"""Standalone multi-instance edge agent runner subscribing to raw plant ticks."""

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import os
import queue
import signal
import threading
import time
from pathlib import Path
from typing import Any

import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode

from contracts import DataSource, LineConfig, load_line_config
from plant.telemetry import CompletedCycleSignal, PlantTelemetrySample, UnitStartedSignal

from .agent import EdgeAgent
from .outbox import SqliteOutbox
from .transport import MqttOutboxPublisher

logger = logging.getLogger(__name__)


def raw_telemetry_topic(line_id: str, machine_id: str) -> str:
    """Internal plant-to-edge telemetry topic (never consumed by twin core)."""
    return f"plant/{line_id}/machine/{machine_id}/raw"


def decode_plant_sample(raw_payload: bytes | bytearray) -> PlantTelemetrySample:
    """Deserialize JSON raw plant tick message into PlantTelemetrySample."""
    data = json.loads(bytes(raw_payload).decode("utf-8"))
    cycles = [
        CompletedCycleSignal(
            machine_id=str(c["machine_id"]),
            unit_id=c.get("unit_id"),
            started_ts=int(c["started_ts"]),
            ended_ts=int(c["ended_ts"]),
            cycle_ms=float(c["cycle_ms"]),
            ideal_ms=float(c["ideal_ms"]),
        )
        for c in data.get("completed_cycles", [])
    ]
    unit_starts = [
        UnitStartedSignal(
            machine_id=str(start["machine_id"]),
            unit_id=start.get("unit_id"),
            started_ts=int(start["started_ts"]),
        )
        for start in data.get("unit_starts", [])
    ]
    return PlantTelemetrySample(
        machine_id=str(data["machine_id"]),
        ts=int(data["ts"]),
        data_source="simulated",
        sensors={k: (float(v) if v is not None else None) for k, v in data["sensors"].items()},
        infeed_part_present=bool(data["infeed_part_present"]),
        outfeed_blocked=bool(data["outfeed_blocked"]),
        machine_fault_active=bool(data["machine_fault_active"]),
        machine_setup_active=bool(data["machine_setup_active"]),
        completed_cycles=cycles,
        unit_starts=unit_starts,
        current_unit_id=data.get("current_unit_id"),
        current_unit_started_ts=(
            int(data["current_unit_started_ts"])
            if data.get("current_unit_started_ts") is not None
            else None
        ),
    )


def decode_plant_sample_or_reject(
    raw_payload: bytes | bytearray,
    *,
    outbox: SqliteOutbox,
) -> PlantTelemetrySample | None:
    """Decode telemetry, persisting invalid payloads instead of escaping the MQTT callback."""
    try:
        return decode_plant_sample(raw_payload)
    except Exception as exc:
        logger.exception("Rejected raw plant telemetry payload")
        try:
            outbox.record_rejected_message(bytes(raw_payload), str(exc))
        except Exception:
            logger.exception("Failed to persist rejected raw plant telemetry payload")
        return None


def run_edge_service(
    *,
    machine_id: str,
    line_config: LineConfig,
    outbox_db_path: Path,
    mqtt_host: str,
    mqtt_port: int,
    stop_event: threading.Event | None = None,
    ready_event: threading.Event | None = None,
    raw_qos: int = 1,
    sample_queue: queue.SimpleQueue[PlantTelemetrySample] | None = None,
) -> None:
    """Run one EdgeAgent instance connected to MQTT until stop_event is set."""
    stop_flag = stop_event or threading.Event()
    outbox = SqliteOutbox(outbox_db_path)
    publisher = MqttOutboxPublisher(
        outbox=outbox,
        host=mqtt_host,
        port=mqtt_port,
        client_id=f"edge-pub-{line_config.line_id}-{machine_id}",
    )
    agent = EdgeAgent(
        machine_id=machine_id,
        line_config=line_config,
        outbox=outbox,
        data_source=DataSource.SIMULATED,
        publisher=publisher,
    )
    raw_topic = raw_telemetry_topic(line_config.line_id, machine_id)
    last_raw_wall_ms = int(time.time() * 1000)
    last_sample_ts: int | None = None
    sample_lock = threading.Lock()

    if sample_queue is not None:
        publisher.start()
        try:
            while not stop_flag.is_set() and not publisher.connected:
                stop_flag.wait(0.05)
            if ready_event is not None and not stop_flag.is_set():
                ready_event.set()
            last_raw_wall_ms = int(time.time() * 1000)
            while not stop_flag.is_set():
                got_sample = False
                try:
                    sample = sample_queue.get(timeout=0.5)
                    got_sample = True
                    while True:
                        last_raw_wall_ms = int(time.time() * 1000)
                        last_sample_ts = sample.ts
                        agent.process_sample(sample)
                        if stop_flag.is_set():
                            break
                        try:
                            sample = sample_queue.get_nowait()
                        except queue.Empty:
                            break
                except queue.Empty:
                    pass
                if not got_sample and not stop_flag.is_set():
                    now_wall_ms = int(time.time() * 1000)
                    idle_ms = now_wall_ms - last_raw_wall_ms
                    if idle_ms >= line_config.edge.heartbeat_interval_ms:
                        base_ts = (
                            last_sample_ts + idle_ms if last_sample_ts is not None else now_wall_ms
                        )
                        agent.tick_clock(base_ts)
        finally:
            publisher.stop()
            outbox.close()
        return

    sub_client = mqtt.Client(
        callback_api_version=CallbackAPIVersion.VERSION2,
        client_id=f"edge-sub-{line_config.line_id}-{machine_id}",
        clean_session=True,
        protocol=mqtt.MQTTv311,
        reconnect_on_failure=True,
    )

    def on_connect(
        client: mqtt.Client,
        userdata: Any,
        flags: mqtt.ConnectFlags,
        reason_code: ReasonCode,
        properties: Properties | None,
    ) -> None:
        del userdata, flags, properties
        if reason_code == 0 or not reason_code.is_failure:
            client.subscribe(raw_topic, qos=raw_qos)

    def on_subscribe(
        client: mqtt.Client,
        userdata: Any,
        mid: int,
        reason_code_list: list[ReasonCode],
        properties: Properties | None,
    ) -> None:
        del client, userdata, mid, reason_code_list, properties
        if ready_event is not None:
            ready_event.set()

    def on_message(
        client: mqtt.Client,
        userdata: Any,
        msg: mqtt.MQTTMessage,
    ) -> None:
        del client, userdata
        nonlocal last_raw_wall_ms, last_sample_ts
        sample = decode_plant_sample_or_reject(msg.payload, outbox=outbox)
        if sample is None:
            return
        try:
            with sample_lock:
                last_raw_wall_ms = int(time.time() * 1000)
                last_sample_ts = sample.ts
                agent.process_sample(sample)
        except Exception as exc:
            logger.exception("Failed to process raw plant telemetry")
            try:
                outbox.record_rejected_message(bytes(msg.payload), str(exc))
            except Exception:
                logger.exception("Failed to persist rejected raw plant telemetry")

    sub_client.on_connect = on_connect
    sub_client.on_subscribe = on_subscribe
    sub_client.on_message = on_message

    publisher.start()
    sub_client.connect_async(mqtt_host, mqtt_port, keepalive=30)
    sub_client.loop_start()

    try:
        with sample_lock:
            last_raw_wall_ms = int(time.time() * 1000)
        while not stop_flag.is_set():
            now_wall_ms = int(time.time() * 1000)
            with sample_lock:
                idle_ms = now_wall_ms - last_raw_wall_ms
                if idle_ms >= line_config.edge.heartbeat_interval_ms:
                    base_ts = (
                        last_sample_ts + idle_ms if last_sample_ts is not None else now_wall_ms
                    )
                    agent.tick_clock(base_ts)
            stop_flag.wait(0.5)
    finally:
        with contextlib.suppress(Exception):
            sub_client.disconnect()
        sub_client.loop_stop()
        publisher.stop()
        outbox.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run a Virtual-Indus v2 edge agent")
    parser.add_argument(
        "--machine-id",
        default=os.environ.get("MACHINE_ID", "M1"),
        help="Configured machine ID (e.g. M1..M5)",
    )
    parser.add_argument(
        "--line-config",
        type=Path,
        default=Path(os.environ.get("LINE_CONFIG", "config/line.yaml")),
        help="Path to line.yaml",
    )
    parser.add_argument(
        "--outbox-db",
        type=Path,
        default=None,
        help="Path to SQLite WAL outbox file",
    )
    parser.add_argument(
        "--mqtt-host",
        default=os.environ.get("MQTT_HOST", "localhost"),
        help="MQTT broker hostname",
    )
    parser.add_argument(
        "--mqtt-port",
        type=int,
        default=int(os.environ.get("MQTT_PORT", "1883")),
        help="MQTT broker port",
    )
    args = parser.parse_args(argv)

    line_cfg = load_line_config(args.line_config)
    db_path = args.outbox_db or Path(
        os.environ.get("OUTBOX_DB", f"outbox_{args.machine_id}.sqlite3")
    )

    stop_event = threading.Event()

    def _handle_signal(signum: int, frame: Any) -> None:
        del signum, frame
        stop_event.set()

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    run_edge_service(
        machine_id=args.machine_id,
        line_config=line_cfg,
        outbox_db_path=db_path,
        mqtt_host=args.mqtt_host,
        mqtt_port=args.mqtt_port,
        stop_event=stop_event,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
