"""Fail-closed provider routing shared by backend AI endpoints and tools."""
from __future__ import annotations

from ml_service.app.providers.policy import ExternalLLMDisabled, is_local_only

SUPPORTED_PHOTO_PROVIDERS = frozenset({"aitunnel", "ollama", "gigachat"})


def resolve_photo_review_provider(configured: str, requested: str | None = None) -> str:
    """Return the effective photo provider; external choices fail closed locally."""
    selected = str(requested or configured).strip().lower()
    if is_local_only():
        if selected != "ollama":
            raise ExternalLLMDisabled()
        return "ollama"
    if selected not in SUPPORTED_PHOTO_PROVIDERS:
        raise ValueError("Недопустимый провайдер фотоанализа")
    return selected
