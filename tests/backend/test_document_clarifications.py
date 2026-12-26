"""Interactive clarifications, rule reuse and immutable source workbook."""
from hashlib import sha256
from io import BytesIO
import json
from uuid import uuid4

from openpyxl import Workbook
import pytest
from sqlalchemy import text

from app.integration.document_worker import claim, process
from tests.backend.test_document_analysis_api import BASE
from tests.backend.test_document_registration import registration
from tests.backend.test_management import managed
from tests.backend.test_runtime_integration import runtime
from tests.backend.test_workbooks import workbook_site


def book_bytes(book):
    stream = BytesIO()
    book.save(stream)
    data = stream.getvalue()
    return data, sha256(data).hexdigest()


def schedule_book(*, month="Январь", days=31, sheet_name="Лист1", with_group=False,
                  norm_headers=False, row4_minutes=None):
    book = Workbook()
    sheet = book.active
    sheet.title = sheet_name
    sheet["A1"] = "Система теплоснабжения"
    headers = ["№", "Наименование операции", "Вид ТО", "Периодичность", "Время на опер. Ч"]
    extra = []
    if norm_headers:
        headers = ["№", "Наименование операции", "Вид ТО", "Периодичность"]
        extra = ["кол-во человек", "Нормо-часы"]
    for i, label in enumerate([*headers, *extra], 1):
        sheet.cell(3, i, label)
    day_col = len(headers) + len(extra) + 1
    sheet.cell(3, day_col, 1)
    sheet.cell(2, day_col, month)
    for day in range(1, days + 1):
        sheet.cell(3, day_col + day - 1, day)
    day_marks = ["день\nночь"] * days
    to2 = ["ТО2"] * 10 + [None] * (days - 10)
    weekly = [None] * days
    for day in (5, 12, 19, 26):
        if day <= days:
            weekly[day - 1] = "ТО1"
    window = [None] * days
    for day in range(5, min(10, days) + 1):
        window[day - 1] = "ТО1"

    def row(values):
        sheet.append(values)

    if with_group:
        row(["1", "Внешний осмотр оборудования", "ТО1", "2/сутки", None, *day_marks])
        row(["1.1", "Кроссовая 1", "ТО1", "2/сутки", 3, *day_marks])
        row(["1.2", "Кроссовая 2", "ТО1", "2/сутки", 3, *day_marks])
        row(["1.3", "Кроссовая 3", "ТО1", "2/сутки", 3, *day_marks])
    elif norm_headers:
        row(["1.1", "Контроль параметров", "ТО1", "1/мес", 2, 60, *(["ТО1"] * 6 + [None] * (days - 6))])
        row(["1.2", "Проверка связи", "ТО2", None, 1, 30, *weekly])
    else:
        row(["1.1", "Осмотр оборудования", "ТО1", "2/сутки", row4_minutes, *day_marks])
        row(["1.2", "Чистка фильтра", "ТО2", "1/мес", None, *to2])
        row(["1.3", "Проверка связи", "ТО1", None, 0.5, *weekly])
        row(["1.4", "Годовая проверка", "ТО3", "1/год", None])
        row(["1.5", "Работа по событию", "ТО2", "по необходимости", 1, *window])
    return book_bytes(book)


def clarify(client, path, clarification_id, **body):
    return client.post(path + "/clarifications/" + clarification_id.replace(":", "%3A"),
                       json={"request_id": str(uuid4()), **body})


