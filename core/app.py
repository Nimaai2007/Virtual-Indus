"""FastAPI service exposing twin state, metrics, bottleneck, incidents, decisions, and WS /stream."""

from __future__ import annotations

import argparse
import asyncio
import hmac
import os
import threading
import time
from collections import deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from fastapi import FastAPI, Header, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from contracts import (
    AskRequest,
    AskResponse,
    BottleneckResponse,
    EventType,
    ExposureComparison,
    IncidentDetailResponse,
    IncidentListResponse,
    IncidentRecord,
    InspectionVerdict,
    LineConfig,
    LineEvent,
    LineStateResponse,
    MetricsResponse,
    ReasonerOutput,
    RecommendationDecisionRecord,
    RecommendationDecisionRequest,
    StreamMessage,
    UnitVisitRecord,
    WhatIfRequest,
    WhatIfResult,
    load_line_config,
)

from .event_log import SqliteEventLog
from .ingest import CoreIngestService, MqttCoreSubscriber


class _StreamHub:
    """Thread-safe WebSocket fan-out hub converting core updates into StreamMessages."""

    def __init__(self, ingest: CoreIngestService, event_log: SqliteEventLog) -> None:
        self._ingest = ingest
        self._log = event_log
        self._loop: asyncio.AbstractEventLoop | None = None
        self._clients: set[asyncio.Queue[str]] = set()
        self._last_snapshot_push_wall = 0.0

    def attach_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def register(self) -> asyncio.Queue[str]:
        q: asyncio.Queue[str] = asyncio.Queue(maxsize=256)
        self._clients.add(q)
        return q

    def unregister(self, q: asyncio.Queue[str]) -> None:
        self._clients.discard(q)

    def _enqueue_json(self, raw_json: str) -> None:
        for q in list(self._clients):
            if q.full():
                with suppress(asyncio.QueueEmpty):
                    q.get_nowait()
            with suppress(asyncio.QueueFull):
                q.put_nowait(raw_json)

    def broadcast_message(self, msg: StreamMessage) -> None:
        if self._loop is None or not self._clients:
            return
        raw_json = msg.model_dump_json(by_alias=True)
        with suppress(RuntimeError):
            self._loop.call_soon_threadsafe(self._enqueue_json, raw_json)

    def broadcast_snapshots(self) -> None:
        if self._loop is None or not self._clients:
            return
        state = self._ingest.get_state()
        metrics = self._ingest.get_metrics()
        bottleneck = self._ingest.get_bottleneck()
        ts = state.as_of_ts
        for msg_type, payload in (
            ("state", state.model_dump(mode="json", by_alias=True)),
            ("metrics", metrics.model_dump(mode="json", by_alias=True)),
            ("bottleneck", bottleneck.model_dump(mode="json", by_alias=True)),
        ):
            self.broadcast_message(
                StreamMessage(type=msg_type, ts=ts, data=payload)  # type: ignore[arg-type]
            )

    def on_event_applied(self, event: LineEvent) -> None:
        if self._loop is None or not self._clients:
            return
        self.broadcast_message(
            StreamMessage(
                type="event",
                ts=event.ts,
                data=event.model_dump(mode="json", by_alias=True),
            )
        )
        now = time.monotonic()
        if event.type.value != "heartbeat" or (now - self._last_snapshot_push_wall) >= 0.5:
            self._last_snapshot_push_wall = now
            self.broadcast_snapshots()

    def on_incident_updated(self, incident: IncidentRecord) -> None:
        self.broadcast_message(
            StreamMessage(
                type="incident",
                ts=incident.updated_ts,
                data=incident.model_dump(mode="json", by_alias=True),
            )
        )


