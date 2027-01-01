"""Event validation, lateness ordering, snapshot-backed replay, and MQTT ingest."""

from __future__ import annotations

import contextlib
import heapq
import json
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode

from contracts import (
    BottleneckResponse,
    ExposureComparison,
    IncidentRecord,
    InspectionVerdict,
    LineConfig,
    LineEvent,
    LineStateResponse,
    MachineState,
    MetricsResponse,
    UnitVisitRecord,
    WhatIfRequest,
    WhatIfResult,
    parse_event,
    parse_event_json,
)

from .bottleneck import compute_bottleneck_response
from .event_log import OrderKey, SqliteEventLog, StoredEventRecord
from .incidents import IncidentBuilder, compare_exposure, trace_units
from .metrics import compute_metrics_response
from .twin import TwinState, replay_event_records
from .whatif import run_what_if

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class IngestResult:
    """Outcome of ingesting one event into the core."""

    event_id: str
    accepted: bool
    duplicate: bool
    applied_immediately: bool
    recomputed_from_snapshot: bool


class CoreIngestService:
    """Thread-safe event ingest service enforcing Rule 5 (pure function of event log)."""

    def __init__(
        self,
        *,
        line_config: LineConfig,
        event_log: SqliteEventLog,
        lateness_window_ms: int | None = None,
        on_state_updated: Callable[[LineEvent], None] | None = None,
        on_incident_updated: Callable[[IncidentRecord], None] | None = None,
        auto_incidents: bool = True,
    ) -> None:
        self._line_config = line_config
        self._log = event_log
        self._lateness_ms = (
            line_config.core.lateness_window_ms
            if lateness_window_ms is None
            else lateness_window_ms
        )
        self._on_state_updated = on_state_updated
        self._on_incident_updated = on_incident_updated
        self._auto_incidents = auto_incidents
        self._incident_builder = IncidentBuilder(line_config)
        self._incident_builder.restore(event_log)
        self._last_incident_eval_ts: int | None = None
        self._lock = threading.RLock()

        # Reconstruct live twin state from existing event log on startup.
        self._twin = TwinState(line_config)
        self._pending_heap: list[tuple[OrderKey, StoredEventRecord]] = []
        self._pending_ids: set[str] = set()
        self._max_seen_ts: int | None = None
        self._last_live_wall_ms: int | None = None
        self._events_since_snapshot = 0
        self._last_visit_count = 0

        existing = self._log.iter_ordered_events()
        if existing:
            for rec in existing:
                self._twin.apply(rec.event, ingest_ts=rec.ingest_ts)
            self._max_seen_ts = self._twin.last_event_ts
            self._sync_unit_visits()

    @property
    def line_config(self) -> LineConfig:
        return self._line_config

    @property
    def event_log(self) -> SqliteEventLog:
        return self._log

    def pending_lateness_count(self) -> int:
        with self._lock:
            return len(self._pending_heap)

    def ingest_raw_json(
        self,
        raw_payload: bytes | bytearray | str,
        *,
        ingest_ts: int | None = None,
        flush: bool = False,
    ) -> IngestResult:
        """Validate raw JSON payload and pass into the ordered ingest pipeline."""
        raw_bytes = bytes(raw_payload) if isinstance(raw_payload, bytearray) else raw_payload
        event = parse_event_json(raw_bytes)
        return self.ingest_event(event, ingest_ts=ingest_ts, flush=flush)

    def ingest_event(
        self,
        event: LineEvent | dict[str, Any],
        *,
        ingest_ts: int | None = None,
        flush: bool = False,
    ) -> IngestResult:
        """Validate, append to SQLite WAL log, and apply respecting 2 s lateness."""
        validated = event if not isinstance(event, dict) else parse_event(event)
        if validated.machine_id not in {machine.id for machine in self._line_config.machines}:
            raise ValueError(
                f"Unknown machine_id {validated.machine_id!r} for line "
                f"{self._line_config.line_id!r}."
            )
        with self._lock:
            inserted = self._log.append(validated, ingest_ts=ingest_ts)
            if not inserted:
                return IngestResult(
                    event_id=validated.event_id,
                    accepted=True,
                    duplicate=True,
                    applied_immediately=False,
                    recomputed_from_snapshot=False,
                )

            rec = StoredEventRecord(
                event_id=validated.event_id,
                ts=validated.ts,
                machine_id=validated.machine_id,
                seq=validated.seq,
                boot_id=validated.boot_id,
                event_type=validated.type.value,
                ingest_ts=ingest_ts,
                event=validated,
            )
            order_key: OrderKey = (rec.ts, rec.machine_id, rec.seq)
            if self._max_seen_ts is None or rec.ts > self._max_seen_ts:
                self._max_seen_ts = rec.ts

            heapq.heappush(self._pending_heap, (order_key, rec))
            self._pending_ids.add(rec.event_id)
            if ingest_ts is not None:
                self._last_live_wall_ms = int(time.time() * 1000)

            recomputed = False
            applied_now = False
            if flush or self._lateness_ms == 0:
                recomputed = self._apply_ready_events(watermark_ts=None)
                applied_now = rec.event_id not in self._pending_ids
            else:
                assert self._max_seen_ts is not None
                watermark = self._max_seen_ts - self._lateness_ms
                recomputed = self._apply_ready_events(watermark_ts=watermark)
                applied_now = rec.event_id not in self._pending_ids

            return IngestResult(
                event_id=validated.event_id,
                accepted=True,
                duplicate=False,
                applied_immediately=applied_now,
                recomputed_from_snapshot=recomputed,
            )

    def flush(self) -> int:
        """Apply all remaining events held in the lateness buffer immediately."""
        with self._lock:
            count = len(self._pending_heap)
            if count > 0:
                self._apply_ready_events(watermark_ts=None)
            return count

    def _apply_ready_events(self, *, watermark_ts: int | None) -> bool:
        ready: list[StoredEventRecord] = []
        while self._pending_heap:
            order_key, rec = self._pending_heap[0]
            if watermark_ts is not None and order_key[0] > watermark_ts:
                break
            heapq.heappop(self._pending_heap)
            self._pending_ids.discard(rec.event_id)
            ready.append(rec)

        if not ready:
            return False

        earliest_ready = ready[0]
        earliest_key: OrderKey = (
            earliest_ready.ts,
            earliest_ready.machine_id,
            earliest_ready.seq,
        )
        recomputed = False
        if (
            self._twin.last_applied_order_key is not None
            and earliest_key <= self._twin.last_applied_order_key
        ):
            # Out-of-order / post-outage event preceded already-applied state:
            # restore latest snapshot strictly before earliest_key and replay forward.
            self._recompute_from_snapshot(earliest_key)
            recomputed = True
            if self._on_state_updated is not None:
                self._on_state_updated(ready[-1].event)
        else:
            for rec in ready:
                self._twin.apply(rec.event, ingest_ts=rec.ingest_ts)
                self._events_since_snapshot += 1
                if self._events_since_snapshot >= self._line_config.core.snapshot_interval_events:
                    self._save_checkpoint()
                if self._on_state_updated is not None:
                    self._on_state_updated(rec.event)

        self._sync_unit_visits(force=recomputed, events=ready)
        if self._auto_incidents and ready:
            last_ev = ready[-1].event
            down_trigger = any(
                r.event.type.value == "state_change"
                and getattr(r.event.payload, "to", None) == MachineState.DOWN
                for r in ready
            )
            if (
                recomputed
                or down_trigger
                or self._last_incident_eval_ts is None
                or (last_ev.ts - self._last_incident_eval_ts) >= 15_000
            ):
                self._last_incident_eval_ts = last_ev.ts
                updated_incs = self._incident_builder.evaluate(
                    self._twin, self._log, as_of_ts=last_ev.ts
                )
                if self._on_incident_updated is not None:
                    for inc in updated_incs:
                        self._on_incident_updated(inc)
        return recomputed

    def _recompute_from_snapshot(self, target_key: OrderKey) -> None:
        snap = self._log.latest_snapshot_before(target_key)
        if snap is not None:
            restored = TwinState.from_snapshot_dict(self._line_config, json.loads(snap.state_json))
            after_key: OrderKey | None = snap.order_key
        else:
            restored = TwinState(self._line_config)
            after_key = None

        all_after = self._log.iter_ordered_events(after_key=after_key)
        for rec in all_after:
            if rec.event_id in self._pending_ids:
                continue
            restored.apply(rec.event, ingest_ts=rec.ingest_ts)

        self._twin = restored
        self._events_since_snapshot = 0
        self._last_visit_count = 0

    def _save_checkpoint(self) -> None:
        if self._twin.last_applied_order_key is None:
            return
        self._log.save_snapshot(
            order_key=self._twin.last_applied_order_key,
            events_applied=self._twin.total_events_applied,
            state_payload=self._twin.to_snapshot_dict(),
        )
        self._events_since_snapshot = 0

    def _sync_unit_visits(
        self,
        *,
        force: bool = False,
        events: list[StoredEventRecord] | None = None,
    ) -> None:
        if force:
            self._log.replace_unit_visits(self._twin.unit_visits)
            self._last_visit_count = len(self._twin.unit_visits)
            return

        if len(self._twin.unit_visits) > self._last_visit_count:
            new_visits = self._twin.unit_visits[self._last_visit_count :]
            self._log.append_unit_visits(new_visits)
            self._last_visit_count = len(self._twin.unit_visits)

        if events:
            for rec in events:
                if rec.event.type.value == "inspection":
                    # Find matching unit visit updated in TwinState.
                    for visit in reversed(self._twin.unit_visits):
                        if visit.machine_id == rec.machine_id and visit.verdict is not None:
                            self._log.update_visit_verdict(
                                visit.unit_id, visit.machine_id, visit.verdict
                            )
                            break

    def effective_live_as_of_ts(self) -> int | None:
        """Estimate current simulation/live timestamp accounting for wall-clock silence."""
        with self._lock:
            last_ev = self._twin.last_event_ts
            if last_ev is None:
                return None
            if self._last_live_wall_ms is None:
                return last_ev
            elapsed = max(0, int(time.time() * 1000) - self._last_live_wall_ms)
            if elapsed > self._line_config.core.heartbeat_timeout_ms:
                return last_ev + elapsed
            return last_ev

    def set_on_state_updated(self, callback: Callable[[LineEvent], None] | None) -> None:
        with self._lock:
            self._on_state_updated = callback

    def set_on_incident_updated(self, callback: Callable[[IncidentRecord], None] | None) -> None:
        with self._lock:
            self._on_incident_updated = callback

    def run_what_if(self, request: WhatIfRequest, *, as_of_ts: int | None = None) -> WhatIfResult:
        with self._lock:
            eval_ts = as_of_ts if as_of_ts is not None else self.effective_live_as_of_ts()
            return run_what_if(self._twin, self._line_config, request, as_of_ts=eval_ts)

    def trace_units(
        self,
        *,
        unit_ids: list[str] | None = None,
        machine_id: str | None = None,
        verdict: InspectionVerdict | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        with self._lock:
            return trace_units(
                self._twin,
                unit_ids=unit_ids,
                machine_id=machine_id,
                verdict=verdict,
                limit=limit,
            )

    def compare_exposure(
        self,
        *,
        affected_machine_id: str,
        upstream_machine_id: str | None = None,
        signal: str | None = None,
        as_of_ts: int | None = None,
    ) -> list[ExposureComparison]:
        with self._lock:
            eval_ts = as_of_ts if as_of_ts is not None else self.effective_live_as_of_ts()
            return compare_exposure(
                self._twin,
                self._line_config,
                affected_machine_id=affected_machine_id,
                upstream_machine_id=upstream_machine_id,
                signal=signal,
                as_of_ts=eval_ts,
            )

    def evaluate_incidents(self, *, as_of_ts: int | None = None) -> list[IncidentRecord]:
        with self._lock:
            eval_ts = as_of_ts if as_of_ts is not None else self.effective_live_as_of_ts()
            updated = self._incident_builder.evaluate(self._twin, self._log, as_of_ts=eval_ts)
            if self._on_incident_updated is not None:
                for inc in updated:
                    self._on_incident_updated(inc)
            return updated

    def get_state(self, *, as_of_ts: int | None = None) -> LineStateResponse:
        with self._lock:
            eval_ts = as_of_ts if as_of_ts is not None else self.effective_live_as_of_ts()
            return self._twin.build_line_state_response(as_of_ts=eval_ts)

    def get_metrics(self, *, as_of_ts: int | None = None) -> MetricsResponse:
        with self._lock:
            eval_ts = as_of_ts if as_of_ts is not None else self.effective_live_as_of_ts()
            return compute_metrics_response(self._twin, self._line_config, as_of_ts=eval_ts)

    def get_bottleneck(self, *, as_of_ts: int | None = None) -> BottleneckResponse:
        with self._lock:
            eval_ts = as_of_ts if as_of_ts is not None else self.effective_live_as_of_ts()
            return compute_bottleneck_response(self._twin, self._line_config, as_of_ts=eval_ts)

    def get_unit_visits(self, unit_id: str | None = None) -> list[UnitVisitRecord]:
        with self._lock:
            if unit_id is None:
                return list(self._twin.unit_visits)
            return [v for v in self._twin.unit_visits if v.unit_id == unit_id]

    def replay_from_log(
        self, *, as_of_ts: int | None = None
    ) -> tuple[
        LineStateResponse,
        MetricsResponse,
        BottleneckResponse,
    ]:
        """Recompute state, metrics, and bottleneck purely from the SQLite event log."""
        records = self._log.iter_ordered_events()
        replayed = replay_event_records(self._line_config, records)
        return (
            replayed.build_line_state_response(as_of_ts=as_of_ts),
            compute_metrics_response(replayed, self._line_config, as_of_ts=as_of_ts),
            compute_bottleneck_response(replayed, self._line_config, as_of_ts=as_of_ts),
        )


def line_events_wildcard_topic(line_id: str) -> str:
    """Return MQTT subscription wildcard topic for all machines on a line."""
    return f"line/{line_id}/machine/+/events"


class MqttCoreSubscriber:
    """Persistent-session QoS 1 MQTT subscriber feeding CoreIngestService."""

    def __init__(
        self,
        *,
        ingest_service: CoreIngestService,
        host: str,
        port: int = 1883,
        client_id: str | None = None,
        flush_on_receive: bool = False,
        on_message_processed: Callable[[float], None] | None = None,
    ) -> None:
        self._ingest = ingest_service
        self._host = host
        self._port = port
        self._flush_on_receive = flush_on_receive
        self._on_message_processed = on_message_processed
        line_id = ingest_service.line_config.line_id
        self._topic = line_events_wildcard_topic(line_id)
        self._client = mqtt.Client(
            callback_api_version=CallbackAPIVersion.VERSION2,
            client_id=client_id or f"core-twin-{line_id}",
            clean_session=False,
            protocol=mqtt.MQTTv311,
            reconnect_on_failure=True,
        )
        self._client.reconnect_delay_set(min_delay=1, max_delay=5)
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._client.on_message = self._on_message
        self._connected = False

    @property
    def connected(self) -> bool:
        return self._connected

    @property
    def thread_alive(self) -> bool:
        thread = self._client._thread
        return thread is not None and thread.is_alive()

    @property
    def healthy(self) -> bool:
        return self.connected and self.thread_alive

    def start(self) -> None:
        self._client.connect_async(self._host, self._port, keepalive=30)
        self._client.loop_start()

    def stop(self) -> None:
        with contextlib.suppress(Exception):
            self._client.disconnect()
        self._client.loop_stop()

    def _on_connect(
        self,
        client: mqtt.Client,
        userdata: Any,
        flags: mqtt.ConnectFlags,
        reason_code: ReasonCode,
        properties: Properties | None,
    ) -> None:
        del userdata, flags, properties
        if reason_code == 0 or not reason_code.is_failure:
            self._connected = True
            client.subscribe(self._topic, qos=1)

    def _on_disconnect(
        self,
        client: mqtt.Client,
        userdata: Any,
        disconnect_flags: mqtt.DisconnectFlags,
        reason_code: ReasonCode,
        properties: Properties | None,
    ) -> None:
        del client, userdata, disconnect_flags, reason_code, properties
        self._connected = False

    def _on_message(
        self,
        client: mqtt.Client,
        userdata: Any,
        msg: mqtt.MQTTMessage,
    ) -> None:
        del client, userdata
        now_ms = int(time.time() * 1000)
        started = time.perf_counter()
        try:
            self._ingest.ingest_raw_json(
                msg.payload, ingest_ts=now_ms, flush=self._flush_on_receive
            )
        except Exception as exc:
            logger.exception("Rejected MQTT event payload")
            try:
                self._ingest.event_log.record_rejected_message(bytes(msg.payload), str(exc))
            except Exception:
                logger.exception("Failed to persist rejected MQTT event payload")
        finally:
            if self._on_message_processed is not None:
                self._on_message_processed((time.perf_counter() - started) * 1000.0)
