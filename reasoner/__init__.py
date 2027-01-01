"""Virtual-Indus v2 async LLM reasoner package."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .audit import AuditRecord, ReasonerAuditStore
from .engine import ExplainResult, ReasonerEngine
from .provider import (
    GeminiProvider,
    LLMProvider,
    LLMResponse,
    LLMToolCall,
    OpenAICompatibleProvider,
    build_provider_from_env,
)
from .tools import (
    READ_ONLY_TOOL_NAMES,
    TOOL_DECLARATIONS,
    HttpToolBackend,
    InProcessToolBackend,
    ToolBackend,
)
from .validator import (
    ToolCallRecord,
    ToolEvidenceCorpus,
    build_incident_template_summary,
    validate_grounded_output,
)

if TYPE_CHECKING:
    from .app import create_reasoner_app

__all__ = [
    "AuditRecord",
    "ExplainResult",
    "GeminiProvider",
    "HttpToolBackend",
    "InProcessToolBackend",
    "LLMProvider",
    "LLMResponse",
    "LLMToolCall",
    "OpenAICompatibleProvider",
    "READ_ONLY_TOOL_NAMES",
    "ReasonerAuditStore",
    "ReasonerEngine",
    "TOOL_DECLARATIONS",
    "ToolBackend",
    "ToolCallRecord",
    "ToolEvidenceCorpus",
    "build_incident_template_summary",
    "build_provider_from_env",
    "create_reasoner_app",
    "validate_grounded_output",
]


def __getattr__(name: str) -> Any:
    if name == "create_reasoner_app":
        from . import app

        return getattr(app, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