@pytest.mark.parametrize("managed", [True], indirect=True)
def test_clarification_resolution_persists_immutable_excel_and_reuses_rule(registration, workbook_site, managed):
    register, engine, admin, ids = registration
    first, _ = schedule_book()
    (item,) = register(uuid4(), [("Январь.xlsx", first)])
    assert process(engine, claim(engine, site_id=ids["site"]), workbook_site[1].state.models)
    path = BASE + "/" + item["analysis_id"]
    # Clarifications, decisions and staffing are restricted to the chief engineer.
    assert admin.get(path + "/source-calendar").status_code == 403
    assert admin.get(path + "/clarifications").status_code == 403
    assert admin.get(path + "/staffing").status_code == 403
    assert clarify(admin, path, "issue:duration:Январь", action="confirm", value="20").status_code == 403
    plan = admin.chief.get(path + "/source-calendar").json()["calendar"]
    assert plan["month"] == "2027-01"
    clarifications = admin.chief.get(path + "/clarifications").json()
    duration = next(c for c in clarifications["items"] if c["kind"] == "duration")
    assert duration["affected_rows"] == [4, 5]
    frequency = next(c for c in clarifications["items"] if c["kind"] == "frequency")
    assert frequency["affected_rows"] == [6]
    calendar = next(c for c in clarifications["items"] if c["kind"] == "calendar")
    assert calendar["affected_rows"] == [8]
    unmarked = next(c for c in clarifications["items"] if c["kind"] == "unmarked")
    assert unmarked["affected_rows"] == [7]

    # Idempotent repeat and conflict on the same receipt key.
    unordered_key = str(uuid4())
    unordered_body = {"action": "defer", "option": "Отложить", "request_id": unordered_key}
    first_defer = admin.chief.post(path + "/clarifications/" + unmarked["id"].replace(":", "%3A"), json=unordered_body)
    second_defer = admin.chief.post(path + "/clarifications/" + unmarked["id"].replace(":", "%3A"), json=unordered_body)
    assert first_defer.status_code == second_defer.status_code == 200
    assert first_defer.json() == second_defer.json()
    changed_repeat = admin.chief.post(path + "/clarifications/" + unmarked["id"].replace(":", "%3A"),
                                      json={**unordered_body, "option": "Другой вариант"})
    assert changed_repeat.status_code == 409
    reset_unmarked = clarify(admin.chief, path, unmarked["id"], action="reset")
    assert reset_unmarked.status_code == 200 and reset_unmarked.json()["state"] == "open"
    assert reset_unmarked.json()["revision"] == 2
    reconfirm_unmarked = clarify(admin.chief, path, unmarked["id"], action="confirm",
                                 option=unmarked["options"][0], expected_revision=2)
    assert reconfirm_unmarked.status_code == 200, reconfirm_unmarked.text
    assert reconfirm_unmarked.json()["revision"] == 3

    # Deferring keeps the question open for later.
    deferred = clarify(admin.chief, path, duration["id"], action="defer", option="Отложить")
    assert deferred.status_code == 200, deferred.text
    assert deferred.json()["status"] == "deferred"
    after_defer = admin.chief.get(path + "/clarifications").json()["items"]
    assert next(c for c in after_defer if c["id"] == duration["id"])["status"] == "deferred"

    # Confirm duration for both rows without modifying the original workbook.
    confirmed = clarify(admin.chief, path, duration["id"], action="confirm",
                       option="Указать длительность", value="30", unit="minutes",
                       rows=[4, 5])
    assert confirmed.status_code == 200, confirmed.text
    body = confirmed.json()
    assert body["status"] == "confirmed" and body["rule_id"]
    result = admin.chief.get(path + "/source-calendar").json()["calendar"]
    tasks = {t["row"]: t for t in result["tasks"]}
    assert float(tasks[4]["minutes"]) == 30.0 and float(tasks[5]["minutes"]) == 30.0
    assert result["count"] == 63  # 2 passes/day + one monthly window
    with engine.connect() as conn:
        assert bytes(conn.scalar(text("""SELECT content FROM source_workbook_versions
            WHERE site_id=:site AND book_id=:book AND version=1"""),
            dict(ids, book=item["book_id"]))) == first
        assert conn.scalar(text("""SELECT count(*) FROM document_clarifications
            WHERE site_id=:site AND analysis_id=:id AND clarification_id=:clarification"""),
            dict(ids, id=item["analysis_id"], clarification=duration["id"])) == 1
        assert conn.scalar(text("""SELECT count(*) FROM document_clarification_events
            WHERE site_id=:site AND analysis_id=:id AND clarification_id=:clarification"""),
            dict(ids, id=item["analysis_id"], clarification=duration["id"])) == 2
        assert conn.scalar(text("""SELECT count(*) FROM site_clarification_rules
            WHERE site_id=:site AND analysis_id=:id AND kind='duration' AND active"""),
            dict(ids, id=item["analysis_id"])) == 1

    # Idempotent repeat returns the same decision; a different payload with the same key conflicts.
    repeat_id = body["decision_id"]
    assert repeat_id
    cl = admin.chief.get(path + "/clarifications").json()
    assert any(event["action"] == "confirm" for event in cl["history"])

    # Frequency and calendar answers also survive as overrides.
    freq = clarify(admin.chief, path, frequency["id"], action="confirm",
                   frequency="1/нед")
    assert freq.status_code == 200, freq.text
    cal_answer = clarify(admin.chief, path, calendar["id"], action="confirm",
                         option="Одно окно в диапазоне")
    assert cal_answer.status_code == 200, cal_answer.text
    refreshed = admin.chief.get(path + "/source-calendar").json()["calendar"]
    tasks = {t["row"]: t for t in refreshed["tasks"]}
    assert 6 in tasks and tasks[6]["frequency"] == "1/нед"
    assert 8 in tasks and tasks[8]["windows"] == [[5, 10]]
    assert refreshed["profile_signature"]
    with engine.connect() as conn:
        assert conn.scalar(text("""SELECT count(*) FROM maintenance_rules r
            JOIN regulation_editions e USING(site_id, regulation_edition_id)
            JOIN regulation_documents d USING(site_id, regulation_document_id)
            WHERE r.site_id=:site AND d.external_reference=:ref
              AND r.publication_status='draft' AND NOT e.is_approved"""),
            dict(ids, ref=f"document-analysis:{item['analysis_id']}")) >= 1

    # A similar workbook in the next month with another sheet name inherits the confirmed rule.
    second, _ = schedule_book(month="Февраль 2027", days=28, sheet_name="Другой лист")
    (next_item,) = register(uuid4(), [("Февраль.xlsx", second)])
    assert process(engine, claim(engine, site_id=ids["site"]), workbook_site[1].state.models)
    next_path = BASE + "/" + next_item["analysis_id"]
    next_plan = admin.chief.get(next_path + "/source-calendar").json()["calendar"]
    next_tasks = {t["row"]: t for t in next_plan["tasks"]}
    assert next_plan["source"] == "Другой лист"
    assert float(next_tasks[4]["minutes"]) == 30.0 and float(next_tasks[5]["minutes"]) == 30.0
    assert any(item["kind"] == "duration" for item in next_plan.get("inherited_rules", []))
    assert next_plan.get("profile_signature") == refreshed["profile_signature"]

    # An explicit source value is never overwritten by the remembered duration rule.
    third, _ = schedule_book(month="Март 2027", sheet_name="Третий лист", row4_minutes=1)
    (third_item,) = register(uuid4(), [("Март.xlsx", third)])
    assert process(engine, claim(engine, site_id=ids["site"]), workbook_site[1].state.models)
    third_plan = admin.chief.get(BASE + "/" + third_item["analysis_id"] + "/source-calendar").json()["calendar"]
    third_tasks = {t["row"]: t for t in third_plan["tasks"]}
    assert float(third_tasks[4]["minutes"]) == 60.0  # explicit 1 hour from the workbook
    assert float(third_tasks[5]["minutes"]) == 30.0  # inherited clarification fills only the gap


def simple_book(sheet_name, month, title="Осмотр оборудования", kind="ТО1", frequency="1/мес",
                duration=None, marks=(5, 6, 7), days=31):
    book = Workbook()
    sheet = book.active
    sheet.title = sheet_name
    sheet["A1"] = "Система теплоснабжения"
    for i, label in enumerate(["№", "Наименование операции", "Вид ТО", "Периодичность", "Время на опер. Ч"], 1):
        sheet.cell(3, i, label)
    sheet.cell(2, 6, month)
    for day in range(1, days + 1):
        sheet.cell(3, 5 + day, day)
    sheet.append(["1.1", title, kind, frequency, duration,
                  *([kind if day in marks else None for day in range(1, days + 1)])])
    return book_bytes(book)


