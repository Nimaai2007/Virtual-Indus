"""Single-container supervisor starting mosquitto, core, sim, and reasoner in order."""

from __future__ import annotations

import contextlib
import logging
import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

logger = logging.getLogger("deploy.start")

_SQLITE_PATTERNS: tuple[str, ...] = (
    "*.sqlite",
    "*.sqlite3",
    "*.sqlite-wal",
    "*.sqlite-shm",
    "*.sqlite3-wal",
    "*.sqlite3-shm",
    "*.db",
    "*.db-wal",
    "*.db-shm",
)


def _configure_logging() -> None:
    root = logging.getLogger()
    if not root.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
        root.addHandler(handler)
    root.setLevel(logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


def cleanup_sqlite_files(data_dir: Path, explicit_paths: list[Path] | None = None) -> int:
    """Remove stale SQLite database, WAL, and SHM files on boot."""
    removed = 0
    if data_dir.exists():
        for pattern in _SQLITE_PATTERNS:
            for file_path in data_dir.glob(pattern):
                if file_path.is_file():
                    file_path.unlink(missing_ok=True)
                    removed += 1
    for path in explicit_paths or []:
        for suffix in ("", "-wal", "-shm"):
            candidate = Path(f"{path}{suffix}")
            if candidate.is_file():
                candidate.unlink(missing_ok=True)
                removed += 1
    return removed


def write_mosquitto_config(conf_path: Path, *, host: str = "127.0.0.1", port: int = 1883) -> Path:
    """Write a local-only, persistence-disabled Mosquitto config."""
    conf_path.parent.mkdir(parents=True, exist_ok=True)
    conf_path.write_text(
        "\n".join(
            [
                f"listener {port} {host}",
                "allow_anonymous true",
                "persistence false",
                "max_queued_messages 250000",
                "log_dest stdout",
                # Hide noise from non-MQTT connections; remove temporarily
                # when debugging MQTT client connections.
                "connection_messages false",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return conf_path


def _check_tcp(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def _check_http_ok(client: httpx.Client, url: str, *, require_key: str | None = None) -> bool:
    try:
        resp = client.get(url, timeout=2.0)
        if resp.status_code != 200:
            return False
        if require_key is not None:
            data = resp.json()
            return bool(data.get(require_key))
        return True
    except Exception:
        return False


def _check_sim_live(client: httpx.Client, core_url: str) -> bool:
    """Confirm plant + all edge machines are live (beyond initial UNKNOWN/calibration)."""
    try:
        resp = client.get(f"{core_url}/state", timeout=2.0)
        if resp.status_code != 200:
            return False
        data = resp.json()
        machines = data.get("machines") or []
        return (
            len(machines) > 0
            and int(data.get("total_events_applied", 0)) > 0
            and all(str(m.get("state", "UNKNOWN")) != "UNKNOWN" for m in machines)
        )
    except Exception:
        return False


def _wait_ready(
    *,
    description: str,
    check_fn: Callable[[], bool],
    processes: list[tuple[str, subprocess.Popen[Any]]],
    shutdown_check: Callable[[], bool],
    timeout_s: float = 120.0,
    probe_interval_s: float = 1.0,
) -> None:
    deadline = time.monotonic() + timeout_s
    next_probe = 0.0
    while time.monotonic() < deadline:
        if shutdown_check():
            raise RuntimeError(f"Shutdown requested while waiting for {description}")
        for name, proc in processes:
            code = proc.poll()
            if code is not None:
                raise RuntimeError(
                    f"Child process {name!r} exited early with code {code} while waiting for {description}"
                )
        now = time.monotonic()
        if now >= next_probe:
            if check_fn():
                logger.info("%s is ready", description)
                return
            next_probe = now + probe_interval_s
        time.sleep(0.25)
    raise TimeoutError(f"Timed out after {timeout_s}s waiting for {description}")


def _terminate_children(processes: list[tuple[str, subprocess.Popen[Any]]]) -> None:
    for name, proc in reversed(processes):
        if proc.poll() is None:
            logger.info("Sending SIGTERM to %s (pid=%s)", name, proc.pid)
            with contextlib.suppress(OSError):
                proc.terminate()

    deadline = time.monotonic() + 12.0
    for name, proc in reversed(processes):
        if proc.poll() is not None:
            continue
        remaining = max(0.2, deadline - time.monotonic())
        try:
            proc.wait(timeout=remaining)
        except subprocess.TimeoutExpired:
            logger.warning("Killing unresponsive child %s (pid=%s)", name, proc.pid)
            try:
                proc.kill()
                proc.wait(timeout=2.0)
            except OSError:
                pass


def supervise() -> int:
    """Start mosquitto, core, sim, and reasoner sequentially and supervise them."""
    _configure_logging()

    port = int(os.environ.get("PORT", "10000"))
    data_dir = Path(os.environ.get("DATA_DIR", "/data"))
    data_dir.mkdir(parents=True, exist_ok=True)

    core_db = Path(os.environ.get("CORE_DB", str(data_dir / "core_twin.sqlite3")))
    reasoner_db = Path(os.environ.get("REASONER_DB", str(data_dir / "reasoner_audit.sqlite3")))
    line_config = os.environ.get("LINE_CONFIG", "config/line.yaml")
    scenario_path = os.environ.get("SCENARIO_PATH", "scenarios/s4_m5_jam_blocking.yaml")
    mqtt_host = "127.0.0.1"
    mqtt_port = 1883
    reasoner_port = 8001

    removed = cleanup_sqlite_files(data_dir, explicit_paths=[core_db, reasoner_db])
    logger.info("Cleaned up %d stale SQLite file(s) in %s", removed, data_dir)

    mosquitto_conf = write_mosquitto_config(
        data_dir / "mosquitto.conf",
        host=mqtt_host,
        port=mqtt_port,
    )

    child_env = os.environ.copy()
    child_env["PYTHONUNBUFFERED"] = "1"
    existing_pp = child_env.get("PYTHONPATH", "")
    repo_str = str(_REPO_ROOT)
    child_env["PYTHONPATH"] = f"{repo_str}{os.pathsep}{existing_pp}" if existing_pp else repo_str
    child_env["DATA_DIR"] = str(data_dir)
    child_env["LINE_CONFIG"] = line_config
    child_env["SCENARIO_PATH"] = scenario_path

    shutdown_requested = False
    processes: list[tuple[str, subprocess.Popen[Any]]] = []

    def _on_signal(signum: int, frame: Any) -> None:
        del frame
        nonlocal shutdown_requested
        logger.info("Supervisor received signal %s; forwarding shutdown to children", signum)
        shutdown_requested = True
        for _, proc in reversed(processes):
            if proc.poll() is None:
                with contextlib.suppress(OSError):
                    proc.terminate()

    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)

    def _spawn(name: str, cmd: list[str]) -> subprocess.Popen[Any]:
        logger.info("Starting %s: %s", name, " ".join(cmd))
        proc = subprocess.Popen(
            cmd,
            cwd=str(_REPO_ROOT),
            env=child_env,
            stdout=sys.stdout,
            stderr=subprocess.STDOUT,
        )
        processes.append((name, proc))
        return proc

    try:
        with httpx.Client() as http_client:
            # 1. Mosquitto
            _spawn("mosquitto", ["mosquitto", "-c", str(mosquitto_conf)])
            _wait_ready(
                description=f"mosquitto ({mqtt_host}:{mqtt_port})",
                check_fn=lambda: _check_tcp(mqtt_host, mqtt_port),
                processes=processes,
                shutdown_check=lambda: shutdown_requested,
                timeout_s=45.0,
                probe_interval_s=0.25,
            )

            # 2. Twin Core
            core_url = f"http://127.0.0.1:{port}"
            reasoner_url = f"http://127.0.0.1:{reasoner_port}"
            _spawn(
                "core",
                [
                    sys.executable,
                    "-m",
                    "core",
                    "--host",
                    "0.0.0.0",
                    "--port",
                    str(port),
                    "--mqtt-host",
                    mqtt_host,
                    "--mqtt-port",
                    str(mqtt_port),
                    "--reasoner-url",
                    reasoner_url,
                    "--db-path",
                    str(core_db),
                    "--line-config",
                    line_config,
                ],
            )
            _wait_ready(
                description=f"core ({core_url}/health)",
                check_fn=lambda: _check_http_ok(
                    http_client, f"{core_url}/health", require_key="mqtt_connected"
                ),
                processes=processes,
                shutdown_check=lambda: shutdown_requested,
                timeout_s=120.0,
                probe_interval_s=1.0,
            )

            # 3. Simulator (5 edge agents + looping plant)
            _spawn(
                "sim",
                [
                    sys.executable,
                    "deploy/sim.py",
                    "--line-config",
                    line_config,
                    "--scenario",
                    scenario_path,
                    "--mqtt-host",
                    mqtt_host,
                    "--mqtt-port",
                    str(mqtt_port),
                    "--outbox-dir",
                    str(data_dir),
                ],
            )
            _wait_ready(
                description="sim (initial events flowing to core)",
                check_fn=lambda: _check_sim_live(http_client, core_url),
                processes=processes,
                shutdown_check=lambda: shutdown_requested,
                timeout_s=180.0,
                probe_interval_s=2.0,
            )

            # 4. Reasoner
            _spawn(
                "reasoner",
                [
                    sys.executable,
                    "-m",
                    "reasoner",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(reasoner_port),
                    "--core-url",
                    core_url,
                    "--audit-db",
                    str(reasoner_db),
                    "--poll-interval",
                    "5.0",
                ],
            )
            _wait_ready(
                description=f"reasoner ({reasoner_url}/health)",
                check_fn=lambda: _check_http_ok(http_client, f"{reasoner_url}/health"),
                processes=processes,
                shutdown_check=lambda: shutdown_requested,
                timeout_s=240.0,
                probe_interval_s=2.0,
            )

        logger.info("All 4 services started and ready; entering supervision loop")
        while not shutdown_requested:
            for name, proc in processes:
                code = proc.poll()
                if code is not None:
                    if shutdown_requested:
                        break
                    logger.error(
                        "Child %s exited unexpectedly with code %s; stopping all services",
                        name,
                        code,
                    )
                    _terminate_children(processes)
                    return code if code != 0 else 1
            time.sleep(0.25)

        _terminate_children(processes)
        return 0
    except Exception:
        logger.exception("Supervisor failure; shutting down children")
        _terminate_children(processes)
        return 1


def main() -> int:
    return supervise()


if __name__ == "__main__":
    raise SystemExit(main())
