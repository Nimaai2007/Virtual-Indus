"""Live MQTT plant simulator service publishing raw per-machine telemetry ticks."""

from __future__ import annotations

import argparse
import json
import logging
import os
import queue
import signal
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion

from contracts import load_line_config, load_scenario_config

from .simulator import PlantSimulator
from .telemetry import CompletedCycleSignal, PlantTelemetrySample, UnitStartedSignal

logger = logging.getLogger(__name__)


def raw_telemetry_topic(line_id: str, machine_id: str) -> str:
    """Internal plant-to-edge telemetry topic."""
    return f"plant/{line_id}/machine/{machine_id}/raw"


def _live_tick_interval_s(tick_ms: int, *, speed: float) -> float:
    """Keep wall-clock telemetry cadence aligned with the live simulation clock."""
    del speed
    return tick_ms / 1000.0


def _next_simulation_start(previous_end_ts: int, tick_ms: int) -> int:
    """Start the next repeated scenario immediately after the previous final tick."""
    return previous_end_ts + tick_ms


def _serialize_sample(sample: PlantTelemetrySample, *, run_number: int) -> str:
    prefix = f"run-{run_number}-"
    payload = {
        "machine_id": sample.machine_id,
        "ts": sample.ts,
        "data_source": sample.data_source,
        "sensors": sample.sensors,
        "infeed_part_present": sample.infeed_part_present,
        "outfeed_blocked": sample.outfeed_blocked,
        "machine_fault_active": sample.machine_fault_active,
        "machine_setup_active": sample.machine_setup_active,
        "completed_cycles": [
            {
                "machine_id": c.machine_id,
                "unit_id": f"{prefix}{c.unit_id}" if c.unit_id is not None else None,
                "started_ts": c.started_ts,
                "ended_ts": c.ended_ts,
                "cycle_ms": c.cycle_ms,
                "ideal_ms": c.ideal_ms,
            }
            for c in sample.completed_cycles
        ],
        "unit_starts": [
            {
                "machine_id": u.machine_id,
                "unit_id": f"{prefix}{u.unit_id}" if u.unit_id is not None else None,
                "started_ts": u.started_ts,
            }
            for u in sample.unit_starts
        ],
        "current_unit_id": (
            f"{prefix}{sample.current_unit_id}" if sample.current_unit_id is not None else None
        ),
        "current_unit_started_ts": sample.current_unit_started_ts,
    }
    return json.dumps(payload, separators=(",", ":"))


def _with_run_prefix(sample: PlantTelemetrySample, *, run_number: int) -> PlantTelemetrySample:
    """Return sample with unit_ids prefixed by `run-{run_number}-` across loop iterations."""
    prefix = f"run-{run_number}-"
    return PlantTelemetrySample(
        machine_id=sample.machine_id,
        ts=sample.ts,
        data_source=sample.data_source,
        sensors=sample.sensors,
        infeed_part_present=sample.infeed_part_present,
        outfeed_blocked=sample.outfeed_blocked,
        machine_fault_active=sample.machine_fault_active,
        machine_setup_active=sample.machine_setup_active,
        completed_cycles=[
            CompletedCycleSignal(
                machine_id=c.machine_id,
                unit_id=f"{prefix}{c.unit_id}" if c.unit_id is not None else None,
                started_ts=c.started_ts,
                ended_ts=c.ended_ts,
                cycle_ms=c.cycle_ms,
                ideal_ms=c.ideal_ms,
            )
            for c in sample.completed_cycles
        ],
        unit_starts=[
            UnitStartedSignal(
                machine_id=u.machine_id,
                unit_id=f"{prefix}{u.unit_id}" if u.unit_id is not None else None,
                started_ts=u.started_ts,
            )
            for u in sample.unit_starts
        ],
        current_unit_id=(
            f"{prefix}{sample.current_unit_id}" if sample.current_unit_id is not None else None
        ),
        current_unit_started_ts=sample.current_unit_started_ts,
    )


