"""Run the 5 edge agents and looping plant simulator as threads in one process."""

from __future__ import annotations

import argparse
import functools
import inspect
import logging
import os
import queue
import signal
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from contracts import LineConfig, load_line_config  # noqa: E402
from edge.runner import run_edge_service  # noqa: E402
from plant.service import run_plant_mqtt_service  # noqa: E402
from plant.telemetry import PlantTelemetrySample  # noqa: E402

logger = logging.getLogger("deploy.sim")


def _configure_logging() -> None:
    root = logging.getLogger()
    if not root.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
        root.addHandler(handler)
    root.setLevel(logging.INFO)


def run_sim_threads(
    *,
    line_config_path: Path,
    scenario_path: Path,
    mqtt_host: str,
    mqtt_port: int,
    outbox_dir: Path,
    speed: float = 1.0,
    loop: bool = True,
    stop_event: threading.Event | None = None,
    shutdown_flag: Callable[[], bool] | None = None,
    startup_delay_s: float = 0.5,
) -> int:
    """Launch edge agents for all configured machines and the plant loop as daemon threads."""
    line_cfg: LineConfig = load_line_config(line_config_path)
    outbox_dir.mkdir(parents=True, exist_ok=True)
    stop_flag = stop_event or threading.Event()

    failures: list[str] = []
    failure_lock = threading.Lock()
    threads: list[threading.Thread] = []

    def _is_shutdown() -> bool:
        return shutdown_flag() if shutdown_flag is not None else stop_flag.is_set()

    def _spawn(name: str, target: Callable[[], None]) -> None:
        def _runner() -> None:
            try:
                target()
            except Exception:
                logger.exception("Thread %s crashed with unhandled exception", name)
                with failure_lock:
                    failures.append(name)
                stop_flag.set()
            else:
                if not _is_shutdown():
                    logger.error("Thread %s exited unexpectedly while simulator was running", name)
                    with failure_lock:
                        failures.append(name)
                    stop_flag.set()

        thread = threading.Thread(target=_runner, name=name, daemon=True)
        threads.append(thread)
        thread.start()

    machine_ids = [m.id for m in line_cfg.ordered_machines()]
    logger.info("Starting %d edge agent threads: %s", len(machine_ids), machine_ids)
    edge_params = inspect.signature(run_edge_service).parameters
    plant_params = inspect.signature(run_plant_mqtt_service).parameters
    accepts_ready_event = "ready_event" in edge_params
    accepts_edge_raw_qos = "raw_qos" in edge_params
    use_inproc_queues = "sample_queue" in edge_params and "sample_queues" in plant_params
    sample_queues: dict[str, queue.SimpleQueue[PlantTelemetrySample]] | None = (
        {mid: queue.SimpleQueue() for mid in machine_ids} if use_inproc_queues else None
    )
    ready_events: list[threading.Event] = []
    for mid in machine_ids:
        outbox_path = outbox_dir / f"outbox_{mid}.sqlite3"
        edge_kwargs: dict[str, Any] = {
            "machine_id": mid,
            "line_config": line_cfg,
            "outbox_db_path": outbox_path,
            "mqtt_host": mqtt_host,
            "mqtt_port": mqtt_port,
            "stop_event": stop_flag,
        }
        if accepts_ready_event:
            ready_evt = threading.Event()
            ready_events.append(ready_evt)
            edge_kwargs["ready_event"] = ready_evt
        if accepts_edge_raw_qos:
            edge_kwargs["raw_qos"] = 0
        if sample_queues is not None:
            edge_kwargs["sample_queue"] = sample_queues[mid]
        _spawn(
            f"edge-{mid}",
            functools.partial(run_edge_service, **edge_kwargs),
        )

    for idx, ready_evt in enumerate(ready_events):
        while not stop_flag.is_set() and not ready_evt.wait(timeout=0.25):
            for thread in threads:
                if not thread.is_alive() and not _is_shutdown():
                    logger.error("Detected dead thread during startup: %s", thread.name)
                    stop_flag.set()
                    break
        if stop_flag.is_set():
            break
        logger.debug(
            "Edge thread %s reported ready (%d/%d)", machine_ids[idx], idx + 1, len(ready_events)
        )

    if startup_delay_s > 0:
        stop_flag.wait(startup_delay_s)

    if not stop_flag.is_set():
        logger.info("Starting plant MQTT thread (scenario=%s, loop=%s)", scenario_path, loop)
        plant_kwargs: dict[str, Any] = {
            "line_config_path": line_config_path,
            "scenario_path": scenario_path,
            "mqtt_host": mqtt_host,
            "mqtt_port": mqtt_port,
            "speed": speed,
            "loop": loop,
            "stop_event": stop_flag,
        }
        if "raw_qos" in plant_params:
            plant_kwargs["raw_qos"] = 0
        if sample_queues is not None:
            plant_kwargs["sample_queues"] = sample_queues
        _spawn(
            "plant",
            functools.partial(run_plant_mqtt_service, **plant_kwargs),
        )

    unexpected_death = False
    while not stop_flag.is_set():
        for thread in threads:
            if not thread.is_alive() and not _is_shutdown():
                logger.error("Detected dead thread: %s", thread.name)
                unexpected_death = True
                stop_flag.set()
                break
        if not stop_flag.is_set():
            stop_flag.wait(0.25)

    stop_flag.set()
    for thread in threads:
        thread.join(timeout=5.0)
        if thread.is_alive():
            logger.warning("Thread %s did not terminate within timeout", thread.name)

    with failure_lock:
        if failures or unexpected_death:
            logger.error("Exiting non-zero due to thread failure(s): %s", failures)
            return 1
    logger.info("All simulator threads stopped cleanly")
    return 0


def main(argv: list[str] | None = None) -> int:
    _configure_logging()
    parser = argparse.ArgumentParser(
        description="Run Virtual-Indus edge agents and plant simulator in one process"
    )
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
    parser.add_argument("--mqtt-host", default=os.environ.get("MQTT_HOST", "127.0.0.1"))
    parser.add_argument("--mqtt-port", type=int, default=int(os.environ.get("MQTT_PORT", "1883")))
    parser.add_argument(
        "--outbox-dir",
        type=Path,
        default=Path(os.environ.get("DATA_DIR", "/data")),
    )
    parser.add_argument("--speed", type=float, default=float(os.environ.get("SIM_SPEED", "1.0")))
    args = parser.parse_args(argv)

    stop_event = threading.Event()
    shutdown_requested = False

    def _handle_signal(signum: int, frame: Any) -> None:
        del frame
        nonlocal shutdown_requested
        logger.info("Received signal %s; stopping simulator threads", signum)
        shutdown_requested = True
        stop_event.set()

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    return run_sim_threads(
        line_config_path=args.line_config,
        scenario_path=args.scenario,
        mqtt_host=args.mqtt_host,
        mqtt_port=args.mqtt_port,
        outbox_dir=args.outbox_dir,
        speed=args.speed,
        loop=True,
        stop_event=stop_event,
        shutdown_flag=lambda: shutdown_requested,
    )


if __name__ == "__main__":
    raise SystemExit(main())
