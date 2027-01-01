"""Read-only tool definitions and dispatchers for the LLM reasoner."""

from __future__ import annotations

from typing import Any, Protocol

import httpx

from contracts import InspectionVerdict, WhatIfChange, WhatIfRequest
from core.ingest import CoreIngestService

READ_ONLY_TOOL_NAMES: tuple[str, ...] = (
    "get_line_state",
    "get_metrics",
    "get_bottleneck",
    "get_events",
    "trace_units",
    "compare_exposure",
    "run_what_if",
)

TOOL_DECLARATIONS: list[dict[str, Any]] = [
    {
        "name": "get_line_state",
        "description": "Read current machine states, buffer levels, staleness, and clock skew alerts.",
        "parameters": {
            "type": "object",
            "properties": {
                "as_of_ts": {"type": "integer", "description": "Optional evaluation epoch ms."}
            },
        },
    },
    {
        "name": "get_metrics",
        "description": "Read rolling 5-minute and shift OEE, Availability, Performance, Quality, losses, and line throughput.",
        "parameters": {
            "type": "object",
            "properties": {
                "as_of_ts": {"type": "integer", "description": "Optional evaluation epoch ms."}
            },
        },
    },
    {
        "name": "get_bottleneck",
        "description": "Read Method A (active period) and Method B (arrows) bottleneck verdicts and agreement status.",
        "parameters": {
            "type": "object",
            "properties": {
                "as_of_ts": {"type": "integer", "description": "Optional evaluation epoch ms."}
            },
        },
    },
    {
        "name": "get_events",
        "description": "Read recent validated telemetry events (state_change, cycle_complete, anomaly, inspection, data_quality).",
        "parameters": {
            "type": "object",
            "properties": {
                "machine_id": {"type": "string"},
                "event_type": {"type": "string"},
                "start_ts": {"type": "integer", "description": "Inclusive start epoch ms."},
                "end_ts": {"type": "integer", "description": "Inclusive end epoch ms."},
                "limit": {"type": "integer"},
            },
        },
    },
    {
        "name": "trace_units",
        "description": "Trace physical or FIFO-inferred unit visit paths across machines.",
        "parameters": {
            "type": "object",
            "properties": {
                "unit_ids": {"type": "array", "items": {"type": "string"}},
                "machine_id": {"type": "string"},
                "verdict": {"type": "string", "enum": ["ok", "defect"]},
                "limit": {"type": "integer"},
            },
        },
    },
    {
        "name": "compare_exposure",
        "description": "Compare defect rates of units exposed vs. unexposed to upstream anomalies using unit genealogy.",
        "parameters": {
            "type": "object",
            "properties": {
                "affected_machine_id": {"type": "string"},
                "upstream_machine_id": {"type": "string"},
                "signal": {"type": "string"},
                "as_of_ts": {"type": "integer"},
            },
            "required": ["affected_machine_id"],
        },
    },
    {
        "name": "run_what_if",
        "description": "Simulate counterfactual changes from live line snapshot without touching real machines.",
        "parameters": {
            "type": "object",
            "properties": {
                "changes": {
                    "type": "array",
                    "items": {"type": "object"},
                },
                "horizon_minutes": {"type": "number"},
                "replications": {"type": "integer"},
                "seed": {"type": "integer"},
            },
        },
    },
]


class ToolBackend(Protocol):
    """Read-only interface providing twin state and simulation tools to the reasoner."""

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any: ...


class InProcessToolBackend:
    """Executes read-only tools directly against CoreIngestService."""

    def __init__(self, ingest: CoreIngestService) -> None:
        self._ingest = ingest

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        if name not in READ_ONLY_TOOL_NAMES:
            raise ValueError(f"Tool {name!r} is not an allowed read-only tool.")

        if name == "get_line_state":
            as_of = arguments.get("as_of_ts")
            return self._ingest.get_state(
                as_of_ts=int(as_of) if as_of is not None else None
            ).model_dump(mode="json", by_alias=True)

        if name == "get_metrics":
            as_of = arguments.get("as_of_ts")
            return self._ingest.get_metrics(
                as_of_ts=int(as_of) if as_of is not None else None
            ).model_dump(mode="json", by_alias=True)

        if name == "get_bottleneck":
            as_of = arguments.get("as_of_ts")
            return self._ingest.get_bottleneck(
                as_of_ts=int(as_of) if as_of is not None else None
            ).model_dump(mode="json", by_alias=True)

        if name == "get_events":
            machine_id = arguments.get("machine_id")
            event_type = arguments.get("event_type")
            limit = min(100, max(1, int(arguments.get("limit", 40))))
            events = self._ingest.event_log.query_events(
                limit=limit,
                machine_id=str(machine_id) if machine_id else None,
                event_type=str(event_type) if event_type else None,
                start_ts=int(arguments["start_ts"])
                if arguments.get("start_ts") is not None
                else None,
                end_ts=int(arguments["end_ts"]) if arguments.get("end_ts") is not None else None,
            )
            return [ev.model_dump(mode="json", by_alias=True) for ev in events]

        if name == "trace_units":
            raw_uids = arguments.get("unit_ids")
            uids = [str(u) for u in raw_uids] if isinstance(raw_uids, list) else None
            mid = str(arguments["machine_id"]) if arguments.get("machine_id") else None
            raw_v = arguments.get("verdict")
            verdict = InspectionVerdict(str(raw_v)) if raw_v else None
            limit = min(100, max(1, int(arguments.get("limit", 30))))
            return self._ingest.trace_units(
                unit_ids=uids, machine_id=mid, verdict=verdict, limit=limit
            )

        if name == "compare_exposure":
            aff = str(arguments["affected_machine_id"])
            up = (
                str(arguments["upstream_machine_id"])
                if arguments.get("upstream_machine_id")
                else None
            )
            sig = str(arguments["signal"]) if arguments.get("signal") else None
            as_of = arguments.get("as_of_ts")
            res = self._ingest.compare_exposure(
                affected_machine_id=aff,
                upstream_machine_id=up,
                signal=sig,
                as_of_ts=int(as_of) if as_of is not None else None,
            )
            return [item.model_dump(mode="json") for item in res]

        if name == "run_what_if":
            raw_changes = arguments.get("changes") or []
            changes = [WhatIfChange.model_validate(c) for c in raw_changes]
            req = WhatIfRequest(
                horizon_minutes=float(arguments.get("horizon_minutes", 15.0)),
                replications=min(20, max(1, int(arguments.get("replications", 5)))),
                seed=int(arguments.get("seed", 42)),
                changes=changes,
            )
            return self._ingest.run_what_if(req).model_dump(mode="json")

        raise ValueError(f"Unhandled tool: {name!r}")


