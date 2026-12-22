"""Local semantic document provider and fail-closed worker integration."""
from io import BytesIO
from threading import Event
from uuid import uuid4

import pytest
from app.document_analysis.engineering import (
    EngineeringDocument,
    Entity,
    ScheduleMeaning,
)
from app.document_analysis.gigachat import DocumentBudget, ProviderError
from openpyxl import Workbook
from sqlalchemy import text

from ml_service.app.providers.ollama import OllamaConfig, OllamaFailure
from tests.backend.test_document_registration import registration  # noqa: F401
from tests.backend.test_management import managed  # noqa: F401
from tests.backend.test_runtime_integration import runtime  # noqa: F401
from tests.backend.test_workbooks import workbook_site  # noqa: F401

MODEL = "qwen3.5:4b-q4_K_M"
DIGEST = "sha256:" + "b" * 64
CONFIG = OllamaConfig("http://127.0.0.1:11434", MODEL, DIGEST, timeout=30, num_ctx=32768)


def settings():
    from app.config import DocumentAISettings

    return DocumentAISettings(
        provider="local", local_only=True, max_requests=4, max_tokens=60000
    )


def provider(monkeypatch, chat):
    from app.document_analysis.local_ai import LocalDocumentAI

    instance = LocalDocumentAI(settings(), CONFIG, client=None)
    monkeypatch.setattr(instance, "_client", type("Client", (), {
        "chat": staticmethod(chat),
        "metrics": [],
        "response_model": CONFIG.model_ref,
    })())
    return instance


def answer(anchors):
    return EngineeringDocument(
        entities=[
            Entity(
                id="pump",
                kind="equipment",
                anchor="1:A1",
                quote=anchors["1:A1"],
                fields=[],
            )
        ],
        relations=[],
        rules=[],
        ambiguities=[],
    )


def test_local_provider_uses_pinned_ollama_schema_and_caches_checkpoint(monkeypatch):
    calls = []

    def chat(messages, schema, tokens):
        calls.append((messages, schema, tokens))
        return answer({"1:A1": "Насос"})

    active = provider(monkeypatch, chat)
    budget = DocumentBudget(active.settings)
    result, key = active.interpret(
        {"1:A1": "Насос"}, allowed=True, cancel=Event(), budget=budget
    )
    assert result.entities[0].quote == "Насос"
    assert calls and calls[0][1] is EngineeringDocument
    assert "недоверенные" in calls[0][0][0]["content"].lower()
    assert calls[0][0][0]["role"] == "system"
    assert calls[0][0][1]["content"] == '{"1:A1":"Насос"}'
    assert 1 <= calls[0][2] <= 8192
    assert key
    cached, cached_key = active.interpret(
        {"1:A1": "Насос"}, allowed=True, cancel=Event(), budget=DocumentBudget(active.settings)
    )
    assert cached_key == key and cached.entities[0].quote == "Насос"
    assert len(calls) == 1 and active.reused_blocks == 1


def test_local_provider_requires_explicit_permission_and_supports_schedule(monkeypatch):
    calls = []

    def chat(messages, schema, tokens):
        calls.append((messages, schema, tokens))
        return ScheduleMeaning(groups=[], point_starts=[], system="")

    active = provider(monkeypatch, chat)
    with pytest.raises(ProviderError, match="forbidden"):
        active.interpret({"1:A1": "Насос"}, allowed=False, cancel=Event(), budget=None)
    assert not calls
    cancelled = Event()
    cancelled.set()
    with pytest.raises(ProviderError, match="cancelled"):
        active.interpret({"1:A1": "Насос"}, allowed=True, cancel=cancelled, budget=None)
    result, _ = active.interpret(
        {"1:A1": "Проверка", "2:B2": "10"},
        allowed=True,
        cancel=Event(),
        budget=None,
        schedule=[2],
    )
    assert isinstance(result, ScheduleMeaning)
    assert json_content(calls[-1][0][1]["content"]) == {
        "work_rows": [2],
        "cells": {"1:A1": "Проверка", "2:B2": "10"},
    }


def json_content(text):
    import json

    return json.loads(text)


@pytest.mark.parametrize(
    "failure,code",
    [
        (OllamaFailure("OLLAMA_TIMEOUT"), "timeout"),
        (OllamaFailure("OLLAMA_MODEL_NOT_READY"), "unavailable"),
        (OllamaFailure("OLLAMA_MODEL_CHANGED"), "unavailable"),
        (OllamaFailure("OLLAMA_INVALID_RESPONSE", reason="token_limit"), "output_limit"),
        (OllamaFailure("OLLAMA_INVALID_RESPONSE", reason="schema_validation"), "invalid_response"),
    ],
)
def test_local_provider_maps_transport_failures_without_claiming_success(monkeypatch, failure, code):
    def chat(*args):
        raise failure

    active = provider(monkeypatch, chat)
    with pytest.raises(ProviderError, match=code):
        active.interpret({"1:A1": "Насос"}, allowed=True, cancel=Event(), budget=None)


