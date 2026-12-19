"""Chief engineer chooses one GigaChat model shared by the assistant and Excel analysis."""
from contextlib import closing

import pytest
from sqlalchemy import text

from tests.backend.test_management import managed, join
from tests.backend.test_runtime_integration import runtime

BASE = "/api/v1/maintenance/ai/model-settings"
CATALOG = {
    "id": "gigachat",
    "name": "GigaChat",
    "status": "ready",
    "error_code": None,
    "models": [
        {"id": "GigaChat-2-Max", "name": "GigaChat-2-Max", "selectable": True},
        {"id": "GigaChat-2-Pro", "name": "GigaChat-2-Pro", "selectable": True},
    ],
}


@pytest.fixture
def ai_case(managed, monkeypatch, tmp_path):
    from app import ai_settings
    from app.assistant.gigachat_provider import GigaChatFailure

    monkeypatch.setenv("GIGACHAT_CREDENTIALS", "synthetic-secret-not-for-output")
    monkeypatch.setenv("GIGACHAT_MODEL", "GigaChat-2-Max")
    monkeypatch.setenv("FIXRATE_PRIVATE_ROOT", str(tmp_path / "private"))
    monkeypatch.delenv("FIXRATE_LLM_LOCAL_ONLY", raising=False)
    monkeypatch.delenv("ASSISTANT_PROVIDER", raising=False)

    def provider_models(site_id=None, credentials_override=None):
        if credentials_override in ("synthetic-secret-not-for-output", "new-site-key-0123456789"):
            return ["GigaChat-2-Max", "GigaChat-2-Pro"]
        raise GigaChatFailure("GIGACHAT_AUTH_FAILED")

    monkeypatch.setattr(ai_settings, "_models_via_provider", provider_models)
    yield managed


def choose(client, model="GigaChat-2-Pro", revision=0):
    return client.put(BASE, json={"model": model, "expected_revision": revision})


def test_only_chief_engineer_can_read_and_change_the_site_model(ai_case):
    _, _, admin, login, _ = ai_case
    assert admin.get(BASE).status_code == 403
    assert choose(admin).status_code == 403
    _, email = join(ai_case, "engineer")
    with closing(login(email)) as engineer:
        assert engineer.get(BASE).status_code == 403
        assert choose(engineer).status_code == 403
    assert admin.chief.get(BASE).status_code == 200


def test_settings_expose_catalog_without_credentials_and_persist_revision(ai_case):
    engine, _, admin, _, ids = ai_case
    current = admin.chief.get(BASE)
    assert current.status_code == 200, current.text
    data = current.json()
    assert data["provider"] == "gigachat" and data["model"] == "GigaChat-2-Max"
    assert data["revision"] == 0 and data["is_default"] is True and data["credentials_configured"] is True
    assert data["credentials_source"] == "server"
    assert data["catalog"]["status"] == "ready" and len(data["catalog"]["models"]) == 2
    assert "synthetic-secret-not-for-output" not in current.text
    assert current.headers["cache-control"] == "private, no-store"

    saved = choose(admin.chief)
    assert saved.status_code == 200, saved.text
    assert saved.json()["model"] == "GigaChat-2-Pro" and saved.json()["revision"] == 1
    assert saved.json()["is_default"] is False
    assert admin.chief.get(BASE).json()["model"] == "GigaChat-2-Pro"
    with engine.connect() as db:
        row = db.execute(text("SELECT model,revision,updated_by FROM site_ai_settings WHERE site_id=:site"), ids).one()
        assert tuple(row) == ("GigaChat-2-Pro", 1, ids["chief"])
        audit = db.execute(text("""SELECT after_snapshot FROM audit_events WHERE site_id=:site
            AND entity_type='site_ai_settings' AND action='update'"""), ids).scalar_one()
        assert audit["before"] is None and audit["after"]["model"] == "GigaChat-2-Pro"

    conflict = choose(admin.chief, "GigaChat-2-Max", 0)
    assert conflict.status_code == 409
    invalid = choose(admin.chief, "not-in-catalog", 1)
    assert invalid.status_code == 422
    assert admin.chief.get(BASE).json()["model"] == "GigaChat-2-Pro"


