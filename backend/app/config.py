"""Validated non-secret runtime options, with repository-relative private storage."""
from dataclasses import dataclass, field
import math
import os
from pathlib import Path
from typing import FrozenSet

from ml_service.app.providers.policy import parse_local_only

ROOT = Path(__file__).resolve().parents[2]

@dataclass(frozen=True)
class DocumentAISettings:
    provider: str = "auto"
    scope: str = "GIGACHAT_API_PERS"
    model: str = "GigaChat-2-Max"
    column_model: str = ""
    base_url: str = "https://api.giga.chat/v1"
    ca_bundle: str = ""
    timeout: float = 120
    retries: int = 3
    concurrency: int = 2
    max_requests: int = 30
    max_tokens: int = 200000
    local_only: bool = False
    credentials: str = field(default="", repr=False)

    @classmethod
    def load(cls, number, integer):
        def option(key, default, choices):
            value = os.getenv(key, default).strip()
            if value not in choices:
                raise ValueError(f"{key} has an unsupported value")
            return value

        option("GIGACHAT_VERIFY_SSL_CERTS", "true", {"true", "True", "1"})
        model = os.getenv("GIGACHAT_MODEL", cls.model).strip()
        if not model or len(model) > 100 or not model.isascii() or not model.isprintable():
            raise ValueError("GIGACHAT_MODEL must be a model identifier")
        column_model=os.getenv("DOCUMENT_AI_COLUMN_MODEL","").strip()
        if column_model and (len(column_model)>100 or not column_model.isascii() or not column_model.isprintable()):
            raise ValueError("DOCUMENT_AI_COLUMN_MODEL must be a model identifier")
        return cls(
            provider=option("DOCUMENT_AI_PROVIDER", "auto", {"auto", "local", "gigachat"}),
            scope=option("GIGACHAT_SCOPE", cls.scope, {f"GIGACHAT_API_{s}" for s in ("PERS", "B2B", "CORP")}),
            model=model, column_model=column_model, base_url=option("GIGACHAT_BASE_URL", cls.base_url, {cls.base_url}),
            ca_bundle=os.getenv("GIGACHAT_CA_BUNDLE_FILE", "").strip(),
            timeout=number("GIGACHAT_TIMEOUT", 120, 300),
            retries=integer("GIGACHAT_MAX_RETRIES", 3, 0, 6),
            concurrency=integer("DOCUMENT_AI_MAX_CONCURRENCY", 2, 1, 8),
            max_requests=integer("DOCUMENT_AI_MAX_REQUESTS_PER_DOCUMENT", 30, 1, 200),
            max_tokens=integer("DOCUMENT_AI_MAX_TOKENS_PER_DOCUMENT", 200000, 1, 2000000),
            local_only=parse_local_only(os.getenv("FIXRATE_LLM_LOCAL_ONLY", "")),
            credentials=os.getenv("GIGACHAT_CREDENTIALS", "").strip(),
        )