@pytest.mark.parametrize("managed", [True], indirect=True)
def test_automatic_recovery_from_documents_rule_and_history(registration, workbook_site, managed):
    register, engine, admin, ids = registration
    # Source document with an explicit duration.
    first, _ = simple_book("Январь", "Январь 2027", duration=1)
    (source_item,) = register(uuid4(), [("Основание.xlsx", first)])
    assert process(engine, claim(engine, site_id=ids["site"]), workbook_site[1].state.models)

    # Similar workbook without duration: recovered from the previously uploaded document.
    second, _ = simple_book("Копия", "Февраль 2027", duration=None, days=28)
    (copy_item,) = register(uuid4(), [("Копия.xlsx", second)])
    assert process(engine, claim(engine, site_id=ids["site"]), workbook_site[1].state.models)
    copy_plan = admin.chief.get(BASE + "/" + copy_item["analysis_id"] + "/source-calendar").json()["calendar"]
    recovered = next(t for t in copy_plan["tasks"] if t["row"] == 4)
    assert float(recovered["minutes"]) == 60.0
    assert recovered["duration_estimate"]["source"] == "previous_document"
    assert recovered["duration_estimate"]["auto_applied"] is True
    assert "предварительно" in recovered["duration_estimate"]["explanation"].lower() or \
           "ранее загруженных" in recovered["duration_estimate"]["explanation"].lower()

    # Approved published rule has the highest priority.
    rule_book, _ = simple_book("Регламент", "Январь 2027", title="Регламентная работа", kind="ТО2",
                               frequency="1/мес", duration=None)
    (rule_item,) = register(uuid4(), [("Регламент.xlsx", rule_book)])
    assert process(engine, claim(engine, site_id=ids["site"]), workbook_site[1].state.models)
    with engine.begin() as conn:
        op_row = conn.execute(text("""SELECT system_id, operation_template_id FROM site_source_operations
            WHERE site_id=:site AND analysis_id=:id AND source_row=4"""),
            dict(ids, id=rule_item["analysis_id"])).mappings().one()
        doc = conn.scalar(text("""INSERT INTO regulation_documents(site_id,title,source_kind)
            VALUES (:site,'Утверждённый регламент','customer') RETURNING regulation_document_id"""), ids)
        edition = conn.scalar(text("""INSERT INTO regulation_editions
            (site_id,regulation_document_id,edition_code,effective_from,is_approved)
            VALUES (:site,:doc,'2027',DATE '2027-01-01',true) RETURNING regulation_edition_id"""),
            dict(ids, doc=doc))
        conn.execute(text("""INSERT INTO maintenance_rules
            (site_id,system_id,operation_template_id,regulation_edition_id,rule_version,
             period_unit,period_count,occurrences_per_period,scheduling_mode,source_text,source_ref,
             schedule_parameters,required_people,norm_hours,norm_hours_basis,active_from,publication_status)
            VALUES (:site,:system,:op,:edition,1,'month',1,1,'fixed_interval','Регламент 3 чел.-ч','rule:1',
                    '{}'::jsonb,2,3,'total_person_hours',DATE '2027-01-01','published')"""),
            dict(ids, system=op_row["system_id"], op=op_row["operation_template_id"], edition=edition))
    rule_plan = admin.chief.get(BASE + "/" + rule_item["analysis_id"] + "/source-calendar").json()["calendar"]
    rule_task = next(t for t in rule_plan["tasks"] if t["row"] == 4)
    assert float(rule_task["minutes"]) == 90.0
    assert rule_task["duration_estimate"]["source"] == "approved_rule"
    assert rule_task["duration_estimate"]["status"] == "approved_norm"

    # Accepted history with enough observations gives a transparent preliminary estimate.
    history_book, _ = simple_book("История", "Январь 2027", title="Историческая операция", kind="ТО3",
                                  frequency="1/мес", duration=None)
    (history_item,) = register(uuid4(), [("История.xlsx", history_book)])
    assert process(engine, claim(engine, site_id=ids["site"]), workbook_site[1].state.models)
    with engine.begin() as conn:
        system_id = conn.scalar(text("""SELECT system_id FROM site_source_operations
            WHERE site_id=:site AND analysis_id=:id AND source_row=4"""),
            dict(ids, id=history_item["analysis_id"]))
        is_training = conn.scalar(text("SELECT is_training FROM sites WHERE site_id=:site"), ids)
        for index, (minutes, observed) in enumerate(((30, "2027-01-05"), (40, "2027-01-06"), (50, "2027-01-07")), 1):
            snapshot = {"title": "Историческая операция", "maintenance_type": "ТО3"}
            if is_training:
                snapshot["training_segment"] = f"history-segment-{index}"
            order_id = conn.scalar(text("""INSERT INTO work_orders
                (site_id,system_id,origin,status,operation_snapshot,required_people_snapshot,
                 norm_hours_snapshot,norm_hours_basis_snapshot,planned_start_at,planned_end_at,
                 started_at,completed_at,created_by)
                VALUES (:site,:system,'manual','completed',CAST(:snap AS jsonb),1,1,'unknown',
                        CAST(:begin AS timestamptz),CAST(:finish AS timestamptz),
                        CAST(:begin AS timestamptz),CAST(:finish AS timestamptz),:actor)
                RETURNING work_order_id"""),
                dict(ids, system=system_id, actor=ids["chief"],
                     snap=json.dumps(snapshot, ensure_ascii=False),
                     begin=f"2027-01-0{index}T09:00:00+00:00", finish=f"2027-01-0{index}T10:00:00+00:00"))
            report_id = conn.scalar(text("""INSERT INTO work_reports
                (site_id,work_order_id,submitted_by,status,submitted_at,execution_context)
                VALUES (:site,:order,:actor,'reviewed',now(),CAST(:context AS jsonb))
                RETURNING work_report_id"""),
                dict(ids, order=order_id, actor=ids["chief"],
                     context=f'{{"started_at":"{observed}T09:00:00+00:00","performed_at":"{observed}T{9 + minutes // 60:02d}:{minutes % 60:02d}:00+00:00"}}'))
            conn.execute(text("""INSERT INTO acceptance_reviews
                (site_id,work_order_id,work_report_id,reviewer_user_id,decision,reviewed_at)
                VALUES (:site,:order,:report,:actor,'accepted',now())"""),
                dict(ids, order=order_id, report=report_id, actor=ids["chief"]))
    history_plan = admin.chief.get(BASE + "/" + history_item["analysis_id"] + "/source-calendar").json()["calendar"]
    history_task = next(t for t in history_plan["tasks"] if t["row"] == 4)
    assert history_task["duration_estimate"]["source"] == "accepted_history"
    assert history_task["duration_estimate"]["status"] == "historical_estimate"
    assert history_task["duration_estimate"]["count"] == 3
    assert float(history_task["minutes"]) == 50.0
    assert "3 принятым работам" in history_task["duration_estimate"]["explanation"]


@pytest.mark.parametrize("managed", [True], indirect=True)
def test_staffing_preview_and_partial_plan_with_unplaced_reasons(registration, workbook_site, managed):
    register, engine, admin, ids = registration
    group_book, _ = schedule_book(with_group=True)
    (item,) = register(uuid4(), [("Маршрут.xlsx", group_book)])
    assert process(engine, claim(engine, site_id=ids["site"]), workbook_site[1].state.models)
    path = BASE + "/" + item["analysis_id"]
    staffing = admin.chief.get(path + "/staffing", params={"workers": 1})
    assert staffing.status_code == 200, staffing.text
    data = staffing.json()
    assert data["unknown_operations"] == 0
    assert data["current"]["peak_day_minutes"] == 1080.0
    assert data["current"]["required_workers_lower_bound"] == 2
    assert data["current"]["overloaded_days"] == 31
    assert data["current"]["deficit_minutes"] == 6200.0
    assert data["current"]["sufficient_known"] is False
    enough = admin.chief.get(path + "/staffing", params={"workers": 2}).json()
    assert enough["current"]["sufficient_known"] is True
    assert enough["current"]["deficit_minutes"] == 0.0
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM training_plan_versions WHERE site_id=:site"), ids) == 0
        # #29 creates provisional equipment cards from the three timed child points of the route.
        assert conn.scalar(text("SELECT count(*) FROM equipment WHERE site_id=:site"), ids) == 3

    # Unknown durations stay visible and are not counted as zero load.
    unknown_book, _ = schedule_book()
    (unknown_item,) = register(uuid4(), [("Без длительностей.xlsx", unknown_book)])
    assert process(engine, claim(engine, site_id=ids["site"]), workbook_site[1].state.models)
    unknown_path = BASE + "/" + unknown_item["analysis_id"]
    unknown_staffing = admin.chief.get(unknown_path + "/staffing", params={"workers": 3}).json()
    assert unknown_staffing["unknown_operations"] == 2
    assert "итоговая потребность может быть выше" in unknown_staffing["unknown_note"]

    # CP-SAT places the possible part and explains the rest; release is blocked.
    calculate = admin.chief.post(path + "/training-plan",
                                 json=dict(action="calculate", expected_revision=0, request_id=str(uuid4())))
    assert calculate.status_code == 200, calculate.text
    plan = admin.chief.get(path + "/training-plan").json()
    assert plan["state"] == "draft" and plan["unplaced"]
    assert all(item["reason_code"] in ("no_capacity_in_window", "duration_exceeds_fund",
                                       "duration_exceeds_window", "source_issue") for item in plan["unplaced"])
    assert len(plan["jobs"]) > 0
    approve = admin.chief.post(path + "/training-plan",
                               json=dict(action="approve", expected_revision=1, request_id=str(uuid4())))
    assert approve.status_code == 409 and "неразмещ" in approve.json()["detail"].lower()
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM work_orders WHERE site_id=:site"), ids) == 0
    # A clarification that changes the monthly route makes the saved draft stale.
    calendar = admin.chief.get(path + "/source-calendar").json()["calendar"]
    overload = next(c for c in calendar["clarifications"] if c["kind"] == "overload_scope")
    changed = clarify(admin.chief, path, overload["id"], action="confirm",
                      option="Норматив на весь маршрут")
    assert changed.status_code == 200, changed.text
    stale = admin.chief.post(path + "/training-plan",
                             json=dict(action="approve", expected_revision=1, request_id=str(uuid4())))
    assert stale.status_code == 409 and "изменились" in stale.json()["detail"].lower()