def test_catalog_failure_does_not_change_saved_model(ai_case, monkeypatch):
    from app import ai_settings
    from app.assistant.gigachat_provider import GigaChatFailure

    _, _, admin, _, _ = ai_case
    assert choose(admin.chief).status_code == 200

    def unavailable(site_id=None, credentials_override=None):
        raise GigaChatFailure("GIGACHAT_UNAVAILABLE")

    monkeypatch.setattr(ai_settings, "_models_via_provider", unavailable)
    failed = choose(admin.chief, "GigaChat-2-Max", 1)
    assert failed.status_code == 503
    assert admin.chief.get(BASE).json()["model"] == "GigaChat-2-Pro"


def test_site_api_key_is_private_and_used_for_the_catalog(ai_case, monkeypatch):
    from app import ai_settings
    from app.assistant.gigachat_provider import GigaChatFailure

    engine, _, admin, _, ids = ai_case
    seen = []

    def provider_models(site_id=None, credentials_override=None):
        seen.append((site_id, credentials_override))
        if credentials_override == "new-site-key-0123456789":
            return ["GigaChat-2-Max", "GigaChat-2-Pro"]
        raise GigaChatFailure("GIGACHAT_AUTH_FAILED")

    monkeypatch.setattr(ai_settings, "_models_via_provider", provider_models)
    rejected = admin.chief.put(BASE, json={"api_key": "wrong-key-0123456789", "expected_revision": 0})
    assert rejected.status_code == 422
    assert not (ai_settings._credential_file(ids["site"])).exists()

    saved = admin.chief.put(BASE, json={
        "api_key": "new-site-key-0123456789", "model": "GigaChat-2-Pro", "expected_revision": 0,
    })
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["credentials_source"] == "site" and body["credentials_configured"] is True
    assert "new-site-key-0123456789" not in saved.text
    path = ai_settings._credential_file(ids["site"])
    assert path.read_text(encoding="ascii").strip() == "new-site-key-0123456789"
    assert seen[-1][1] == "new-site-key-0123456789"
    assert "new-site-key-0123456789" not in str(admin.chief.get(BASE).json())
    with engine.connect() as db:
        audit = db.scalar(text("""SELECT string_agg(after_snapshot::text,'') FROM audit_events
            WHERE site_id=:site AND entity_type='site_ai_settings'"""), ids)
        assert "new-site-key-0123456789" not in (audit or "")
    cleared = admin.chief.put(BASE, json={"reset_api_key": True, "expected_revision": 1})
    assert cleared.status_code == 200, cleared.text
    assert not path.exists() and cleared.json()["credentials_source"] == "server"


def test_rejected_update_cannot_replace_existing_site_key(ai_case, monkeypatch):
    from app import ai_settings
    from app.integration import ai_model_settings

    engine, _, admin, _, ids = ai_case
    saved = admin.chief.put(BASE, json={
        "api_key": "new-site-key-0123456789", "model": "GigaChat-2-Pro", "expected_revision": 0,
    })
    assert saved.status_code == 200, saved.text

    def fail_audit(*args, **kwargs):
        raise RuntimeError("synthetic audit failure")

    monkeypatch.setattr(ai_model_settings, "_audit", fail_audit)
    failed = admin.chief.put(BASE, json={
        "api_key": "synthetic-secret-not-for-output", "model": "GigaChat-2-Max", "expected_revision": 1,
    })
    assert failed.status_code == 500
    path = ai_settings._credential_file(ids["site"])
    assert path.read_text(encoding="ascii").strip() == "new-site-key-0123456789"
    with engine.connect() as db:
        row = db.execute(text("SELECT model,revision FROM site_ai_settings WHERE site_id=:site"), ids).one()
        assert tuple(row) == ("GigaChat-2-Pro", 1)