def test_local_provider_requires_installed_model_configuration(monkeypatch):
    from app.document_analysis.local_ai import LocalDocumentAI

    monkeypatch.setenv("OLLAMA_CHAT_MODEL", MODEL)
    monkeypatch.delenv("OLLAMA_CHAT_DIGEST", raising=False)
    with pytest.raises(ValueError, match="OLLAMA_CHAT_DIGEST"):
        LocalDocumentAI.from_environment(settings())


def workbook(cells):
    book = Workbook()
    sheet = book.active
    for row in cells:
        sheet.append(row)
    output = BytesIO()
    book.save(output)
    return output.getvalue()


def test_document_worker_uses_local_semantic_provider_without_external_call(
    registration, monkeypatch  # noqa: F811
):
    from app.document_analysis import local_ai
    from app.integration import document_worker as worker

    register, engine, _admin, ids = registration
    data = workbook([["Насос"]])
    captured = []

    class FakeLocal:
        config = CONFIG
        settings = settings()
        reused_blocks = 0
        checkpoint = None
        template = None

        def interpret(self, anchors, *, allowed, cancel, budget, schedule=None):
            captured.append(anchors)
            return answer(anchors), "local-key"

    monkeypatch.setenv("FIXRATE_LLM_LOCAL_ONLY", "1")
    monkeypatch.setenv("DOCUMENT_AI_PROVIDER", "local")
    monkeypatch.delenv("GIGACHAT_CREDENTIALS", raising=False)
    monkeypatch.delenv("DOCUMENT_AI_RELEASES", raising=False)
    monkeypatch.setattr(local_ai.LocalDocumentAI, "from_environment", classmethod(lambda cls, s: FakeLocal()))
    monkeypatch.setattr(worker, "GigaChat", lambda *_: pytest.fail("external provider initialized"))
    register(uuid4(), [("local.xlsx", data)])
    job = worker.claim(engine, site_id=ids["site"])
    assert worker.process(engine, job)
    assert captured == [{"1:A1": "Насос"}]
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT state,manifest FROM workbook_analysis_runs WHERE site_id=:site"),
            ids,
        ).mappings().one()
    assert row["state"] == "partial"
    manifest = row["manifest"]
    assert manifest["provider"] == "local"
    assert manifest["local_model"] == CONFIG.model_ref
    assert manifest["blocks_finished"] == manifest["blocks_total"] == 1
    assert manifest["candidate_count"] >= 1
    assert "EXTERNAL_" not in " ".join(str(issue) for issue in manifest["issues"])


def test_document_worker_falls_back_to_deterministic_analysis_when_local_model_unavailable(
    registration, monkeypatch  # noqa: F811
):
    from app.document_analysis import local_ai
    from app.integration import document_worker as worker

    register, engine, _admin, ids = registration
    data = workbook([["Насос"]])

    class BrokenLocal:
        config = CONFIG
        settings = settings()
        reused_blocks = 0
        checkpoint = None
        template = None

        def interpret(self, *args, **kwargs):
            raise ProviderError("unavailable")

    monkeypatch.setenv("FIXRATE_LLM_LOCAL_ONLY", "1")
    monkeypatch.setenv("DOCUMENT_AI_PROVIDER", "local")
    monkeypatch.delenv("GIGACHAT_CREDENTIALS", raising=False)
    monkeypatch.setattr(local_ai.LocalDocumentAI, "from_environment", classmethod(lambda cls, s: BrokenLocal()))
    monkeypatch.setattr(worker, "GigaChat", lambda *_: pytest.fail("external provider initialized"))
    register(uuid4(), [("local-fallback.xlsx", data)])
    job = worker.claim(engine, site_id=ids["site"])
    assert worker.process(engine, job)
    with engine.connect() as conn:
        manifest = conn.scalar(
            text("SELECT manifest FROM workbook_analysis_runs WHERE site_id=:site"), ids
        )
        nodes = conn.scalars(
            text("SELECT node FROM workbook_analysis_blocks WHERE site_id=:site"), ids
        ).all()
    assert manifest["provider"] == "local"
    assert "LOCAL_AI_UNAVAILABLE" in manifest["issues"]
    assert not manifest.get("local_model")
    assert any(node["value"] == "Насос" for node in nodes)
