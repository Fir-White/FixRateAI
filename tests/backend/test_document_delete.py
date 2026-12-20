"""Permanent deletion of an uploaded Excel document with full DB cleanup."""
from contextlib import closing
from io import BytesIO
import os
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.integration.document_worker import claim, process
from tests.backend.test_document_analysis_api import BASE
from tests.backend.test_document_calendar import calendar_book
from tests.backend.test_document_registration import registration
from tests.backend.test_draft_plans import worker
from tests.backend.test_management import join, managed
from tests.backend.test_runtime_integration import PREFIX, runtime
from tests.backend.test_workbooks import workbook_site


def _upload_book(register, book, filename="Удаляемый документ.xlsx"):
    stream = BytesIO()
    book.save(stream)
    (item,) = register(uuid4(), [(filename, stream.getvalue())])
    return item


def _counts(engine, site, book, analyses):
    tables = {
        "books": "SELECT count(*) FROM source_workbooks WHERE site_id=:site AND book_id=:book",
        "versions": "SELECT count(*) FROM source_workbook_versions WHERE site_id=:site AND book_id=:book",
        "analyses": "SELECT count(*) FROM workbook_analysis_runs WHERE site_id=:site AND analysis_id=ANY(CAST(:analyses AS uuid[]))",
        "blocks": "SELECT count(*) FROM workbook_analysis_blocks WHERE site_id=:site AND analysis_id=ANY(CAST(:analyses AS uuid[]))",
        "plans": "SELECT count(*) FROM training_plan_versions WHERE site_id=:site AND analysis_id=ANY(CAST(:analyses AS uuid[]))",
        "calendars": "SELECT count(*) FROM site_source_calendars WHERE site_id=:site AND analysis_id=ANY(CAST(:analyses AS uuid[]))",
        "operations": "SELECT count(*) FROM site_source_operations WHERE site_id=:site AND analysis_id=ANY(CAST(:analyses AS uuid[]))",
        "clarifications": "SELECT count(*) FROM document_clarifications WHERE site_id=:site AND analysis_id=ANY(CAST(:analyses AS uuid[]))",
        "clarification_events": "SELECT count(*) FROM document_clarification_events WHERE site_id=:site AND analysis_id=ANY(CAST(:analyses AS uuid[]))",
        "rules": "SELECT count(*) FROM maintenance_rules WHERE site_id=:site AND schedule_parameters->>'analysis_id'=ANY(CAST(:texts AS text[]))",
        "documents": "SELECT count(*) FROM regulation_documents WHERE site_id=:site AND external_reference=ANY(CAST(:refs AS text[]))",
        "editions": "SELECT count(*) FROM regulation_editions WHERE site_id=:site AND regulation_document_id IN (SELECT regulation_document_id FROM regulation_documents WHERE site_id=:site AND external_reference=ANY(CAST(:refs AS text[])))",
        "orders": "SELECT count(*) FROM work_orders WHERE site_id=:site AND operation_snapshot->>'analysis_id'=ANY(CAST(:texts AS text[]))",
        "assignments": "SELECT count(*) FROM work_assignments WHERE site_id=:site AND work_order_id IN (SELECT work_order_id FROM work_orders WHERE site_id=:site AND operation_snapshot->>'analysis_id'=ANY(CAST(:texts AS text[])))",
        "templates": "SELECT count(*) FROM operation_templates WHERE site_id=:site AND operation_template_id IN (SELECT operation_template_id FROM site_source_operations WHERE site_id=:site AND analysis_id=ANY(CAST(:analyses AS uuid[])) AND operation_template_id IS NOT NULL)",
        "systems": "SELECT count(*) FROM engineering_systems WHERE site_id=:site AND system_id IN (SELECT system_id FROM site_source_operations WHERE site_id=:site AND analysis_id=ANY(CAST(:analyses AS uuid[])) AND system_id IS NOT NULL)",
    }
    texts = [str(value) for value in analyses]
    refs = [f"document-analysis:{value}" for value in texts]
    params = dict(site=site, book=book, analyses=analyses, texts=texts, refs=refs)
    with engine.connect() as conn:
        return {name: conn.scalar(text(sql), params) for name, sql in tables.items()}


