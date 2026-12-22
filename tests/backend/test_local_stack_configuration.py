"""Local AI profile defaults for Compose and the loopback launcher."""
import json
from pathlib import Path

import yaml

from scripts.start_local import (
    apply_local_ai_defaults,
    prepared_local_model,
    read_ai_environment,
)

ROOT = Path(__file__).resolve().parents[2]
DIGEST = "sha256:" + "d" * 64


def test_prepared_local_model_pins_digest_and_rejects_unsafe_metadata(tmp_path):
    metadata = tmp_path / "model.json"
    metadata.write_text(json.dumps({
        "model": "qwen3.5:4b-q4_K_M",
        "digest": DIGEST,
        "docker_url": "http://host.docker.internal:11434",
    }), encoding="utf-8")
    values = prepared_local_model(metadata)
    assert values["OLLAMA_CHAT_MODEL"] == "qwen3.5:4b-q4_K_M"
    assert values["OLLAMA_CHAT_DIGEST"] == DIGEST
    assert values["OLLAMA_CHAT_BASE_URL"] == "http://host.docker.internal:11434"
    assert values["OLLAMA_VISION_DIGEST"] == DIGEST

    for bad in (
        {"model": "qwen3.5:4b-q4_K_M", "digest": "sha256:short"},
        {"model": "qwen3.5:cloud", "digest": DIGEST},
        {"model": "qwen3.5:4b-q4_K_M", "digest": DIGEST, "docker_url": "https://api.aitunnel.ru/v1"},
        {"model": "qwen3.5:4b-q4_K_M", "digest": DIGEST, "docker_url": "http://evil.example:11434"},
    ):
        metadata.write_text(json.dumps(bad), encoding="utf-8")
        assert prepared_local_model(metadata) == {}
    assert prepared_local_model(tmp_path / "missing.json") == {}


def test_local_defaults_override_external_settings_and_drop_keys():
    requested = {"ASSISTANT_PROVIDER": "aitunnel", "PHOTO_REVIEW_PROVIDER": "aitunnel",
                 "DOCUMENT_AI_PROVIDER": "gigachat", "FIXRATE_LLM_LOCAL_ONLY": "0"}
    values = {"ASSISTANT_PROVIDER": "aitunnel"}
    prepared = {"OLLAMA_CHAT_MODEL": "qwen3.5:4b-q4_K_M", "OLLAMA_CHAT_DIGEST": DIGEST,
                "OLLAMA_CHAT_BASE_URL": "http://host.docker.internal:11434",
                "OLLAMA_BASE_URL": "http://host.docker.internal:11434",
                "OLLAMA_VISION_MODEL": "qwen3.5:4b-q4_K_M", "OLLAMA_VISION_DIGEST": DIGEST}
    result = apply_local_ai_defaults(values, requested, prepared=prepared)
    assert result["FIXRATE_LLM_LOCAL_ONLY"] == "1"
    assert result["ASSISTANT_PROVIDER"] == "ollama"
    assert result["DOCUMENT_AI_PROVIDER"] == "local"
    assert result["PHOTO_REVIEW_PROVIDER"] == "ollama"
    assert result["FORECAST_PROVIDER"] == "rf"
    assert result["AITUNNEL_API_KEY"] == result["AI_TUNNEL_API_KEY"] == ""
    assert result["OLLAMA_CHAT_DIGEST"] == DIGEST
    assert result["OLLAMA_VISION_DIGEST"] == DIGEST


def test_local_vision_profile_keeps_separate_vision_metadata():
    prepared = {"OLLAMA_CHAT_MODEL": "chat:local", "OLLAMA_CHAT_DIGEST": DIGEST,
                "OLLAMA_CHAT_BASE_URL": "http://host.docker.internal:11434",
                "OLLAMA_BASE_URL": "http://host.docker.internal:11434",
                "OLLAMA_VISION_MODEL": "vision:local", "OLLAMA_VISION_DIGEST": DIGEST}
    result = apply_local_ai_defaults({}, {}, local_vision=True, prepared=prepared)
    assert result["OLLAMA_CHAT_MODEL"] == "chat:local"
    assert "OLLAMA_VISION_MODEL" not in result and "OLLAMA_BASE_URL" not in result
    assert "PHOTO_REVIEW_PROVIDER" not in result


def test_launcher_allowlist_carries_local_only_ai_settings(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "FIXRATE_LLM_LOCAL_ONLY=1\nDOCUMENT_AI_PROVIDER=local\n"
        "PHOTO_REVIEW_PROVIDER=ollama\nOLLAMA_CHAT_DIGEST=" + DIGEST + "\n"
        "DATABASE_URL=do-not-import\n",
        encoding="utf-8",
    )
    assert read_ai_environment(env_file, {}) == {
        "FIXRATE_LLM_LOCAL_ONLY": "1",
        "DOCUMENT_AI_PROVIDER": "local",
        "PHOTO_REVIEW_PROVIDER": "ollama",
        "OLLAMA_CHAT_DIGEST": DIGEST,
    }


def test_compose_defaults_are_local_and_cloud_is_explicit():
    base = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))
    env = base["services"]["app"]["environment"]
    assert env["FIXRATE_LLM_LOCAL_ONLY"] == "${FIXRATE_LLM_LOCAL_ONLY:-1}"
    assert env["DOCUMENT_AI_PROVIDER"] == "${DOCUMENT_AI_PROVIDER:-local}"
    assert env["ASSISTANT_PROVIDER"] == "${ASSISTANT_PROVIDER:-ollama}"
    assert env["PHOTO_REVIEW_PROVIDER"] == "${PHOTO_REVIEW_PROVIDER:-ollama}"
    assert env["FORECAST_PROVIDER"] == "${FORECAST_PROVIDER:-rf}"

    local = yaml.safe_load((ROOT / "compose.ollama.yaml").read_text(encoding="utf-8"))
    local_env = local["services"]["app"]["environment"]
    assert local_env["FIXRATE_LLM_LOCAL_ONLY"] == "1"
    assert local_env["DOCUMENT_AI_PROVIDER"] == "local"
    assert local_env["ASSISTANT_PROVIDER"] == "ollama"
    assert local_env["PHOTO_REVIEW_PROVIDER"] == "ollama"
    assert local_env["FORECAST_PROVIDER"] == "rf"
    assert local_env["AITUNNEL_API_KEY"] == ""
    assert local_env["AI_TUNNEL_API_KEY"] == ""
    assert local_env["GIGACHAT_CREDENTIALS"] == ""

    cloud = yaml.safe_load((ROOT / "compose.cloud.yaml").read_text(encoding="utf-8"))
    cloud_env = cloud["services"]["app"]["environment"]
    assert cloud_env["FIXRATE_LLM_LOCAL_ONLY"] == "0"
    assert cloud_env["DOCUMENT_AI_PROVIDER"] == "${DOCUMENT_AI_PROVIDER:-auto}"
