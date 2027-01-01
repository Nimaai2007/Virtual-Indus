"""Deterministic TypeScript declaration generator from exported JSON Schemas."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _format_prop_key(name: str) -> str:
    return name if _IDENT_RE.match(name) else json.dumps(name)


def _schema_to_ts(schema: dict[str, Any], defs: dict[str, Any]) -> str:
    if "$ref" in schema:
        ref = str(schema["$ref"])
        if ref.startswith("#/$defs/"):
            return str(ref.split("/")[-1])
        return "unknown"

    if "const" in schema:
        return json.dumps(schema["const"])

    if "enum" in schema:
        return " | ".join(json.dumps(v) for v in schema["enum"])

    if "anyOf" in schema:
        parts = [_schema_to_ts(sub, defs) for sub in schema["anyOf"]]
        deduped = list(dict.fromkeys(parts))
        return " | ".join(deduped)

    if "oneOf" in schema:
        parts = [_schema_to_ts(sub, defs) for sub in schema["oneOf"]]
        deduped = list(dict.fromkeys(parts))
        return " | ".join(deduped)

    if "allOf" in schema:
        parts = [_schema_to_ts(sub, defs) for sub in schema["allOf"]]
        deduped = list(dict.fromkeys(parts))
        return " & ".join(deduped)

    schema_type = schema.get("type")
    if isinstance(schema_type, list):
        return " | ".join(_primitive_to_ts(t) for t in schema_type)

    if schema_type == "array":
        items = schema.get("items", {})
        item_ts = _schema_to_ts(items, defs)
        if "|" in item_ts or "&" in item_ts:
            return f"Array<{item_ts}>"
        return f"{item_ts}[]"

    if schema_type == "object":
        props = schema.get("properties")
        if props:
            required = set(schema.get("required", []))
            lines = ["{"]
            for key, prop_schema in sorted(props.items()):
                opt = "" if key in required else "?"
                prop_ts = _schema_to_ts(prop_schema, defs)
                lines.append(f"  {_format_prop_key(key)}{opt}: {prop_ts};")
            lines.append("}")
            return "\n".join(lines)

        additional = schema.get("additionalProperties")
        if isinstance(additional, dict):
            val_ts = _schema_to_ts(additional, defs)
            return f"Record<string, {val_ts}>"
        return "Record<string, unknown>"

    if isinstance(schema_type, str):
        return _primitive_to_ts(schema_type)

    return "unknown"


def _primitive_to_ts(schema_type: str) -> str:
    mapping = {
        "string": "string",
        "integer": "number",
        "number": "number",
        "boolean": "boolean",
        "null": "null",
        "object": "Record<string, unknown>",
        "array": "unknown[]",
    }
    return mapping.get(schema_type, "unknown")


def _emit_named_type(name: str, schema: dict[str, Any], defs: dict[str, Any]) -> str:
    if schema.get("type") == "object" and schema.get("properties"):
        required = set(schema.get("required", []))
        lines = [f"export interface {name} {{"]
        for key, prop_schema in sorted(schema["properties"].items()):
            opt = "" if key in required else "?"
            prop_ts = _schema_to_ts(prop_schema, defs)
            indented = prop_ts.replace("\n", "\n  ")
            lines.append(f"  {_format_prop_key(key)}{opt}: {indented};")
        lines.append("}")
        return "\n".join(lines)

    ts_expr = _schema_to_ts(schema, defs)
    return f"export type {name} = {ts_expr};"


def generate_typescript_from_bundle(bundle: dict[str, Any]) -> str:
    """Render deterministic TypeScript definitions from the exported JSON Schema bundle."""
    defs: dict[str, Any] = bundle.get("$defs", {})
    top_props: dict[str, Any] = bundle.get("properties", {})

    sections: list[str] = [
        "// AUTO-GENERATED FROM contracts/schemas/contracts.bundle.json.",
        "// Do not edit manually; run `python -m contracts.export_schemas`.",
        "",
    ]

    for def_name in sorted(defs):
        sections.append(_emit_named_type(def_name, defs[def_name], defs))
        sections.append("")

    for alias_name in sorted(top_props):
        prop_schema = top_props[alias_name]
        # Avoid re-emitting if identical name already exists in $defs.
        if alias_name in defs:
            continue
        sections.append(_emit_named_type(alias_name, prop_schema, defs))
        sections.append("")

    return "\n".join(sections).rstrip() + "\n"


def generate_typescript_file(bundle_path: Path, output_path: Path) -> str:
    """Read bundle JSON Schema and write TypeScript declarations to output_path."""
    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    rendered = generate_typescript_from_bundle(bundle)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(rendered, encoding="utf-8", newline="\n")
    return rendered
