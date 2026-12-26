"""Fail-closed policy for all AI provider boundaries.

Local-only mode is a security boundary, not a hint: external providers must
refuse to build a transport or send a request, while local callers keep their
explicit unavailable status.
"""
from __future__ import annotations

import os

_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
_FALSE_VALUES = frozenset({"", "0", "false", "no", "off"})
_VALUES = _TRUE_VALUES | _FALSE_VALUES


class ExternalLLMDisabled(ValueError):
    """Stable error used when a local-only installation rejects an external AI call."""

    def __init__(self):
        super().__init__(
            "EXTERNAL_LLM_DISABLED: External LLM providers are disabled in local-only execution"
        )


def parse_local_only(value) -> bool:
    """Parse the single documented switch; malformed values fail closed."""
    raw = ("" if value is None else str(value)).strip().lower()
    if raw not in _VALUES:
        raise ValueError("FIXRATE_LLM_LOCAL_ONLY must be true or false")
    return raw in _TRUE_VALUES


def is_local_only(environment=None) -> bool:
    values = os.environ if environment is None else environment
    return parse_local_only(values.get("FIXRATE_LLM_LOCAL_ONLY", ""))


def external_ai_allowed(environment=None) -> bool:
    return not is_local_only(environment)


def require_external_ai_allowed(environment=None) -> None:
    if is_local_only(environment):
        raise ExternalLLMDisabled()