def crew_book():
    book = Workbook()
    sheet = book.active
    sheet.title = "Январь"
    sheet["A1"] = "Система теплоснабжения"
    for i, label in enumerate(["№", "Наименование операции", "Вид ТО", "Периодичность",
                               "Кол-во человек", "Нормо-часы"], 1):
        sheet.cell(3, i, label)
    sheet.cell(2, 7, "Январь")
    for day in range(1, 32):
        sheet.cell(3, 6 + day, day)
    sheet.append(["1.1", "Проверка бригадой", "ТО1", "1/мес", 2, 1.5,
                  *(["ТО1" if day in (5, 6, 7) else None for day in range(1, 32)])])
    return book_bytes(book)


@pytest.mark.parametrize("managed", [True], indirect=True)
def test_staffing_counts_crew_person_minutes(registration, workbook_site, managed):
    register, engine, admin, ids = registration
    book, _ = crew_book()
    (item,) = register(uuid4(), [("Бригада.xlsx", book)])
    assert process(engine, claim(engine, site_id=ids["site"]), workbook_site[1].state.models)
    path = BASE + "/" + item["analysis_id"]
    staffing = admin.chief.get(path + "/staffing",
                               params={"workers": 1, "capacity_minutes": 120})
    assert staffing.status_code == 200, staffing.text
    data = staffing.json()
    assert data["current"]["peak_day_minutes"] == 180.0  # 90 elapsed min x crew 2
    assert data["current"]["deficit_minutes"] == 60.0
    assert data["current"]["required_workers_lower_bound"] == 2
    assert data["current"]["sufficient_known"] is False
    enough = admin.chief.get(path + "/staffing",
                             params={"workers": 2, "capacity_minutes": 120}).json()
    assert enough["current"]["sufficient_known"] is True
    assert enough["current"]["deficit_minutes"] == 0.0
    crew_short = admin.chief.get(path + "/staffing",
                                 params={"workers": 1, "capacity_minutes": 200}).json()
    assert crew_short["current"]["deficit_minutes"] == 0.0
    assert crew_short["current"]["crew_deficit"] == 1
    assert crew_short["current"]["sufficient_known"] is False


@pytest.mark.parametrize("managed", [True], indirect=True)
def test_stale_approved_plan_can_be_revised_but_not_released(registration, workbook_site, managed):
    register, engine, admin, ids = registration
    book, _ = crew_book()
    (item,) = register(uuid4(), [("Жизненный цикл.xlsx", book)])
    assert process(engine, claim(engine, site_id=ids["site"]), workbook_site[1].state.models)
    path = BASE + "/" + item["analysis_id"]
    items = admin.chief.get(path + "/clarifications").json()["items"]
    scope = next(c for c in items if c["kind"] == "norm_scope")
    assert scope["revision"] == 0
    calendar_view = admin.chief.get(path + "/source-calendar").json()["calendar"]
    assert next(c for c in calendar_view["clarifications"] if c["kind"] == "norm_scope")["revision"] == 0
    api = path + "/training-plan"
    calculate = admin.chief.post(api, json=dict(action="calculate", expected_revision=0,
                                                request_id=str(uuid4())))
    assert calculate.status_code == 200, calculate.text
    approve = admin.chief.post(api, json=dict(action="approve", expected_revision=1,
                                              request_id=str(uuid4())))
    assert approve.status_code == 200, approve.text
    changed = clarify(admin.chief, path, scope["id"], action="confirm", option="Время на бригаду")
    assert changed.status_code == 200, changed.text
    calendar_view = admin.chief.get(path + "/source-calendar").json()["calendar"]
    assert next(c for c in calendar_view["clarifications"] if c["kind"] == "norm_scope")["revision"] == 1
    blocked = admin.chief.post(api, json=dict(action="release", expected_revision=2,
                                              request_id=str(uuid4())))
    assert blocked.status_code == 409 and "изменились" in blocked.json()["detail"].lower()
    revised = admin.chief.post(api, json=dict(action="revise", expected_revision=2,
                                              request_id=str(uuid4())))
    assert revised.status_code == 200, revised.text
    plan = admin.chief.get(api).json()
    assert plan["revision"] == 3 and plan["state"] == "draft"
    assert plan["jobs"] and all(float(job["minutes"]) == 45.0 for job in plan["jobs"])


@pytest.mark.parametrize("managed", [True], indirect=True)
def test_clarification_overlay_keeps_configured_scenario(registration, workbook_site, managed):
    register, engine, admin, ids = registration
    book, _ = schedule_book()
    (item,) = register(uuid4(), [("Сценарий.xlsx", book)])
    assert process(engine, claim(engine, site_id=ids["site"]), workbook_site[1].state.models)
    path = BASE + "/" + item["analysis_id"]
    calendar = admin.chief.get(path + "/clarifications").json()
    duration = next(c for c in calendar["items"] if c["kind"] == "duration")
    confirmed = clarify(admin.chief, path, duration["id"], action="confirm",
                        option="Указать длительность", value="30", unit="minutes", rows=[4, 5])
    assert confirmed.status_code == 200, confirmed.text
    configured = admin.chief.post(path + "/training-plan", json=dict(
        action="configure", expected_revision=0, request_id=str(uuid4()),
        scenario_year=2028, shift_hours=12,
    ))
    assert configured.status_code == 200, configured.text
    effective = admin.chief.get(path + "/source-calendar").json()["calendar"]
    assert effective["month"] == "2028-01"
    assert effective["capacity"] == 480
    tasks = {task["row"]: task for task in effective["tasks"]}
    assert float(tasks[4]["minutes"]) == 30.0
    assert float(tasks[5]["minutes"]) == 30.0


