"""Replay a saved real GigaChat schedule reply without any network call.

The saved reply is local/private evidence and is supplied through an env file:
{"payload_sha256": "...", "reply": {...}, "technical": ["1:A1", ...], "model": "..."}.
The production GigaChat adapter performs its normal payload fingerprint and
checkpoint lookup; the mock HTTP transport fails if any request is attempted.
"""
import json
import os
from hashlib import sha256
from pathlib import Path
from threading import Event
from time import monotonic

import httpx
import pytest


def _reply_file():
    value = os.environ.get("FIXRATE_REAL_GIGACHAT_REPLAY")
    if not value or not Path(value).is_file():
        pytest.skip("Saved real GigaChat reply is not provided locally")
    return json.loads(Path(value).read_text(encoding="utf-8-sig"))


def _customer_book(fragment):
    root = os.environ.get("FIXRATE_CUSTOMER_XLSX_DIR")
    if not root or not Path(root).is_dir():
        pytest.skip("Customer workbook directory is not configured")
    key = "".join(fragment.split()).lower()
    matches = [path for path in Path(root).iterdir()
               if "".join(path.name.split()).lower().startswith(key) and path.name.lower().endswith(".xlsx")]
    if not matches:
        pytest.skip("Customer workbook for replay is missing")
    return matches[0]


def test_saved_real_gigachat_schedule_reply_replays(monkeypatch):
    from app.config import RuntimeSettings
    from app.document_analysis.extract import extract
    from app.document_analysis.source_calendar import source_calendar
    from app.document_analysis.engineering import interpret_document
    from app.document_analysis.gigachat import GigaChat, DocumentBudget

    saved = _reply_file()
    model = saved.get("model") or "GigaChat-3-Ultra"
    monkeypatch.setenv("GIGACHAT_CREDENTIALS", "fixture-only")
    monkeypatch.setenv("GIGACHAT_MODEL", model)
    monkeypatch.setenv("FIXRATE_LLM_LOCAL_ONLY", "0")
    monkeypatch.setenv("DOCUMENT_AI_PROVIDER", "gigachat")
    settings = RuntimeSettings.from_environment().document_ai
    book = _customer_book("График для проверки 12.12.26")
    data = book.read_bytes()
    checksum = sha256(data).hexdigest()
    document = extract(data, expected_sha256=checksum)
    plan = source_calendar(data, checksum, training_site=True, timezone="Asia/Yekaterinburg")
    lookups = []

    def no_network(_request):
        raise AssertionError("Replay must not perform network requests")

    def checkpoint(key, value=None):
        if value is not None:
            return None
        lookups.append(key)
        if key == saved["payload_sha256"]:
            return saved["reply"]
        return None

    provider = GigaChat(settings, transport=httpx.MockTransport(no_network))
    provider.checkpoint = checkpoint
    result = interpret_document(document, provider, release=set(saved["technical"]),
                                budget=DocumentBudget(settings), cancel=Event(),
                                deadline=monotonic() + 60, progress=lambda _: None, calendar=plan)
    assert lookups and lookups[0] == saved["payload_sha256"]
    assert len(saved["technical"]) == 1167
    assert provider.reused_blocks >= 1
    assert result["blocks_finished"] == result["blocks_total"]
    assert result["engineering"]["categories"]
    assert result["engineering"]["points"]
    assert result["engineering"]["context_cells"] == len(saved["technical"])
