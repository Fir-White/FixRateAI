"""Fail-closed local-only routing for backend AI endpoints and assistant tools."""
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient


def test_photo_review_routing_allows_only_local_provider_in_local_only(monkeypatch):
    from app.integration.ai_providers import resolve_photo_review_provider

    from ml_service.app.providers.policy import ExternalLLMDisabled

    monkeypatch.setenv("FIXRATE_LLM_LOCAL_ONLY", "1")
    assert resolve_photo_review_provider("ollama") == "ollama"
    assert resolve_photo_review_provider("aitunnel", "ollama") == "ollama"
    with pytest.raises(ExternalLLMDisabled):
        resolve_photo_review_provider("aitunnel")
    with pytest.raises(ExternalLLMDisabled):
        resolve_photo_review_provider("ollama", "aitunnel")
    monkeypatch.delenv("FIXRATE_LLM_LOCAL_ONLY")
    assert resolve_photo_review_provider("aitunnel") == "aitunnel"


def test_ai_models_endpoint_local_only_marks_external_unavailable_without_keys(monkeypatch):
    from app.assistant import model_catalog
    from app.main import create_app

    monkeypatch.setenv("FIXRATE_LLM_LOCAL_ONLY", "1")
    monkeypatch.setenv("AITUNNEL_API_KEY", "fixture-secret-not-for-output")
    monkeypatch.setenv("GIGACHAT_CREDENTIALS", "fixture-secret-not-for-output")
    monkeypatch.delenv("PHOTO_REVIEW_PROVIDER", raising=False)
    monkeypatch.delenv("FORECAST_PROVIDER", raising=False)
    monkeypatch.setattr(
        model_catalog,
        "request_json",
        lambda *a, **k: pytest.fail("external catalog request must be blocked"),
    )
    monkeypatch.setattr(
        "ml_service.app.cv.local_vision.scan_local_ollama_models",
        lambda: (True, [{"id": "qwen3.5:4b-q4_K_M", "name": "qwen3.5:4b-q4_K_M", "digest": "sha256:" + "a" * 64}], None),
    )
    app = create_app()
    route = next(r for r in app.routes if getattr(r, "path", None) == "/api/v1/maintenance/ai/models")
    dependency = route.dependant.dependencies[0].call
    app.dependency_overrides[dependency] = lambda: SimpleNamespace(
        principal=SimpleNamespace(site_id="fixture-site")
    )
    response = TestClient(app).get("/api/v1/maintenance/ai/models")
    assert response.status_code == 200, response.text
    body = response.json()
    assert "fixture-secret-not-for-output" not in response.text
    assert body["current_provider"] == "ollama"
    providers = {item["id"]: item for item in body["providers"]}
    assert "gigachat" not in providers
    assert providers["ollama"]["available"] is True
    assert providers["ollama"]["models"][0]["id"] == "qwen3.5:4b-q4_K_M"
    assert providers["aitunnel"]["available"] is False
    assert providers["aitunnel"]["error"] == "EXTERNAL_LLM_DISABLED"
    assert providers["aitunnel"]["models"] == []


def test_photo_agent_client_is_none_for_external_provider_in_local_only(monkeypatch):
    from app.assistant.tool_agent_tools import ToolSession

    monkeypatch.setenv("FIXRATE_LLM_LOCAL_ONLY", "1")
    monkeypatch.setattr(
        "ml_service.app.providers.aitunnel.AITunnelConfig.from_environment",
        lambda *a, **k: pytest.fail("external provider config must not be created"),
    )
    app = SimpleNamespace(
        state=SimpleNamespace(
            settings=SimpleNamespace(photo_review_provider="aitunnel"),
            photo_agent_provider_factory=None,
        )
    )
    assert ToolSession._photo_agent_client(SimpleNamespace(app=app)) is None
