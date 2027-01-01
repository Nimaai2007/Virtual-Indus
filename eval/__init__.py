"""Virtual-Indus v2 evaluation harness package."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .run import EvaluationReport, run_evaluation

__all__ = ["EvaluationReport", "run_evaluation"]


def __getattr__(name: str) -> Any:
    if name in ("EvaluationReport", "run_evaluation"):
        from . import run

        return getattr(run, name)
    raise AttributeError(f"module 'eval' has no attribute {name!r}")
