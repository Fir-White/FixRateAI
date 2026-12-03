import asyncio
from contextlib import closing
from datetime import date, datetime, timedelta
import json
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text

from tests.backend.test_management import config, equipment, join, managed
from tests.backend.test_runtime_integration import PREFIX, runtime

BASE = PREFIX + "/technical-instructions"


@pytest.fixture
def instruction_site(managed):
    engine, _, admin, _, ids = managed
    asset = equipment(admin, ids)
    site_zone = ZoneInfo(admin.chief.get("/api/v1/auth/session").json()["profile"]["timezone"])
    # Leave room for local midnight between fixture setup and XLSX preview/apply.
    service_day = datetime.now(site_zone).date() + timedelta(days=1)
    operation = admin.chief.post(f"{PREFIX}/equipment/{asset['equipment_id']}/service-configurations",
                                json=config(service_day))
    assert operation.status_code == 201, operation.text
    try:
        yield managed, operation.json()["operation_id"], asset["equipment_id"]
    finally:
        with engine.begin() as connection:
            for table in ("assistant_actions", "assistant_turns"):
                connection.execute(text(f"""
                    DELETE FROM {table} WHERE conversation_id IN (
                        SELECT conversation_id FROM assistant_conversations WHERE site_id=:site
                    )
                """), {"site": ids["site"]})
            connection.execute(text("DELETE FROM assistant_conversations WHERE site_id=:site"), {"site": ids["site"]})
            connection.execute(text("DELETE FROM assistant_model_preferences WHERE site_id=:site"), {"site": ids["site"]})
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


def test_general_rag_finds_words_in_guillemets_only_in_approved_instruction(instruction_site):
    from app.integration.source_revision_worker import process_pending_revisions

    (engine, app, admin, _, ids), operation, asset = instruction_site
    chief = admin.chief
    fields = dict(document_type="manual", operation_ids=[operation], equipment_id=asset)
    approved_text = "Перед осмотром сверить инвентарную бирку на стенде «Биркометр» с журналом."
    draft_text = "Непроверенные сведения: стенд «Биркометр» и «Черновикометр»."

    def create(title, content):
        response = chief.post(BASE, json=fields | dict(title=title, content=content, request_id=str(uuid4())))
        assert response.status_code == 201
        return response.json()["document_id"]

    def search(query):
        response = chief.get(PREFIX + "/rag/search", params={"q": query})
        assert response.status_code == 200
        return response.json()

    document = create("Утверждённый паспорт", approved_text)
    draft = create("Проект паспорта", draft_text)
    approved = chief.post(f"{BASE}/{document}/approve", json={"expected_revision": 1})
    assert approved.status_code == 200
    assert process_pending_revisions(app) == 1

    for query in ("биркометр", "«БИРКОМЕТР»"):
        result = search(query)
        assert result["status"] == "OK", query
        assert [(c["document_id"], c["source_ref"], c["snippet"]) for c in result["citations"]] == [
            (document, f"{BASE}/{document}/revisions/1", approved_text)
        ]
    assert search("черновикометр")["citations"] == []
    assert chief.get(f"{BASE}/{draft}/revisions/1").json()["status"] == "draft"
    with engine.connect() as db:
        assert db.execute(text("""
            SELECT
                EXISTS (SELECT 1 FROM source_revision_events WHERE site_id=:site AND entity_id=:draft),
                EXISTS (SELECT 1 FROM technical_instruction_search WHERE site_id=:site AND document_id=:draft)
        """), dict(site=ids["site"], draft=draft)).one() == (False, False)