@pytest.mark.parametrize("managed", [True], indirect=True)
def test_norm_scope_and_group_scope_answers_recompute_plan(registration, workbook_site, managed):
    register, engine, admin, ids = registration
    norm_book, _ = schedule_book(norm_headers=True)
    group_book, _ = schedule_book(with_group=True)
    items = register(uuid4(), [("Норма.xlsx", norm_book), ("Маршрут.xlsx", group_book)])
    for _ in items:
        assert process(engine, claim(engine, site_id=ids["site"]), workbook_site[1].state.models)

    norm_path = BASE + "/" + items[0]["analysis_id"]
    norm_plan = admin.chief.get(norm_path + "/source-calendar").json()["calendar"]
    norm_question = next(c for c in norm_plan["clarifications"] if c["kind"] == "norm_scope")
    assert set(norm_question["affected_rows"]) == {4, 5}
    answer = clarify(admin.chief, norm_path, norm_question["id"], action="confirm",
                     option="Время на бригаду")
    assert answer.status_code == 200, answer.text
    changed = admin.chief.get(norm_path + "/source-calendar").json()["calendar"]
    task = next(t for t in changed["tasks"] if t["row"] == 4)
    assert float(task["minutes"]) == 30.0  # 60 min total crew norm (#47) / crew 2 = 30 min elapsed
    assert task["norm_scope"] == "per_crew" and task["labor_minutes"] == "60"
    assert next(c for c in changed["clarifications"] if c["kind"] == "norm_scope")["status"] == "confirmed"

    group_path = BASE + "/" + items[1]["analysis_id"]
    group_plan = admin.chief.get(group_path + "/source-calendar").json()["calendar"]
    overload = next(c for c in group_plan["clarifications"] if c["kind"] == "overload_scope")
    route = next(c for c in group_plan["clarifications"] if c["kind"] == "group_scope")
    assert group_plan["tasks"][0]["overload"]["percent"] == 122.7

    whole = clarify(admin.chief, group_path, overload["id"], action="confirm",
                    option="Норматив на весь маршрут")
    assert whole.status_code == 200, whole.text
    whole_plan = admin.chief.get(group_path + "/source-calendar").json()["calendar"]
    parent = next(t for t in whole_plan["tasks"] if t["row"] == 4)
    assert float(parent["minutes"]) == 270.0
    assert parent.get("overload") is None
    assert whole_plan["overload"] == 0

    separate = clarify(admin.chief, group_path, route["id"], action="confirm",
                       option="Отдельные самостоятельные работы")
    assert separate.status_code == 200, separate.text
    split_plan = admin.chief.get(group_path + "/source-calendar").json()["calendar"]
    split_tasks = {t["row"]: t for t in split_plan["tasks"]}
    assert set(split_tasks) == {5, 6, 7}
    assert [float(split_tasks[row]["minutes"]) for row in (5, 6, 7)] == [180.0, 180.0, 180.0]
    assert all(split_tasks[row].get("split_from") == 4 for row in (5, 6, 7))
    with engine.connect() as conn:
        # #29 creates provisional equipment cards from the three timed child points of the route.
        assert conn.scalar(text("SELECT count(*) FROM equipment WHERE site_id=:site"), ids) == 3


def repro29_book():
    book = Workbook()
    sheet = book.active
    sheet.title = "ГрафикТО_Репро29"
    sheet["A1"] = "Система электроснабжения"
    for i, label in enumerate(["№", "Наименование операции", "Вид ТО", "Периодичность", "Время на опер. Ч"], 1):
        sheet.cell(3, i, label)
    sheet.cell(2, 6, "Январь 2027")
    for day in range(1, 32):
        sheet.cell(3, 5 + day, day)
    to2 = ["ТО2"] * 10 + [None] * 21
    weekly = ["ТО1" if d in (5, 12, 19, 26) else None for d in range(1, 32)]
    window = ["ТО1" if 5 <= d <= 10 else None for d in range(1, 32)]
    tor = ["ТОр" if d == 15 else None for d in range(1, 32)]
    sheet.append(["1.1", "Осмотр щита", "ТО1", "1/мес", None, *(["ТО1" if d == 3 else None for d in range(1, 32)])])
    sheet.append(["1.2", "Чистка фильтра", "ТО2", "1/мес", None, *to2])
    sheet.append(["1.3", "Проверка связи", "ТО1", None, 0.5, *weekly])
    sheet.append(["1.4", "Годовая проверка", "ТО3", "1/год", None])
    sheet.append(["1.5", "Работа по событию", "ТО2", "по необходимости", 1, *window])
    sheet.append(["1.6", "Ревизия клемм", "ТОр", "1/мес", 1, *tor])
    return book_bytes(book)


def _add_training_worker(workbook_site, ids):
    from tests.backend.test_draft_plans import worker
    user = worker(workbook_site, "Учебный исполнитель")
    with workbook_site[0].begin() as conn:
        conn.execute(text("INSERT INTO training_site_workers(site_id,slot,user_id) VALUES (:site,1,:user)"),
                     dict(ids, user=user))
    return user


