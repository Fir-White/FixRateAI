import asyncio
from contextlib import closing
from datetime import date
import json
from uuid import uuid4

import pytest
from sqlalchemy import text

from tests.backend.test_management import config, equipment, join, managed
from tests.backend.test_runtime_integration import PREFIX, runtime

BASE = PREFIX + "/technical-instructions"


@pytest.fixture
def instruction_site(managed):
    engine, _, admin, _, ids = managed
    asset = equipment(admin, ids)
    operation = admin.chief.post(f"{PREFIX}/equipment/{asset['equipment_id']}/service-configurations",
                               json=config(date.today()))
    assert operation.status_code == 201, operation.text
    try:
        yield managed, operation.json()["operation_id"], asset["equipment_id"]
    finally:
        with engine.begin() as connection:
            for table in ("technical_instruction_operations", "technical_instruction_revisions",
                          "technical_instruction_documents"):
                if connection.scalar(text("SELECT to_regclass(:table)"), {"table": table}):
                    connection.execute(text(f"DELETE FROM {table} WHERE site_id=:site"), {"site": ids["site"]})


def test_chief_can_preserve_original_edit_and_approve_an_instruction(instruction_site):
    (_, _, admin, _, _), operation, asset = instruction_site
    doc_text = "# Контроль\n\nЗаписать замечание.".encode()
    data = {
        "operation_ids": [operation],
        "equipment_id": asset,
        "document_type": "procedure",
        "request_id": str(uuid4()),
    }
    upload = dict(data={"metadata": json.dumps(data)}, files={"file": ("inspection.txt", doc_text, "text/plain")})
    assert admin.post(BASE + "/upload", **upload).status_code == 403
    created = admin.chief.post(BASE + "/upload", **upload)
    assert created.status_code == 201, created.text
    document = created.json()
    assert document["status"] == "draft"
    assert document["title"] == "Контроль"
    assert document["parts"] == [{"text": "Записать замечание.", "section": "Контроль", "page": None}]
    assert admin.chief.post(BASE + "/upload", **upload).json()["document_id"] == document["document_id"]
    endpoint = f"{BASE}/{document['document_id']}"

    original = admin.chief.get(f"{endpoint}/revisions/1/original")
    assert original.content == doc_text
    assert "attachment" in original.headers["Content-Disposition"]

    revise = dict(data, expected_revision=1, request_id=str(uuid4()), title="Сверка маркировки",
                  content="Сверить маркировку корпуса со спецификацией.")
    updated = admin.chief.post(endpoint + "/revisions", json=revise)
    assert updated.status_code == 201, updated.text
    assert updated.json()["revision"] == 2
    assert admin.chief.post(endpoint + "/revisions", json=revise).json()["revision"] == 2
    assert admin.chief.post(endpoint + "/revisions", json=dict(revise, request_id=str(uuid4()))).status_code == 409
    assert admin.chief.post(endpoint + "/approve", json={"expected_revision": 1}).status_code == 409
    assert admin.chief.post(endpoint + "/approve", json={"expected_revision": 2}).status_code == 200
    assert admin.chief.post(endpoint + "/approve", json={"expected_revision": 2}).json()["status"] == "approved"
    assert admin.chief.get(f"{endpoint}/revisions/1").json()["title"] == "Контроль"
    assert admin.chief.get(f"{endpoint}/revisions/2/original").content == doc_text
    history = admin.chief.get(endpoint + "/revisions")
    assert history.status_code == 200, history.text
    assert [(row["revision"], row["status"]) for row in history.json()["items"]] == [(2, "approved"), (1, "draft")]
    assert admin.chief.post(endpoint + "/revisions/1/archive", json={"expected_revision": 1}).status_code == 409
    assert admin.chief.post(endpoint + "/revisions/1/archive", json={"expected_revision": 2}).json()["status"] == "archived"
    matching = admin.chief.get(BASE, params={"operation_id": operation})
    assert matching.status_code == 200 and matching.json()["items"][0]["revision"] == 2


def test_failed_extraction_does_not_drop_original_or_allow_approval(instruction_site):
    (_, _, admin, _, _), operation, _ = instruction_site
    data = {"operation_ids": [operation], "document_type": "manual", "request_id": str(uuid4())}
    content = b"\xffnot UTF-8"
    result = admin.chief.post(BASE + "/upload", data={"metadata": json.dumps(data)},
                              files={"file": ("procedure.txt", content, "text/plain")})
    assert result.status_code == 201, result.text
    row = result.json()
    endpoint = f"{BASE}/{row['document_id']}"
    assert row["status"] == "draft" and row["extraction_error"]
    assert admin.chief.get(f"{endpoint}/revisions/1/original").content == content
    assert admin.chief.post(endpoint + "/approve", json={"expected_revision": 1}).status_code == 422