def test_approved_instruction_publishes_to_general_rag_without_revision_rollback(instruction_site, monkeypatch):
    from app.integration.source_revision_worker import process_pending_revisions
    from ml_service.app.rag import service as rag_service
    from tests.backend.test_runtime_integration import login as demo_login

    managed_case, operation, asset = instruction_site
    engine, app, admin, login, ids = managed_case
    _, executor_email = join(managed_case)
    _, engineer_email = join(managed_case, role="engineer")
    chief = admin.chief
    queue = PREFIX + "/source/revisions"
    draft = dict(title="Закрытый учебный паспорт", document_type="manual",
                 operation_ids=[operation], equipment_id=asset)
    marker = "сапфирометр"
    texts = [f"Сапфирометр: отметка в журнале, вариант {nr}." for nr in range(1, 5)]

    def search(client, **params):
        response = client.get(PREFIX + "/rag/search", params={"q": marker, **params})
        assert response.status_code == 200
        return response.json()

    def events(status="pending"):
        with engine.connect() as db:
            rows = db.execute(text("""
                SELECT event_id,source_revision,payload FROM source_revision_events
                WHERE site_id=:site AND entity_id=:doc AND status=:status
            """), dict(site=ids["site"], doc=doc, status=status)).mappings()
            return {row["source_revision"]: dict(row) for row in rows}

    saved = chief.post(BASE, json=draft | dict(request_id=str(uuid4()), content=texts[0]))
    assert saved.status_code == 201
    doc = saved.json()["document_id"]
    path = f"{BASE}/{doc}"

    def approve(nr):
        response = chief.post(path + "/approve", json={"expected_revision": nr})
        assert response.status_code == 200 and response.json()["status"] == "approved"

    def revise(nr, **fields):
        response = chief.post(path + "/revisions", json=draft | dict(
            request_id=str(uuid4()), expected_revision=nr - 1, content=texts[nr - 1], **fields))
        assert response.status_code == 201 and response.json()["status"] == "draft"

    def assert_revision(client, nr):
        result = search(client)
        assert [(row["source_revision"], row["snippet"], row["source_ref"]) for row in result["citations"]] == [
            (f"rev-{nr}", texts[nr - 1], f"{path}/revisions/{nr}")
        ], result["status"]
        assert result["status"] == "OK"

    with closing(login(executor_email)) as executor, closing(demo_login(app, "chief_engineer")) as foreign, \
            closing(login(engineer_email)) as engineer:
        unauthorized = (executor, foreign, admin)
        baseline = [search(client) for client in unauthorized]
        queue_baseline = [client.get(queue).json() for client in (admin, chief)]
        assert not search(chief)["citations"] and not events()
        approve(1)
        approve(1)
        assert set(events()) == {1} and not search(chief)["citations"]
        assert process_pending_revisions(app) == 1
        assert_revision(chief, 1)
        assert_revision(engineer, 1)
        assert chief.get(PREFIX + "/rag/search", params={"q": marker}).headers["Cache-Control"] == "private, no-store"

        revise(2)
        assert_revision(chief, 1)
        approve(2)
        assert not search(chief)["citations"]
        revise(3)
        approve(3)
        pending = events()
        assert set(pending) == {2, 3}
        assert texts[1] not in json.dumps(pending[2]["payload"], ensure_ascii=False)
        assert [client.get(queue).json() for client in (admin, chief)] == queue_baseline
        for client in (admin, chief):
            assert client.post(f"{queue}/{pending[2]['event_id']}/published").status_code == 404
        with engine.begin() as db:
            db.execute(text("SELECT event_id FROM source_revision_events WHERE event_id=:id FOR UPDATE"),
                       dict(id=pending[2]["event_id"]))
            assert process_pending_revisions(app) == 1
            assert set(events("published")) == {1, 3}
            assert_revision(chief, 3)
        assert process_pending_revisions(app) == 1  # Actual event for revision 2 arrives after 3.
        assert process_pending_revisions(app) == 0
        assert set(events("published")) == {1, 2, 3}
        assert_revision(chief, 3)
        assert search(chief, requested_revision="rev-3")["citations"] == search(chief)["citations"]
        assert not search(chief, requested_revision="rev-2")["citations"]
        assert [search(client) for client in unauthorized] == baseline
        assert executor.get(f"{path}/revisions/3").status_code == 403
        assert foreign.get(f"{path}/revisions/3").status_code == 404

        monkeypatch.setattr(rag_service, "_GLOBAL_RAG_SERVICE", None)
        assert_revision(chief, 3)
        revise(4, effective_from="2099-12-01")
        approve(4)
        assert process_pending_revisions(app) == 1
        assert_revision(chief, 3)
        archived = chief.post(path + "/revisions/3/archive", json={"expected_revision": 4})
        assert archived.status_code == 200
        assert not search(chief)["citations"]  # Archiving must not resurrect an obsolete edition.

        long_text = "Учебная запись. " * 160 + "Результат проверен гранулометром перед осмотром."
        saved = chief.post(BASE, json=draft | dict(request_id=str(uuid4()), content=long_text))
        assert saved.status_code == 201
        path_long = f"{BASE}/{saved.json()['document_id']}"
        assert chief.post(path_long + "/approve", json={"expected_revision": 1}).status_code == 200
        assert process_pending_revisions(app) == 1
        citation = search(chief, q="гранулометра")["citations"][0]
        assert citation["source_ref"] == f"{path_long}/revisions/1"
        assert "гранулометром" in citation["snippet"] and len(citation["snippet"]) < 1810