@pytest.mark.parametrize("managed", [True], indirect=True)
def test_workbook_edit_preserves_confirmed_clarifications_and_reopens_only_changed_rows(
    registration, workbook_site, managed
):
    register, engine, admin, ids = registration
    _add_training_worker(workbook_site, ids)
    original, _ = repro29_book()
    (item,) = register(uuid4(), [("synthetic_repro29_v1.xlsx", original)])
    assert process(engine, claim(engine, site_id=ids["site"]), workbook_site[1].state.models)
    path_v1 = BASE + "/" + item["analysis_id"]
    clars_v1 = {c["kind"]: c for c in admin.chief.get(path_v1 + "/clarifications").json()["items"]}
    assert set(clars_v1) >= {"duration", "frequency", "unmarked", "calendar", "maintenance_kind"}

    # Confirm all 5 clarifications (4 with remember=True, frequency with remember=False to test same-book carry-over).
    assert clarify(admin.chief, path_v1, clars_v1["duration"]["id"], action="confirm",
                   option="Указать длительность", value="30", unit="minutes", rows=[4, 5],
                   remember=True).status_code == 200
    assert clarify(admin.chief, path_v1, clars_v1["frequency"]["id"], action="confirm",
                   frequency="1/нед", rows=[6], remember=False).status_code == 200
    assert clarify(admin.chief, path_v1, clars_v1["unmarked"]["id"], action="confirm",
                   option=clars_v1["unmarked"]["options"][0], remember=True).status_code == 200
    assert clarify(admin.chief, path_v1, clars_v1["calendar"]["id"], action="confirm",
                   option="Одно окно в диапазоне", rows=[8], remember=True).status_code == 200
    assert clarify(admin.chief, path_v1, clars_v1["maintenance_kind"]["id"], action="confirm",
                   option="Плановое ТО1", rows=[9], remember=True).status_code == 200

    # Calculate, approve, release and assign work orders on v1.
    plan_api = path_v1 + "/training-plan"
    roster_key = admin.chief.get(plan_api).json()["roster_key"]
    assert roster_key
    assert admin.chief.post(plan_api, json=dict(action="calculate", expected_revision=0,
                                                request_id=str(uuid4()))).status_code == 200
    assert admin.chief.post(plan_api, json=dict(action="approve", expected_revision=1,
                                                request_id=str(uuid4()))).status_code == 200
    assert admin.chief.post(plan_api, json=dict(action="release", expected_revision=2,
                                                request_id=str(uuid4()))).status_code == 200
    assert admin.chief.post(plan_api, json=dict(action="assign", expected_revision=3,
                                                roster_key=roster_key,
                                                request_id=str(uuid4()))).status_code == 200
    with engine.connect() as conn:
        orders_before = conn.scalar(text("SELECT count(*) FROM work_orders WHERE site_id=:site"), ids)
    assert orders_before == 8

    # Edit only unrelated header cell A1 -> version 2, then analyze v2.
    versions_url = f"/api/v1/maintenance/workbooks/{item['book_id']}/versions"
    saved_v2 = admin.chief.post(
        versions_url + "/1/cells",
        params={"include_analysis": "true"},
        json=dict(sheet="ГрафикТО_Репро29", request_id=str(uuid4()),
                  edits=[dict(row=1, values={"A": "Система электроснабжения (ред. 2)"})]),
    )
    assert saved_v2.status_code == 200, saved_v2.text
    v2_meta = saved_v2.json()["workbook"]
    assert v2_meta["version"] == 2

    reg_v2 = admin.chief.post(
        BASE + "/existing",
        json=dict(request_id=str(uuid4()), book_id=item["book_id"], version=2,
                  source_sha256=v2_meta["sha256"], external_consent=False, include_analysis=True),
    )
    assert reg_v2.status_code == 202, reg_v2.text
    analysis_v2 = reg_v2.json()["analysis_id"]
    assert process(engine, claim(engine, site_id=ids["site"]), workbook_site[1].state.models)

    # All 5 clarifications must be carried over (0 open), tasks resolved, orders & v1 bytes preserved.
    path_v2 = BASE + "/" + analysis_v2
    v2_clars = admin.chief.get(path_v2 + "/clarifications").json()["items"]
    open_v2 = [c for c in v2_clars if c.get("status") in (None, "open", "partially_resolved")]
    assert open_v2 == [], f"Unexpected open clarifications on v2: {open_v2}"
    v2_cal = admin.chief.get(path_v2 + "/source-calendar").json()["calendar"]
    v2_tasks = {t["row"]: t for t in v2_cal["tasks"]}
    assert float(v2_tasks[4]["minutes"]) == 30.0 and float(v2_tasks[5]["minutes"]) == 30.0
    assert v2_tasks[6]["frequency"] == "1/нед"
    assert v2_tasks[8]["windows"] == [[5, 10]]
    assert v2_tasks[9]["kind"] == "ТО1"
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM work_orders WHERE site_id=:site"), ids) == orders_before
        assert bytes(conn.scalar(text("""SELECT content FROM source_workbook_versions
            WHERE site_id=:site AND book_id=:book AND version=1"""),
            dict(ids, book=item["book_id"]))) == original

    # Edit v2 -> v3: change row 4 title (still no duration) and set explicit ТО2 on row 9.
    # Only row 4 should reopen; row 5 stays inherited; row 9 uses explicit ТО2.
    saved_v3 = admin.chief.post(
        versions_url + "/2/cells",
        params={"include_analysis": "true"},
        json=dict(sheet="ГрафикТО_Репро29", request_id=str(uuid4()), edits=[
            dict(row=4, values={"B": "Новая операция без нормы"}),
            dict(row=9, values={"C": "ТО2", "T": "ТО2"}),
        ]),
    )
    assert saved_v3.status_code == 200, saved_v3.text
    v3_meta = saved_v3.json()["workbook"]
    assert v3_meta["version"] == 3
    reg_v3 = admin.chief.post(
        BASE + "/existing",
        json=dict(request_id=str(uuid4()), book_id=item["book_id"], version=3,
                  source_sha256=v3_meta["sha256"], external_consent=False, include_analysis=True),
    )
    assert reg_v3.status_code == 202, reg_v3.text
    analysis_v3 = reg_v3.json()["analysis_id"]
    assert process(engine, claim(engine, site_id=ids["site"]), workbook_site[1].state.models)
    path_v3 = BASE + "/" + analysis_v3
    v3_clars = admin.chief.get(path_v3 + "/clarifications").json()["items"]
    open_v3 = [c for c in v3_clars if c.get("status") in (None, "open", "partially_resolved")]
    assert len(open_v3) == 1 and open_v3[0]["kind"] == "duration" and open_v3[0]["affected_rows"] == [4], [
        (c["kind"], c.get("affected_rows"), c.get("status"), c.get("detail")) for c in open_v3
    ]
    v3_tasks = {t["row"]: t for t in admin.chief.get(path_v3 + "/source-calendar").json()["calendar"]["tasks"]}
    assert float(v3_tasks[5]["minutes"]) == 30.0
    assert v3_tasks[9]["kind"] == "ТО2"

    # Resetting an inherited clarification on v3 actually reopens it.
    v3_cal_clar = next(c for c in v3_clars if c["kind"] == "calendar")
    reset_resp = clarify(admin.chief, path_v3, v3_cal_clar["id"], action="reset")
    assert reset_resp.status_code == 200, reset_resp.text
    v3_after_reset = admin.chief.get(path_v3 + "/clarifications").json()["items"]
    reopened = [c for c in v3_after_reset if c["kind"] == "calendar" and c.get("status") == "open"]
    assert reopened and reopened[0]["affected_rows"] == [8]


def tor_schedule_book():
    book = Workbook()
    sheet = book.active
    sheet.title = "График ТО"
    sheet["A1"] = "Система электроснабжения"
    for i, label in enumerate(["№", "Наименование операции", "Вид ТО", "Периодичность", "Время на опер. Ч"], 1):
        sheet.cell(3, i, label)
    sheet.cell(2, 6, "Февраль 2027")
    for day in range(1, 29):
        sheet.cell(3, 5 + day, day)
    marks = [None] * 28
    marks[3] = "ТОР"
    sheet.append(["1.1", "Текущий ремонт насоса", "ТОР", "1/мес", 1.0, *marks])
    marks = [None] * 28
    marks[10] = "ТОр"
    sheet.append(["1.2", "Ревизия клеммника", "ТОр", "1/мес", 0.5, *marks])
    return book_bytes(book)


