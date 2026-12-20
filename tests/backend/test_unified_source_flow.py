"""Unified Excel import -> engineering model -> plan -> execution -> acceptance."""
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.document_analysis.source_calendar import source_calendar
from app.integration.document_worker import claim, process
from tests.backend.test_document_analysis_api import BASE
from tests.backend.test_document_registration import registration
from tests.backend.test_draft_plans import worker
from tests.backend.test_management import managed
from tests.backend.test_runtime_integration import PREFIX, runtime
from tests.backend.test_workbooks import workbook_site

ROOT = Path(__file__).resolve().parents[2]


def test_independent_excel_files_keep_honest_limits():
    technical = (ROOT / "data/customer/techical_service_schedule.xlsx").read_bytes()
    plan = source_calendar(technical, sha256(technical).hexdigest(), training_site=True, timezone="Asia/Yekaterinburg")
    assert plan["month"] == "2027-10"
    assert plan["system"] == "Система ХВС,ГВС,ЖБО"
    assert len(plan["tasks"]) == 3 and len(plan["excluded"]) == 3
    assert plan["count"] == 93
    assert plan["overload"] == 0
    assert any("Нормо-часы" in note for note in plan["review"])
    assert any("не указан год" in note for note in plan["review"])

    undated = (ROOT / "data/customer/intelligent_planning_2027.xlsx").read_bytes()
    work_list = source_calendar(undated, sha256(undated).hexdigest(), training_site=True, timezone="Asia/Yekaterinburg")
    assert work_list["source"] == "Лист2"
    assert work_list["month"] is None and work_list["days"] == [] and work_list["tasks"] == []
    assert len(work_list["excluded"]) >= 10
    assert work_list["candidate_year"] == 2027
    first = work_list["excluded"][0]
    assert first["row"] == 6 and first["sheet"] == "Лист2"
    assert first["month_marks"][0]["cell"] == "H6" and first["month_marks"][0]["formula"] == "G6*F6"
    assert first["month_marks"][0]["cache"] == "0"
    i6 = next(mark for mark in first["month_marks"] if mark["cell"] == "I6")
    assert i6["month"] == 2 and i6["value"] == "8"
    assert len(first["month_marks"]) == 12
    assert "12 дн." not in " ".join(work_list["review"])
    assert any("дневной календарь" in note and "не формируется" in note for note in work_list["review"])
    assert work_list["excluded"][0]["kind"] == "ТО1" and work_list["excluded"][0]["minutes"] is not None


