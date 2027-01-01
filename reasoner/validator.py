"""Strict grounding validation and deterministic template fallback for LLM outputs."""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from contracts import (
    ConfidenceLevel,
    IncidentRecord,
    ReasonerAction,
    ReasonerOutput,
)

# Matches numbers not glued onto an alphanumeric/colon identifier prefix (e.g. M2, B4, INC-1).
_NUMBER_RE = re.compile(r"(?<![A-Za-z0-9_:.])(?:(?<![0-9])-)?\d+(?:\.\d+)?")
_EVENT_ID_CANDIDATE_RE = re.compile(r"[A-Za-z0-9_-]+:[A-Za-z0-9_-]+:\d+")
_COLON_NUMBER_RE = re.compile(r"(?<![A-Za-z0-9_])[\w ]+:\s*(-?\d+(?:\.\d+)?)")
_MACHINE_ID_RE = re.compile(r"\bM\d+\b")
_CAUSAL_LANGUAGE_RE = re.compile(
    r"\b(?:cause[sd]?|causing|because|due to|resulted in|led to)\b", re.IGNORECASE
)
_PERCENT_RE = re.compile(r"(?P<number>\d+(?:\.\d+)?)\s*(?:%|percent\b)", re.IGNORECASE)
_WORD_PERCENT_RE = re.compile(
    r"\b(?P<number>zero|one|two|three|four|five|six|seven|eight|nine|ten|"
    r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|"
    r"nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|"
    r"one hundred|a hundred)\s+percent\b",
    re.IGNORECASE,
)
_RATIO_TERMS = re.compile(
    r"\b(?:oee|availability|performance|quality|ratio|rate|share)\b", re.IGNORECASE
)
_METRIC_FIELDS = frozenset(
    {
        "availability",
        "performance",
        "quality",
        "oee",
        "total_count",
        "good_count",
        "defect_count",
        "uninspected_count",
        "planned_time_ms",
        "run_time_ms",
        "line_throughput_per_hour",
        "good_units_out",
        "uninspected_units_out",
        "exposed_total",
        "exposed_defects",
        "exposed_defect_rate",
        "unexposed_total",
        "unexposed_defects",
        "unexposed_defect_rate",
        "value",
        "baseline",
        "cycle_ms",
        "ideal_ms",
    }
)
_WORD_PERCENT_VALUES = {
    "zero": 0.0,
    "one": 1.0,
    "two": 2.0,
    "three": 3.0,
    "four": 4.0,
    "five": 5.0,
    "six": 6.0,
    "seven": 7.0,
    "eight": 8.0,
    "nine": 9.0,
    "ten": 10.0,
    "eleven": 11.0,
    "twelve": 12.0,
    "thirteen": 13.0,
    "fourteen": 14.0,
    "fifteen": 15.0,
    "sixteen": 16.0,
    "seventeen": 17.0,
    "eighteen": 18.0,
    "nineteen": 19.0,
    "twenty": 20.0,
    "thirty": 30.0,
    "forty": 40.0,
    "fifty": 50.0,
    "sixty": 60.0,
    "seventy": 70.0,
    "eighty": 80.0,
    "ninety": 90.0,
    "one hundred": 100.0,
    "a hundred": 100.0,
}


@dataclass
class ToolCallRecord:
    """One executed read-only tool call and its parsed response."""

    tool_call_id: str
    name: str
    arguments: dict[str, Any]
    result: Any