def run_plant_mqtt_service(
    *,
    line_config_path: Path,
    scenario_path: Path,
    mqtt_host: str,
    mqtt_port: int,
    speed: float = 1.0,
    loop: bool = False,
    stop_event: threading.Event | None = None,
    raw_qos: int = 1,
    sample_queues: Mapping[str, queue.SimpleQueue[PlantTelemetrySample]] | None = None,
) -> None:
    """Stream raw sensor ticks over MQTT (or in-process queues when provided) at 1x cadence."""
    line_cfg = load_line_config(line_config_path)
    scenario = load_scenario_config(scenario_path)
    stop_flag = stop_event or threading.Event()

    client: mqtt.Client | None = None
    if sample_queues is None:
        client = mqtt.Client(
            callback_api_version=CallbackAPIVersion.VERSION2,
            client_id=f"plant-{line_cfg.line_id}",
            clean_session=True,
            protocol=mqtt.MQTTv311,
            reconnect_on_failure=True,
        )
        client.connect_async(mqtt_host, mqtt_port, keepalive=30)
        client.loop_start()

    try:
        iteration = 0
        next_start_ts: int | None = None
        if speed != 1.0:
            logger.warning("Live plant speed is fixed at 1.0; ignoring --speed=%s", speed)
        while not stop_flag.is_set():
            sim = PlantSimulator(
                line_cfg,
                scenario,
                start_ts=next_start_ts if next_start_ts is not None else int(time.time() * 1000),
            )
            next_start_ts = _next_simulation_start(sim.end_ts, scenario.tick_ms)
            tick_interval_s = _live_tick_interval_s(scenario.tick_ms, speed=speed)
            next_wall = time.monotonic()

            for _, samples in sim.iter_ticks():
                if stop_flag.is_set():
                    break
                if sample_queues is not None:
                    for sample in samples:
                        target_q = sample_queues.get(sample.machine_id)
                        if target_q is not None:
                            target_q.put(_with_run_prefix(sample, run_number=iteration))
                else:
                    assert client is not None
                    for sample in samples:
                        topic = raw_telemetry_topic(line_cfg.line_id, sample.machine_id)
                        payload = _serialize_sample(sample, run_number=iteration)
                        client.publish(topic, payload=payload, qos=raw_qos, retain=False)
                next_wall += tick_interval_s
                now_wall = time.monotonic()
                sleep_s = next_wall - now_wall
                if sleep_s > 0:
                    stop_flag.wait(sleep_s)
                elif sleep_s < -tick_interval_s:
                    next_wall = now_wall

            iteration += 1
            if not loop:
                break
    finally:
        if client is not None:
            client.disconnect()
            client.loop_stop()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run live Virtual-Indus plant MQTT service")
    parser.add_argument(
        "--line-config",
        type=Path,
        default=Path(os.environ.get("LINE_CONFIG", "config/line.yaml")),
    )
    parser.add_argument(
        "--scenario",
        type=Path,
        default=Path(os.environ.get("SCENARIO_PATH", "scenarios/s4_m5_jam_blocking.yaml")),
    )
    parser.add_argument("--mqtt-host", default=os.environ.get("MQTT_HOST", "localhost"))
    parser.add_argument("--mqtt-port", type=int, default=int(os.environ.get("MQTT_PORT", "1883")))
    parser.add_argument("--speed", type=float, default=float(os.environ.get("SIM_SPEED", "1.0")))
    parser.add_argument(
        "--loop",
        action="store_true",
        default=os.environ.get("SIM_LOOP", "false").lower() == "true",
    )
    args = parser.parse_args(argv)

    stop_event = threading.Event()

    def _on_sig(signum: int, frame: Any) -> None:
        del signum, frame
        stop_event.set()

    signal.signal(signal.SIGINT, _on_sig)
    signal.signal(signal.SIGTERM, _on_sig)

    run_plant_mqtt_service(
        line_config_path=args.line_config,
        scenario_path=args.scenario,
        mqtt_host=args.mqtt_host,
        mqtt_port=args.mqtt_port,
        speed=args.speed,
        loop=args.loop,
        stop_event=stop_event,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