def test_instruction_index_errors_do_not_publish_partial_data(instruction_site, monkeypatch):
    from fastapi import HTTPException
    from app.integration import source_revision_worker, technical_instructions

    (engine, app, admin, _, ids), operation, asset = instruction_site
    chief = admin.chief
    saved = chief.post(BASE, json=dict(
        title="Учебный паспорт", document_type="manual", operation_ids=[operation], equipment_id=asset,
        request_id=str(uuid4()), content="Сверить показание виброметра."))
    assert saved.status_code == 201
    doc = saved.json()["document_id"]
    path = f"{BASE}/{doc}/revisions/1"
    approve = f"{BASE}/{doc}/approve"
    enqueue = technical_instructions.enqueue_instruction
    index = source_revision_worker.index_instruction

    def enqueue_then_fail(*args):
        enqueue(*args)
        raise HTTPException(503, "TEST queue failure")

    with monkeypatch.context() as changes:
        changes.setattr(technical_instructions, "enqueue_instruction", enqueue_then_fail)
        assert chief.post(approve, json={"expected_revision": 1}).status_code == 503
    assert chief.get(path).json()["status"] == "draft"
    with engine.connect() as db:
        params = dict(site=ids["site"], doc=doc)
        assert db.scalar(text("SELECT count(*) FROM source_revision_events WHERE site_id=:site AND entity_id=:doc"),
                         params) == 0
    assert chief.post(approve, json={"expected_revision": 1}).status_code == 200

    def index_then_fail(*args):
        index(*args)
        raise ValueError("TEST index failure")

    with monkeypatch.context() as changes:
        changes.setattr(source_revision_worker, "index_instruction", index_then_fail)
        assert source_revision_worker.process_pending_revisions(app) == 0
    assert chief.get(path).json()["status"] == "approved"
    with engine.connect() as db:
        assert db.execute(text("""
            SELECT status,published_at FROM source_revision_events WHERE site_id=:site AND entity_id=:doc
        """), params).one() == ("failed", None)
        assert db.scalar(text("""
            SELECT count(*) FROM technical_instruction_search WHERE site_id=:site AND document_id=:doc
        """), params) == 0
    assert chief.get(PREFIX + "/rag/search", params={"q": "виброметра"}).json()["citations"] == []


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


def test_ai_draft_uses_confirmed_source_and_does_not_publish_suggestions(instruction_site, monkeypatch):
    (_, _, admin, _, _), operation, asset = instruction_site
    source_doc = admin.chief.post(BASE, json={
        "title": "Паспорт учебного стенда", "content": "Перед осмотром сверить инвентарную бирку.",
        "operation_ids": [operation], "equipment_id": asset, "document_type": "passport", "request_id": str(uuid4()),
    }).json()
    assert admin.chief.post(f"{BASE}/{source_doc['document_id']}/approve", json={"expected_revision": 1}).status_code == 200

    from app.assistant import service

    class Model:
        calls = 0
        response_model = "fixture-text"

        def chat(self, messages, schema, tokens):
            self.calls += 1
            context = json.loads(messages[-1]["content"])
            sources = context["approved_sources"]
            source = next(s for s in sources if s["title"] == "Паспорт учебного стенда")
            assert "сверить инвентарную бирку" in source["excerpt"]
            return schema.model_validate({"sections": [
                {"kind": "preparation", "suggestion": "Подготовить чистый журнал.", "source_ids": [source["id"]]},
                {"kind": "safety", "suggestion": "Испытать при 999 бар по ГОСТ 9999.", "source_ids": []},
            ]})

    model = Model()
    monkeypatch.setattr(service, "provider", lambda selection: model)
    command = {"operation_id": operation, "equipment_id": asset, "request_id": str(uuid4())}
    assert admin.post(BASE + "/generate", json=command).status_code == 403
    generated = admin.chief.post(BASE + "/generate", json=command)
    assert generated.status_code == 201, generated.text
    row = generated.json()
    assert row["status"] == "draft"
    content = " ".join(part["text"] for part in row["parts"])
    assert "Подготовить чистый журнал" in content
    assert "инвентарную бирку" in content
    assert "Уточнить у инженера" in content
    assert "999" not in content
    assert any("ИИ" in warning for warning in row["warnings"])
    again = admin.chief.post(BASE + "/generate", json=command)
    assert again.status_code == 200
    assert again.json()["document_id"] == row["document_id"] and model.calls == 1


