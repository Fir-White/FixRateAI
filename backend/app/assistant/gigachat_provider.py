"""GigaChat transport for the FixRateAI assistant chat (supports plain text, JSON schema, and function calling)."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import logging
import os
import re
import ssl
from threading import Lock
import time
from uuid import uuid4

import httpx
from pydantic import ValidationError

from ml_service.app.providers.policy import is_local_only

OAUTH_URL = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"
DEFAULT_BASE_URL = "https://gigachat.devices.sberbank.ru/api/v1"
DEFAULT_MODEL = "GigaChat-2-Max"

_TOKEN_LOCK = Lock()
logger = logging.getLogger(__name__)
_TOKEN_CACHE: dict[tuple[str, str], tuple[str, float]] = {}


class GigaChatFailure(Exception):
    """Stable non-secret provider failure code."""

    def __init__(self, code: str, *, reason: str | None = None):
        super().__init__(code)
        self.reason = reason


@dataclass(frozen=True)
class GigaChatConfig:
    model: str
    credentials: str = field(repr=False)
    scope: str = "GIGACHAT_PERS"
    base_url: str = DEFAULT_BASE_URL
    timeout: float = 60.0
    verify_ssl: bool = True
    ca_bundle: str = ""

    @classmethod
    def from_environment(cls, environment=None) -> "GigaChatConfig":
        values = os.environ if environment is None else environment
        creds = (values.get("GIGACHAT_CREDENTIALS") or "").strip()
        scope = (values.get("GIGACHAT_SCOPE") or "GIGACHAT_PERS").strip() or "GIGACHAT_PERS"
        model = (values.get("GIGACHAT_MODEL") or DEFAULT_MODEL).strip() or DEFAULT_MODEL
        base_url = (values.get("GIGACHAT_BASE_URL") or DEFAULT_BASE_URL).strip().rstrip("/")
        verify_raw = (values.get("GIGACHAT_VERIFY_SSL_CERTS") or "true").strip().lower()
        verify_ssl = verify_raw not in ("0", "false", "no", "off")
        ca_bundle = (values.get("GIGACHAT_CA_BUNDLE_FILE") or "").strip()
        try:
            timeout = float(values.get("GIGACHAT_TIMEOUT", "60"))
        except ValueError:
            timeout = 60.0
        timeout = max(5.0, min(110.0, timeout))
        return cls(
            model=model,
            credentials=creds,
            scope=scope,
            base_url=base_url,
            timeout=timeout,
            verify_ssl=verify_ssl,
            ca_bundle=ca_bundle,
        )

    @property
    def api_key(self) -> str:
        return self.credentials

    @property
    def model_ref(self) -> str:
        return "gigachat:" + self.model


def _strip_json_fences(raw: str) -> str:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


class GigaChatAssistantClient:
    supports_dialogue_routing = True
    supports_semantic_plan = True
    supports_request_coverage = True

    def __init__(self, config: GigaChatConfig):
        self.config = config
        self.deadline = time.monotonic() + config.timeout
        self.response_model: str | None = None
        self.response_diagnostics: list[dict] = []

    def _ssl_verify(self):
        if not self.config.verify_ssl:
            return False
        if self.config.ca_bundle and os.path.isfile(self.config.ca_bundle):
            ctx = ssl.create_default_context()
            ctx.load_verify_locations(cafile=self.config.ca_bundle)
            return ctx
        return True

    def _access_token(self, client: httpx.Client) -> str:
        if not self.config.credentials:
            raise GigaChatFailure("GIGACHAT_NOT_CONFIGURED")
        cache_key = (self.config.credentials, self.config.scope)
        with _TOKEN_LOCK:
            cached = _TOKEN_CACHE.get(cache_key)
            if cached and time.time() + 60 < cached[1]:
                return cached[0]
            try:
                resp = client.post(
                    OAUTH_URL,
                    headers={
                        "Authorization": "Basic " + self.config.credentials,
                        "RqUID": str(uuid4()),
                        "Accept": "application/json",
                    },
                    data={"scope": self.config.scope},
                )
            except httpx.HTTPError:
                raise GigaChatFailure("GIGACHAT_UNAVAILABLE", reason="oauth_transport") from None
            if resp.status_code in (400, 401, 403):
                raise GigaChatFailure("GIGACHAT_AUTH_FAILED")
            if resp.status_code != 200:
                raise GigaChatFailure("GIGACHAT_UNAVAILABLE", reason=f"oauth_{resp.status_code}")
            try:
                data = resp.json()
                token = data["access_token"]
                expiry = float(data["expires_at"]) / 1000.0
            except (ValueError, KeyError, TypeError):
                raise GigaChatFailure("GIGACHAT_INVALID_RESPONSE") from None
            _TOKEN_CACHE[cache_key] = (token, expiry)
            return token

    def list_models(self, *, transport=None) -> list[str]:
        """Return the model identifiers available to the server's API key."""
        if is_local_only():
            logger.warning("external_llm_blocked provider=gigachat stage=models")
            raise GigaChatFailure("EXTERNAL_LLM_DISABLED")
        if not self.config.credentials:
            raise GigaChatFailure("GIGACHAT_NOT_CONFIGURED")
        timeout = min(30.0, self.config.timeout)
        try:
            with httpx.Client(
                timeout=timeout,
                verify=self._ssl_verify(),
                follow_redirects=False,
                trust_env=False,
                transport=transport,
            ) as client:
                token = self._access_token(client)
                resp = client.get(
                    self.config.base_url + "/models",
                    headers={"Authorization": "Bearer " + token, "Accept": "application/json"},
                )
        except httpx.TimeoutException:
            raise GigaChatFailure("GIGACHAT_TIMEOUT", reason="timeout") from None
        except httpx.HTTPError:
            raise GigaChatFailure("GIGACHAT_UNAVAILABLE", reason="transport") from None
        if resp.status_code in (401, 403):
            raise GigaChatFailure("GIGACHAT_AUTH_FAILED")
        if resp.status_code == 429:
            raise GigaChatFailure("GIGACHAT_RATE_LIMITED")
        if resp.status_code != 200:
            raise GigaChatFailure("GIGACHAT_UNAVAILABLE", reason=f"http_{resp.status_code}")
        try:
            data = resp.json()
            rows = data.get("data")
            if not isinstance(rows, list) or len(rows) > 1000:
                raise ValueError
            ids = []
            for row in rows:
                name = row.get("id") if isinstance(row, dict) else None
                if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,99}", name):
                    raise ValueError
                if name not in ids:
                    ids.append(name)
        except (ValueError, AttributeError, TypeError):
            raise GigaChatFailure("GIGACHAT_INVALID_RESPONSE", reason="models") from None
        return sorted(ids, key=str.casefold)

    def _upload_image(self, client: httpx.Client, token: str, b64_data: str) -> str:
        import base64
        raw = base64.b64decode(b64_data)
        resp = client.post(
            self.config.base_url + "/files",
            headers={"Authorization": "Bearer " + token, "Accept": "application/json"},
            data={"purpose": "general"},
            files={"file": ("photo.jpg", raw, "image/jpeg")},
        )
        if resp.status_code != 200:
            raise GigaChatFailure("GIGACHAT_UNAVAILABLE", reason=f"file_upload_{resp.status_code}")
        file_id = resp.json().get("id")
        if not isinstance(file_id, str) or not file_id:
            raise GigaChatFailure("GIGACHAT_INVALID_RESPONSE", reason="file_id_missing")
        return file_id

    def _convert_messages(self, messages: list[dict], schema, tools, *, client: httpx.Client | None = None, token: str = "") -> list[dict]:
        tool_names: dict[str, str] = {}
        system_parts: list[str] = []
        converted: list[dict] = []

        for msg in messages:
            role = msg.get("role", "user")
            content = msg.get("content")
            if content is None:
                content = ""
            if not isinstance(content, str):
                content = json.dumps(content, ensure_ascii=False)

            if role == "system":
                if content.strip():
                    system_parts.append(content.strip())
                continue

            if role == "assistant" and msg.get("tool_calls"):
                calls = msg["tool_calls"]
                for call in calls:
                    cid = call.get("id")
                    fn = call.get("function") or {}
                    if cid and fn.get("name"):
                        tool_names[cid] = fn["name"]
                first = calls[0]
                fn = first.get("function") or {}
                raw_args = fn.get("arguments", {})
                if isinstance(raw_args, str):
                    try:
                        parsed_args = json.loads(raw_args)
                    except json.JSONDecodeError:
                        parsed_args = {}
                else:
                    parsed_args = raw_args if isinstance(raw_args, dict) else {}
                converted.append({
                    "role": "assistant",
                    "content": content or "",
                    "function_call": {
                        "name": fn.get("name", ""),
                        "arguments": parsed_args,
                    },
                })
                continue

            if role == "tool":
                cid = msg.get("tool_call_id", "")
                fn_name = msg.get("name") or tool_names.get(cid, "tool")
                # GigaChat expects function role content to be valid JSON string
                fn_content = content.strip()
                try:
                    json.loads(fn_content)
                except (ValueError, TypeError):
                    fn_content = json.dumps({"result": fn_content}, ensure_ascii=False)
                converted.append({
                    "role": "function",
                    "name": fn_name,
                    "content": fn_content,
                })
                continue

            entry: dict = {"role": role, "content": content}
            if msg.get("images") and client is not None and token:
                attachments = [self._upload_image(client, token, img_b64) for img_b64 in msg["images"]]
                if attachments:
                    entry["attachments"] = attachments
            converted.append(entry)

        if schema is not None:
            system_parts.append(
                "Return ONLY ONE valid JSON object matching this schema. No markdown fences, no commentary. "
                "Keep all property names in English exactly as in the schema; write descriptive values in Russian. "
                "JSON schema: " + json.dumps(schema.model_json_schema(), ensure_ascii=False)
            )

        if system_parts:
            converted.insert(0, {"role": "system", "content": "\n\n".join(system_parts)})
        return converted

    def _sanitize_schema(self, schema: dict, defs: dict | None = None) -> dict:
        if not isinstance(schema, dict):
            return {"type": "string"}
        defs = defs if defs is not None else (schema.get("$defs") or schema.get("definitions") or {})
        if "$ref" in schema:
            ref_name = str(schema["$ref"]).rsplit("/", 1)[-1]
            target = defs.get(ref_name)
            if isinstance(target, dict):
                return self._sanitize_schema(target, defs)
            return {"type": "string"}
        if "anyOf" in schema and isinstance(schema["anyOf"], list):
            non_null = [s for s in schema["anyOf"] if isinstance(s, dict) and s.get("type") != "null"]
            chosen = self._sanitize_schema(non_null[0], defs) if non_null else {"type": "string"}
            if schema.get("description") and "description" not in chosen:
                chosen["description"] = str(schema["description"])[:256]
            return chosen
        out: dict = {}
        t = schema.get("type")
        if isinstance(t, list):
            t = next((x for x in t if x != "null"), "string")
        if t in ("object", "array", "string", "integer", "number", "boolean"):
            out["type"] = t
        elif "properties" in schema:
            out["type"] = "object"
        else:
            out["type"] = "string"
        if schema.get("description"):
            out["description"] = str(schema["description"])[:256]
        if isinstance(schema.get("enum"), list) and schema["enum"]:
            out["enum"] = schema["enum"][:50]
        if out["type"] == "object":
            props = schema.get("properties")
            out["properties"] = (
                {k: self._sanitize_schema(v, defs) for k, v in props.items() if isinstance(v, dict)}
                if isinstance(props, dict)
                else {}
            )
            req = schema.get("required")
            if isinstance(req, list):
                valid_req = [r for r in req if r in out["properties"]]
                if valid_req:
                    out["required"] = valid_req
        elif out["type"] == "array":
            items = schema.get("items")
            out["items"] = self._sanitize_schema(items, defs) if isinstance(items, dict) else {"type": "string"}
        return out

    def _convert_functions(self, tools: list[dict]) -> list[dict]:
        functions: list[dict] = []
        for item in tools:
            fn = item.get("function") if isinstance(item, dict) and item.get("type") == "function" else item
            if not isinstance(fn, dict) or not fn.get("name"):
                continue
            raw_params = fn.get("parameters") or {"type": "object", "properties": {}}
            params = self._sanitize_schema(raw_params)
            if params.get("type") != "object":
                params = {"type": "object", "properties": {}}
            functions.append({
                "name": fn["name"],
                "description": (fn.get("description") or fn["name"])[:512],
                "parameters": params,
            })
        return functions

    def chat(self, messages, schema, tokens, *, tools=None):
        if is_local_only():
            logger.warning("external_llm_blocked provider=gigachat stage=chat")
            raise GigaChatFailure("EXTERNAL_LLM_DISABLED")
        diagnostic = {
            "schema": schema.__name__ if schema else "tools" if tools is not None else "text",
            "max_tokens": tokens,
            "stage": "request",
        }
        self.response_diagnostics.append(diagnostic)
        if not self.config.credentials:
            raise GigaChatFailure("GIGACHAT_NOT_CONFIGURED")
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise GigaChatFailure("GIGACHAT_TIMEOUT")

        with httpx.Client(
            timeout=remaining,
            verify=self._ssl_verify(),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            token = self._access_token(client)
            payload: dict = {
                "model": self.config.model,
                "messages": self._convert_messages(messages, schema, tools, client=client, token=token),
                "stream": False,
                "max_tokens": min(max(int(tokens or 1024), 64), 4096),
                "temperature": 0.2 if (schema or tools) else 0.4,
            }
            if tools:
                fns = self._convert_functions(tools)
                if fns:
                    payload["functions"] = fns
                    payload["function_call"] = "auto"
            try:
                resp = client.post(
                    self.config.base_url + "/chat/completions",
                    headers={
                        "Authorization": "Bearer " + token,
                        "Content-Type": "application/json",
                        "Accept": "application/json",
                    },
                    json=payload,
                )
            except httpx.TimeoutException:
                diagnostic["error_code"] = "GIGACHAT_TIMEOUT"
                raise GigaChatFailure("GIGACHAT_TIMEOUT", reason="timeout") from None
            except httpx.HTTPError:
                diagnostic["error_code"] = "GIGACHAT_UNAVAILABLE"
                raise GigaChatFailure("GIGACHAT_UNAVAILABLE", reason="transport") from None

            if resp.status_code == 401:
                with _TOKEN_LOCK:
                    _TOKEN_CACHE.pop((self.config.credentials, self.config.scope), None)
                raise GigaChatFailure("GIGACHAT_AUTH_FAILED")
            if resp.status_code == 429:
                raise GigaChatFailure("GIGACHAT_RATE_LIMITED")
            if resp.status_code != 200:
                diagnostic["error_code"] = f"GIGACHAT_HTTP_{resp.status_code}"
                raise GigaChatFailure("GIGACHAT_UNAVAILABLE", reason=f"http_{resp.status_code}")

            try:
                envelope = resp.json()
                choice = envelope["choices"][0]
                message = choice["message"]
            except (ValueError, KeyError, IndexError, TypeError):
                raise GigaChatFailure("GIGACHAT_INVALID_RESPONSE") from None

            self.response_model = envelope.get("model") or self.config.model
            diagnostic["stage"] = "validated"

            if tools is not None:
                out = {
                    "role": "assistant",
                    "content": message.get("content") or "",
                }
                fc = message.get("function_call")
                if isinstance(fc, dict) and fc.get("name"):
                    args = fc.get("arguments")
                    args_str = args if isinstance(args, str) else json.dumps(args or {}, ensure_ascii=False)
                    out["tool_calls"] = [{
                        "id": "call_" + uuid4().hex[:12],
                        "type": "function",
                        "function": {
                            "name": fc["name"],
                            "arguments": args_str,
                        },
                    }]
                return out

            content = (message.get("content") or "").strip()
            if schema is not None:
                cleaned = _strip_json_fences(content)
                try:
                    return schema.model_validate_json(cleaned)
                except ValidationError:
                    # Try extracting first JSON object if surrounded by extra text
                    start = cleaned.find("{")
                    end = cleaned.rfind("}")
                    if start != -1 and end > start:
                        try:
                            return schema.model_validate_json(cleaned[start:end + 1])
                        except ValidationError:
                            pass
                    diagnostic["error_code"] = "GIGACHAT_INVALID_RESPONSE"
                    raise GigaChatFailure("GIGACHAT_INVALID_RESPONSE", reason="output_schema") from None

            if not content:
                raise GigaChatFailure("GIGACHAT_INVALID_RESPONSE", reason="empty")
            return content[:32000]

    def assistant_chat(self, messages, schema, tokens):
        try:
            return self.chat(messages, schema, tokens)
        except GigaChatFailure as exc:
            if exc.reason not in ("transport", "output_schema") or self.deadline - time.monotonic() < 8:
                raise
            return self.chat(messages, schema, tokens)

    def text(self, messages, tokens=4096):
        return self.chat(messages, None, tokens)

    def tool_chat(self, messages, tools, tokens):
        return self.chat(messages, None, tokens, tools=tools)