@dataclass
class ToolEvidenceCorpus:
    """All event IDs, entity IDs, and numeric literals observed in tool results."""

    allowed_event_ids: set[str] = field(default_factory=set)
    allowed_entity_ids: set[str] = field(default_factory=set)
    allowed_numbers: set[float] = field(default_factory=set)
    numbers_by_tool_call: dict[str, set[float]] = field(default_factory=dict)
    metrics_by_tool_call: dict[str, dict[str, set[float]]] = field(default_factory=dict)
    has_insufficient_exposure_only: bool = False
    has_sufficient_exposure_comparison: bool = False
    _exposure_flags: list[bool] = field(default_factory=list)

    def ingest_tool_result(self, record: ToolCallRecord) -> None:
        nums: set[float] = set()
        self._walk_value(record.result, nums)
        self.allowed_numbers.update(nums)
        self.numbers_by_tool_call[record.tool_call_id] = nums
        metrics: dict[str, set[float]] = {}
        self._collect_metric_values(record.result, metrics)
        self.metrics_by_tool_call[record.tool_call_id] = metrics
        self.allowed_entity_ids.add(record.tool_call_id)

        if record.name == "compare_exposure" and isinstance(record.result, list):
            for item in record.result:
                if isinstance(item, dict) and "insufficient_evidence" in item:
                    self._exposure_flags.append(bool(item["insufficient_evidence"]))
            self.has_insufficient_exposure_only = bool(self._exposure_flags) and all(
                self._exposure_flags
            )
            self.has_sufficient_exposure_comparison = any(
                not insufficient for insufficient in self._exposure_flags
            )

    def _collect_metric_values(self, value: Any, metrics: dict[str, set[float]]) -> None:
        if isinstance(value, dict):
            machine_id = value.get("machine_id")
            if isinstance(machine_id, str):
                self.allowed_entity_ids.add(machine_id)
                payload = value.get("payload")
                if isinstance(payload, dict):
                    signal = payload.get("signal")
                    signal_value = payload.get("value")
                    if (
                        isinstance(signal, str)
                        and isinstance(signal_value, (int, float))
                        and not isinstance(signal_value, bool)
                    ):
                        metrics.setdefault(f"{machine_id}_{signal}", set()).add(float(signal_value))
                    for field_name, field_value in payload.items():
                        if (
                            field_name in _METRIC_FIELDS
                            and isinstance(field_value, (int, float))
                            and not isinstance(field_value, bool)
                        ):
                            metrics.setdefault(f"{machine_id}_{field_name}", set()).add(
                                float(field_value)
                            )
                for field_name, field_value in value.items():
                    if (
                        field_name in _METRIC_FIELDS
                        and isinstance(field_value, (int, float))
                        and not isinstance(field_value, bool)
                    ):
                        metrics.setdefault(f"{machine_id}_{field_name}", set()).add(
                            float(field_value)
                        )
            else:
                for field_name, field_value in value.items():
                    if (
                        field_name in _METRIC_FIELDS
                        and isinstance(field_value, (int, float))
                        and not isinstance(field_value, bool)
                    ):
                        metrics.setdefault(field_name, set()).add(float(field_value))
                        metrics.setdefault(f"line_{field_name}", set()).add(float(field_value))
            for item in value.values():
                self._collect_metric_values(item, metrics)
            return
        if isinstance(value, list):
            for item in value:
                self._collect_metric_values(item, metrics)

    def ingest_incident_context(self, incident: IncidentRecord) -> None:
        """Allow IDs/numbers already returned by the core inside the incident object."""
        self.allowed_entity_ids.add(incident.incident_id)
        self.allowed_entity_ids.add(incident.affected_machine_id)
        for eid in incident.evidence_event_ids:
            self.allowed_event_ids.add(eid)
            self.allowed_entity_ids.add(eid)
        for rec in incident.recommendations:
            self.allowed_entity_ids.add(rec.recommendation_id)
        nums: set[float] = set()
        self._walk_value(incident.model_dump(mode="json"), nums)
        self.allowed_numbers.update(nums)

    def _walk_value(self, value: Any, nums: set[float]) -> None:
        if isinstance(value, bool) or value is None:
            return
        if isinstance(value, (int, float)):
            fval = float(value)
            if math.isfinite(fval):
                nums.add(fval)
            return
        if isinstance(value, str):
            for eid in _EVENT_ID_CANDIDATE_RE.findall(value):
                self.allowed_event_ids.add(eid)
                self.allowed_entity_ids.add(eid)
            # Also capture numeric literals embedded inside tool summary strings.
            cleaned = value
            for eid in _EVENT_ID_CANDIDATE_RE.findall(value):
                cleaned = cleaned.replace(eid, " ")
            for m in _NUMBER_RE.findall(cleaned):
                try:
                    fval = float(m)
                    if math.isfinite(fval):
                        nums.add(fval)
                except ValueError:
                    pass
            return
        if isinstance(value, dict):
            for key, item in value.items():
                if key in (
                    "event_id",
                    "last_applied_event_id",
                ) and isinstance(item, str):
                    self.allowed_event_ids.add(item)
                    self.allowed_entity_ids.add(item)
                elif key in (
                    "machine_id",
                    "buffer_id",
                    "unit_id",
                    "incident_id",
                    "recommendation_id",
                    "upstream_machine_id",
                    "downstream_machine_id",
                    "affected_machine_id",
                    "reported_bottleneck_machine_id",
                    "bottleneck_machine_id",
                    "boot_id",
                ) and isinstance(item, str):
                    self.allowed_entity_ids.add(item)
                self._walk_value(item, nums)
            return
        if isinstance(value, list):
            for item in value:
                self._walk_value(item, nums)


