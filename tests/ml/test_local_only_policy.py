"""Local-only AI policy: exact configuration, fail-closed transports and no external calls."""
from types import SimpleNamespace

import httpx
import pytest

from ml_service.app.providers.aitunnel import AITunnelClient, AITunnelConfig, AITunnelFailure


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("1", True),
        (" true ", True),
        ("YES", True),
        ("on", True),
        ("", False),
        ("0", False),
        (" false ", False),
        ("No", False),
        ("OFF", False),
    ],
)
def test_local_only_value_parsing(raw, expected):
    from ml_service.app.providers.policy import parse_local_only

    assert parse_local_only(raw) is expected


def test_local_only_rejects_invalid_value():
    from ml_service.app.providers.policy import parse_local_only

    with pytest.raises(ValueError, match="FIXRATE_LLM_LOCAL_ONLY"):
        parse_local_only("sometimes")


def test_aitunnel_configuration_is_disabled_in_local_only():
    env = {"FIXRATE_LLM_LOCAL_ONLY": "1", "AITUNNEL_API_KEY": "fixture-secret"}
    with pytest.raises(ValueError, match="EXTERNAL_LLM_DISABLED") as error:
        AITunnelConfig.from_environment("chat", env)
    assert "fixture-secret" not in str(error.value)


def test_aitunnel_client_never_calls_network_in_local_only(monkeypatch):
    monkeypatch.setenv("FIXRATE_LLM_LOCAL_ONLY", "1")
    config = AITunnelConfig(model="qwen3.7-flash", api_key="fixture-secret")
    client = AITunnelClient(config)

    def fail(*args, **kwargs):
        raise AssertionError("external network call was attempted")

    monkeypatch.setattr(client.opener, "open", fail)
    with pytest.raises(AITunnelFailure, match="EXTERNAL_LLM_DISABLED"):
        client.chat([{"role": "user", "content": "fixture"}], None, 10)


def test_gigachat_transport_never_calls_network_in_local_only(monkeypatch):
    from app.assistant.gigachat_provider import (
        GigaChatAssistantClient,
        GigaChatConfig,
        GigaChatFailure,
    )

    monkeypatch.setenv("FIXRATE_LLM_LOCAL_ONLY", "1")
    monkeypatch.setattr(httpx, "Client", lambda *a, **k: pytest.fail("network attempted"))
    client = GigaChatAssistantClient(
        GigaChatConfig(model="GigaChat-2-Max", credentials="fixture-secret")
    )
    with pytest.raises(GigaChatFailure, match="EXTERNAL_LLM_DISABLED"):
        client.chat([{"role": "user", "content": "fixture"}], None, 50)
    with pytest.raises(GigaChatFailure, match="EXTERNAL_LLM_DISABLED"):
        client.list_models()


def test_runtime_settings_local_only_skips_external_key_validation(monkeypatch):
    from app.config import RuntimeSettings

    monkeypatch.setenv("FIXRATE_LLM_LOCAL_ONLY", " true ")
    monkeypatch.delenv("AITUNNEL_API_KEY", raising=False)
    monkeypatch.delenv("AI_TUNNEL_API_KEY", raising=False)
    monkeypatch.setenv("PHOTO_REVIEW_PROVIDER", "aitunnel")
    monkeypatch.setenv("FORECAST_PROVIDER", "aitunnel")
    settings = RuntimeSettings.from_environment()
    assert settings.llm_local_only is True
    assert settings.document_ai.local_only is True
    assert settings.photo_review_provider == "aitunnel"
    assert settings.forecast_provider == "aitunnel"


def test_runtime_settings_local_only_defaults_vision_to_ollama(monkeypatch):
    from app.config import RuntimeSettings

    monkeypatch.setenv("FIXRATE_LLM_LOCAL_ONLY", "1")
    monkeypatch.delenv("PHOTO_REVIEW_PROVIDER", raising=False)
    monkeypatch.delenv("FORECAST_PROVIDER", raising=False)
    monkeypatch.setenv("AITUNNEL_API_KEY", "")
    settings = RuntimeSettings.from_environment()
    assert settings.photo_review_provider == "ollama"
    assert settings.forecast_provider == "rf"


def test_runtime_settings_reject_invalid_local_only_flag(monkeypatch):
    from app.config import RuntimeSettings

    monkeypatch.setenv("FIXRATE_LLM_LOCAL_ONLY", "sometimes")
    with pytest.raises(ValueError, match="FIXRATE_LLM_LOCAL_ONLY"):
        RuntimeSettings.from_environment()