@pytest.mark.parametrize(("sections", "status"), [
    ([{"kind": "safety", "suggestion": "", "source_ids": [99999]}], 502),
    ([{"kind": "safety", "suggestion": "", "source_ids": "not-an-array"}], 503),
])
def test_ai_draft_rejects_unverifiable_model_data(instruction_site, monkeypatch, sections, status):
    from app.assistant import service
    (_, _, admin, _, _), operation, asset = instruction_site

    class Model:
        def chat(self, *_):
            return {"sections": sections}

    monkeypatch.setattr(service, "provider", lambda _: Model())
    result = admin.chief.post(BASE + "/generate", json={
        "operation_id": operation, "equipment_id": asset, "request_id": str(uuid4()),
    })
    assert result.status_code == status, result.text
    assert admin.chief.get(BASE, params={"operation_id": operation}).json()["items"] == []


@pytest.mark.parametrize("changed", ["", "equipment", "model"], ids=["confirm_once", "stale", "provider_changed"])
def test_v4_instruction_generation_requires_confirmation_and_saves_one_draft(instruction_site, monkeypatch, changed):
    from dataclasses import replace
    from app.assistant import service
    from tests.backend.test_assistant import thread, confirm
    from tests.backend.test_assistant_tool_agent import send

    (engine, app, admin, _, ids), operation, asset = instruction_site
    monkeypatch.setitem(app.state._state, "settings", replace(app.state.settings, assistant_agent_version="v4"))

    class Agent:
        def tool_chat(self, messages, tools, tokens):
            if messages[-1]["role"] == "tool":
                return {"content": "Проверьте отдельное предложение."}
            return {"tool_calls": [{"function": {"name": "propose_instruction_draft", "arguments": {
                "operation_id": operation, "equipment_id": asset,
            }}}]}

    class Generator:
        calls = 0

        def chat(self, *_):
            self.calls += 1
            return {"sections": [{"kind": "reporting", "suggestion": "Подготовить запись.", "source_ids": []}]}

    generator = Generator()
    monkeypatch.setattr(app.state, "assistant_provider_factory", Agent, raising=False)
    monkeypatch.setattr(service, "provider", lambda _: generator)
    chief = admin.chief
    chat = thread(chief)
    result = send(chief, chat, "Подготовь черновик технологической инструкции для этого оборудования.")
    card, = result["actions"]
    assert card["tool_name"] == "instruction_generate" and card["status"] == "proposed"
    assert card["before_snapshot"]["preview"]["operation_id"] == operation
    assert chief.get(BASE, params={"operation_id": operation}).json()["items"] == []
    assert generator.calls == 0
    assert confirm(admin, card).status_code == 404
    if changed == "equipment":
        with engine.begin() as connection:
            connection.execute(text("""
                UPDATE equipment SET revision=revision+1 WHERE site_id=:site AND equipment_id=:asset
            """), {"site": ids["site"], "asset": asset})
    elif changed == "model":
        with engine.begin() as connection:
            connection.execute(text("""
                INSERT INTO assistant_model_preferences(user_id,site_id,role,provider,model,is_alias)
                VALUES (:user,:site,'chief_engineer','aitunnel','auto',true)
            """), {"site": ids["site"], "user": ids["chief"]})
    if changed:
        assert confirm(chief, card).status_code == 409
        assert generator.calls == 0
        assert chief.get(BASE, params={"operation_id": operation}).json()["items"] == []
        return
    for _ in range(2):
        executed = confirm(chief, card)
        assert executed.status_code == 200, executed.text
        assert executed.json()["status"] == "succeeded"
        assert executed.json()["result"]["verification"]["status"] == "confirmed"
    row, = chief.get(BASE, params={"operation_id": operation}).json()["items"]
    assert row["status"] == "draft" and row["equipment_id"] == asset
    assert generator.calls == 1


def test_generation_rechecks_membership_after_model_returns(instruction_site, monkeypatch):
    from app.assistant import service
    (engine, _, admin, login, ids), operation, asset = instruction_site
    chief_email = f"chief-{ids['marker']}@example.test"

    class Generator:
        def chat(self, *_):
            with engine.begin() as connection:
                connection.execute(text("""
                    UPDATE site_memberships SET role='engineer' WHERE site_id=:site AND user_id=:user
                """), {"site": ids["site"], "user": ids["chief"]})
            return {"sections": [{"kind": "reporting", "suggestion": "Подготовить запись.", "source_ids": []}]}

    monkeypatch.setattr(service, "provider", lambda _: Generator())
    result = admin.chief.post(BASE + "/generate", json={
        "operation_id": operation, "equipment_id": asset, "request_id": str(uuid4()),
    })
    assert result.status_code == 403, result.text
    with closing(login(chief_email)) as engineer:
        assert engineer.get(BASE, params={"operation_id": operation}).json()["items"] == []


