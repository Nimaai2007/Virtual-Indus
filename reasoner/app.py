"""Standalone async worker and FastAPI service for the LLM reasoner."""

from __future__ import annotations

import argparse
import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from fastapi import FastAPI

from contracts import AskRequest, AskResponse, IncidentRecord

from .audit import ReasonerAuditStore
from .engine import ExplainResult, ReasonerEngine
from .provider import LLMProvider, build_provider_from_env
from .tools import HttpToolBackend, ToolBackend


def create_reasoner_app(
    *,
    core_url: str | None = None,
    provider: LLMProvider | None = None,
    tools: ToolBackend | None = None,
    audit_db_path: str | Path = "reasoner_audit.sqlite3",
    poll_interval_s: float | None = 2.0,
    admin_token: str | None = None,
) -> FastAPI:
    """Create the separate async reasoner service (`core` never waits for it)."""
    resolved_admin_token = (
        admin_token if admin_token is not None else os.environ.get("ADMIN_TOKEN", "")
    ).strip() or None
    audit_store = ReasonerAuditStore(audit_db_path)
    resolved_provider = provider if provider is not None else build_provider_from_env()
    resolved_tools: ToolBackend = (
        tools if tools is not None else HttpToolBackend(core_url or "http://127.0.0.1:8000")
    )
    engine = ReasonerEngine(
        provider=resolved_provider,
        tools=resolved_tools,
        audit_store=audit_store,
    )

    async def _poll_pending_incidents(stop_evt: asyncio.Event) -> None:
        if not core_url or poll_interval_s is None:
            return
        base = core_url.rstrip("/")
        async with httpx.AsyncClient(timeout=10.0) as client:
            while not stop_evt.is_set():
                try:
                    r = await client.get(f"{base}/incidents")
                    if r.status_code == 200:
                        raw_list = r.json().get("incidents", [])
                        for raw_inc in raw_list:
                            if raw_inc.get("llm_status") != "pending":
                                continue
                            inc = IncidentRecord.model_validate(raw_inc)
                            if inc.llm_status == "pending":
                                res = await engine.explain_incident(inc)
                                post_headers = (
                                    {"X-Admin-Token": resolved_admin_token}
                                    if resolved_admin_token is not None
                                    else None
                                )
                                await client.post(
                                    f"{base}/incidents/{inc.incident_id}/explanation",
                                    json={
                                        "llm_status": res.status,
                                        "llm_explanation": res.output.model_dump(mode="json"),
                                    },
                                    headers=post_headers,
                                )
                except Exception:
                    pass
                with suppress(TimeoutError):
                    await asyncio.wait_for(stop_evt.wait(), timeout=poll_interval_s)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        del app
        stop_evt = asyncio.Event()
        poller = (
            asyncio.create_task(_poll_pending_incidents(stop_evt))
            if core_url and poll_interval_s is not None
            else None
        )
        try:
            yield
        finally:
            stop_evt.set()
            if poller is not None:
                poller.cancel()
                with suppress(asyncio.CancelledError):
                    await poller
            audit_store.close()

    app = FastAPI(
        title="Virtual-Indus v2 LLM Reasoner",
        version="2.0.0",
        lifespan=lifespan,
    )
    app.state.engine = engine
    app.state.audit_store = audit_store

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "provider_configured": resolved_provider is not None,
        }

    @app.post("/ask", response_model=AskResponse)
    async def ask(body: AskRequest) -> AskResponse:
        incident: IncidentRecord | None = None
        if body.incident_id and core_url:
            with suppress(Exception):
                async with httpx.AsyncClient(timeout=5.0) as client:
                    r = await client.get(f"{core_url.rstrip('/')}/incidents/{body.incident_id}")
                    if r.status_code == 200:
                        incident = IncidentRecord.model_validate(r.json()["incident"])
        return await engine.answer_question(question=body.question, incident=incident)

    @app.post("/explain/{incident_id}")
    async def explain(incident_id: str, body: dict[str, Any]) -> dict[str, Any]:
        inc = IncidentRecord.model_validate(body)
        res: ExplainResult = await engine.explain_incident(inc)
        return {
            "incident_id": res.incident_id,
            "status": res.status,
            "cache_hit": res.cache_hit,
            "rejected_reasons": res.rejected_reasons,
            "latency_ms": res.latency_ms,
            "output": res.output.model_dump(mode="json"),
        }

    @app.get("/audits")
    def audits(limit: int = 50) -> list[dict[str, Any]]:
        return [
            {
                "audit_id": a.audit_id,
                "created_ts": a.created_ts,
                "incident_id": a.incident_id,
                "question": a.question,
                "cache_hit": a.cache_hit,
                "status": a.status,
                "rejected_reasons": a.rejected_reasons,
                "latency_ms": a.latency_ms,
                "tool_calls": a.tool_calls,
                "output": a.output,
            }
            for a in audit_store.list_audits(limit=limit)
        ]

    return app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Virtual-Indus v2 LLM reasoner worker")
    parser.add_argument("--core-url", default=os.environ.get("CORE_URL", "http://127.0.0.1:8000"))
    parser.add_argument(
        "--audit-db",
        type=Path,
        default=Path(os.environ.get("REASONER_DB", "reasoner_audit.sqlite3")),
    )
    parser.add_argument("--host", default=os.environ.get("REASONER_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("REASONER_PORT", "8001")))
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=float(os.environ.get("REASONER_POLL_INTERVAL_S", "2.0")),
    )
    args = parser.parse_args(argv)

    app = create_reasoner_app(
        core_url=args.core_url,
        audit_db_path=args.audit_db,
        poll_interval_s=args.poll_interval,
        admin_token=os.environ.get("ADMIN_TOKEN"),
    )
    uvicorn.run(app, host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