def _number_in_allowed(candidate: float, allowed: set[float]) -> bool:
    return any(abs(candidate - ref) <= 1e-6 for ref in allowed)


def _extract_prose_numbers(text: str, known_entities: set[str]) -> list[float]:
    cleaned = text
    for ent in sorted(known_entities, key=len, reverse=True):
        if ent:
            cleaned = cleaned.replace(ent, " ")
    # Strip any unknown event_id patterns too (handled by event_id validation).
    cleaned = _EVENT_ID_CANDIDATE_RE.sub(" ", cleaned)

    found: list[float] = []
    for token in _NUMBER_RE.findall(cleaned):
        try:
            fval = float(token)
            if math.isfinite(fval):
                found.append(fval)
        except ValueError:
            pass
    found.extend(float(match.group(1)) for match in _COLON_NUMBER_RE.finditer(cleaned))
    for match in _WORD_PERCENT_RE.finditer(cleaned):
        number = match.group("number").lower()
        found.append(_WORD_PERCENT_VALUES[number])
    return found


def _ratio_metric_name(name: str) -> bool:
    return name.lower().split("_")[-1] in {
        "availability",
        "performance",
        "quality",
        "oee",
        "rate",
        "share",
        "ratio",
        "defect_rate",
    }


def _metric_number_matches(candidate: float, allowed: set[float], *, allow_percent: bool) -> bool:
    if _number_in_allowed(candidate, allowed):
        return True
    return allow_percent and _number_in_allowed(candidate / 100.0, allowed)


def _metric_names(corpus: ToolEvidenceCorpus) -> set[str]:
    return {name for metrics in corpus.metrics_by_tool_call.values() for name in metrics}


def parse_raw_reasoner_json(raw_text: str) -> dict[str, Any]:
    """Parse JSON from model output, tolerating optional markdown code fences."""
    stripped = raw_text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if len(lines) >= 2 and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        stripped = "\n".join(lines).strip()
    data = json.loads(stripped)
    if not isinstance(data, dict):
        raise ValueError("Reasoner JSON output must be an object.")
    return data


