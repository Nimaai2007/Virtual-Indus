"""Live MQTT plant simulator service publishing raw per-machine telemetry ticks."""

from __future__ import annotations

import argparse
import json
import os
import signal
import threading
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion

from contracts import load_line_config, load_scenario_config

from .simulator import PlantSimulator


def raw_telemetry_topic(line_id: str, machine_id: str) -> str:
    """Internal plant-to-edge telemetry topic."""
    return f"plant/{line_id}/machine/{machine_id}/raw"


def run_plant_mqtt_service(
    *,
    line_config_path: Path,
    scenario_path: Path,
    mqtt_host: str,
    mqtt_port: int,
    speed: float = 1.0,
    loop: bool = False,
    stop_event: threading.Event | None = None,
) -> None:
    """Stream raw sensor ticks over MQTT at `tick_ms / speed` cadence."""
    line_cfg = load_line_config(line_config_path)
    scenario = load_scenario_config(scenario_path)
    stop_flag = stop_event or threading.Event()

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
        while not stop_flag.is_set():
            sim = PlantSimulator(
                line_cfg,
                scenario,
                start_ts=int(time.time() * 1000) + iteration * 1000,
            )
            tick_interval_s = max(0.005, (scenario.tick_ms / 1000.0) / max(speed, 0.1))
            next_wall = time.monotonic()

            for _, samples in sim.iter_ticks():
                if stop_flag.is_set():
                    break
                for sample in samples:
                    topic = raw_telemetry_topic(line_cfg.line_id, sample.machine_id)
                    payload = json.dumps(asdict(sample), separators=(",", ":"))
                    client.publish(topic, payload=payload, qos=1, retain=False)
                next_wall += tick_interval_s
                sleep_s = next_wall - time.monotonic()
                if sleep_s > 0:
                    stop_flag.wait(sleep_s)

            iteration += 1
            if not loop:
                break
    finally:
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
    parser.add_argument("--speed", type=float, default=float(os.environ.get("SIM_SPEED", "2.0")))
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