@pytest.mark.parametrize("managed", [True], indirect=True)
def test_permanent_delete_cleans_database_and_requires_chief_engineer_password(registration, workbook_site, managed):
    register, engine, admin, ids = registration
    chief = admin.chief
    password = os.environ["FIXRATE_TEST_PASSWORD"]
    with engine.connect() as conn:
        existing_systems = set(conn.scalars(text("SELECT system_id FROM engineering_systems WHERE site_id=:site"), ids))
    people = [worker(workbook_site, f"Delete worker {index}") for index in range(3)]
    with engine.begin() as conn:
        for slot, user in enumerate(people, 1):
            conn.execute(text("INSERT INTO training_site_workers(site_id,slot,user_id) VALUES (:site,:slot,:user)"),
                         dict(site=ids["site"], slot=slot, user=user))
    item = _upload_book(register, calendar_book())
    assert process(engine, claim(engine, site_id=ids["site"]), workbook_site[1].state.models)
    analysis_id = item["analysis_id"]
    book_id = item["book_id"]
    path = BASE + "/" + analysis_id
    api = path + "/training-plan"
    roster = chief.get(api).json()["roster_key"]
    assert roster
    stale_token = None
    for revision, action in enumerate(["calculate", "approve", "release", "assign"]):
        command = dict(action=action, expected_revision=revision, request_id=str(uuid4()))
        if action == "assign":
            command["roster_key"] = roster
        response = chief.post(api, json=command)
        assert response.status_code == 200, response.text
        if action == "calculate":
            stale_token = chief.get(path).json()["delete_token"]
    before = _counts(engine, ids["site"], book_id, [analysis_id])
    assert before["analyses"] == 1 and before["plans"] >= 1
    assert before["orders"] == 3 and before["assignments"] == 3
    assert before["templates"] >= 1 and before["systems"] == 1 and before["rules"] >= 1
    current = chief.get(path).json()
    assert current["deletable"] is True and current["revision"] > 1
    assert stale_token and stale_token != current["delete_token"]

    url = path + "/delete"
    key = str(uuid4())
    def command(**overrides):
        return dict(dict(request_id=key, expected_revision=current["revision"], acknowledge_permanent=True,
                         password=password, delete_token=current["delete_token"]), **overrides)
    assert admin.post(url, json=command()).status_code == 403
    _, engineer_email = join(managed, "engineer")
    with closing(workbook_site[3](engineer_email)) as engineer:
        assert engineer.post(url, json=command()).status_code == 403
    missing_ack = command()
    missing_ack.pop("acknowledge_permanent")
    assert chief.post(url, json=missing_ack).status_code == 422
    assert chief.post(url, json=command(password="wrong-password")).status_code == 403
    assert chief.post(url, json=command(expected_revision=current["revision"] + 1)).status_code == 409
    assert chief.post(url, json=command(delete_token=stale_token)).status_code == 409
    assert chief.post(url, json=command(delete_token=None)).status_code == 409
    assert _counts(engine, ids["site"], book_id, [analysis_id]) == before
    deleted = chief.post(url, json=command())
    assert deleted.status_code == 200, deleted.text
    result = deleted.json()
    assert result["deleted"] is True and result["book_id"] == book_id and result["analysis_id"] == analysis_id
    assert result["counts"]["orders"] == 3 and result["counts"]["plans"] == before["plans"]
    after = _counts(engine, ids["site"], book_id, [analysis_id])
    assert all(value == 0 for value in after.values()), after
    with engine.connect() as conn:
        assert conn.scalar(text("""SELECT count(*) FROM source_workbooks WHERE site_id=:site AND book_id=:book"""),
                           dict(ids, book=book_id)) == 0
        assert conn.scalar(text("""SELECT count(*) FROM work_orders WHERE site_id=:site"""), ids) == 0
        assert conn.scalar(text("""SELECT count(*) FROM work_assignments WHERE site_id=:site"""), ids) == 0
        assert conn.scalar(text("""SELECT count(*) FROM operation_templates WHERE site_id=:site"""), ids) == 0
        assert conn.scalar(text("""SELECT count(*) FROM maintenance_rules WHERE site_id=:site"""), ids) == 0
        assert conn.scalar(text("""SELECT count(*) FROM regulation_documents WHERE site_id=:site"""), ids) == 0
        assert set(conn.scalars(text("""SELECT system_id FROM engineering_systems WHERE site_id=:site"""), ids)) == existing_systems
        assert conn.scalar(text("""SELECT count(*) FROM audit_events WHERE site_id=:site
            AND entity_type='workbook_analysis_runs' AND action='permanent_delete'"""), ids) == 1
    assert chief.get(path).status_code == 404
    replay = chief.post(url, json=command())
    assert replay.status_code == 200 and replay.json() == result
    other = chief.post(url, json=command(request_id=str(uuid4())))
    assert other.status_code == 404
    assert chief.get(BASE).json()["total"] == 0