@dataclass(frozen=True)
class RuntimeSettings:
    cookie_secure: bool
    photo_storage_root: Path
    photo_review_timeout_seconds: float
    forecast_timeout_seconds: float
    photo_review_max_files: int
    photo_review_max_bytes: int
    photo_review_provider: str = "aitunnel"
    forecast_provider: str = "rf"
    active_roles: FrozenSet[str] = frozenset()
    assistant_agent_version: str = "v4"
    assistant_v3_pipeline: str = "v3"
    assistant_operator_steps: int = 8
    assistant_operator_output_tokens: int = 6000
    document_ai: DocumentAISettings = field(default_factory=DocumentAISettings)
    llm_local_only: bool = False

    @classmethod
    def from_environment(cls):
        from app.security.permissions import permission_profile
        permission_profile()
        secure = os.environ.get("COOKIE_SECURE", "false").strip().lower()
        if secure not in ("true", "false"):
            raise ValueError("COOKIE_SECURE must be true or false")
        raw = os.environ.get("PHOTO_STORAGE_ROOT", "var/photos").strip()
        if not raw:
            raise ValueError("PHOTO_STORAGE_ROOT must not be empty")
        storage = (ROOT / raw).resolve()
        if storage.is_relative_to((ROOT / "frontend/dist").resolve()):
            raise ValueError("PHOTO_STORAGE_ROOT must be outside public frontend files")
        try:
            timeout = float(os.environ.get("PHOTO_REVIEW_TIMEOUT_SECONDS", "20"))
        except ValueError:
            raise ValueError("PHOTO_REVIEW_TIMEOUT_SECONDS must be a number") from None
        if not math.isfinite(timeout) or not 0 < timeout <= 120:
            raise ValueError("PHOTO_REVIEW_TIMEOUT_SECONDS must be in (0, 120]")
        def number(name, default, maximum):
            try:
                value = float(os.environ.get(name, default))
            except ValueError:
                raise ValueError(name + " must be a number") from None
            if not math.isfinite(value) or not 0 < value <= maximum:
                raise ValueError(name + " is outside the supported range")
            return value
        def integer(name, default, minimum, maximum):
            try:
                value = int(os.environ.get(name, default))
            except ValueError:
                raise ValueError(name + " must be an integer") from None
            if not minimum <= value <= maximum:
                raise ValueError(name + " is outside the supported range")
            return value
        local_only = parse_local_only(os.environ.get("FIXRATE_LLM_LOCAL_ONLY", ""))
        provider = os.environ.get("PHOTO_REVIEW_PROVIDER", "ollama" if local_only else "aitunnel").strip().lower()
        if provider not in {"aitunnel", "ollama"}:
            raise ValueError("PHOTO_REVIEW_PROVIDER must be aitunnel or ollama")
        forecast_provider = os.environ.get("FORECAST_PROVIDER", "rf").strip().lower()
        if forecast_provider not in {"rf", "aitunnel"}:
            raise ValueError("FORECAST_PROVIDER must be rf or aitunnel")
        if not local_only and (provider == "aitunnel" or forecast_provider == "aitunnel"):
            from ml_service.app.providers.aitunnel import AITunnelConfig
            if provider == "aitunnel":
                AITunnelConfig.from_environment("vision")
            if forecast_provider == "aitunnel":
                AITunnelConfig.from_environment("forecast")
        configured_roles = os.environ.get("FIXRATE_ACTIVE_ROLES", "").strip()
        active_roles = frozenset(
            role.strip() for role in configured_roles.split(",") if role.strip()
        )
        unknown_roles = active_roles.difference(
            {"director", "chief_engineer", "engineer", "admin", "dispatcher", "executor"}
        )
        if unknown_roles:
            raise ValueError(
                "FIXRATE_ACTIVE_ROLES contains unsupported roles: "
                + ", ".join(sorted(unknown_roles))
            )
        agent_version = os.environ.get("FIXRATE_ASSISTANT_AGENT_VERSION", "v4").strip().lower()
        if agent_version not in {"v2", "v3", "v4"}:
            raise ValueError("FIXRATE_ASSISTANT_AGENT_VERSION must be v2, v3 or v4")
        pipeline = os.environ.get("FIXRATE_ASSISTANT_V3_PIPELINE", "v3").strip().lower()
        if pipeline not in {"v3", "llm_dynamic", "erp_operator"} or (pipeline != "v3" and agent_version != "v3"):
            raise ValueError("FIXRATE_ASSISTANT_V3_PIPELINE must be v3, llm_dynamic or erp_operator with Agent v3 enabled")
        return cls(secure == "true", storage, timeout,
            number("FORECAST_TIMEOUT_SECONDS",
                   "90" if forecast_provider == "aitunnel" and not local_only else "2",
                   120 if forecast_provider == "aitunnel" and not local_only else 5),
            integer("PHOTO_REVIEW_MAX_FILES", "20", 2, 100),
            integer("PHOTO_REVIEW_MAX_BYTES", "52428800", 1, 524288000),
            provider, forecast_provider, active_roles, agent_version, pipeline,
            integer("FIXRATE_ASSISTANT_OPERATOR_STEPS", "8", 1, 24),
            integer("FIXRATE_ASSISTANT_OPERATOR_OUTPUT_TOKENS", "6000", 500, 24000),
            DocumentAISettings.load(number, integer), local_only)
