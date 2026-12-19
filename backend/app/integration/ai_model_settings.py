"""Chief engineer selects one GigaChat model for the assistant and Excel analysis."""
from __future__ import annotations

from fastapi import Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from app import ai_settings
from app.security.sessions import authenticate
from .management import PREFIX, _audit, _edit, _guard

BASE = PREFIX + "/ai/model-settings"


class AiModelCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    model: str | None = Field(default=None, min_length=1, max_length=100, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]*$")
    api_key: str | None = Field(default=None, max_length=4096)
    reset_api_key: bool = False
    expected_revision: int = Field(ge=0, le=2147483647)


def _payload(row, catalog, site_id):
    secret, source = ai_settings.credentials(site_id)
    return dict(
        provider="gigachat",
        model=row["model"] if row else ai_settings.env_model(),
        revision=row["revision"] if row else 0,
        is_default=row is None,
        credentials_configured=bool(secret),
        credentials_source=source,
        catalog=catalog,
    )


def register_routes(app, views):
    @app.get(BASE)
    def read_ai_model(response: Response, v=Depends(views)):
        _guard(v, "chief_engineer", permission="configure_ai_model", exact=True)
        response.headers["Cache-Control"] = "private, no-store"
        row = ai_settings.read(v.session, v.principal.site_id)
        return _payload(row, ai_settings.catalog(v.principal.site_id), v.principal.site_id)

    @app.put(BASE)
    def save_ai_model(command: AiModelCommand, request: Request, response: Response, v=Depends(views)):
        response.headers["Cache-Control"] = "private, no-store"
        _guard(v, "chief_engineer", permission="configure_ai_model", exact=True)
        if command.reset_api_key and command.api_key is not None:
            raise HTTPException(422, "Укажите новый API-ключ или сброс сохранённого ключа, не оба действия.")
        if command.model is None and command.api_key is None and not command.reset_api_key:
            raise HTTPException(422, "Укажите модель или API-ключ GigaChat.")
        if command.api_key and not ai_settings.valid_credentials(command.api_key):
            raise HTTPException(422, "API-ключ GigaChat должен состоять из 16–4096 печатных ASCII-символов без пробелов.")
        if command.reset_api_key:
            proposed = ai_settings.env_credentials()
        elif command.api_key is not None:
            proposed = command.api_key or ai_settings.env_credentials()
        else:
            proposed = ai_settings.credentials(v.principal.site_id)[0]
        catalog = ai_settings.catalog(v.principal.site_id, credentials_override=proposed)
        if command.api_key and catalog["status"] in ("auth_failed", "not_configured"):
            raise HTTPException(422, "GigaChat отклонил API-ключ. Проверьте ключ и повторите.")
        must_validate = command.model is not None or bool(command.api_key)
        if must_validate and catalog["status"] != "ready":
            raise HTTPException(503, "Не удалось получить список моделей GigaChat по указанному API-ключу.")
        if command.model is not None and command.model not in {item["id"] for item in catalog["models"]}:
            raise HTTPException(422, "Модель отсутствует в доступном списке GigaChat.")
        staged = None
        try:
            if command.reset_api_key:
                staged = ai_settings.stage_site_credentials(v.principal.site_id, "")
            elif command.api_key is not None:
                staged = ai_settings.stage_site_credentials(v.principal.site_id, command.api_key)
            saved = None
            with _edit(v, roles=("chief_engineer",), exact_roles=True, permission="configure_ai_model"):
                current_user = authenticate(request, v.session, lock=True)
                if (current_user.user_id, current_user.site_id, current_user.role) != (
                        v.principal.user_id, v.principal.site_id, v.principal.role):
                    raise HTTPException(403, "Контекст доступа изменился; обновите сессию.")
                v.session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                                  {"key": f"site-ai-settings:{v.principal.site_id}"})
                row = v.session.execute(text(
                    "SELECT * FROM site_ai_settings WHERE site_id=:site FOR UPDATE"
                ), {"site": v.principal.site_id}).mappings().first()
                current = row["revision"] if row else 0
                if command.expected_revision != current:
                    raise HTTPException(409, "REVISION_CONFLICT: модель уже изменена; обновите настройки.")
                available = [item["id"] for item in catalog["models"]]
                if command.model is not None:
                    model = command.model
                elif row and row["model"] in available:
                    model = row["model"]
                elif ai_settings.env_model() in available:
                    model = ai_settings.env_model()
                elif available:
                    model = available[0]
                else:
                    model = row["model"] if row else ai_settings.env_model()
                params = dict(
                    site=v.principal.site_id,
                    model=model,
                    revision=current + 1,
                    actor=v.principal.user_id,
                )
                if row is None:
                    saved = v.session.execute(text("""
                        INSERT INTO site_ai_settings(site_id,provider,model,revision,updated_by)
                        VALUES (:site,'gigachat',:model,:revision,:actor) RETURNING *
                    """), params).mappings().one()
                else:
                    saved = v.session.execute(text("""
                        UPDATE site_ai_settings SET model=:model,revision=:revision,updated_by=:actor,updated_at=now()
                        WHERE site_id=:site AND revision=:previous RETURNING *
                    """), params | {"previous": current}).mappings().first()
                    if saved is None:
                        raise HTTPException(409, "REVISION_CONFLICT: модель уже изменена; обновите настройки.")
                _audit(v, "site_ai_settings", v.principal.site_id, "update", {
                    "before": dict(row) if row else None,
                    "after": dict(saved),
                })
            try:
                ai_settings.apply_staged_credentials(staged)
                staged = None
            except OSError:
                raise HTTPException(503, "Не удалось сохранить API-ключ на сервере.") from None
            return _payload(saved, catalog, v.principal.site_id)
        finally:
            ai_settings.discard_staged_credentials(staged)