def validate_grounded_output(
    raw_output: str | dict[str, Any],
    corpus: ToolEvidenceCorpus,
) -> tuple[ReasonerOutput | None, list[str]]:
    """Validate schema plus strict grounding of event IDs, tool_call_ids, and numbers."""
    errors: list[str] = []
    try:
        payload = parse_raw_reasoner_json(raw_output) if isinstance(raw_output, str) else raw_output
        parsed = ReasonerOutput.model_validate(payload)
    except (json.JSONDecodeError, ValueError, ValidationError) as exc:
        return None, [f"Schema validation error: {exc}"]

    # 1. Reject any unknown event_id in evidence or embedded inside prose fields.
    for eid in parsed.evidence:
        if eid not in corpus.allowed_event_ids:
            errors.append(f"Unknown event_id in evidence: {eid!r}")

    text_fields: list[str] = [parsed.headline]
    if parsed.suspected_root_cause:
        text_fields.append(parsed.suspected_root_cause)
    for m in parsed.metrics:
        text_fields.append(m.name)
    for act in parsed.actions:
        text_fields.append(act.action)
        if act.what_if_effect:
            text_fields.append(act.what_if_effect)
    text_fields.extend(parsed.unknowns)

    for text in text_fields:
        for embedded_eid in _EVENT_ID_CANDIDATE_RE.findall(text):
            if embedded_eid not in corpus.allowed_event_ids:
                errors.append(f"Unknown event_id referenced in text: {embedded_eid!r}")

    # 2. Validate metric tool_call_ids and numeric values.
    for m in parsed.metrics:
        if m.tool_call_id not in corpus.numbers_by_tool_call:
            errors.append(f"Unknown tool_call_id in metrics: {m.tool_call_id!r}")
            continue
        available_metrics = corpus.metrics_by_tool_call.get(m.tool_call_id, {})
        metric_values = available_metrics.get(m.name)
        if metric_values is None:
            errors.append(
                f"Metric name {m.name!r} was not returned by tool call {m.tool_call_id!r}."
            )
        elif (
            isinstance(m.value, (int, float))
            and not isinstance(m.value, bool)
            and metric_values is not None
            and not _metric_number_matches(
                float(m.value),
                metric_values,
                allow_percent=_ratio_metric_name(m.name),
            )
        ):
            errors.append(
                f"Metric {m.name!r} value {m.value} was not returned by tool call "
                f"{m.tool_call_id!r}."
            )
        elif isinstance(m.value, str) and metric_values is not None:
            claimed_numbers = _extract_prose_numbers(m.value, corpus.allowed_entity_ids)
            if claimed_numbers and not all(
                _metric_number_matches(
                    number,
                    metric_values,
                    allow_percent=_ratio_metric_name(m.name)
                    and bool(_PERCENT_RE.search(m.value) or _WORD_PERCENT_RE.search(m.value)),
                )
                for number in claimed_numbers
            ):
                errors.append(
                    f"Metric {m.name!r} value {m.value!r} was not returned by tool call "
                    f"{m.tool_call_id!r}."
                )

    # 3. Reject ANY number anywhere in prose that no tool returned.
    available_ratio_metrics = {
        name: values
        for tool_metrics in corpus.metrics_by_tool_call.values()
        for name, values in tool_metrics.items()
        if _ratio_metric_name(name)
    }
    for text in text_fields:
        prose_numbers = _extract_prose_numbers(text, corpus.allowed_entity_ids)
        percent_claim = bool(_PERCENT_RE.search(text) or _WORD_PERCENT_RE.search(text))
        ratio_claim = bool(_RATIO_TERMS.search(text))
        matching_ratio_metrics = available_ratio_metrics
        mentioned_machines = set(_MACHINE_ID_RE.findall(text))
        if mentioned_machines:
            matching_ratio_metrics = {
                name: values
                for name, values in available_ratio_metrics.items()
                if any(name.startswith(f"{machine}_") for machine in mentioned_machines)
            }
        for machine_id in _MACHINE_ID_RE.findall(text):
            if machine_id not in corpus.allowed_entity_ids:
                errors.append(f"Unknown machine_id referenced in text: {machine_id!r}")
        if _CAUSAL_LANGUAGE_RE.search(text):
            errors.append(
                "Causal claims are not supported by the available observational evidence."
            )
        for num in prose_numbers:
            grounded = _number_in_allowed(num, corpus.allowed_numbers)
            if percent_claim and ratio_claim:
                grounded = any(
                    _metric_number_matches(num, values, allow_percent=True)
                    for values in matching_ratio_metrics.values()
                )
            if not grounded:
                errors.append(
                    f"Ungrounded number {num} in text {text!r} was not returned by any tool."
                )

    # 4. Confidence cannot be high when evidence is insufficient.
    if parsed.confidence == ConfidenceLevel.HIGH and (
        parsed.insufficient_evidence
        or not parsed.evidence
        or corpus.has_insufficient_exposure_only
        or not corpus.has_sufficient_exposure_comparison
    ):
        errors.append(
            "Confidence cannot be 'high' without sufficient exposure comparison evidence."
        )

    if errors:
        return None, errors
    return parsed, []


def build_incident_template_summary(incident: IncidentRecord) -> ReasonerOutput:
    """Build a deterministic template ReasonerOutput when the LLM fails or is offline."""
    positive_exps = [
        exp
        for exp in incident.exposure_comparisons
        if not exp.insufficient_evidence
        and exp.exposed_defect_rate is not None
        and exp.unexposed_defect_rate is not None
        and exp.exposed_defects > 0
        and exp.exposed_defect_rate > exp.unexposed_defect_rate + 0.05
    ]
    insufficient = (
        any(e.insufficient_evidence for e in incident.exposure_comparisons)
        or not incident.evidence_event_ids
    )
    suspected = (
        f"Association with {positive_exps[0].upstream_machine_id} {positive_exps[0].anomaly_signal}"
        if positive_exps
        else None
    )
    confidence = (
        ConfidenceLevel.MEDIUM
        if (positive_exps and incident.evidence_event_ids and not insufficient)
        else ConfidenceLevel.LOW
    )
    actions = [
        ReasonerAction(
            action=rec.action,
            priority=rec.priority,
            what_if_effect=rec.what_if_effect,
        )
        for rec in incident.recommendations
    ]
    unknowns: list[str] = ["LLM reasoner unavailable or validation fallback used."]
    if insufficient:
        unknowns.append("Insufficient statistical exposure evidence or event citations.")

    return ReasonerOutput(
        headline=incident.title,
        suspected_root_cause=suspected,
        confidence=confidence,
        evidence=list(incident.evidence_event_ids),
        metrics=[],
        actions=actions,
        unknowns=unknowns,
        insufficient_evidence=insufficient,
    )