@pytest.mark.parametrize("managed", [True], indirect=True)
def test_issue48_tor_clarification_choice_is_saved_and_used(registration, workbook_site, managed):
    register, engine, admin, ids = registration
    raw, _ = tor_schedule_book()
    (item,) = register(uuid4(), [("tor_february.xlsx", raw)])
    assert process(engine, claim(engine, site_id=ids["site"]), workbook_site[1].state.models)
    path = BASE + "/" + item["analysis_id"]
    clars = admin.chief.get(path + "/clarifications").json()["items"]
    card = next(c for c in clars if c.get("kind") == "maintenance_kind")
    assert card["affected_rows"] == [4, 5]
    assert card["blocking"] is True
    assert card["options"] == [
        "Плановое ТО1", "Плановое ТО2", "Плановое ТО3",
        "Оставить как ТОР (ремонт, вне графика ТО)",
    ]
    before = admin.chief.get(path + "/source-calendar").json()["calendar"]
    assert not [t for t in before["tasks"] if t.get("row") in (4, 5)]
    waiting = {e["row"]: e for e in before["excluded"] if e.get("row") in (4, 5)}
    assert set(waiting) == {4, 5}
    assert all("уточн" in e["reason"].lower() for e in waiting.values())
    with engine.connect() as conn:
        assert not conn.scalar(text("SELECT count(*) FROM maintenance_types WHERE code='TOP'"))
        unlinked = conn.execute(text("""SELECT operation_template_id FROM site_source_operations
            WHERE site_id=:site AND analysis_id=:id AND source_row IN (4, 5)"""),
            dict(site=ids["site"], id=item["analysis_id"])).all()
        assert len(unlinked) == 2 and all(row[0] is None for row in unlinked)
    response = clarify(admin.chief, path, card["id"], action="confirm",
                       option="Плановое ТО2", rows=[4, 5], remember=True)
    assert response.status_code == 200, response.text
    assert response.json()["rule_id"]
    cal = admin.chief.get(path + "/source-calendar").json()["calendar"]
    tasks = {t["row"]: t for t in cal["tasks"]}
    assert {t["kind"] for t in tasks.values()} == {"ТО2"}
    assert {t["row"] for t in tasks.values()} == {4, 5}
    assert all(t["normalized_kind"] == "TO2" for t in tasks.values())
    assert not [c for c in cal.get("clarifications", [])
                if c.get("kind") == "maintenance_kind" and c.get("status") in (None, "open", "partially_resolved")]
    with engine.connect() as conn:
        answers = conn.scalars(text("""SELECT answer->>'option' FROM site_clarification_rules
            WHERE site_id=:site AND kind='maintenance_kind' AND active"""), dict(site=ids["site"])).all()
        assert "Плановое ТО2" in answers
        assert not conn.scalar(text("SELECT count(*) FROM maintenance_types WHERE code='TOP'"))
        bound = conn.execute(text("""SELECT mt.code FROM site_source_operations f
            JOIN operation_templates o USING(site_id,system_id,operation_template_id)
            JOIN maintenance_types mt USING(maintenance_type_id)
            WHERE f.site_id=:site AND f.analysis_id=:id AND f.source_row IN (4, 5)"""),
            dict(site=ids["site"], id=item["analysis_id"])).scalars().all()
        assert set(bound) == {"TO2"}
    calc = admin.chief.post(path + "/training-plan", json=dict(
        action="calculate", expected_revision=0, request_id=str(uuid4())))
    assert calc.status_code == 200, calc.text

    # The remembered ТО2 rule must apply to the next version without asking again.
    versions = f"/api/v1/maintenance/workbooks/{item['book_id']}/versions"
    saved_v2 = admin.chief.post(
        versions + "/1/cells",
        params={"include_analysis": "true"},
        json=dict(sheet="График ТО", request_id=str(uuid4()),
                  edits=[dict(row=1, values={"A": "Система электроснабжения (v2)"})]),
    )
    assert saved_v2.status_code == 200, saved_v2.text
    v2_meta = saved_v2.json()["workbook"]
    registered_v2 = admin.chief.post(
        BASE + "/existing",
        json=dict(request_id=str(uuid4()), book_id=item["book_id"], version=2,
                  source_sha256=v2_meta["sha256"], external_consent=False, include_analysis=True),
    )
    assert registered_v2.status_code == 202, registered_v2.text
    assert process(engine, claim(engine, site_id=ids["site"]), workbook_site[1].state.models)
    path_v2 = BASE + "/" + registered_v2.json()["analysis_id"]
    cal_v2 = admin.chief.get(path_v2 + "/source-calendar").json()["calendar"]
    assert {t["row"]: t["kind"] for t in cal_v2["tasks"]} == {4: "ТО2", 5: "ТО2"}
    assert not [c for c in cal_v2.get("clarifications", [])
                if c.get("kind") == "maintenance_kind" and c.get("status") in (None, "open", "partially_resolved")]
    assert "registry_issue" not in cal_v2
    with engine.connect() as conn:
        assert not conn.scalar(text("SELECT count(*) FROM maintenance_types WHERE code='TOP'"))


def _prepare_repro29_v1_and_v2(registration, workbook_site):
    register, engine, admin, ids = registration
    _add_training_worker(workbook_site, ids)
    original, _ = repro29_book()
    (item,) = register(uuid4(), [("synthetic_repro29_v1.xlsx", original)])
    assert process(engine, claim(engine, site_id=ids["site"]), workbook_site[1].state.models)
    path_v1 = BASE + "/" + item["analysis_id"]
    clars_v1 = {c["kind"]: c for c in admin.chief.get(path_v1 + "/clarifications").json()["items"]}
    assert clarify(admin.chief, path_v1, clars_v1["duration"]["id"], action="confirm",
                   option="Указать длительность", value="30", unit="minutes", rows=[4, 5],
                   remember=True).status_code == 200
    assert clarify(admin.chief, path_v1, clars_v1["frequency"]["id"], action="confirm",
                   frequency="1/нед", rows=[6], remember=True).status_code == 200
    assert clarify(admin.chief, path_v1, clars_v1["unmarked"]["id"], action="confirm",
                   option=clars_v1["unmarked"]["options"][0], remember=True).status_code == 200
    assert clarify(admin.chief, path_v1, clars_v1["calendar"]["id"], action="confirm",
                   option="Одно окно в диапазоне", rows=[8], remember=True).status_code == 200
    assert clarify(admin.chief, path_v1, clars_v1["maintenance_kind"]["id"], action="confirm",
                   option="Плановое ТО1", rows=[9], remember=True).status_code == 200

    plan_v1 = path_v1 + "/training-plan"
    roster_key = admin.chief.get(plan_v1).json()["roster_key"]
    assert admin.chief.post(plan_v1, json=dict(action="calculate", expected_revision=0, request_id=str(uuid4()))).status_code == 200
    assert admin.chief.post(plan_v1, json=dict(action="approve", expected_revision=1, request_id=str(uuid4()))).status_code == 200
    assert admin.chief.post(plan_v1, json=dict(action="release", expected_revision=2, request_id=str(uuid4()))).status_code == 200
    assert admin.chief.post(plan_v1, json=dict(action="assign", expected_revision=3, roster_key=roster_key, request_id=str(uuid4()))).status_code == 200

    versions_url = f"/api/v1/maintenance/workbooks/{item['book_id']}/versions"
    saved_v2 = admin.chief.post(
        versions_url + "/1/cells",
        params={"include_analysis": "true"},
        json=dict(sheet="ГрафикТО_Репро29", request_id=str(uuid4()),
                  edits=[dict(row=1, values={"A": "Система электроснабжения (v2)"})]),
    )
    assert saved_v2.status_code == 200, saved_v2.text
    v2_meta = saved_v2.json()["workbook"]
    reg_v2 = admin.chief.post(
        BASE + "/existing",
        json=dict(request_id=str(uuid4()), book_id=item["book_id"], version=2,
                  source_sha256=v2_meta["sha256"], external_consent=False, include_analysis=True),
    )
    assert reg_v2.status_code == 202, reg_v2.text
    analysis_v2 = reg_v2.json()["analysis_id"]
    assert process(engine, claim(engine, site_id=ids["site"]), workbook_site[1].state.models)
    path_v2 = BASE + "/" + analysis_v2
    plan_v2 = path_v2 + "/training-plan"
    assert admin.chief.post(plan_v2, json=dict(action="calculate", expected_revision=0, request_id=str(uuid4()))).status_code == 200
    assert admin.chief.post(plan_v2, json=dict(action="approve", expected_revision=1, request_id=str(uuid4()))).status_code == 200
    assert admin.chief.post(plan_v2, json=dict(action="release", expected_revision=2, request_id=str(uuid4()))).status_code == 200
    return dict(item=item, original=original, analysis_v1=item["analysis_id"], analysis_v2=analysis_v2,
                plan_v2=plan_v2, roster_key=roster_key, engine=engine, admin=admin, ids=ids)