def test_local_only_never_calls_external_catalog(ai_case, monkeypatch):
    from app import ai_settings

    engine, _, admin, _, ids = ai_case
    called = []

    def external(*args, **kwargs):
        called.append(True)
        return ["GigaChat-2-Max"]

    monkeypatch.setattr(ai_settings, "_models_via_provider", external)
    monkeypatch.setenv("FIXRATE_LLM_LOCAL_ONLY", "1")
    response = admin.chief.get(BASE)
    assert response.status_code == 200, response.text
    assert response.json()["catalog"]["error_code"] == "EXTERNAL_LLM_DISABLED"
    refused = choose(admin.chief)
    assert refused.status_code == 503
    assert called == []
    with engine.connect() as db:
        assert not db.scalar(text("SELECT 1 FROM site_ai_settings WHERE site_id=:site"), ids)


def test_assistant_capabilities_use_the_selected_site_model(ai_case):
    _, _, admin, _, _ = ai_case
    assert choose(admin.chief).status_code == 200
    response = admin.chief.get("/api/v1/assistant/capabilities")
    assert response.status_code == 200, response.text
    caps = response.json()
    assert caps["available"] is True and caps["model_ref"] == "gigachat:GigaChat-2-Pro"
    assert caps["model_preference"]["selection"] == {"provider": "gigachat", "model": "GigaChat-2-Pro"}
    assert caps["model_preference"]["revision"] == 1


def test_saved_site_model_is_used_even_with_explicit_cloud_provider(ai_case, monkeypatch):
    _, _, admin, _, _ = ai_case
    monkeypatch.setenv("ASSISTANT_PROVIDER", "aitunnel")
    assert choose(admin.chief).status_code == 200
    caps = admin.chief.get("/api/v1/assistant/capabilities").json()
    assert caps["model_ref"] == "gigachat:GigaChat-2-Pro"
    assert caps["model_preference"]["selection"] == {"provider": "gigachat", "model": "GigaChat-2-Pro"}


def test_assistant_model_catalog_uses_server_key_token(monkeypatch):
    from app.assistant.gigachat_provider import GigaChatAssistantClient, GigaChatConfig
    import httpx

    calls = []

    def fake(request):
        calls.append(request)
        if request.url.path.endswith("/oauth"):
            return httpx.Response(200, json={"access_token": "synthetic-token", "expires_at": 2_000_000_000_000})
        assert request.url.path.endswith("/models")
        assert request.headers["authorization"] == "Bearer synthetic-token"
        return httpx.Response(200, json={"data": [{"id": "GigaChat-2-Pro"}, {"id": "GigaChat-2-Max"}, {"id": "GigaChat-2-Pro"}]})

    client = GigaChatAssistantClient(GigaChatConfig(model="GigaChat-2-Max", credentials="synthetic-only"))
    models = client.list_models(transport=httpx.MockTransport(fake))
    assert models == ["GigaChat-2-Max", "GigaChat-2-Pro"]
    assert len(calls) == 2


def test_site_scope_keeps_the_credential_snapshot_of_the_accepted_turn(monkeypatch, tmp_path):
    from app import ai_settings

    monkeypatch.setenv("GIGACHAT_CREDENTIALS", "env-key-0123456789")
    monkeypatch.setenv("FIXRATE_PRIVATE_ROOT", str(tmp_path / "private"))
    site = "11111111-1111-1111-1111-111111111111"
    ai_settings.save_site_credentials(site, "old-site-key-0123456789")
    with ai_settings.site_scope(site, credential="old-site-key-0123456789", credential_source="site"):
        ai_settings.save_site_credentials(site, "new-site-key-0123456789")
        assert ai_settings.credentials(site) == ("old-site-key-0123456789", "site")
    assert ai_settings.credentials(site) == ("new-site-key-0123456789", "site")


def test_document_settings_use_the_site_model_for_rows_and_columns():
    from app import ai_settings
    from app.config import DocumentAISettings

    original = DocumentAISettings(model="GigaChat-2-Max", column_model="Environment-Columns")
    updated = ai_settings.apply_document_model(original, "GigaChat-2-Pro")
    assert updated.model == updated.column_model == "GigaChat-2-Pro"
    unchanged = ai_settings.apply_document_model(original, None)
    assert unchanged == original
    assert ai_settings.apply_document_model(original, "bad model") == original
