"""Bounded local semantic analysis with honest deterministic fallback."""
from __future__ import annotations

from app.document_analysis.engineering import interpret_document
from app.document_analysis.gigachat import (
    DocumentBudget,
    ProviderError,
    technical_cells,
)
from app.document_analysis.local_ai import LocalDocumentAI
from app.document_analysis.semantics import AnalysisLimit, analyze_local

_LOCAL_REASONS = frozenset(
    {
        "unavailable",
        "timeout",
        "invalid_response",
        "output_limit",
        "quota",
        "forbidden",
        "cancelled",
        "invalid_input",
        "configuration_invalid",
    }
)


def fallback_semantic(document, reason: str):
    semantic = analyze_local(document)
    safe = reason if reason in _LOCAL_REASONS else "failed"
    semantic["issues"].append("LOCAL_AI_" + safe.upper())
    return semantic


def analyze_local_semantic(
    document,
    settings,
    *,
    calendar=None,
    cancel,
    deadline,
    progress,
):
    """Run local LLM interpretation and fall back to deterministic review facts."""
    try:
        provider = LocalDocumentAI.from_environment(settings)
    except ValueError:
        return fallback_semantic(document, "configuration_invalid")
    try:
        semantic = interpret_document(
            document,
            provider,
            release=technical_cells(document),
            budget=DocumentBudget(provider.settings),
            cancel=cancel,
            deadline=deadline,
            progress=progress,
            calendar=calendar,
        )
    except ProviderError as error:
        return fallback_semantic(document, str(error))
    except AnalysisLimit:
        return fallback_semantic(document, "timeout")
    if not semantic.get("blocks_total"):
        semantic = analyze_local(document)
        semantic["issues"].append("LOCAL_AI_NO_TECHNICAL_CELLS")
        semantic["provider"] = "local"
        semantic["local_model"] = provider.config.model_ref
        return semantic
    if not semantic.get("blocks_finished"):
        return fallback_semantic(document, "unavailable")
    semantic["provider"] = "local"
    semantic["local_model"] = provider.config.model_ref
    semantic["reused_blocks"] = provider.reused_blocks
    if semantic["blocks_finished"] < semantic["blocks_total"]:
        semantic["issues"].append("LOCAL_AI_PARTIAL")
    return semantic
