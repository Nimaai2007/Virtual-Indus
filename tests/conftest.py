from __future__ import annotations

import socket
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session")
def mosquitto_broker() -> Iterator[tuple[str, int]]:
    """Start an isolated real Mosquitto broker for transport integration tests."""
    container_id = subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "-d",
            "-p",
            "127.0.0.1::1883",
            "-v",
            f"{ROOT_DIR / 'mosquitto' / 'mosquitto.conf'}:/mosquitto/config/mosquitto.conf:ro",
            "eclipse-mosquitto:2.0.20",
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    try:
        port_output = subprocess.run(
            ["docker", "port", container_id, "1883/tcp"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        port = int(port_output.rsplit(":", maxsplit=1)[1])
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                    break
            except OSError:
                time.sleep(0.1)
        else:
            pytest.fail("Mosquitto container did not accept TCP connections.")
        yield "127.0.0.1", port
    finally:
        subprocess.run(
            ["docker", "stop", container_id],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
