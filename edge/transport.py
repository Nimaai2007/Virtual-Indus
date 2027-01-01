"""MQTT QoS 1 transport draining the SQLite WAL outbox on broker PUBACK."""

from __future__ import annotations

import contextlib
import threading
from typing import Any, Protocol

import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion, MQTTErrorCode
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode

from .outbox import SqliteOutbox


class OutboxPublisher(Protocol):
    """Transport interface used by EdgeAgent to trigger outbox flushing."""

    def notify(self) -> None: ...


class MqttOutboxPublisher:
    """Publishes queued outbox events at MQTT QoS 1 and deletes only on PUBACK."""

    def __init__(
        self,
        *,
        outbox: SqliteOutbox,
        host: str,
        port: int = 1883,
        client_id: str,
        keepalive: int = 30,
        max_inflight: int = 32,
    ) -> None:
        self._outbox = outbox
        self._host = host
        self._port = port
        self._client_id = client_id
        self._keepalive = keepalive
        self._max_inflight = max_inflight

        self._lock = threading.Lock()
        self._connected = False
        self._inflight_mids: dict[int, str] = {}
        self._inflight_event_ids: set[str] = set()
        self._early_acked_mids: set[int] = set()
        self._has_backlog = False
        self._wake_event = threading.Event()
        self._stop_event = threading.Event()
        self._worker_thread: threading.Thread | None = None

        self._client = mqtt.Client(
            callback_api_version=CallbackAPIVersion.VERSION2,
            client_id=client_id,
            clean_session=False,
            protocol=mqtt.MQTTv311,
            reconnect_on_failure=True,
        )
        self._client.reconnect_delay_set(min_delay=1, max_delay=3)
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._client.on_publish = self._on_publish

    @property
    def connected(self) -> bool:
        with self._lock:
            return self._connected

    def start(self) -> None:
        """Connect to MQTT broker in background and start draining the outbox."""
        self._stop_event.clear()
        self._client.connect_async(self._host, self._port, keepalive=self._keepalive)
        self._client.loop_start()
        self._worker_thread = threading.Thread(
            target=self._drain_loop,
            name=f"outbox-drain-{self._client_id}",
            daemon=True,
        )
        self._worker_thread.start()

    def stop(self) -> None:
        """Gracefully stop background loops without discarding unacknowledged outbox rows."""
        self._stop_event.set()
        self._wake_event.set()
        if self._worker_thread is not None:
            self._worker_thread.join(timeout=3.0)
            self._worker_thread = None
        with contextlib.suppress(Exception):
            self._client.disconnect()
        self._client.loop_stop()

    def notify(self) -> None:
        """Wake the drain loop immediately after a new event is enqueued."""
        self._wake_event.set()

    def flush_once(self, batch_size: int = 32) -> int:
        """Publish available outbox records up to `max_inflight`; return count sent."""
        with self._lock:
            if not self._connected:
                return 0
            available_slots = self._max_inflight - len(self._inflight_mids)
            if available_slots <= 0:
                return 0
            inflight_ids = set(self._inflight_event_ids)

        candidates = self._outbox.peek_batch(limit=max(batch_size, available_slots * 2))
        sent = 0
        has_backlog = False
        for rec in candidates:
            if sent >= available_slots:
                has_backlog = True
                break
            if rec.event_id in inflight_ids:
                continue
            if not self.connected:
                break

            # Never hold self._lock across client.publish() to prevent AB-BA lock inversion
            # with paho's network thread callbacks (_on_publish / _on_disconnect).
            info = self._client.publish(
                rec.topic,
                payload=rec.payload_json,
                qos=1,
                retain=False,
            )
            if info.rc != MQTTErrorCode.MQTT_ERR_SUCCESS:
                break

            acked_early = False
            with self._lock:
                if not self._connected:
                    break
                if info.mid in self._early_acked_mids:
                    self._early_acked_mids.discard(info.mid)
                    acked_early = True
                else:
                    self._inflight_mids[info.mid] = rec.event_id
                    self._inflight_event_ids.add(rec.event_id)
                    inflight_ids.add(rec.event_id)

            if acked_early:
                self._outbox.delete_acked(rec.event_id)
            sent += 1
        with self._lock:
            self._has_backlog = has_backlog or sent >= available_slots
        return sent

    def _drain_loop(self) -> None:
        while not self._stop_event.is_set():
            self.flush_once()
            with self._lock:
                backlog = self._has_backlog
            if backlog:
                # Only re-check promptly when there is an unsent backlog queued behind inflight slots.
                self._wake_event.wait(timeout=0.05)
                self._wake_event.clear()
                continue
            self._wake_event.wait(timeout=0.5)
            self._wake_event.clear()

    def _on_connect(
        self,
        client: mqtt.Client,
        userdata: Any,
        flags: mqtt.ConnectFlags,
        reason_code: ReasonCode,
        properties: Properties | None,
    ) -> None:
        del client, userdata, flags, properties
        if reason_code == 0 or not reason_code.is_failure:
            with self._lock:
                self._connected = True
                self._inflight_mids.clear()
                self._inflight_event_ids.clear()
                self._early_acked_mids.clear()
            self._wake_event.set()

    def _on_disconnect(
        self,
        client: mqtt.Client,
        userdata: Any,
        disconnect_flags: mqtt.DisconnectFlags,
        reason_code: ReasonCode,
        properties: Properties | None,
    ) -> None:
        del client, userdata, disconnect_flags, reason_code, properties
        with self._lock:
            self._connected = False
            self._inflight_mids.clear()
            self._inflight_event_ids.clear()
            self._early_acked_mids.clear()

    def _on_publish(
        self,
        client: mqtt.Client,
        userdata: Any,
        mid: int,
        reason_code: ReasonCode,
        properties: Properties | None,
    ) -> None:
        del client, userdata, reason_code, properties
        with self._lock:
            event_id = self._inflight_mids.pop(mid, None)
            if event_id is not None:
                self._inflight_event_ids.discard(event_id)
            elif self._connected:
                self._early_acked_mids.add(mid)
        if event_id is not None:
            self._outbox.delete_acked(event_id)
            with self._lock:
                backlog = self._has_backlog
            if backlog:
                self._wake_event.set()