def test_permanent_delete_removes_document_created_equipment_and_system(registration, workbook_site):
    from tests.backend.test_document_effects import registry
    register, engine, admin, ids = registration
    chief = admin.chief
    password = os.environ["FIXRATE_TEST_PASSWORD"]
    item = register(uuid4(), [registry(ids["site"], "SN-DELETE")])[0]
    assert process(engine, claim(engine, site_id=ids["site"]), workbook_site[1].state.models)
    path = BASE + "/" + item["analysis_id"]
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM equipment WHERE site_id=:site AND asset_code='00017'"), ids) == 1
        assert conn.scalar(text("SELECT count(*) FROM document_import_effects WHERE site_id=:site"), ids) == 1
        assert conn.scalar(text("SELECT count(*) FROM engineering_systems WHERE site_id=:site AND code='TEST-AUTO'"), ids) == 1
        effect_revision = conn.scalar(text("SELECT revision FROM document_import_effects WHERE site_id=:site"), ids)
    state = chief.get(path).json()
    body = dict(request_id=str(uuid4()), expected_revision=state["revision"], acknowledge_permanent=True,
                password=password, delete_token=state["delete_token"])
    with engine.begin() as conn:
        conn.execute(text("UPDATE equipment SET revision=revision+1 WHERE site_id=:site AND asset_code='00017'"), ids)
    edited = chief.post(path + "/delete", json=dict(body, request_id=str(uuid4())))
    assert edited.status_code == 409
    with engine.begin() as conn:
        conn.execute(text("UPDATE equipment SET revision=:rev WHERE site_id=:site AND asset_code='00017'"),
                     dict(ids, rev=effect_revision))
    deleted = chief.post(path + "/delete", json=dict(body, request_id=str(uuid4())))
    assert deleted.status_code == 200, deleted.text
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM equipment WHERE site_id=:site"), ids) == 0
        assert conn.scalar(text("SELECT count(*) FROM engineering_systems WHERE site_id=:site AND code='TEST-AUTO'"), ids) == 0
        assert conn.scalar(text("SELECT count(*) FROM document_import_effects WHERE site_id=:site"), ids) == 0
        assert conn.scalar(text("SELECT count(*) FROM document_decisions WHERE site_id=:site"), ids) == 0
        assert conn.scalar(text("SELECT count(*) FROM workbook_analysis_runs WHERE site_id=:site"), ids) == 0
        assert conn.scalar(text("SELECT count(*) FROM source_workbooks WHERE site_id=:site"), ids) == 0


def test_permanent_delete_preserves_reused_registry_template(registration, workbook_site):
    register, engine, admin, ids = registration
    chief = admin.chief
    password = os.environ["FIXRATE_TEST_PASSWORD"]
    first = _upload_book(register, calendar_book(), "Первый.xlsx")
    assert process(engine, claim(engine, site_id=ids["site"]), workbook_site[1].state.models)
    with engine.connect() as conn:
        templates = conn.execute(text("""SELECT t.code,t.title,t.maintenance_type_id,s.code AS system_code,s.name AS system_name
            FROM operation_templates t JOIN engineering_systems s USING(site_id,system_id)
            WHERE t.site_id=:site ORDER BY t.code"""), ids).mappings().all()
    assert templates
    first_path = BASE + "/" + first["analysis_id"]
    first_state = chief.get(first_path).json()
    removed = chief.post(first_path + "/delete", json=dict(
        request_id=str(uuid4()), expected_revision=first_state["revision"], acknowledge_permanent=True,
        password=password, delete_token=first_state["delete_token"]))
    assert removed.status_code == 200, removed.text
    system_id = uuid4()
    template_ids = []
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO engineering_systems(system_id,site_id,code,name) VALUES (:id,:site,:code,:name)"),
                     dict(ids, id=system_id, code=templates[0]["system_code"], name=templates[0]["system_name"]))
        for tpl in templates:
            template_id = uuid4()
            template_ids.append(template_id)
            conn.execute(text("""INSERT INTO operation_templates(site_id,system_id,operation_template_id,code,title,maintenance_type_id)
                VALUES (:site,:system,:op,:code,:title,:kind)"""),
                dict(ids, system=system_id, op=template_id, code=tpl["code"], title=tpl["title"],
                     kind=tpl["maintenance_type_id"]))
    book = calendar_book()
    book.active["A2"] = "Reuse B"
    second = _upload_book(register, book, "Второй.xlsx")
    assert process(engine, claim(engine, site_id=ids["site"]), workbook_site[1].state.models)
    second_path = BASE + "/" + second["analysis_id"]
    state = chief.get(second_path).json()
    deleted = chief.post(second_path + "/delete", json=dict(
        request_id=str(uuid4()), expected_revision=state["revision"], acknowledge_permanent=True,
        password=password, delete_token=state["delete_token"]))
    assert deleted.status_code == 200, deleted.text
    with engine.connect() as conn:
        assert conn.scalar(text("""SELECT count(*) FROM operation_templates
            WHERE site_id=:site AND operation_template_id=ANY(CAST(:ids AS uuid[]))"""),
            dict(ids, ids=template_ids)) == len(template_ids)
        assert conn.scalar(text("SELECT count(*) FROM engineering_systems WHERE site_id=:site AND system_id=:id"),
                           dict(ids, id=system_id)) == 1
        assert conn.scalar(text("SELECT count(*) FROM source_workbooks WHERE site_id=:site"), ids) == 0
