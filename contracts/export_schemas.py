"""Export JSON Schemas from Pydantic contracts and regenerate TypeScript types."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, TypeAdapter
from pydantic.json_schema import GenerateJsonSchema, JsonSchemaValue, models_json_schema
from pydantic_core import core_schema

from .bottleneck import BottleneckResponse
from .config import LineConfig, ScenarioConfig
from .events import (
    AnomalyEvent,
    CycleCompleteEvent,
    DataQualityEvent,
    HeartbeatEvent,
    InspectionEvent,
    LineEvent,
    StateChangeEvent,
    UnitStartedEvent,
)
from .generate_ts import generate_typescript_file
from .incidents import (
    IncidentDetailResponse,
    IncidentListResponse,
    IncidentRecord,
    RecommendationDecisionRecord,
    RecommendationDecisionRequest,
)
from .metrics import MetricsResponse
from .reasoner import AskRequest, AskResponse, ReasonerOutput
from .twin import LineStateResponse, StreamMessage, UnitVisitRecord
from .whatif import WhatIfRequest, WhatIfResult

ROOT_DIR = Path(__file__).resolve().parent.parent
SCHEMAS_DIR = Path(__file__).resolve().parent / "schemas"
TS_OUTPUT_PATH = ROOT_DIR / "web" / "src" / "types" / "contracts.ts"


class EventSerializationJsonSchema(GenerateJsonSchema):
    """Ensure event discriminators and schema_version are required in schemas."""

    def model_schema(self, schema: core_schema.ModelSchema) -> JsonSchemaValue:
        json_schema = super().model_schema(schema)
        props = json_schema.get("properties", {})
        if "type" in props and "machine_id" in props and "payload" in props:
            required = list(json_schema.get("required", []))
            for field_name in ("type", "schema_version"):
                if field_name in props and field_name not in required:
                    required.append(field_name)
            json_schema["required"] = required
        return json_schema


def build_schema_bundle() -> dict[str, Any]:
    """Build a unified JSON Schema bundle covering all wire and API contracts."""
    models: list[tuple[type[BaseModel], Literal["validation", "serialization"]]] = [
        (StateChangeEvent, "serialization"),
        (CycleCompleteEvent, "serialization"),
        (UnitStartedEvent, "serialization"),
        (AnomalyEvent, "serialization"),
        (InspectionEvent, "serialization"),
        (HeartbeatEvent, "serialization"),
        (DataQualityEvent, "serialization"),
        (LineConfig, "validation"),
        (ScenarioConfig, "validation"),
        (LineStateResponse, "serialization"),
        (UnitVisitRecord, "serialization"),
        (StreamMessage, "serialization"),
        (MetricsResponse, "serialization"),
        (BottleneckResponse, "serialization"),
        (WhatIfRequest, "validation"),
        (WhatIfResult, "serialization"),
        (ReasonerOutput, "serialization"),
        (AskRequest, "validation"),
        (AskResponse, "serialization"),
        (RecommendationDecisionRequest, "validation"),
        (RecommendationDecisionRecord, "serialization"),
        (IncidentRecord, "serialization"),
        (IncidentListResponse, "serialization"),
        (IncidentDetailResponse, "serialization"),
    ]
    _, top_level_schema = models_json_schema(
        models,
        title="VirtualIndusContracts",
        schema_generator=EventSerializationJsonSchema,
    )
    defs = top_level_schema.setdefault("$defs", {})
    props: dict[str, Any] = {}

    for model_cls, _ in models:
        name = model_cls.__name__
        if name in defs:
            props[name] = {"$ref": f"#/$defs/{name}"}

    line_event_schema = TypeAdapter(LineEvent).json_schema(
        mode="serialization",
        schema_generator=EventSerializationJsonSchema,
    )
    if "$defs" in line_event_schema:
        for def_name, def_schema in line_event_schema["$defs"].items():
            defs.setdefault(def_name, def_schema)
    line_event_top = {k: v for k, v in line_event_schema.items() if k != "$defs"}
    defs["LineEvent"] = line_event_top
    props["LineEvent"] = {"$ref": "#/$defs/LineEvent"}

    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "VirtualIndusContracts",
        "type": "object",
        "properties": props,
        "$defs": defs,
    }


def export_all(
    schemas_dir: Path = SCHEMAS_DIR,
    ts_output_path: Path = TS_OUTPUT_PATH,
) -> dict[str, Path]:
    """Write individual JSON schemas, unified bundle, and TypeScript definitions."""
    schemas_dir.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}

    individual_schemas: dict[str, dict[str, Any]] = {
        "line_event.schema.json": TypeAdapter(LineEvent).json_schema(
            mode="serialization",
            schema_generator=EventSerializationJsonSchema,
        ),
        "line_config.schema.json": LineConfig.model_json_schema(mode="validation"),
        "scenario_config.schema.json": ScenarioConfig.model_json_schema(mode="validation"),
        "line_state_response.schema.json": LineStateResponse.model_json_schema(
            mode="serialization"
        ),
        "metrics_response.schema.json": MetricsResponse.model_json_schema(mode="serialization"),
        "bottleneck_response.schema.json": BottleneckResponse.model_json_schema(
            mode="serialization"
        ),
        "whatif_request.schema.json": WhatIfRequest.model_json_schema(mode="validation"),
        "whatif_result.schema.json": WhatIfResult.model_json_schema(mode="serialization"),
        "reasoner_output.schema.json": ReasonerOutput.model_json_schema(mode="serialization"),
        "incident_record.schema.json": IncidentRecord.model_json_schema(mode="serialization"),
    }

    for filename, schema in individual_schemas.items():
        path = schemas_dir / filename
        path.write_text(
            json.dumps(schema, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        written[filename] = path

    bundle_path = schemas_dir / "contracts.bundle.json"
    bundle = build_schema_bundle()
    bundle_path.write_text(
        json.dumps(bundle, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    written["contracts.bundle.json"] = bundle_path

    generate_typescript_file(bundle_path, ts_output_path)
    written["contracts.ts"] = ts_output_path
    return written


def main() -> None:
    written = export_all()
    for name, path in sorted(written.items()):
        print(f"Exported {name} -> {path}")


if __name__ == "__main__":
    main()
