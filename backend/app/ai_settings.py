"""Site-scoped AI model selection shared by the assistant and Excel analysis.

The chief engineer may store a site-specific GigaChat API key in a private file
outside the database and backups. Secrets are never returned by the API, written
to audit/history, or read from browser storage. Changing the model never changes
data-processing consent.
"""
from __future__ import annotations

import os
import re
import tempfile
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace
from pathlib import Path

from sqlalchemy import text

from app.config import ROOT
from ml_service.app.providers.policy import is_local_only

DEFAULT_MODEL = "GigaChat-2-Max"
MODEL_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,99}$")
_SITE_SCOPE: ContextVar[str | None] = ContextVar("fixrate_ai_site", default=None)
_CREDENTIAL_SCOPE: ContextVar[tuple[str, str, str | None] | None] = ContextVar("fixrate_ai_credentials", default=None)


@contextmanager
def site_scope(site_id, *, credential: str | None = None, credential_source: str | None = None):
    site = str(site_id) if site_id else None
    token = _SITE_SCOPE.set(site)
    credential_token = _CREDENTIAL_SCOPE.set(
        (site, credential, credential_source) if site and credential is not None else None
    )
    try:
        yield
    finally:
        _CREDENTIAL_SCOPE.reset(credential_token)
        _SITE_SCOPE.reset(token)


def active_site_id():
    return _SITE_SCOPE.get()


def env_model() -> str:
    value = os.getenv("GIGACHAT_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL
    return value if MODEL_PATTERN.fullmatch(value) else DEFAULT_MODEL


def env_credentials() -> str:
    return os.getenv("GIGACHAT_CREDENTIALS", "").strip()


def _private_root() -> Path:
    explicit = os.getenv("FIXRATE_PRIVATE_ROOT", "").strip()
    if explicit:
        root = Path(explicit)
        return root if root.is_absolute() else ROOT / root
    photo = Path(os.getenv("PHOTO_STORAGE_ROOT", "var/photos").strip() or "var/photos")
    if not photo.is_absolute():
        photo = ROOT / photo
    return photo.parent / "private"


def _credential_file(site_id) -> Path:
    return _private_root() / "ai-credentials" / f"{site_id}.key"


def valid_credentials(value: str) -> bool:
    return isinstance(value, str) and 16 <= len(value) <= 4096 and all(32 < ord(ch) < 127 for ch in value) and not any(ch.isspace() for ch in value)


def _read_site_credentials(site_id) -> str:
    try:
        value = _credential_file(site_id).read_text(encoding="ascii").strip()
        return value if valid_credentials(value) else ""
    except (OSError, UnicodeDecodeError):
        return ""


def credentials(site_id=None) -> tuple[str, str | None]:
    """Return the effective secret and its source without exposing it to callers."""
    site_id = site_id or active_site_id()
    override = _CREDENTIAL_SCOPE.get()
    if override and site_id and override[0] == str(site_id):
        return override[1], override[2]
    if site_id:
        stored = _read_site_credentials(site_id)
        if stored:
            return stored, "site"
    env = env_credentials()
    return (env, "server") if env else ("", None)


def credentials_configured(site_id=None) -> bool:
    return bool(credentials(site_id)[0])


def stage_site_credentials(site_id, value: str | None):
    """Prepare a private credential file; apply only after the DB commits."""
    if value is None:
        return None
    path = _credential_file(site_id)
    if value == "":
        return ("delete", None, path)
    if not valid_credentials(value):
        raise ValueError("Invalid GigaChat API credentials")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    fd, temporary = tempfile.mkstemp(prefix=".key-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="ascii", newline="\n") as handle:
            handle.write(value + "\n")
        try:
            os.chmod(temporary, 0o600)
        except OSError:
            pass
        return ("write", temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def apply_staged_credentials(staged) -> None:
    if not staged:
        return
    action, temporary, path = staged
    if action == "delete":
        try:
            path.unlink()
        except FileNotFoundError:
            pass
    else:
        os.replace(temporary, path)


def discard_staged_credentials(staged) -> None:
    if staged and staged[0] == "write":
        try:
            os.unlink(staged[1])
        except OSError:
            pass


def save_site_credentials(site_id, value: str | None) -> None:
    staged = stage_site_credentials(site_id, value)
    try:
        apply_staged_credentials(staged)
    except BaseException:
        discard_staged_credentials(staged)
        raise


def read(session, site_id):
    row = session.execute(text(
        "SELECT provider,model,revision,updated_by,updated_at FROM site_ai_settings WHERE site_id=:site"
    ), {"site": site_id}).mappings().first()
    return dict(row) if row else None


def current_model(session, site_id) -> str:
    row = session.execute(text("SELECT model FROM site_ai_settings WHERE site_id=:site"), {"site": site_id}).scalar()
    return row if isinstance(row, str) and MODEL_PATTERN.fullmatch(row) else env_model()


def apply_document_model(settings, stored_model: str | None):
    """Use the site's single model for both document rows and column headers."""
    if not stored_model:
        return settings
    if not MODEL_PATTERN.fullmatch(stored_model):
        return settings
    return replace(settings, model=stored_model, column_model=stored_model)


def _models_via_provider(site_id=None, credentials_override: str | None = None):
    from .assistant.gigachat_provider import (
        GigaChatAssistantClient,
        GigaChatConfig,
        GigaChatFailure,
    )

    if is_local_only():
        raise GigaChatFailure("EXTERNAL_LLM_DISABLED")
    secret = credentials_override if credentials_override is not None else credentials(site_id)[0]
    config = replace(GigaChatConfig.from_environment(), credentials=secret)
    client = GigaChatAssistantClient(config)
    return client.list_models()


def catalog(site_id=None, credentials_override: str | None = None):
    from .assistant.gigachat_provider import GigaChatFailure

    if is_local_only():
        return dict(id="gigachat", name="GigaChat", status="unavailable", error_code="EXTERNAL_LLM_DISABLED", models=[])
    secret = credentials_override if credentials_override is not None else credentials(site_id)[0]
    if not secret:
        return dict(id="gigachat", name="GigaChat", status="not_configured", error_code="GIGACHAT_NOT_CONFIGURED", models=[])
    if not valid_credentials(secret):
        return dict(id="gigachat", name="GigaChat", status="unavailable", error_code="GIGACHAT_CONFIGURATION_INVALID", models=[])
    try:
        ids = _models_via_provider(site_id, secret)
    except GigaChatFailure as exc:
        code = str(exc)
        if code == "GIGACHAT_NOT_CONFIGURED":
            status = "not_configured"
        elif code == "GIGACHAT_AUTH_FAILED":
            status = "auth_failed"
        else:
            status = "unavailable"
        return dict(id="gigachat", name="GigaChat", status=status, error_code=code, models=[])
    except ValueError:
        return dict(id="gigachat", name="GigaChat", status="unavailable", error_code="GIGACHAT_CONFIGURATION_INVALID", models=[])
    models = [dict(id=model, name=model, selectable=True) for model in ids]
    return dict(id="gigachat", name="GigaChat", status="ready", error_code=None, models=models)