def test_local_assistant_defaults_to_installed_local_model(monkeypatch):
    from app.assistant import service

    monkeypatch.setenv("FIXRATE_LLM_LOCAL_ONLY", "1")
    monkeypatch.setenv("GIGACHAT_CREDENTIALS", "fixture-secret")
    monkeypatch.delenv("ASSISTANT_PROVIDER", raising=False)
    monkeypatch.setenv("OLLAMA_CHAT_MODEL", "qwen3.5:4b-q4_K_M")
    monkeypatch.setenv("OLLAMA_CHAT_DIGEST", "sha256:" + "a" * 64)
    assert service.configured() == dict(
        available=True,
        model_ref="ollama:qwen3.5:4b-q4_K_M@sha256:" + "a" * 64,
    )


def test_explicit_external_assistant_is_unavailable_in_local_only(monkeypatch):
    from app.assistant import service

    monkeypatch.setenv("FIXRATE_LLM_LOCAL_ONLY", "1")
    monkeypatch.setenv("OLLAMA_CHAT_MODEL", "qwen3.5:4b-q4_K_M")
    monkeypatch.setenv("OLLAMA_CHAT_DIGEST", "sha256:" + "a" * 64)
    selection = {"provider": "aitunnel", "model": "qwen3.7-flash"}
    with pytest.raises(ValueError, match="EXTERNAL_LLM_DISABLED"):
        service.provider(selection)
    assert service.configured(selection) == dict(available=False, model_ref=None)


def test_external_catalog_is_not_queried_in_local_only(monkeypatch):
    from fastapi import HTTPException
    from app.assistant import model_catalog

    monkeypatch.setenv("FIXRATE_LLM_LOCAL_ONLY", "1")
    monkeypatch.setattr(
        model_catalog, "request_json", lambda *a, **k: pytest.fail("external catalog request")
    )
    app = SimpleNamespace(state=SimpleNamespace(assistant_model_catalog=model_catalog.CatalogCache()))
    result = model_catalog.provider_catalog(app, "aitunnel")
    assert result == {
        "id": "aitunnel",
        "name": "AI Tunnel",
        "status": "unavailable",
        "models": [],
        "error_code": "EXTERNAL_LLM_DISABLED",
    }
    with pytest.raises(HTTPException) as error:
        model_catalog.validate_choice(app, "aitunnel", "qwen3.7-flash")
    assert error.value.status_code == 503


def test_gigachat_catalog_helper_refuses_network_in_local_only(monkeypatch):
    from app import ai_settings
    from app.assistant.gigachat_provider import GigaChatFailure

    monkeypatch.setenv("FIXRATE_LLM_LOCAL_ONLY", "1")
    monkeypatch.setattr(httpx, "Client", lambda *a, **k: pytest.fail("network attempted"))
    with pytest.raises(GigaChatFailure, match="EXTERNAL_LLM_DISABLED"):
        ai_settings._models_via_provider(None, "fixture-secret")


def test_cloud_forecast_is_unavailable_without_network_in_local_only(synthetic_snapshot, monkeypatch):
    from ml_service.app.forecast.aitunnel import predict_cloud_maintenance

    monkeypatch.setenv("FIXRATE_LLM_LOCAL_ONLY", "1")
    monkeypatch.setattr(
        "ml_service.app.providers.aitunnel.AITunnelConfig.from_environment",
        lambda *a, **k: pytest.fail("external provider config must not be created"),
    )
    result = predict_cloud_maintenance(synthetic_snapshot)
    assert result.status == "unavailable"
    assert result.error_code == "EXTERNAL_LLM_DISABLED"
    assert result.model_ref is None
    assert result.recommended_date is None


def test_cloud_photo_review_is_unavailable_without_network_in_local_only(
    canonical_photo_review_request, monkeypatch
):
    from ml_service.app.cv.aitunnel import review_cloud_photos
    from tests.ml.test_aitunnel import photos

    monkeypatch.setenv("FIXRATE_LLM_LOCAL_ONLY", "1")
    monkeypatch.setattr(
        "ml_service.app.providers.aitunnel.AITunnelConfig.from_environment",
        lambda *a, **k: pytest.fail("external provider config must not be created"),
    )
    storage = photos(canonical_photo_review_request)
    result = review_cloud_photos(canonical_photo_review_request, storage.__getitem__)
    assert result.status == "unavailable"
    assert result.error_code == "EXTERNAL_LLM_DISABLED"
    assert result.model_ref is None


def test_blocked_external_call_logs_only_safe_metadata(monkeypatch, caplog):
    monkeypatch.setenv("FIXRATE_LLM_LOCAL_ONLY", "1")
    config = AITunnelConfig(model="qwen3.7-flash", api_key="fixture-secret")
    client = AITunnelClient(config)
    with caplog.at_level("WARNING"):
        with pytest.raises(AITunnelFailure, match="EXTERNAL_LLM_DISABLED"):
            client.chat([{"role": "user", "content": "PRIVATE WORKBOOK CONTENT"}], None, 10)
    assert "external_llm_blocked provider=aitunnel stage=chat" in caplog.text
    assert "PRIVATE WORKBOOK CONTENT" not in caplog.text
    assert "fixture-secret" not in caplog.text