def test_technical_instructions_privacy_and_operation_binding(instruction_site):
    managed_case, operation, _ = instruction_site
    _, _, admin, login, _ = managed_case
    request = {"operation_ids": [str(uuid4())], "title": "Проверка", "content": "Осмотреть корпус.",
               "document_type": "procedure", "request_id": str(uuid4())}
    assert admin.chief.post(BASE, json=request).status_code == 404
    saved = admin.chief.post(BASE, json=dict(request, operation_ids=[operation]))
    assert saved.status_code == 201, saved.text
    endpoint = f"{BASE}/{saved.json()['document_id']}/revisions/1"
    _, address = join(managed_case)
    with closing(login(address)) as executor:
        assert executor.get(endpoint).status_code == 403
        assert executor.post(BASE, json=request).status_code == 403


def test_work_order_search_uses_approved_revision_and_freezes_it_at_start(instruction_site):
    managed_case, operation, asset = instruction_site
    engine, app, admin, login, ids = managed_case
    worker, address = join(managed_case)
    _, outsider = join(managed_case)

    def assigned_order():
        order = uuid4()
        with engine.begin() as conn:
            rule = conn.scalar(text("SELECT maintenance_rule_id FROM maintenance_rules WHERE operation_template_id=:op"), {"op": operation})
            check = conn.scalar(text("SELECT checklist_template_id FROM checklist_templates WHERE operation_template_id=:op"), {"op": operation})
            snapshot = {"title": "Контроль", "checklist": [
                {"id": str(check), "text": "Осмотр", "answerKind": "boolean", "required": True, "photoRequired": False}
            ]}
            params = dict(ids, order=order, rule=rule, asset=asset, worker=worker, snapshot=json.dumps(snapshot))
            conn.execute(text("""
                INSERT INTO work_orders(work_order_id,site_id,system_id,maintenance_rule_id,origin,status,
                    required_people_snapshot,norm_hours_snapshot,operation_snapshot)
                VALUES (:order,:site,:system,:rule,'manual','assigned',1,1,CAST(:snapshot AS jsonb))
            """), params)
            conn.execute(text("""
                INSERT INTO work_order_equipment(site_id,system_id,work_order_id,equipment_id)
                VALUES (:site,:system,:order,:asset)
            """), params)
            conn.execute(text("""
                INSERT INTO work_assignments(site_id,work_order_id,user_id,assigned_by)
                VALUES (:site,:order,:worker,:chief)
            """), params)
        return str(order)

    task, upcoming = assigned_order(), assigned_order()
    draft = {"title": "Проверка корпуса", "operation_ids": [operation], "equipment_id": asset,
             "content": "Маркер A-47: записать результат осмотра.", "request_id": str(uuid4()),
             "document_type": "procedure"}
    saved = admin.chief.post(BASE, json=draft)
    assert saved.status_code == 201, saved.text
    identity = saved.json()["document_id"]
    endpoint = BASE + "/" + identity
    run = PREFIX + "/rag/search"
    with closing(login(address)) as executor, closing(login(outsider)) as other:
        args = {"q": "A-47", "task_id": task}
        assert other.get(run, params=args).status_code == 404
        assert executor.get(run, params=args).json()["status"] == "DOCUMENT_NOT_FOUND"
        assert admin.chief.post(endpoint + "/approve", json={"expected_revision": 1}).status_code == 200
        first = executor.get(run, params=args).json()["citations"]
        assert first[0]["source_revision"] == "1" and "A-47" in first[0]["snippet"]
        start = executor.post(f"{PREFIX}/tasks/{task}/start", json={"expected_revision": 1})
        assert start.status_code == 200, start.text
        assert admin.chief.post(endpoint + "/revisions", json=dict(
            draft, expected_revision=1, content="Маркер B-13: записать результат осмотра.", request_id=str(uuid4()),
        )).status_code == 201
        assert admin.chief.post(endpoint + "/approve", json={"expected_revision": 2}).status_code == 200
        frozen = executor.get(run, params=args).json()["citations"]
        assert frozen[0]["source_revision"] == "1" and "B-13" not in frozen[0]["snippet"]
        current = executor.get(run, params={"q": "B-13", "task_id": upcoming}).json()["citations"]
        assert current[0]["source_revision"] == "2"
        manual = executor.get(f"{PREFIX}/tasks/{task}/instructions/{identity}")
        assert manual.status_code == 200, manual.text
        assert manual.json()["revision"] == 1

        from app.assistant.tool_agent_tools import ToolSession
        from app.security.sessions import Principal
        profile = executor.get("/api/v1/auth/session").json()["profile"]
        principal = Principal(worker, ids["site"], "executor", "Test worker", address, "Test site", profile["timezone"])
        headers = {"cookie": "; ".join(f"{key}={value}" for key, value in executor.cookies.items())}
        tools = ToolSession(app, principal, {"subject_task_id": task}, uuid4(), headers, [], local_date=date.today())
        answer = asyncio.run(tools.dispatch("search_work_order_instructions", {"query": "A-47"}))
        assert answer["citations"][0]["source_revision"] == "1"
        assert admin.chief.post(endpoint + "/revisions/2/archive", json={"expected_revision": 2}).status_code == 200
        assert executor.get(run, params={"q": "A-47", "task_id": upcoming}).json()["status"] == "DOCUMENT_NOT_FOUND"
        assert executor.get(f"{PREFIX}/tasks/{task}/instructions/{identity}").json()["revision"] == 1