@pytest.mark.parametrize("managed", [False, True], indirect=True)
def test_site_unified_excel_flow(registration, workbook_site, managed, monkeypatch):
    register, engine, admin, ids = registration
    workers = [worker(workbook_site, f"Техник {index}") for index in (1, 2, 3)]
    with engine.begin() as conn:
        training = conn.scalar(text("SELECT is_training FROM sites WHERE site_id=:site"), ids)
        if training:
            conn.execute(text("INSERT INTO training_site_workers(site_id,slot,user_id) VALUES (:site,:slot,:user)"),
                         [dict(site=ids["site"], slot=i, user=user) for i,user in enumerate(workers,1)])
    content = (ROOT / "data/customer/techical_service_schedule.xlsx").read_bytes()
    item, = register(uuid4(), [("techical_service_schedule.xlsx", content)])
    path = BASE + "/" + item["analysis_id"]

    # Local works and engineering model exist immediately, before external AI.
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM equipment WHERE site_id=:site"), ids) == 0
        assert conn.scalar(text("SELECT count(*) FROM operation_templates WHERE site_id=:site"), ids) >= 3
        assert conn.scalar(text("SELECT count(*) FROM site_source_operations WHERE site_id=:site AND analysis_id=:id"), dict(ids, id=item["analysis_id"])) >= 6
        assert conn.scalar(text("SELECT count(*) FROM maintenance_types WHERE code='TO1'"), {}) >= 1
    preview = admin.chief.get(path + "/source-calendar")
    assert preview.status_code == 200, preview.text
    calendar = preview.json()["calendar"]
    assert calendar["month"] == "2027-10" and len(calendar["tasks"]) == 3 and len(calendar["excluded"]) == 3

    # Background worker still records the local result without inventing external facts.
    with monkeypatch.context() as patch:
        patch.setattr("app.document_analysis.source_calendar.from_document",
                      lambda *args, **kwargs: pytest.fail("Already registered calendar was parsed twice"))
        assert process(engine, claim(engine, site_id=ids["site"]), workbook_site[1].state.models)
    with engine.connect() as conn:
        manifest = conn.scalar(text("SELECT manifest FROM workbook_analysis_runs WHERE site_id=:site AND analysis_id=:id"), dict(ids, id=item["analysis_id"]))
        assert manifest["school_operations"] >= 3 and manifest["blocks_finished"] == manifest["blocks_total"]

    api = path + "/training-plan"
    repeated, = register(uuid4(), [("another-name.xlsx", content)])
    assert repeated["analysis_id"] == item["analysis_id"]
    assert claim(engine, site_id=ids["site"]) is None
    roster = admin.chief.get(api).json()["roster_key"]
    if not training:
        assert roster is None
        assert admin.chief.post(api, json=dict(action="calculate", expected_revision=0, request_id=str(uuid4()))).status_code == 200
        for action in ("approve", "release", "assign", "resync"):
            result = admin.chief.post(api, json=dict(action=action, expected_revision=1, request_id=str(uuid4())))
            assert result.status_code == 409 and "условн" in result.text
        assert admin.chief.get(api).json()["state"] == "draft"
        return
    assert roster
    linked_row = calendar["tasks"][0]["row"]
    with engine.begin() as conn:
        params = dict(ids, analysis=item["analysis_id"], book=item["book_id"], sheet=calendar["source"],
                      row=linked_row, asset=uuid4())
        conn.execute(text("""INSERT INTO equipment(equipment_id,site_id,system_id,asset_code,name,properties)
            SELECT :asset,:site,system_id,'LINKED','Linked','{}'::jsonb FROM site_source_operations
            WHERE site_id=:site AND analysis_id=:analysis AND source_row=:row AND sheet=:sheet"""),params)
        conn.execute(text("""INSERT INTO source_workbook_equipment
            VALUES (:site,:book,1,:sheet,:row,:asset)"""),params)
    for revision, action in enumerate(["calculate", "approve", "release", "assign"]):
        command = dict(action=action, expected_revision=revision, request_id=str(uuid4()))
        if action == "assign":
            command["roster_key"] = roster
        reply = admin.chief.post(api, json=command)
        assert reply.status_code == 200, reply.text

    plan = admin.chief.get(api).json()
    assert plan["state"] == "released" and plan["jobs"] and plan["order_count"] == len(plan["jobs"])
    first = plan["jobs"][0]
    with engine.connect() as conn:
        assert conn.scalar(text("""SELECT count(*) FROM work_order_equipment
            WHERE site_id=:site AND equipment_id=:asset"""),params) == sum(
                job["row"] == linked_row for job in plan["jobs"])
        technician = conn.scalar(text("""SELECT a.user_id FROM work_assignments a
            WHERE a.site_id=:site AND a.work_order_id=CAST(:task AS uuid)
              AND a.status NOT IN ('cancelled','declined')"""),
            dict(ids, task=first["task_id"]))
        email = conn.scalar(text("SELECT email FROM users WHERE user_id=:id"), dict(id=technician))
    task_url = PREFIX + "/tasks/" + first["task_id"]
    with closing(workbook_site[3](email)) as person:
        started = person.post(task_url + "/start", json={"expected_revision": 1})
        assert started.status_code == 200, started.text
        data = started.json()
        check = data["execution"]["checklist"][0]
        reported = person.put(task_url + "/report", json=dict(
            expected_revision=data["task"]["revision"], narrative="Выполнено по инструкции",
            answers={check["id"]: "Выполнено"}, readings=[]))
        assert reported.status_code == 200, reported.text
        submitted = person.post(task_url + "/submit", json={"expected_revision": reported.json()["task"]["revision"]})
        assert submitted.status_code == 200, submitted.text
        decision = admin.chief.post(task_url + "/review", json=dict(
            expected_revision=submitted.json()["task"]["revision"],
            execution_id=submitted.json()["execution"]["id"], verdict="accepted", reason="Проверено инженером"))
        assert decision.status_code == 200, decision.text
        assert decision.json()["task"]["state"] == "accepted"
