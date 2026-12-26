"""Pinned local Ollama semantic interpretation for Excel documents.

The provider implements the same bounded contract as the external document
transport, but never creates an external client or sends data outside the
machine. Suggestions remain review-only candidates for the existing verifier.
"""
from __future__ import annotations

import json
from dataclasses import replace
from hashlib import sha256
from threading import Event

from app.config import DocumentAISettings

from ml_service.app.providers.ollama import OllamaClient, OllamaConfig, OllamaFailure

from .gigachat import DocumentBudget, ProviderError

MAX_OUTPUT_TOKENS = 8192


class LocalDocumentAI:
    """Bounded local semantic provider compatible with ``interpret_document``."""

    def __init__(self, settings: DocumentAISettings, config: OllamaConfig, *, client=None):
        self.config = config
        self.settings = replace(
            settings,
            provider="local",
            local_only=True,
            model=config.model,
            column_model=config.model,
        )
        self._client = client or OllamaClient(config)
        self._templates: dict[str, dict] = {}
        self._checkpoints: dict[str, dict] = {}
        self.reused_blocks = 0
        self.calls = 0

    @classmethod
    def from_environment(cls, settings: DocumentAISettings, *, client=None):
        config = OllamaConfig.from_environment()
        timeout = min(config.timeout, max(1.0, float(settings.timeout)))
        return cls(settings, replace(config, timeout=timeout), client=client)

    def template(self, key, value=None):
        if value is None:
            return self._templates.get(key)
        self._templates[key] = value
        return None

    def checkpoint(self, key, value=None):
        if value is None:
            return self._checkpoints.get(key)
        self._checkpoints[key] = value
        return None

    @staticmethod
    def _fingerprint(payload) -> str:
        raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        return sha256(raw.encode("utf-8")).hexdigest()

    @staticmethod
    def _failure_code(error: OllamaFailure) -> str:
        code = str(error)
        if code == "OLLAMA_TIMEOUT":
            return "timeout"
        if code in {"OLLAMA_MODEL_NOT_READY", "OLLAMA_MODEL_CHANGED", "OLLAMA_UNAVAILABLE"}:
            return "unavailable"
        if code == "OLLAMA_CLOUD_MODEL_REJECTED":
            return "forbidden"
        if code == "OLLAMA_INVALID_RESPONSE":
            return "output_limit" if error.diagnostic.get("reason") == "token_limit" else "invalid_response"
        return "unavailable"

    def _inputs(self, anchors, schedule):
        if not isinstance(anchors, dict) or not anchors or any(
            not isinstance(key, str) or not isinstance(value, str)
            for key, value in anchors.items()
        ):
            raise ProviderError("invalid_input")
        if schedule is not None and (
            not isinstance(schedule, list)
            or not schedule
            or any(type(row) is not int or row <= 0 for row in schedule)
        ):
            raise ProviderError("invalid_input")

    def _prepare(self, anchors, schedule):
        from .engineering import (
            PROMPT,
            SCHEDULE_PROMPT,
            EngineeringDocument,
            ScheduleMeaning,
        )

        if schedule:
            contract, instructions = ScheduleMeaning, SCHEDULE_PROMPT
            user_payload = {"work_rows": schedule, "cells": anchors}
        else:
            contract, instructions = EngineeringDocument, PROMPT
            user_payload = anchors
        messages = [
            {"role": "system", "content": instructions},
            {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False, separators=(",", ":"))},
        ]
        payload = {"model": self.config.model, "messages": messages}
        return contract, messages, payload, self._fingerprint(payload)

    def _reserve(self, budget, payload):
        active = budget or DocumentBudget(self.settings)
        estimated = len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
        completion = active.reserve(estimated)
        return active, estimated, completion

    def _settle(self, budget, estimated, completion):
        metrics = getattr(self._client, "metrics", None) or []
        if not metrics:
            return
        last = metrics[-1] if isinstance(metrics[-1], dict) else {}
        actual = sum(
            value for key in ("prompt_eval_count", "eval_count")
            if type(value := last.get(key)) is int and value > 0
        )
        if actual:
            budget.settle(estimated + completion, actual)

    def interpret(self, anchors, *, allowed, cancel, budget, schedule=None):
        if allowed is not True:
            raise ProviderError("forbidden")
        self._inputs(anchors, schedule)
        cancel = cancel or Event()
        if cancel.is_set():
            raise ProviderError("cancelled")
        contract, messages, payload, key = self._prepare(anchors, schedule)
        saved = self._checkpoints.get(key)
        if saved is not None:
            self.reused_blocks += 1
            return contract.model_validate(saved), key
        active, estimated, completion = self._reserve(budget, payload)
        tokens = max(128, min(MAX_OUTPUT_TOKENS, completion))
        self.calls += 1
        try:
            result = self._client.chat(messages, contract, tokens)
        except OllamaFailure as error:
            raise ProviderError(self._failure_code(error)) from None
        self._settle(active, estimated, completion)
        if cancel.is_set():
            raise ProviderError("cancelled")
        if not isinstance(result, contract):
            raise ProviderError("invalid_response")
        self._checkpoints[key] = result.model_dump(mode="json")
        return result, key