class HttpToolBackend:
    """Executes read-only tools over HTTP against a running twin core API."""

    def __init__(self, core_url: str) -> None:
        self._base = core_url.rstrip("/")

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        if name not in READ_ONLY_TOOL_NAMES:
            raise ValueError(f"Tool {name!r} is not an allowed read-only tool.")

        async with httpx.AsyncClient(timeout=10.0) as client:
            if name == "get_line_state":
                params = (
                    {"as_of_ts": int(arguments["as_of_ts"])}
                    if arguments.get("as_of_ts") is not None
                    else {}
                )
                r = await client.get(f"{self._base}/state", params=params)
                r.raise_for_status()
                return r.json()

            if name == "get_metrics":
                params = (
                    {"as_of_ts": int(arguments["as_of_ts"])}
                    if arguments.get("as_of_ts") is not None
                    else {}
                )
                r = await client.get(f"{self._base}/metrics", params=params)
                r.raise_for_status()
                return r.json()

            if name == "get_bottleneck":
                params = (
                    {"as_of_ts": int(arguments["as_of_ts"])}
                    if arguments.get("as_of_ts") is not None
                    else {}
                )
                r = await client.get(f"{self._base}/bottleneck", params=params)
                r.raise_for_status()
                return r.json()

            if name == "get_events":
                limit = min(100, max(1, int(arguments.get("limit", 40))))
                event_params: dict[str, Any] = {"limit": limit}
                for key in ("machine_id", "event_type", "start_ts", "end_ts"):
                    if arguments.get(key) is not None:
                        event_params[key] = arguments[key]
                r = await client.get(f"{self._base}/events", params=event_params)
                r.raise_for_status()
                return list(r.json())

            if name == "trace_units":
                params_str: dict[str, Any] = {
                    "limit": min(100, max(1, int(arguments.get("limit", 30))))
                }
                if isinstance(arguments.get("unit_ids"), list):
                    params_str["unit_ids"] = ",".join(str(u) for u in arguments["unit_ids"])
                if arguments.get("machine_id"):
                    params_str["machine_id"] = str(arguments["machine_id"])
                if arguments.get("verdict"):
                    params_str["verdict"] = str(arguments["verdict"])
                r = await client.get(f"{self._base}/trace-units", params=params_str)
                r.raise_for_status()
                return r.json()

            if name == "compare_exposure":
                params_exp: dict[str, Any] = {
                    "affected_machine_id": str(arguments["affected_machine_id"])
                }
                if arguments.get("upstream_machine_id"):
                    params_exp["upstream_machine_id"] = str(arguments["upstream_machine_id"])
                if arguments.get("signal"):
                    params_exp["signal"] = str(arguments["signal"])
                if arguments.get("as_of_ts") is not None:
                    params_exp["as_of_ts"] = int(arguments["as_of_ts"])
                r = await client.get(f"{self._base}/compare-exposure", params=params_exp)
                r.raise_for_status()
                return r.json()

            if name == "run_what_if":
                raw_changes = arguments.get("changes") or []
                req = WhatIfRequest(
                    horizon_minutes=float(arguments.get("horizon_minutes", 15.0)),
                    replications=min(20, max(1, int(arguments.get("replications", 5)))),
                    seed=int(arguments.get("seed", 42)),
                    changes=[WhatIfChange.model_validate(c) for c in raw_changes],
                )
                r = await client.post(f"{self._base}/what-if", json=req.model_dump(mode="json"))
                r.raise_for_status()
                return r.json()

        raise ValueError(f"Unhandled tool: {name!r}")