def test_generation_does_not_write_after_logout(instruction_site, monkeypatch):
    from fastapi.testclient import TestClient
    from app.assistant import service
    (_, app, admin, login, ids), operation, asset = instruction_site
    chief = admin.chief

    class Generator:
        def chat(self, *_):
            with closing(TestClient(app, cookies=dict(chief.cookies), headers={"X-CSRF-Token": chief.headers["X-CSRF-Token"]})) as client:
                assert client.post("/api/v1/auth/logout").status_code < 300
            return {"sections": [{"kind": "reporting", "suggestion": "Подготовить запись.", "source_ids": []}]}

    monkeypatch.setattr(service, "provider", lambda _: Generator())
    result = chief.post(BASE + "/generate", json={
        "operation_id": operation, "equipment_id": asset, "request_id": str(uuid4()),
    })
    assert result.status_code == 401, result.text
    with closing(login(f"chief-{ids['marker']}@example.test")) as reopened:
        assert reopened.get(BASE, params={"operation_id": operation}).json()["items"] == []


def test_unclassified_source_cannot_fill_critical_section(instruction_site, monkeypatch):
    from app.assistant import service
    (_, _, admin, _, _), operation, asset = instruction_site
    draft = admin.chief.post(BASE, json={
        "title": "Журнал записей", "content": "Записывать название участка в журнал.",
        "operation_ids": [operation], "equipment_id": asset, "document_type": "other", "request_id": str(uuid4()),
    }).json()
    assert admin.chief.post(f"{BASE}/{draft['document_id']}/approve", json={"expected_revision": 1}).status_code == 200

    class Generator:
        def chat(self, messages, *_):
            sources = json.loads(messages[-1]["content"])["approved_sources"]
            source_id = next(source["id"] for source in sources if source["title"] == "Журнал записей")
            return {"sections": [{"kind": "safety", "suggestion": "", "source_ids": [source_id]}]}

    monkeypatch.setattr(service, "provider", lambda _: Generator())
    result = admin.chief.post(BASE + "/generate", json={
        "operation_id": operation, "equipment_id": asset, "request_id": str(uuid4()),
    })
    assert result.status_code == 201, result.text
    saved = result.json()
    section = next(p for p in saved["parts"] if p["section"] == "Безопасность, квалификация и допуски")
    assert "нет подтверждённых сведений" in section["text"]
    assert "Записывать" not in section["text"]
    assert admin.chief.post(f"{BASE}/{saved['document_id']}/approve", json={"expected_revision": 1}).status_code == 422


def test_v4_confirmation_recovers_saved_instruction_after_lost_receipt(instruction_site, monkeypatch):
    from dataclasses import replace
    from fastapi import HTTPException
    from app.assistant import service
    from tests.backend.test_assistant import thread, confirm
    from tests.backend.test_assistant_tool_agent import send

    (_, app, admin, _, _), operation, asset = instruction_site
    monkeypatch.setitem(app.state._state, "settings", replace(app.state.settings, assistant_agent_version="v4"))

    class Agent:
        def tool_chat(self, messages, tools, tokens):
            return {"tool_calls": [{"function": {"name": "propose_instruction_draft", "arguments": {
                "operation_id": operation, "equipment_id": asset,
            }}}]}

    class Generator:
        calls = 0

        def chat(self, *_):
            self.calls += 1
            return {"sections": [{"kind": "reporting", "suggestion": "Подготовить запись.", "source_ids": []}]}

    generator = Generator()
    monkeypatch.setattr(app.state, "assistant_provider_factory", Agent, raising=False)
    monkeypatch.setattr(service, "provider", lambda _: generator)
    invoke = service.invoke

    async def drop_receipt(app, tool, args, headers):
        result = await invoke(app, tool, args, headers)
        if tool.name == "instruction_generate":
            raise HTTPException(502, "Ответ после записи потерян")
        return result

    monkeypatch.setattr(service, "invoke", drop_receipt)
    chief = admin.chief
    card, = send(chief, thread(chief), "Подготовь черновик инструкции с ИИ.")["actions"]
    first = confirm(chief, card)
    assert first.status_code == 200 and first.json()["status"] == "uncertain"
    record, = chief.get(BASE, params={"operation_id": operation}).json()["items"]
    replay = confirm(chief, card)
    assert replay.status_code == 200 and replay.json()["status"] == "succeeded"
    assert replay.json()["result"]["data"]["document_id"] == record["document_id"]
    assert replay.json()["result"]["verification"]["status"] == "confirmed"
    assert generator.calls == 1