def create_app(
    *,
    line_config: LineConfig,
    db_path: str | Path,
    mqtt_host: str | None = None,
    mqtt_port: int = 1883,
    lateness_window_ms: int | None = None,
    reasoner_url: str | None = None,
    cors_origins: list[str] | None = None,
    admin_token: str | None = None,
    ask_rate_limit_per_minute: int = 10,
) -> FastAPI:
    """Create a FastAPI app backed by SQLite WAL event log and CoreIngestService."""
    resolved_admin_token = (
        admin_token if admin_token is not None else os.environ.get("ADMIN_TOKEN", "")
    ).strip() or None
    ask_timestamps: deque[float] = deque()
    ask_rate_lock = threading.Lock()

    def _require_admin_token(x_admin_token: str | None) -> None:
        if resolved_admin_token is None:
            return
        if not x_admin_token or not hmac.compare_digest(x_admin_token, resolved_admin_token):
            raise HTTPException(
                status_code=401,
                detail="Missing or invalid X-Admin-Token header.",
            )

    event_log = SqliteEventLog(db_path)
    ingest = CoreIngestService(
        line_config=line_config,
        event_log=event_log,
        lateness_window_ms=lateness_window_ms,
    )
    hub = _StreamHub(ingest, event_log)
    ingest.set_on_state_updated(hub.on_event_applied)
    ingest.set_on_incident_updated(hub.on_incident_updated)

    subscriber: MqttCoreSubscriber | None = (
        MqttCoreSubscriber(
            ingest_service=ingest,
            host=mqtt_host,
            port=mqtt_port,
            flush_on_receive=False,
        )
        if mqtt_host
        else None
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        del app
        loop = asyncio.get_running_loop()
        hub.attach_loop(loop)
        if subscriber is not None:
            subscriber.start()

        async def _staleness_pump() -> None:
            while True:
                await asyncio.sleep(1.0)
                hub.broadcast_snapshots()

        pump_task = asyncio.create_task(_staleness_pump())
        try:
            yield
        finally:
            pump_task.cancel()
            with suppress(asyncio.CancelledError):
                await pump_task
            if subscriber is not None:
                subscriber.stop()
            event_log.close()

    app = FastAPI(
        title="Virtual-Indus v2 Digital Twin Core",
        version="2.0.0",
        lifespan=lifespan,
    )
    origins = cors_origins or [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.event_log = event_log
    app.state.ingest = ingest
    app.state.hub = hub
    app.state.subscriber = subscriber

    @app.get("/health")
    def health() -> dict[str, Any]:
        sequence_gaps = event_log.sequence_gaps()
        mqtt_healthy = subscriber.healthy if subscriber is not None else True
        return {
            "status": "ok" if mqtt_healthy and not sequence_gaps else "degraded",
            "line_id": line_config.line_id,
            "events_logged": event_log.count_events(),
            "pending_lateness": ingest.pending_lateness_count(),
            "mqtt_connected": subscriber.connected if subscriber is not None else False,
            "mqtt_thread_alive": subscriber.thread_alive if subscriber is not None else False,
            "sequence_gaps": sequence_gaps,
        }

    @app.get("/state", response_model=LineStateResponse)
    def get_state(
        as_of_ts: int | None = Query(default=None, ge=0),
    ) -> LineStateResponse:
        return ingest.get_state(as_of_ts=as_of_ts)

    @app.get("/metrics", response_model=MetricsResponse)
    def get_metrics(
        as_of_ts: int | None = Query(default=None, ge=0),
    ) -> MetricsResponse:
        return ingest.get_metrics(as_of_ts=as_of_ts)

    @app.get("/bottleneck", response_model=BottleneckResponse)
    def get_bottleneck(
        as_of_ts: int | None = Query(default=None, ge=0),
    ) -> BottleneckResponse:
        return ingest.get_bottleneck(as_of_ts=as_of_ts)

    @app.get("/unit-visits", response_model=list[UnitVisitRecord])
    def get_unit_visits(
        unit_id: str | None = Query(default=None),
    ) -> list[UnitVisitRecord]:
        return ingest.get_unit_visits(unit_id=unit_id)

    @app.get("/trace-units")
    def get_trace_units(
        unit_ids: str | None = Query(default=None),
        machine_id: str | None = Query(default=None),
        verdict: InspectionVerdict | None = None,
        limit: int = Query(default=50, ge=1, le=200),
    ) -> list[dict[str, Any]]:
        parsed_ids = [u.strip() for u in unit_ids.split(",") if u.strip()] if unit_ids else None
        return ingest.trace_units(
            unit_ids=parsed_ids,
            machine_id=machine_id,
            verdict=verdict,
            limit=limit,
        )

    @app.get("/compare-exposure", response_model=list[ExposureComparison])
    def get_compare_exposure(
        affected_machine_id: str = Query(...),
        upstream_machine_id: str | None = Query(default=None),
        signal: str | None = Query(default=None),
        as_of_ts: int | None = Query(default=None, ge=0),
    ) -> list[ExposureComparison]:
        return ingest.compare_exposure(
            affected_machine_id=affected_machine_id,
            upstream_machine_id=upstream_machine_id,
            signal=signal,
            as_of_ts=as_of_ts,
        )

    @app.get("/events")
    def get_recent_events(
        limit: int = Query(default=100, ge=1, le=500),
        machine_id: str | None = Query(default=None),
        event_type: EventType | None = None,
        start_ts: int | None = Query(default=None, ge=0),
        end_ts: int | None = Query(default=None, ge=0),
    ) -> list[dict[str, Any]]:
        if start_ts is not None and end_ts is not None and start_ts > end_ts:
            raise HTTPException(status_code=422, detail="start_ts must be <= end_ts.")
        return [
            ev.model_dump(mode="json", by_alias=True)
            for ev in event_log.query_events(
                limit=limit,
                machine_id=machine_id,
                event_type=event_type.value if event_type is not None else None,
                start_ts=start_ts,
                end_ts=end_ts,
            )
        ]

    @app.get("/incidents", response_model=IncidentListResponse)
    def get_incidents() -> IncidentListResponse:
        return IncidentListResponse(incidents=event_log.list_incidents())

    @app.get("/incidents/{incident_id}", response_model=IncidentDetailResponse)
    def get_incident(incident_id: str) -> IncidentDetailResponse:
        incident = event_log.get_incident(incident_id)
        if incident is None:
            raise HTTPException(status_code=404, detail=f"Incident {incident_id!r} not found.")
        return IncidentDetailResponse(incident=incident)

    @app.post("/incidents/{incident_id}/explanation", response_model=IncidentDetailResponse)
    def attach_incident_explanation(
        incident_id: str,
        body: dict[str, Any],
        x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
    ) -> IncidentDetailResponse:
        _require_admin_token(x_admin_token)
        incident = event_log.get_incident(incident_id)
        if incident is None:
            raise HTTPException(status_code=404, detail=f"Incident {incident_id!r} not found.")
        raw_status = str(body.get("llm_status", "completed"))
        if raw_status not in ("pending", "completed", "fallback", "offline"):
            raise HTTPException(status_code=422, detail=f"Invalid llm_status: {raw_status!r}")
        raw_exp = body.get("llm_explanation")
        parsed_exp = ReasonerOutput.model_validate(raw_exp) if raw_exp is not None else None
        updated = incident.model_copy(
            update={
                "llm_explanation": parsed_exp,
                "llm_status": raw_status,
                "updated_ts": max(incident.updated_ts, int(time.time() * 1000)),
            }
        )
        event_log.upsert_incident(updated)
        hub.on_incident_updated(updated)
        return IncidentDetailResponse(incident=updated)

    @app.post(
        "/recommendations/{recommendation_id}/decision",
        response_model=RecommendationDecisionRecord,
    )
    def post_recommendation_decision(
        recommendation_id: str,
        body: RecommendationDecisionRequest,
    ) -> RecommendationDecisionRecord:
        # Advisory only: record operator decision in SQLite, never actuate a machine.
        now_ts = ingest.effective_live_as_of_ts() or int(time.time() * 1000)
        record = event_log.record_decision(
            recommendation_id=recommendation_id,
            req=body,
            decided_at_ts=now_ts,
        )
        if record is None:
            raise HTTPException(
                status_code=404,
                detail=f"Recommendation {recommendation_id!r} not found.",
            )
        updated_incident = event_log.get_incident(record.incident_id)
        if updated_incident is not None:
            hub.broadcast_message(
                StreamMessage(
                    type="incident",
                    ts=record.decided_at_ts,
                    data=updated_incident.model_dump(mode="json", by_alias=True),
                )
            )
        return record

    @app.post("/what-if", response_model=WhatIfResult)
    def post_what_if(
        body: WhatIfRequest,
        as_of_ts: int | None = Query(default=None, ge=0),
    ) -> WhatIfResult:
        try:
            return ingest.run_what_if(body, as_of_ts=as_of_ts)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/ask", response_model=AskResponse)
    async def post_ask(body: AskRequest) -> AskResponse:
        now = time.monotonic()
        with ask_rate_lock:
            while ask_timestamps and (now - ask_timestamps[0]) >= 60.0:
                ask_timestamps.popleft()
            if len(ask_timestamps) >= ask_rate_limit_per_minute:
                raise HTTPException(
                    status_code=429,
                    detail=(
                        f"Rate limit exceeded on /ask (max {ask_rate_limit_per_minute} "
                        "requests per minute)."
                    ),
                    headers={"Retry-After": "60"},
                )
            ask_timestamps.append(now)
        if not reasoner_url:
            return AskResponse(
                question=body.question,
                status="offline",
                answer=None,
                template_summary=(
                    "LLM reasoner is currently offline. Deterministic metrics, bottleneck, "
                    "and incident logs remain live on the twin core."
                ),
            )
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post(
                    f"{reasoner_url.rstrip('/')}/ask",
                    json=body.model_dump(mode="json"),
                )
                resp.raise_for_status()
                return AskResponse.model_validate(resp.json())
        except Exception:
            return AskResponse(
                question=body.question,
                status="offline",
                answer=None,
                template_summary=(
                    "LLM reasoner did not respond; falling back to deterministic twin core data."
                ),
            )

    @app.post("/events")
    def post_event(
        payload: dict[str, Any],
        flush: bool = Query(default=False),
        ingest_ts: int | None = Query(default=None, ge=0),
        x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
    ) -> dict[str, Any]:
        _require_admin_token(x_admin_token)
        effective_ingest_ts = ingest_ts if ingest_ts is not None else int(time.time() * 1000)
        try:
            res = ingest.ingest_event(payload, ingest_ts=effective_ingest_ts, flush=flush)
        except Exception as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            "event_id": res.event_id,
            "accepted": res.accepted,
            "duplicate": res.duplicate,
            "applied_immediately": res.applied_immediately,
            "recomputed_from_snapshot": res.recomputed_from_snapshot,
        }

    @app.post("/flush")
    def flush_lateness(
        x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
    ) -> dict[str, int]:
        _require_admin_token(x_admin_token)
        flushed = ingest.flush()
        if flushed > 0:
            hub.broadcast_snapshots()
        return {"flushed": flushed}

    @app.websocket("/stream")
    async def websocket_stream(websocket: WebSocket) -> None:
        await websocket.accept()
        queue = hub.register()
        try:
            # Push initial state/metrics/bottleneck snapshots immediately on connect.
            state = ingest.get_state()
            metrics = ingest.get_metrics()
            bottleneck = ingest.get_bottleneck()
            ts = state.as_of_ts
            for msg_type, payload in (
                ("state", state.model_dump(mode="json", by_alias=True)),
                ("metrics", metrics.model_dump(mode="json", by_alias=True)),
                ("bottleneck", bottleneck.model_dump(mode="json", by_alias=True)),
            ):
                initial_msg = StreamMessage(
                    type=msg_type,  # type: ignore[arg-type]
                    ts=ts,
                    data=payload,
                )
                await websocket.send_text(initial_msg.model_dump_json(by_alias=True))

            for inc in event_log.list_incidents():
                inc_msg = StreamMessage(
                    type="incident",
                    ts=inc.updated_ts,
                    data=inc.model_dump(mode="json", by_alias=True),
                )
                await websocket.send_text(inc_msg.model_dump_json(by_alias=True))

            while True:
                msg_text = await queue.get()
                await websocket.send_text(msg_text)
        except WebSocketDisconnect:
            pass
        finally:
            hub.unregister(queue)

    return app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Virtual-Indus v2 twin core API")
    parser.add_argument(
        "--line-config",
        type=Path,
        default=Path(os.environ.get("LINE_CONFIG", "config/line.yaml")),
    )
    parser.add_argument(
        "--db-path",
        type=Path,
        default=Path(os.environ.get("CORE_DB", "core_twin.sqlite3")),
    )
    parser.add_argument("--host", default=os.environ.get("CORE_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("CORE_PORT", "8000")))
    parser.add_argument("--mqtt-host", default=os.environ.get("MQTT_HOST", ""))
    parser.add_argument("--mqtt-port", type=int, default=int(os.environ.get("MQTT_PORT", "1883")))
    parser.add_argument("--reasoner-url", default=os.environ.get("REASONER_URL", ""))
    args = parser.parse_args(argv)

    raw_cors = os.environ.get("CORS_ORIGINS", "")
    cors_origins = [
        origin.strip().rstrip("/") for origin in raw_cors.split(",") if origin.strip()
    ] or None
    admin_token = os.environ.get("ADMIN_TOKEN")

    cfg = load_line_config(args.line_config)
    app = create_app(
        line_config=cfg,
        db_path=args.db_path,
        mqtt_host=args.mqtt_host or None,
        mqtt_port=args.mqtt_port,
        reasoner_url=args.reasoner_url or None,
        cors_origins=cors_origins,
        admin_token=admin_token,
    )
    uvicorn.run(app, host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