@pytest.mark.parametrize("managed", [True], indirect=True)
def test_issue29_replace_previous_orders_flow_and_idempotency(registration, workbook_site, managed):
    ctx = _prepare_repro29_v1_and_v2(registration, workbook_site)
    admin, engine, ids = ctx["admin"], ctx["engine"], ctx["ids"]
    plan_v2, roster_key = ctx["plan_v2"], ctx["roster_key"]

    bad_flag = admin.chief.post(plan_v2, json=dict(
        action="revise", expected_revision=3, request_id=str(uuid4()), replace_previous_orders=True))
    assert bad_flag.status_code == 422

    read_v2 = admin.chief.get(plan_v2).json()
    assert read_v2["previous_orders"]["count"] == 8
    assert read_v2["previous_orders"]["replaceable"] == 8
    assert read_v2["previous_orders"]["blocking"] == 0
    assert read_v2["previous_orders"]["version"] == 1

    no_flag = admin.chief.post(plan_v2, json=dict(
        action="assign", expected_revision=3, roster_key=roster_key, request_id=str(uuid4())))
    assert no_flag.status_code == 409
    assert "8" in no_flag.text and "v1" in no_flag.text

    req_id = str(uuid4())
    ok = admin.chief.post(plan_v2, json=dict(
        action="assign", expected_revision=3, roster_key=roster_key,
        request_id=req_id, replace_previous_orders=True))
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["superseded_orders"] == 8
    assert body["order_count"] == 8

    repeat = admin.chief.post(plan_v2, json=dict(
        action="assign", expected_revision=3, roster_key=roster_key,
        request_id=req_id, replace_previous_orders=True))
    assert repeat.status_code == 200
    assert repeat.json() == body
    mismatch = admin.chief.post(plan_v2, json=dict(
        action="assign", expected_revision=3, roster_key=roster_key,
        request_id=req_id, replace_previous_orders=False))
    assert mismatch.status_code == 409
    again = admin.chief.post(plan_v2, json=dict(
        action="assign", expected_revision=4, roster_key=roster_key,
        request_id=str(uuid4()), replace_previous_orders=True))
    assert again.status_code == 409

    with engine.connect() as conn:
        v1_statuses = conn.scalars(text("""SELECT status FROM work_orders
            WHERE site_id=:site AND operation_snapshot->>'analysis_id'=:a1"""),
            dict(ids, a1=ctx["analysis_v1"])).all()
        assert len(v1_statuses) == 8 and set(v1_statuses) == {"cancelled"}
        v1_assign_statuses = conn.scalars(text("""SELECT wa.status FROM work_assignments wa
            JOIN work_orders o USING(site_id,work_order_id)
            WHERE wa.site_id=:site AND o.operation_snapshot->>'analysis_id'=:a1"""),
            dict(ids, a1=ctx["analysis_v1"])).all()
        assert len(v1_assign_statuses) == 8 and set(v1_assign_statuses) == {"cancelled"}
        v2_snaps = conn.scalars(text("""SELECT operation_snapshot FROM work_orders
            WHERE site_id=:site AND operation_snapshot->>'analysis_id'=:a2 AND status='assigned'"""),
            dict(ids, a2=ctx["analysis_v2"])).all()
        assert len(v2_snaps) == 8
        assert all(s.get("book_id") == ctx["item"]["book_id"] and s.get("book_version") == 2 for s in v2_snaps)
        superseded_audit = conn.scalar(text("""SELECT count(*) FROM audit_events
            WHERE site_id=:site AND entity_type='work_orders' AND action='training_superseded'"""), ids)
        assert superseded_audit == 8
        assert bytes(conn.scalar(text("""SELECT content FROM source_workbook_versions
            WHERE site_id=:site AND book_id=:book AND version=1"""),
            dict(ids, book=ctx["item"]["book_id"]))) == ctx["original"]


@pytest.mark.parametrize("managed", [True], indirect=True)
def test_issue29_started_or_foreign_orders_block_replacement(registration, workbook_site, managed):
    ctx = _prepare_repro29_v1_and_v2(registration, workbook_site)
    admin, engine, ids = ctx["admin"], ctx["engine"], ctx["ids"]
    plan_v2, roster_key = ctx["plan_v2"], ctx["roster_key"]

    with engine.begin() as conn:
        first_wo = conn.scalar(text("""SELECT work_order_id FROM work_orders
            WHERE site_id=:site AND operation_snapshot->>'analysis_id'=:a1
            ORDER BY work_order_id LIMIT 1"""), dict(ids, a1=ctx["analysis_v1"]))
        conn.execute(text("""UPDATE work_orders SET status='in_progress', started_at=now()
            WHERE site_id=:site AND work_order_id=:wo"""), dict(ids, wo=first_wo))

    read_v2 = admin.chief.get(plan_v2).json()
    assert read_v2["previous_orders"]["blocking"] == 1
    blocked = admin.chief.post(plan_v2, json=dict(
        action="assign", expected_revision=3, roster_key=roster_key,
        request_id=str(uuid4()), replace_previous_orders=True))
    assert blocked.status_code == 409
    with engine.connect() as conn:
        cancelled = conn.scalar(text("""SELECT count(*) FROM work_orders
            WHERE site_id=:site AND operation_snapshot->>'analysis_id'=:a1 AND status='cancelled'"""),
            dict(ids, a1=ctx["analysis_v1"]))
        assert cancelled == 0

    with engine.begin() as conn:
        conn.execute(text("""UPDATE work_orders SET status='assigned', started_at=NULL
            WHERE site_id=:site AND work_order_id=:wo"""), dict(ids, wo=first_wo))
        sample = conn.execute(text("""SELECT o.system_id, wa.user_id, wa.start_at, wa.end_at
            FROM work_orders o JOIN work_assignments wa USING(site_id,work_order_id)
            WHERE o.site_id=:site AND o.operation_snapshot->>'analysis_id'=:a1 LIMIT 1"""),
            dict(ids, a1=ctx["analysis_v1"])).mappings().one()
        foreign_wo = uuid4()
        conn.execute(text("""INSERT INTO work_orders(site_id,work_order_id,system_id,origin,status,created_by,
            planned_start_at,planned_end_at,regulatory_deadline_at,required_people_snapshot,norm_hours_snapshot,
            norm_hours_basis_snapshot,operation_snapshot)
            VALUES (:site,:wo,:sys,'manual','assigned',:actor,:s,:e,:e,1,1,'per_person',
                    '{"code":"MANUAL-001","title":"Внеплановый ремонт","training_segment":"manual-foreign"}'::jsonb)"""),
            dict(ids, wo=foreign_wo, sys=sample["system_id"], actor=ids["chief"],
                 s=sample["start_at"], e=sample["end_at"]))
        conn.execute(text("""INSERT INTO work_assignments(site_id,work_order_id,user_id,assigned_by,start_at,end_at,reason)
            VALUES (:site,:wo,:uid,:actor,:s,:e,'Ручной наряд')"""),
            dict(ids, wo=foreign_wo, uid=sample["user_id"], actor=ids["chief"],
                 s=sample["start_at"], e=sample["end_at"]))

    foreign_resp = admin.chief.post(plan_v2, json=dict(
        action="assign", expected_revision=3, roster_key=roster_key,
        request_id=str(uuid4()), replace_previous_orders=True))
    assert foreign_resp.status_code == 409
    assert "MANUAL-001" in foreign_resp.text
    with engine.connect() as conn:
        cancelled = conn.scalar(text("""SELECT count(*) FROM work_orders
            WHERE site_id=:site AND operation_snapshot->>'analysis_id'=:a1 AND status='cancelled'"""),
            dict(ids, a1=ctx["analysis_v1"]))
        assert cancelled == 0

