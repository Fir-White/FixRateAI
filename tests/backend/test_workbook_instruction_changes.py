"""Contract for editing an instruction through an immutable XLSX version."""
import json
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.catalog_excel import read_workbook, write_workbook
from tests.backend.test_technical_instructions import BASE, PREFIX, instruction_site, managed, runtime


SHEET = "Правка инструкции"
HEADERS = ("Операция UUID", "Инструкция UUID", "Ревизия", "Название", "Текст", "Версия операции")


@pytest.fixture
def workbook_instruction_case(instruction_site):
    (engine, _, admin, _, ids), operation, asset = instruction_site
    try:
        yield admin, operation, asset
    finally:
        with engine.begin() as connection:
            for table in ("source_workbook_versions", "source_workbooks"):
                connection.execute(text(f"DELETE FROM {table} WHERE site_id=:site"), {"site": ids["site"]})


def test_xlsx_diff_creates_one_draft_and_preserves_approved_original(workbook_instruction_case):
    admin, operation, asset = workbook_instruction_case
    chief = admin.chief
    original = "# Осмотр\n\nСверить старую маркировку.".encode()
    uploaded = chief.post(BASE + "/upload", data={"metadata": json.dumps({
        "title": "Исходная инструкция", "operation_ids": [operation], "equipment_id": asset,
        "document_type": "procedure", "request_id": str(uuid4()),
    })}, files={"file": ("marked.txt", original, "text/plain")})
    assert uploaded.status_code == 201, uploaded.text
    document = uploaded.json()["document_id"]
    endpoint = f"{BASE}/{document}"
    assert chief.post(endpoint + "/approve", json={"expected_revision": 1}).status_code == 200

    exported = chief.get(endpoint + "/revisions/1/xlsx", params={"operation_id": operation})
    assert exported.status_code == 200, exported.text
    rows = read_workbook(exported.content)[SHEET]
    assert tuple(rows[0][1][column]["value"] for column in "ABCDEF") == HEADERS
    assert tuple(rows[1][1][column]["value"] for column in "ABCD") == (
        operation, document, "1", "Исходная инструкция",
    )
    assert "Сверить старую маркировку." in rows[1][1]["E"]["value"]

    updated = write_workbook({SHEET: [HEADERS, [operation, document, "1", "Новая инструкция",
                                              "## Осмотр\n\nСверить новую маркировку.", rows[1][1]["F"]["value"]]]})
    book = chief.post(PREFIX + "/workbooks", files={"file": (
        "instructions.xlsx", updated, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )})
    assert book.status_code == 201, book.text
    book_info = book.json()
    changes = f"{PREFIX}/workbooks/{book_info['book_id']}/versions/{book_info['version']}/instruction-changes"
    command = {"reason": "Уточнить формулировку инструкции"}
    assert admin.get(endpoint + "/revisions/1/xlsx", params={"operation_id": operation}).status_code == 403
    assert admin.post(changes + "/preview", json=command).status_code == 403
    checked = chief.post(changes + "/preview", json=command)
    assert checked.status_code == 200, checked.text
    preview = checked.json()
    assert preview["expected_revision"] == 1
    assert preview["changes"]["title"] == {"before": "Исходная инструкция", "after": "Новая инструкция"}
    assert "Сверить новую маркировку." in preview["changes"]["content"]["after"]
    before = chief.get(endpoint + "/revisions").json()["items"]
    assert [(row["revision"], row["status"]) for row in before] == [(1, "approved")]

    apply = dict(command, preview_digest=preview["preview_digest"], request_id=str(uuid4()))
    for _ in range(2):
        saved = chief.post(changes + "/apply", json=apply)
        assert saved.status_code == 200, saved.text
        assert saved.json()["document_id"] == document and saved.json()["revision"] == 2
        assert saved.json()["status"] == "draft"
    history = chief.get(endpoint + "/revisions").json()["items"]
    assert [(row["revision"], row["status"]) for row in history] == [(2, "draft"), (1, "approved")]
    assert chief.get(endpoint + "/revisions/2/original").content == original
    assert chief.post(changes + "/apply", json=dict(apply, reason="Иная причина")).status_code == 409
    assert chief.post(changes + "/preview", json=command).status_code == 409


