"""Verification of single-sheet customer schedules, shuffled columns, and 064->065 / undo invariants."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
from io import BytesIO
from uuid import uuid4

from openpyxl import Workbook
import pytest
from sqlalchemy import text

from app.integration.document_worker import claim, process
from tests.backend.test_document_analysis_api import BASE
from tests.backend.test_document_registration import registration
from tests.backend.test_management import managed
from tests.backend.test_runtime_integration import PREFIX, runtime
from tests.backend.test_workbooks import workbook_site


def single_sheet_customer_schedule() -> bytes:
    """Mimics a real single-sheet hierarchical customer workbook without ДЕМО sheets."""
    book = Workbook()
    s = book.active
    s.title = "Эл Гор"
    s["A1"] = "ПЕРЕЧЕНЬ И ПЕРИОДИЧНОСТЬ ВЫПОЛНЕНИЯ РАБОТ ПО ТЕХНИЧЕСКОМУ ОБСЛУЖИВАНИЮ"
    s["A2"] = "Система Электроснабжения"
    s["H2"] = "Январь"
    s.append(["№", "Наименование операции", "Вид ТО", "Периодичность", "Время на опер. Ч", "Деталь", "Наработка часов"])
    row4 = ["1", "Вводное распределительное устройство, щитовое оборудование", None, None, None, None, None, *range(1, 32)]
    s.append(row4)
    marks_daily = ["день\nночь"] * 31
    # Multi-check complex (rows 5..9 checks + rows 10..11 points, duration must NOT be multiplied by 2 checks)
    s.append(["1.1", "Контроль параметров сети", "ТО1", "2/сутки", None, None, None, *marks_daily])
    s.append(["1.2", "Контроль температуры в помещении", "ТО1", "2/сутки", None, None, None, *marks_daily])
    s.append([None, "ГРЩ А", "ТО1", "2/сутки", 0.33, None, None])
    s.append([None, "ВРУ-1", "ТО1", "2/сутки", 0.25, None, None])
    # Monthly window complex
    marks_to2 = [None] * 18 + ["ТО2"] * 13
    s.append(["1.5", "Осмотр и устранение видимых неисправностей", "ТО2", "1/мес", None, None, None, *marks_to2])
    s.append([None, "ГРЩ А", "ТО2", "1/мес", 0.5, None, None])
    # Non-standard mixed Latin/Cyrillic ТOр without January marks
    s.append(["1.15", "Контроль токовой нагрузки", "ТOр", "2/год", None, None, None])
    # Missing periodicity and marks (like 5.1 / 5.2)
    s.append(["5.1", "Проверка записей в журнале ДГУ", "ТО1", None, None, None, None])
    # Weekly operation with non-7-day intervals (5, 13, 21)
    marks_weekly = [None] * 31
    for d in (5, 13, 21):
        marks_weekly[d - 1] = "ТО1"
    s.append(["6.1", "Осмотр электродвигателей ИТП", "ТО1", "1/нед", None, None, None, *marks_weekly])
    s.append([None, "ИТП", "ТО1", "1/нед", 0.5, None, None])
    buf = BytesIO()
    book.save(buf)
    return buf.getvalue()


def shuffled_second_schedule() -> bytes:
    """Independent flat schedule with reordered columns, minutes unit, and explicit month+year in header."""
    book = Workbook()
    s = book.active
    s.title = "ОВиК Февраль"
    s["A1"] = "Система: Вентиляция и кондиционирование"
    s["E1"] = "Февраль 2027"
    s.append(["Периодичность", "Длительность, мин", "Вид ТО", "Наименование работ", *range(1, 29)])
    s.append(["1/нед", 30, "ТО1", "Осмотр приточной установки ПУ-1", *(["ТО1" if d in (3, 10, 17, 24) else None for d in range(1, 29)])])
    s.append(["1/мес", 90, "ТО2", "Чистка фильтров и проверка ремней", *(["ТО2" if 15 <= d <= 20 else None for d in range(1, 29)])])
    s.append(["1/год", None, "ТО3", "Сезонная консервация калорифера"])
    buf = BytesIO()
    book.save(buf)
    return buf.getvalue()


def test_unknown_band_needs_a_decision_and_does_not_multiply():
    from openpyxl import load_workbook
    from app.document_analysis.source_calendar import source_calendar
    book=load_workbook(BytesIO(shuffled_second_schedule()))
    s=book.active
    s["A4"]="По состоянию"
    out=BytesIO()
    book.save(out)
    data=out.getvalue()
    plan=source_calendar(data,sha256(data).hexdigest(),training_site=True,timezone="UTC")
    row=next(op for op in plan["excluded"] if op["row"]==4)
    assert row["windows"]==[[15,20]] and row["readiness"]["calendar"]=="ambiguous"
    assert row["readiness"]["load"] and not row["readiness"]["planning"]
    assert not any(j["row"]==4 for d in plan["days"] for j in d["jobs"])
    for d in range(15,21):
        s.cell(4,4+d,"одно окно")
    out=BytesIO()
    book.save(out)
    data=out.getvalue()
    plan=source_calendar(data,sha256(data).hexdigest(),training_site=True,timezone="UTC")
    assert [j["window"] for d in plan["days"] for j in d["jobs"] if j["row"]==4]==[[15,20]]


@pytest.mark.parametrize("managed", [True], indirect=True)
def test_single_sheet_customer_and_shuffled_workbooks_end_to_end(registration, workbook_site, managed):
    from tests.backend.test_draft_plans import worker

    register, engine, admin, ids = registration
    workers = [worker(workbook_site, f"Trainee {i}") for i in range(3)]
    with engine.begin() as conn:
        for slot, user in enumerate(workers, 1):
            conn.execute(
                text("INSERT INTO training_site_workers(site_id,slot,user_id) VALUES (:site,:slot,:user)"),
                dict(site=ids["site"], slot=slot, user=user),
            )

    listing_meta = admin.chief.get(BASE).json()
    assert listing_meta["external_available"] is False

    # 1. Upload both the hierarchical customer workbook and the shuffled-column workbook without GigaChat
    first_bytes = single_sheet_customer_schedule()
    second_bytes = shuffled_second_schedule()
    items = register(uuid4(), [("График_Эл_Гор.xlsx", first_bytes), ("ОВиК_Февраль.xlsx", second_bytes)])
    assert len(items) == 2
    for _ in items:
        assert process(engine, claim(engine, site_id=ids["site"]), workbook_site[1].state.models)

    # Verify domain entities created in PostgreSQL without inventing equipment rows
    with engine.connect() as conn:
        sys_names = set(conn.scalars(text("SELECT name FROM engineering_systems WHERE site_id=:site AND is_active"), ids))
        assert {"Система Электроснабжения", "Вентиляция и кондиционирование"} <= sys_names
        assert conn.scalar(text("SELECT count(*) FROM operation_templates WHERE site_id=:site AND is_active"), ids) == 8
        assert conn.scalar(text("SELECT count(*) FROM equipment WHERE site_id=:site"), ids) == 0

    # Verify customer schedule complex grouping, provenance, and warnings
    p1 = BASE + "/" + items[0]["analysis_id"]
    run1 = admin.chief.get(p1).json()
    assert run1["manifest"]["mapped"] >= 32
    assert run1["manifest"]["school_operations"] == 5
    cal1 = admin.chief.get(p1 + "/source-calendar").json()["calendar"]
    annual,missing=cal1["excluded"]
    assert annual["section"].startswith("Вводное") and annual["section_cell"]=="B4"
    assert annual["kind"]=="ТOр" and annual["normalized_kind"]=="TOP"
    assert annual["readiness"]["period"]=="unmarked" and annual["readiness"]["recognized"]
    assert not annual["readiness"]["complete"] and not annual["readiness"]["release"]
    assert "frequency" in missing["issues"] and "calendar" in missing["issues"]
    review=admin.chief.get(p1+"/candidates?view=review").json()
    assert review["total"] < 10
    assert any(n.get("calendar_issue")=="Не указаны периодичность и отметки на месяц" for n in review["items"])
    all_values=admin.chief.get(p1+"/candidates?limit=100").json()
    assert all_values["total"]==run1["manifest"]["candidate_count"]
    assert any(n["kind"]=="mark" and n["effect"]=="calendar" for n in all_values["items"])
    assert cal1["month"] == "2027-01" and cal1["training"] is True
    assert cal1["scenario"]["unconfirmed"] is True
    # Complex 1.1+1.2 with ГРЩ А (0.33h) + ВРУ-1 (0.25h) = 0.58h = 34.8 min (NOT multiplied by 2 sub-checks!)
    assert float(cal1["tasks"][0]["minutes"]) == pytest.approx(34.8)
    reasons = {e["title"]: e["reason"] for e in cal1["excluded"]}
    assert reasons["Проверка записей в журнале ДГУ"] == "Не указаны периодичность и отметки на месяц"
    assert reasons["Контроль токовой нагрузки"] == "Нет отметок на месяц"
    assert any("ТOр" in note for note in cal1["review"])
    assert any("интервалы отличаются от 7 дней" in note for note in cal1["review"])
    assert any("время не умножалось" in note for note in cal1["review"])

    # Verify second independent shuffled-column workbook + scenario configuration + full execution cycle
    p2 = BASE + "/" + items[1]["analysis_id"]
    cal2 = admin.chief.get(p2 + "/source-calendar").json()["calendar"]
    assert cal2["month"] == "2027-02" and len(cal2["days"]) == 28
    assert [t["minutes"] for t in cal2["tasks"]] == [30, 90]

    api2 = p2 + "/training-plan"
    cfg = admin.chief.post(
        api2,
        json=dict(action="configure", expected_revision=0, request_id=str(uuid4()), shift_hours=18, to_share=0.5),
    )
    assert cfg.status_code == 200 and cfg.json()["revision"] == 1
    updated_cal2 = admin.chief.get(p2 + "/source-calendar").json()["calendar"]
    assert updated_cal2["capacity"] == 540 and updated_cal2["reserve"] == 540

    for rev, action in ((1, "approve"), (2, "release"), (3, "assign")):
        payload = dict(action=action, expected_revision=rev, request_id=str(uuid4()))
        if action == "assign":
            payload["roster_key"] = admin.chief.get(api2).json()["roster_key"]
        res = admin.chief.post(api2, json=payload)
        assert res.status_code == 200, res.text

    jobs = admin.chief.get(api2).json()["jobs"]
    assert len(jobs) == 5
    first_job = jobs[0]
    task_url = PREFIX + "/tasks/" + first_job["task_id"]

    # Undo while tasks are only 'assigned' is tested separately; here start & complete a task and verify undo blocks!
    with closing(workbook_site[3](workers[first_job["worker"] - 1] + "@example.test")) as tech:
        started = tech.post(task_url + "/start", json={"expected_revision": 1})
        assert started.status_code == 200, started.text
        # P2 check: once execution has started, undo MUST refuse with 409
        cur_rev = admin.chief.get(p2).json()["revision"]
        blocked_undo = admin.chief.post(
            p2 + "/undo", json=dict(request_id=str(uuid4()), expected_revision=cur_rev)
        )
        assert blocked_undo.status_code == 409
        data = started.json()
        chk = data["execution"]["checklist"][0]
        reported = tech.put(
            task_url + "/report",
            json=dict(
                expected_revision=data["task"]["revision"],
                narrative="Фильтры и ремни проверены",
                answers={chk["id"]: "Норма"},
                readings=[],
            ),
        )
        assert reported.status_code == 200
        submitted = tech.post(task_url + "/submit", json=dict(expected_revision=reported.json()["task"]["revision"]))
        assert submitted.status_code == 200
        sub_data = submitted.json()

    reviewed = admin.chief.post(
        task_url + "/review",
        json=dict(
            expected_revision=sub_data["task"]["revision"],
            execution_id=sub_data["execution"]["id"],
            verdict="accepted",
            reason="Принято главным инженером",
        ),
    )
    assert reviewed.status_code == 200 and reviewed.json()["task"]["state"] == "accepted"


@pytest.mark.parametrize("managed", [True], indirect=True)
def test_p1_backfill_064_to_065_and_p2_undo_revokes_untouched_assigned_orders(registration, workbook_site, managed):
    from tests.backend.test_draft_plans import worker

    register, engine, admin, ids = registration
    workers = [worker(workbook_site, f"Slot {i}") for i in range(3)]
    with engine.begin() as conn:
        for slot, user in enumerate(workers, 1):
            conn.execute(
                text("INSERT INTO training_site_workers(site_id,slot,user_id) VALUES (:site,:slot,:user)"),
                dict(site=ids["site"], slot=slot, user=user),
            )

    raw = shuffled_second_schedule()
    req_id = uuid4()
    (item,) = register(req_id, [("legacy_064.xlsx", raw)])
    assert process(engine, claim(engine, site_id=ids["site"]), workbook_site[1].state.models)
    path = BASE + "/" + item["analysis_id"]
    api = path + "/training-plan"

    # Create draft revision 1, then simulate pre-065 state (NULL registry columns in site_source_operations)
    assert admin.chief.post(api, json=dict(action="calculate", expected_revision=0, request_id=str(uuid4()))).status_code == 200
    with engine.begin() as conn:
        conn.execute(
            text("""UPDATE site_source_operations
                SET system_id=NULL, system_revision=NULL, operation_template_id=NULL, operation_revision=NULL
                WHERE site_id=:site AND analysis_id=:id"""),
            dict(ids, id=item["analysis_id"]),
        )

    # P1 check 1: modifying the pre-065 draft backfills links automatically instead of failing with 409
    approved = admin.chief.post(api, json=dict(action="approve", expected_revision=1, request_id=str(uuid4())))
    assert approved.status_code == 200, approved.text
    with engine.connect() as conn:
        unlinked = conn.scalar(
            text("""SELECT count(*) FROM site_source_operations
                WHERE site_id=:site AND analysis_id=:id AND NOT (operation ? 'reason') AND operation_template_id IS NULL"""),
            dict(ids, id=item["analysis_id"]),
        )
        assert unlinked == 0

    # P1 check 2: clearing links again and replaying the exact same registration request_id also restores links
    with engine.begin() as conn:
        conn.execute(
            text("""UPDATE site_source_operations
                SET system_id=NULL, system_revision=NULL, operation_template_id=NULL, operation_revision=NULL
                WHERE site_id=:site AND analysis_id=:id"""),
            dict(ids, id=item["analysis_id"]),
        )
    register(req_id, [("legacy_064.xlsx", raw)])
    with engine.connect() as conn:
        unlinked_after_replay = conn.scalar(
            text("""SELECT count(*) FROM site_source_operations
                WHERE site_id=:site AND analysis_id=:id AND NOT (operation ? 'reason') AND operation_template_id IS NULL"""),
            dict(ids, id=item["analysis_id"]),
        )
        assert unlinked_after_replay == 0

    # Release & assign tasks, then test concurrent/safe undo revoking untouched 'assigned' orders
    assert admin.chief.post(api, json=dict(action="release", expected_revision=2, request_id=str(uuid4()))).status_code == 200
    rkey = admin.chief.get(api).json()["roster_key"]
    assert admin.chief.post(
        api, json=dict(action="assign", expected_revision=3, request_id=str(uuid4()), roster_key=rkey)
    ).status_code == 200

    run_rev = admin.chief.get(path).json()["revision"]
    undone = admin.chief.post(path + "/undo", json=dict(request_id=str(uuid4()), expected_revision=run_rev))
    assert undone.status_code == 200, undone.text
    assert undone.json()["manifest"]["cancelled_orders"] == 5

    with engine.connect() as conn:
        statuses = set(
            conn.scalars(
                text("SELECT status FROM work_orders WHERE site_id=:site AND operation_snapshot->>'analysis_id'=:id"),
                dict(ids, id=item["analysis_id"]),
            )
        )
        assert statuses == {"cancelled"}
        active_assigns = conn.scalar(
            text("""SELECT count(*) FROM work_assignments a JOIN work_orders w USING(site_id,work_order_id)
                WHERE a.site_id=:site AND w.operation_snapshot->>'analysis_id'=:id AND a.status NOT IN ('cancelled','declined')"""),
            dict(ids, id=item["analysis_id"]),
        )
        assert active_assigns == 0

    # Historical version read & Excel export of dispatched revision 4 remain accessible!
    assert admin.chief.get(api + "?revision=4").status_code == 200
    assert admin.chief.get(api + "/export.xlsx?revision=4").status_code == 200