@pytest.mark.parametrize("changed", ["operation", "document", "book"])
def test_reviewed_xlsx_cannot_overwrite_newer_state(workbook_instruction_case, instruction_site, changed):
    (engine, _, _, _, ids), _, _ = instruction_site
    admin, operation, asset = workbook_instruction_case
    chief = admin.chief
    original = {"title": "Исходная инструкция", "operation_ids": [operation], "equipment_id": asset,
                "document_type": "procedure", "content": "Старый текст."}
    created = chief.post(BASE, json=dict(original, request_id=str(uuid4())))
    assert created.status_code == 201, created.text
    document = created.json()["document_id"]
    endpoint = f"{BASE}/{document}"
    exported = chief.get(endpoint + "/revisions/1/xlsx", params={"operation_id": operation})
    assert exported.status_code == 200
    token = read_workbook(exported.content)[SHEET][1][1]["F"]["value"]

    def upload_payload(title):
        return {"file": ("instruction.xlsx", write_workbook({
            SHEET: [HEADERS, [operation, document, 1, title, "Правка из Excel.", token]],
        }), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}

    book = chief.post(PREFIX + "/workbooks", files=upload_payload("Версия Excel"))
    assert book.status_code == 201, book.text
    book_path = f"{PREFIX}/workbooks/{book.json()['book_id']}"
    changes = book_path + "/versions/1/instruction-changes"
    command = {"reason": "Уточнить формулировку"}
    result = chief.post(changes + "/preview", json=command)
    assert result.status_code == 200, result.text
    if changed == "operation":
        with engine.begin() as connection:
            connection.execute(text("""
                UPDATE operation_templates SET description='Более свежее описание'
                WHERE site_id=:site AND operation_template_id=:operation
            """), {"site": ids["site"], "operation": operation})
    elif changed == "document":
        saved = chief.post(endpoint + "/revisions", json=dict(
            original, title="Свежая правка инженера", expected_revision=1, request_id=str(uuid4()),
        ))
        assert saved.status_code == 201, saved.text
    else:
        newer = chief.post(book_path + "/versions/from-file", files=upload_payload("Более новая книга"), data={
            "expected_version": "1", "idempotency_key": str(uuid4()),
        })
        assert newer.status_code == 201, newer.text
    assert chief.post(changes + "/preview", json=command).status_code == 409
    apply = dict(command, preview_digest=result.json()["preview_digest"], request_id=str(uuid4()))
    rejected = chief.post(changes + "/apply", json=apply)
    assert rejected.status_code == 409, rejected.text
    rows = chief.get(endpoint + "/revisions").json()["items"]
    assert [row["title"] for row in rows] == (
        ["Свежая правка инженера", "Исходная инструкция"] if changed == "document" else ["Исходная инструкция"]
    )


def test_v4_workbook_instruction_requires_confirmation(workbook_instruction_case, instruction_site, monkeypatch):
    from dataclasses import replace
    from tests.backend.test_assistant import confirm, thread
    from tests.backend.test_assistant_tool_agent import send

    (_, app, _, _, _), _, _ = instruction_site
    admin, operation, asset = workbook_instruction_case
    chief = admin.chief
    response = chief.post(BASE, json={
        "title": "Исходная инструкция", "operation_ids": [operation], "equipment_id": asset,
        "document_type": "procedure", "content": "Открыть журнал.", "request_id": str(uuid4()),
    })
    assert response.status_code == 201, response.text
    document = response.json()["document_id"]
    endpoint = f"{BASE}/{document}"
    exported = chief.get(endpoint + "/revisions/1/xlsx", params={"operation_id": operation})
    token = read_workbook(exported.content)[SHEET][1][1]["F"]["value"]
    content = write_workbook({SHEET: [HEADERS, [operation, document, 1, "Правка учебного XLSX", "Заполнить журнал.", token]]})
    response = chief.post(PREFIX + "/workbooks", files={"file": (
        "draft.xlsx", content, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )})
    assert response.status_code == 201, response.text
    book = response.json()

    class Agent:
        def tool_chat(self, messages, tools, tokens):
            if messages[-1]["role"] == "tool":
                return {"content": "Проверьте правку."}
            return {"tool_calls": [{"function": {"name": "propose_workbook_instruction", "arguments": {
                "book_id": book["book_id"], "version": book["version"], "reason": "Уточнить описание",
            }}}]}

    monkeypatch.setitem(app.state._state, "settings", replace(app.state.settings, assistant_agent_version="v4"))
    monkeypatch.setattr(app.state, "assistant_provider_factory", Agent, raising=False)
    result = send(chief, thread(chief), "Подготовь правку инструкции из этой книги.")
    card, = result["actions"]
    assert card["tool_name"] == "workbook_instruction_apply"
    assert card["before_snapshot"]["preview"]["changes"]["content"]["after"] == "Заполнить журнал."
    assert [r["revision"] for r in chief.get(endpoint + "/revisions").json()["items"]] == [1]
    assert confirm(admin, card).status_code == 404
    for _ in range(2):
        updated = confirm(chief, card)
        assert updated.status_code == 200, updated.text
        assert updated.json()["result"]["verification"]["status"] == "confirmed"
    assert [r["revision"] for r in chief.get(endpoint + "/revisions").json()["items"]] == [2, 1]
