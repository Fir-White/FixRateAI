"""Order-table routes and write boundaries."""
from calendar import isleap
from datetime import date, datetime, time, timedelta
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
import io
from uuid import uuid4
from zipfile import ZipFile
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import event, text

from app.integration.demo import demo_id
from app.main import create_app
from app.manage import seed_demo
from tests.backend.test_installation_bootstrap import installation

BASE = "/api/v1/maintenance/planning/order-table"
API = "/api/v1/maintenance"
TASK = str(demo_id("assignment-order"))
PASSWORD = "Synthetic-order-table-fixture-2026!"


def test_order_table_contract_is_registered():
    app = create_app()
    routes = {(route.path, method) for route in app.routes for method in getattr(route, "methods", ())}
    assert {(BASE, "GET"), (BASE + "/bindings", "GET"), (BASE + "/preview", "POST"),
            (BASE + "/apply", "POST"), (BASE + "/export.xlsx", "GET")} <= routes


def test_apply_schedule_with_shifted_headers_on_two_sheets(lab):
    from app.catalog_excel import write_workbook

    engine, _, chief, demo_day, _ = lab
    binding = chief.get(BASE + "/bindings", params={"q": "ALG03"}).json()["items"][0]
    upcoming = (demo_day.replace(day=1) + timedelta(days=32)).replace(day=1)
    first, second, third = (upcoming + timedelta(days=offset) for offset in range(3))
    headers = ["Заметки", "Начало", "Код операции", "Инвентарный номер", "Крайний срок", "Код работы"]
    data = write_workbook({
        "Первая площадка": [["Годовой план"], [], headers,
                            ["", local(first), binding["code"], binding["asset_code"], str(first), "ALT-1"]],
        "Вторая площадка": [headers, ["", local(second), "", binding["asset_code"], str(second), "ALT-2"]],
    })
    root = API + "/workbooks"
    uploaded = chief.post(root, files={"file": ("Layout.xlsx", data)}, data={"document_type": "maintenance_schedule"})
    assert uploaded.status_code == 201, uploaded.text
    book = uploaded.json()["book_id"]
    path = f"{root}/{book}/versions/1"
    check = chief.get(path + "/schedule-check")
    assert check.status_code == 200, check.text
    assert check.json()["issues"][0] | {"message": ""} == {
        "message": "", "sheet": "Вторая площадка", "row": 2, "column": "C", "offset": 0,
        "task_id": None, "task_title": None,
    }
    saved = chief.post(path + "/cells", json=dict(sheet="Вторая площадка", request_id=str(uuid4()),
                      sync_schedule=True, edits=[dict(row=2, values={"C": binding["code"]})]))
    assert saved.status_code == 200, saved.text
    assert saved.json()["schedule"]["added"] == 2
    with engine.connect() as conn:
        links = conn.execute(text("""
            SELECT e.planned_date,o.operation_snapshot->'workbook_schedule'->>'sheet' AS source_sheet
            FROM source_workbook_schedule_rows r JOIN work_orders o USING(site_id,work_order_id)
            JOIN schedule_entries e USING(site_id,schedule_entry_id) WHERE r.book_id=:book ORDER BY e.planned_date
        """), {"book": book}).all()
    assert links == [(first, "Первая площадка"), (second, "Вторая площадка")]

    other = write_workbook({"Другое здание": [headers,
                           ["", local(third), binding["code"], binding["asset_code"], str(third), "ALT-3"]]})
    uploaded_other = chief.post(root, files={"file": ("Second.xlsx", other)}, data={"document_type": "maintenance_schedule"})
    assert uploaded_other.status_code == 201, uploaded_other.text
    other_book = uploaded_other.json()["book_id"]
    saved_other = chief.post(f"{root}/{other_book}/versions/1/cells", json=dict(sheet="Другое здание",
                             request_id=str(uuid4()), sync_schedule=True))
    assert saved_other.status_code == 200, saved_other.text
    with engine.connect() as conn:
        plans = conn.execute(text("""
            SELECT count(DISTINCT e.schedule_plan_id),count(*)
            FROM source_workbook_schedule_rows r JOIN work_orders o USING(site_id,work_order_id)
            JOIN schedule_entries e USING(site_id,schedule_entry_id) WHERE r.book_id IN (:first,:second)
        """), {"first": book, "second": other_book}).one()
    assert plans == (1, 3)


def test_save_excel_schedule_updates_real_calendar_once(lab):
    from app.catalog_excel import write_workbook
    from app.integration.workbook_schedule import SCHEDULE_HEADERS, SCHEDULE_SHEET

    engine, app, chief, demo_day, _ = lab
    binding = next(item for item in chief.get(BASE + "/bindings", params={"q": "ALG03"}).json()["items"]
                   if item["binding_id"] == str(demo_id("assignment-binding")))
    day = demo_day + timedelta(days=3)
    stable = "PPR-1"
    data = write_workbook({SCHEDULE_SHEET: [SCHEDULE_HEADERS, [stable, binding["asset_code"], binding["code"],
        local(day), str(day), "1.25", "Original note"]]})
    root = API + "/workbooks"
    response = chief.post(root, files={"file": ("Schedule.xlsx", data)}, data={"document_type": "other"})
    assert response.status_code == 201, response.text
    book = response.json()["book_id"]
    by_version = f"{root}/{book}/versions"

    def count():
        with engine.connect() as conn:
            return conn.scalar(text("SELECT count(*) FROM source_workbook_schedule_rows WHERE book_id=:book"), {"book": book})

    check = chief.get(by_version + "/1/schedule-check", params={"document_type": "maintenance_schedule"})
    assert check.status_code == 200, check.text
    assert check.json()["state"] == "ready" and count() == 0
    with closing(TestClient(app)) as engineer, closing(TestClient(app)) as director:
        sign_in(engineer, "engineer")
        sign_in(director, "director")
        assert engineer.get(root + "/schedules").status_code == 200
        assert engineer.get(by_version + "/1/schedule-check").status_code == 200
        assert director.get(root + "/schedules").status_code == 403
        assert director.get(API + "/ui/calendar", params=dict(year=day.year, month=day.month)).status_code == 200
        for user in (engineer, director):
            assert user.post(by_version + "/1/cells", json=dict(sheet=SCHEDULE_SHEET, request_id=str(uuid4()),
                             sync_schedule=True)).status_code == 403

    command = dict(sheet=SCHEDULE_SHEET, request_id=str(uuid4()), sync_schedule=True,
                   expected_type="other", document_type="maintenance_schedule")
    first = chief.post(by_version + "/1/cells", json=command)
    assert first.status_code == 200, first.text
    assert first.json()["schedule"]["state"] == "updated" and first.json()["schedule"]["added"] == 1
    assert chief.post(by_version + "/1/cells", json=command).json() == first.json()
    assert count() == 1
    assert chief.post(by_version + "/1/cells", json=dict(sheet=SCHEDULE_SHEET, request_id=str(uuid4()),
                      sync_schedule=True)).json()["schedule"]["state"] == "current"
    assert chief.patch(f"{root}/{book}/type", json=dict(expected_type="maintenance_schedule",
                       document_type="other")).status_code == 409
    calendar = chief.get(API + "/ui/calendar", params=dict(year=day.year, month=day.month))
    with engine.connect() as conn:
        projected = conn.execute(text("""SELECT o.work_order_id,e.schedule_entry_id,e.planned_date
            FROM source_workbook_schedule_rows s JOIN work_orders o USING(site_id,work_order_id)
            JOIN schedule_entries e USING(site_id,schedule_entry_id) WHERE s.book_id=:book"""), {"book": book}).one()
    task = str(projected.work_order_id)
    assert projected.planned_date == day and any(item["taskId"] == task for item in calendar.json())
    load = chief.get(f"{API}/planning/workload", params=dict(year=day.year, month=day.month))
    assert load.status_code == 200, load.text
    day_load = next(item for item in load.json()["days"] if item["date"] == str(day))
    counted = [row for row in day_load["occurrences"] if row["occurrence_id"] == str(projected.schedule_entry_id)]
    assert len(counted) == 1 and float(counted[0]["person_hours"]) == 2
    listing = chief.get(root + "/schedules", params=dict(q="schedule", kind="maintenance_schedule"))
    assert listing.status_code == 200, listing.text
    assert listing.json()["items"][0]["state"] == "current"

    move = dict(sheet=SCHEDULE_SHEET, request_id=str(uuid4()), sync_schedule=True,
                edits=[dict(row=2, values={"D": local(day, 11)})])
    second = chief.post(by_version + "/1/cells", json=move)
    assert second.status_code == 200, second.text
    assert second.json()["workbook"]["version"] == 2 and second.json()["schedule"]["changed"] == 1
    assert chief.post(by_version + "/1/cells", json={**move, "request_id":str(uuid4())}).status_code == 409
    assert chief.get(f"{API}/ui/tasks/{task}").json()["task"]["scheduledStart"][:16] == local(day, 11)
    assert chief.get(by_version + "/1/xlsx").content == data
    invalid = chief.post(by_version + "/2/cells", json=dict(sheet=SCHEDULE_SHEET, request_id=str(uuid4()),
                         sync_schedule=True, edits=[dict(row=2, values={"C":"unknown"})]))
    assert invalid.status_code == 200, invalid.text
    assert invalid.json()["workbook"]["version"] == 3
    assert invalid.json()["schedule"]["state"] == "requires_review"
    assert invalid.json()["schedule"]["issues"][0]["column"] == "C" and count() == 1
    assert chief.get(f"{API}/ui/tasks/{task}").json()["task"]["scheduledStart"][:16] == local(day, 11)

    copy = write_workbook({SCHEDULE_SHEET: [SCHEDULE_HEADERS, ["PPR-2", binding["asset_code"], binding["code"],
        local(day, 14), str(day), "1.25", "Same calendar slot"]]})
    duplicate = chief.post(root, files={"file": ("Another schedule.xlsx", copy)},
                           data={"document_type": "maintenance_schedule"}).json()["book_id"]
    blocked = chief.post(f"{root}/{duplicate}/versions/1/cells", json=dict(sheet=SCHEDULE_SHEET,
                         request_id=str(uuid4()), sync_schedule=True))
    assert blocked.status_code == 200, blocked.text
    assert blocked.json()["schedule"]["state"] == "requires_review"
    assert [item["taskId"] for item in chief.get(API + "/ui/calendar", params=dict(year=day.year, month=day.month)).json()
            if item["occurrenceDate"] == str(day) and item["operationCode"] == binding["code"]] == [task]

    live = chief.get(f"{API}/ui/tasks/{task}").json()["task"]
    external_request, external = preview(chief, dict(kind="existing", task_id=task,
        expected_revision=live["revision"], note="Уточнено в нарядах"))
    assert external["can_apply"], external
    applied = chief.post(BASE + "/apply", json=apply_data(external_request, external))
    assert applied.status_code == 200, applied.text
    confirmed_order = chief.get(f"{API}/ui/tasks/{task}").json()["task"]
    stale = chief.post(by_version + "/3/cells", json=dict(sheet=SCHEDULE_SHEET, request_id=str(uuid4()),
                       sync_schedule=True, edits=[dict(row=2, values={"C": binding["code"]})]))
    assert stale.status_code == 200, stale.text
    assert stale.json()["workbook"]["version"] == 4
    assert stale.json()["schedule"]["state"] == "requires_review"
    assert stale.json()["schedule"]["issues"][0]["column"] == "G"
    assert "Наряд изменился вне Excel" in stale.json()["schedule"]["issues"][0]["message"]
    assert_same_order(chief.get(f"{API}/ui/tasks/{task}").json()["task"], confirmed_order)
    matched = chief.post(by_version + "/4/cells", json=dict(sheet=SCHEDULE_SHEET, request_id=str(uuid4()),
                         sync_schedule=True, edits=[dict(row=2, values={"G": "Уточнено в нарядах"})]))
    assert matched.status_code == 200, matched.text
    assert matched.json()["workbook"]["version"] == 5 and matched.json()["schedule"]["state"] == "current"
    assert chief.get(by_version + "/5/schedule-check").json()["state"] == "current"
    assert chief.get(root + "/schedules", params=dict(q="schedule")).json()["items"][0]["state"] == "current"
    assert count() == 1
    assert chief.delete(f"{root}/{book}", params={"expected_version": 5}).status_code == 204
    assert chief.get(by_version + "/5/xlsx").status_code == 404
    assert [item["taskId"] for item in chief.get(API + "/ui/calendar", params=dict(year=day.year, month=day.month)).json()
            if item["occurrenceDate"] == str(day) and item["operationCode"] == binding["code"]] == [task]
    assert_same_order(chief.get(f"{API}/ui/tasks/{task}").json()["task"], confirmed_order)


def test_workbook_calendar_conflict_preserves_saved_excel_and_previous_calendar(lab, monkeypatch):
    from app.catalog_excel import write_workbook
    from app.integration import workbook_schedule

    engine, _, chief, demo_day, _ = lab
    binding = chief.get(BASE + "/bindings", params={"q": "ALG03"}).json()["items"][0]
    first, second = demo_day + timedelta(days=5), demo_day + timedelta(days=6)
    sheet = workbook_schedule.SCHEDULE_SHEET
    original = write_workbook({sheet: [workbook_schedule.SCHEDULE_HEADERS,
        ["original", binding["asset_code"], binding["code"], local(first), str(first), "2", "Прежняя заметка"]]})
    files = API + "/workbooks"
    uploaded = chief.post(files, files={"file": ("Retry-PPR.xlsx", original)},
                          data={"document_type": "maintenance_schedule"})
    assert uploaded.status_code == 201, uploaded.text
    book = uploaded.json()["book_id"]
    versions = f"{files}/{book}/versions"
    base = dict(sheet=sheet, sync_schedule=True)
    initial = chief.post(versions + "/1/cells", json=dict(base, request_id=str(uuid4())))
    assert initial.json()["schedule"]["state"] == "updated", initial.text

    def current_calendar():
        with engine.connect() as conn:
            return conn.execute(text("""SELECT s.row_key,s.work_order_id,
                o.operation_snapshot->>'worksheet_note' AS note,
                o.revision,e.revision AS entry_revision,s.order_revision AS linked_order_revision,
                s.entry_revision AS linked_entry_revision
                FROM source_workbook_schedule_rows s JOIN work_orders o USING(site_id,work_order_id)
                JOIN schedule_entries e USING(site_id,schedule_entry_id)
                WHERE s.book_id=:book ORDER BY s.row_key"""), dict(book=book)).all()

    def calendar_versions():
        with engine.connect() as conn:
            return conn.execute(text("""SELECT schedule_checked_version,schedule_applied_version
                FROM source_workbooks WHERE book_id=:book"""), dict(book=book)).one()

    before = current_calendar()
    real_publish = workbook_schedule._publish

    def conflict_after_calendar_writes(v, book_id, version, changes):
        real_publish(v, book_id, version, changes)
        assert v.session.scalar(text("SELECT count(*) FROM source_workbook_schedule_rows WHERE book_id=:book"),
                                dict(book=book_id)) == 2
        raise HTTPException(409, "Календарь изменился параллельно. Повторите обновление расписания.")

    command = dict(base, request_id=str(uuid4()), edits=[dict(row=2, values={"G": "Новая заметка"})],
                   added=[dict(A="new", B=binding["asset_code"], C=binding["code"],
                               D=local(second), E=str(second), F="2")])
    with monkeypatch.context() as patch:
        patch.setattr(workbook_schedule, "_publish", conflict_after_calendar_writes)
        saved = chief.post(versions + "/1/cells", json=command)
    assert saved.status_code == 200, saved.text
    assert saved.json()["workbook"]["version"] == 2
    assert saved.json()["schedule"]["state"] == "update_failed"
    assert chief.get(versions + "/2/schedule-check").json()["state"] == "update_failed"
    assert chief.get(files + "/schedules", params={"q": "Retry-PPR"}).json()["items"][0]["state"] == "update_failed"
    cells = chief.get(versions + "/2/cells").json()["rows"]
    assert next(row for row in cells if row["number"] == 2)["values"]["G"] == "Новая заметка"
    assert chief.get(versions + "/1/xlsx").content == original
    assert current_calendar() == before
    assert calendar_versions() == (2, 1)
    assert chief.post(versions + "/1/cells", json=command).json() == saved.json()
    assert current_calendar() == before
    with engine.begin() as conn:
        conn.execute(text("UPDATE work_orders SET status='assigned' WHERE work_order_id=:task"), dict(task=before[0][1]))
    refresh = chief.get(versions + "/2/schedule-check").json()
    assert refresh["state"] == "update_failed" and refresh["issue_count"] == 2
    assert refresh["issues"][0] == saved.json()["schedule"]["issues"][0]
    assert refresh["issues"][1]["column"] == "G" and refresh["issues"][1]["task_id"] == str(before[0][1])
    with engine.begin() as conn:
        conn.execute(text("UPDATE work_orders SET status='draft' WHERE work_order_id=:task"), dict(task=before[0][1]))

    retried = chief.post(versions + "/2/cells", json=dict(base, request_id=str(uuid4())))
    assert retried.status_code == 200, retried.text
    assert retried.json()["workbook"]["version"] == 2
    assert retried.json()["schedule"]["state"] == "updated"
    assert (retried.json()["schedule"]["added"], retried.json()["schedule"]["changed"]) == (1, 1)
    projected = current_calendar()
    assert all(row.revision == row.linked_order_revision and row.entry_revision == row.linked_entry_revision for row in projected)
    rows = {row.row_key: (row.work_order_id, row.note, row.revision, row.entry_revision) for row in projected}
    assert rows["original"] == (before[0][1], "Новая заметка", before[0][3] + 1, before[0][4] + 1)
    assert set(rows) == {"new", "original"}
    assert calendar_versions() == (2, 2)
    assert chief.get(versions + "/2/schedule-check").json()["state"] == "current"
    assert [item["version"] for item in chief.get(versions).json()["items"]] == [2, 1]


def test_workbook_calendar_keeps_local_night_boundaries_and_rejects_cross_book_overlap(lab):
    from app.catalog_excel import write_workbook
    from app.integration.workbook_schedule import SCHEDULE_HEADERS, SCHEDULE_SHEET

    engine, _, chief, demo_day, tz = lab
    binding = chief.get(BASE + "/bindings", params={"q": "ALG03"}).json()["items"][0]
    year = next(value for value in range(demo_day.year + 2, demo_day.year + 10) if isleap(value))
    dec, jan, feb, mar = date(year - 1, 12, 31), date(year, 1, 1), date(year, 2, 29), date(year, 3, 1)
    files = API + "/workbooks"

    def upload_schedule(filename, rows):
        response = chief.post(files, files={"file": (filename, write_workbook({SCHEDULE_SHEET: [SCHEDULE_HEADERS, *rows]}))},
                              data={"document_type": "maintenance_schedule"})
        assert response.status_code == 201, response.text
        return response.json()["book_id"]

    def row(key, start, due):
        return [key, binding["asset_code"], binding["code"], start, str(due), "2", ""]

    def save(book, version, **kwargs):
        response = chief.post(f"{files}/{book}/versions/{version}/cells", json=dict(
            sheet=SCHEDULE_SHEET, sync_schedule=True, request_id=str(uuid4()), **kwargs))
        assert response.status_code == 200, response.text
        return response.json()["schedule"]

    book = upload_schedule("Night boundaries.xlsx", [
        row("year_boundary", f"{year-1}-02-29T23:30", jan),
        row("month_boundary", f"{feb}T23:30", f"{year}-02-30"),
    ])
    invalid = save(book, 1)
    assert invalid["state"] == "needs_data"
    assert [(item["row"], item["column"]) for item in invalid["issues"]] == [(2, "D"), (3, "E")]
    corrected = save(book, 1, edits=[dict(row=2, values={"D": f"{dec}T23:30"}), dict(row=3, values={"E": str(mar)})])
    assert corrected["state"] == "updated" and corrected["added"] == 2

    second = upload_schedule("Overlapping night.xlsx", [
        row("overlap", f"{jan}T00:15", jan),
        row("independent", f"{mar}T00:30", mar),
    ])
    denied = save(second, 1)
    assert denied["state"] == "requires_review" and denied["added"] == 0
    assert [(item["row"], item["column"]) for item in denied["issues"]] == [(2, "D")]
    assert "Оборудование занято" in denied["issues"][0]["message"]

    def projected():
        with engine.connect() as conn:
            return {row.row_key: row for row in conn.execute(text("""SELECT s.row_key,s.work_order_id,e.planned_date,
                p.period_year,p.period_month,o.planned_start_at,o.planned_end_at,e.regulatory_deadline_on
                FROM source_workbook_schedule_rows s JOIN work_orders o USING(site_id,work_order_id)
                JOIN schedule_entries e USING(site_id,schedule_entry_id)
                JOIN schedule_plans p USING(site_id,schedule_plan_id)
                WHERE s.book_id IN (:first,:second)"""), dict(first=book, second=second))}

    before = projected()
    assert set(before) == {"year_boundary", "month_boundary"}
    for key, start, end in [("year_boundary", dec, jan), ("month_boundary", feb, mar)]:
        work = before[key]
        assert (work.period_year, work.period_month, work.planned_date) == (start.year, start.month, start)
        assert work.planned_start_at.astimezone(tz) == datetime.combine(start, time(23, 30), tz)
        assert work.planned_end_at.astimezone(tz) == datetime.combine(end, time(0, 30), tz)
        assert work.regulatory_deadline_on == end
        calendar = chief.get(API + "/ui/calendar", params=dict(year=start.year, month=start.month))
        assert calendar.status_code == 200, calendar.text
        assert any(item["taskId"] == str(work.work_order_id) and item["occurrenceDate"] == str(start)
                   for item in calendar.json())

    adjacent = save(second, 1, edits=[dict(row=2, values={"D": f"{jan}T00:30"})])
    assert adjacent["state"] == "updated" and adjacent["added"] == 2
    after = projected()
    assert set(after) == {"year_boundary", "month_boundary", "overlap", "independent"}
    assert {key: after[key] for key in before} == before

    completed = before["year_boundary"].work_order_id
    with engine.begin() as conn:
        conn.execute(text("""UPDATE work_orders SET status='completed',started_at=planned_start_at,
            completed_at=planned_end_at,revision=revision+1 WHERE work_order_id=:task"""), dict(task=completed))

    def finished_order():
        with engine.connect() as conn:
            return conn.scalar(text("SELECT to_jsonb(o) FROM work_orders o WHERE work_order_id=:task"),
                               dict(task=completed))

    historical = finished_order()
    blocked = save(book, 2, edits=[dict(row=2, values={"G": "Отметка в Excel после завершения"})])
    assert blocked["state"] == "requires_review" and blocked["changed"] == 0
    assert blocked["issues"][0]["task_id"] == str(completed)
    assert blocked["issues"][0]["column"] == "G"
    assert "Наряд завершён" in blocked["issues"][0]["message"]
    assert finished_order() == historical
    assert projected() == after


@pytest.fixture
def lab(installation, monkeypatch):
    engine, _ = installation
    for name in ("FIXRATE_ACTIVE_ROLES", "FIXRATE_DEMO_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    seed_demo(engine, PASSWORD)
    with engine.begin() as conn:
        conn.execute(text("""UPDATE maintenance_rules SET schedule_parameters =
            schedule_parameters || '{"methodology_ref":"TEST: проверенный регламент"}'::jsonb
            WHERE maintenance_rule_id=:id"""), dict(id=demo_id("assignment-rule")))
        day, tz = conn.execute(text("""
            SELECT e.planned_date,s.timezone FROM schedule_entries e JOIN sites s USING(site_id)
            WHERE e.schedule_entry_id=:id"""), dict(id=demo_id("assignment-entry"))).one()
    app = create_app(engine)
    with TestClient(app) as chief:
        sign_in(chief, "chief_engineer")
        yield engine, app, chief, day, ZoneInfo(tz)


def sign_in(client, role):
    role = "executive" if role == "director" else role
    auth = client.post("/api/v1/auth/login", json=dict(email=f"fixrate-demo-{role}@example.test", password=PASSWORD))
    assert auth.status_code == 200
    client.headers["X-CSRF-Token"] = auth.json()["csrfToken"]


def local(day, hour=10):
    return datetime.combine(day, time(hour)).isoformat(timespec="minutes")


def preview(client, *changes):
    request = dict(changes=list(changes), reason="TEST: проверка рабочего окна")
    reply = client.post(BASE + "/preview", json=request)
    assert reply.status_code == 200
    return request, reply.json()


def apply_data(request, plan, **kwargs):
    return dict(request, preview_digest=plan["preview_digest"], idempotency_key=str(uuid4()), **kwargs)


def assert_same_order(actual, expected):
    # The minute countdown is computed on read, not saved as part of the order.
    assert {key: value for key, value in actual.items() if key != "deadlineRemainingMinutes"} == {
        key: value for key, value in expected.items() if key != "deadlineRemainingMinutes"
    }


def test_preview_apply_replay_and_xlsx_without_rewriting_norm(lab):
    engine, _, chief, day, _ = lab
    task = chief.get(f"{API}/ui/tasks/{TASK}").json()["task"]
    assert TASK in {row["task_id"] for row in chief.get(BASE, params=dict(month=str(day)[:7])).json()["items"]}
    binding = str(demo_id("assignment-binding"))
    assert binding in {item["binding_id"] for item in chief.get(BASE + "/bindings", params=dict(q="ALG03")).json()["items"]}
    request, plan = preview(chief, dict(kind="existing", task_id=TASK, expected_revision=task["revision"],
        planned_start=local(day), note="=1+1", planned_person_hours="2.50"),
        dict(kind="new", binding_id=binding, planned_start=local(day + timedelta(days=1)), due_date=str(day + timedelta(days=1))))
    assert plan["can_apply"] and [item["action"] for item in plan["items"]] == ["update", "create"], plan
    assert_same_order(chief.get(f"{API}/ui/tasks/{TASK}").json()["task"], task)
    new_id = plan["items"][1]["task_id"]
    assert chief.get(f"{API}/ui/tasks/{new_id}").status_code == 404
    command = apply_data(request, plan)
    saved = chief.post(BASE + "/apply", json=command)
    assert saved.status_code == 200, saved.text
    assert not saved.json()["replayed"]
    assert chief.post(BASE + "/apply", json=command).json() == dict(saved.json(), replayed=True)
    assert chief.post(BASE + "/apply", json=dict(command, reason="Другой запрос")).status_code == 409
    current = chief.get(f"{API}/ui/tasks/{TASK}").json()["task"]
    assert current["scheduledStart"][:16] == local(day)
    assert current["normHours"] == task["normHours"]
    assert current["plannedPersonHours"] == "2.5" and current["planningNote"] == "=1+1"
    added = chief.get(f"{API}/ui/tasks/{new_id}").json()["task"]
    assert added["state"] == "draft" and not added["assignees"]
    assert added["mandatoryDueDate"] == str(day + timedelta(days=1))
    again = preview(chief, request["changes"][1])[1]
    assert not again["can_apply"]
    xlsx = chief.get(BASE + "/export.xlsx", params=dict(month=str(day)[:7]))
    assert xlsx.status_code == 200
    with ZipFile(io.BytesIO(xlsx.content)) as book:
        xml = book.read("xl/worksheets/sheet1.xml")
        assert b'<f>' not in xml and b'=1+1' in xml
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM work_orders WHERE work_order_id=:id"), dict(id=new_id)) == 1
        assert conn.scalar(text("SELECT revision FROM schedule_entries WHERE schedule_entry_id=:id"),
                           dict(id=demo_id("assignment-entry"))) == 2


def test_assigned_requires_own_confirmation_retains_workers_and_notifies(lab):
    engine, _, chief, day, _ = lab
    task = chief.get(f"{API}/ui/tasks/{TASK}").json()["task"]
    crew_id = str(demo_id("assignment-crew"))
    search = chief.post(f"{API}/tasks/{TASK}/assignment-preview",
        json=dict(expected_revision=task["revision"], start_local=local(day, 9), end_local=local(day, 11), crew_id=crew_id))
    initial = search.json()["command"]
    assert initial
    assigned = chief.post(f"{API}/tasks/{TASK}/assign", json=dict(initial, crew_id=crew_id, reason="TEST: исходное назначение"))
    assert assigned.status_code == 200
    old = assigned.json()["task"]
    row = dict(kind="existing", task_id=TASK, expected_revision=old["revision"], planned_start=local(day, 13))
    request, plan = preview(chief, row)
    assert plan["can_apply"] and plan["requires_assigned_confirmation"], plan
    assert chief.post(BASE + "/apply", json=apply_data(request, plan)).status_code == 409
    assert_same_order(chief.get(f"{API}/ui/tasks/{TASK}").json()["task"], old)
    assert not preview(chief, dict(row, planned_start=local(day, 18)))[1]["can_apply"]
    assert not preview(chief, row, row)[1]["can_apply"]
    command = apply_data(request, plan, confirm_assigned=True)
    reply = chief.post(BASE + "/apply", json=command)
    assert reply.status_code == 200, reply.text
    assert chief.post(BASE + "/apply", json=command).json()["replayed"]
    new = chief.get(f"{API}/ui/tasks/{TASK}").json()["task"]
    assert new["revision"] == old["revision"] + 1
    assert new["assignees"] == old["assignees"] and new["scheduledStart"][:16] == local(day, 13)
    listed = chief.get(BASE, params=dict(month=str(day)[:7], q=TASK))
    assert listed.status_code == 200, listed.text
    assert listed.json()["items"][0]["worker_names"] == sorted(worker["name"] for worker in search.json()["selectedWorkers"])
    with engine.connect() as conn:
        assert conn.scalar(text("""SELECT count(*) FROM maintenance_notifications WHERE work_order_id=:id
            AND event_key LIKE :pattern"""), dict(id=TASK, pattern="%:rescheduled")) == len(old["assignees"])
        assert conn.scalar(text("""SELECT count(*) FROM work_assignments WHERE work_order_id=:id
            AND crew_id=:crew AND status='assigned'"""), dict(id=TASK, crew=crew_id)) == len(old["assignees"])


def test_foreign_role_stale_preview_and_history_block_all_writes(lab):
    engine, app, chief, day, _ = lab
    old = chief.get(f"{API}/ui/tasks/{TASK}").json()["task"]
    row = dict(kind="existing", task_id=TASK, expected_revision=old["revision"], note="TEST")
    request, plan = preview(chief, row)
    with closing(TestClient(app)) as engineer:
        sign_in(engineer, "engineer")
        assert engineer.get(BASE, params=dict(month=str(day)[:7])).status_code == 403
        assert engineer.post(BASE + "/preview", json=request).status_code == 403
        assert engineer.post(BASE + "/apply", json=apply_data(request, plan)).status_code == 403
    assert not preview(chief, dict(row, task_id=str(uuid4())))[1]["can_apply"]
    assert not preview(chief, dict(row, planned_start=local(day + timedelta(days=1))))[1]["can_apply"]
    with engine.begin() as conn:
        conn.execute(text("UPDATE work_orders SET status='in_progress', started_at=now(), revision=revision+1 WHERE work_order_id=:id"), dict(id=TASK))
    assert chief.post(BASE + "/apply", json=apply_data(request, plan)).status_code == 409
    assert not preview(chief, dict(row, expected_revision=old["revision"]+1))[1]["can_apply"]


def test_apply_is_atomic_and_parallel_retry_is_single_write(lab):
    engine, app, chief, day, _ = lab
    task = chief.get(f"{API}/ui/tasks/{TASK}").json()["task"]
    row = dict(kind="existing", task_id=TASK, expected_revision=task["revision"], note="TEST: параллельный повтор")
    request, plan = preview(chief, row)
    assert plan["can_apply"]
    bad = dict(request, changes=[row, dict(kind="existing", task_id=str(uuid4()), expected_revision=1, note="TEST")])
    assert chief.post(BASE + "/apply", json=apply_data(bad, plan)).status_code == 409
    assert_same_order(chief.get(f"{API}/ui/tasks/{TASK}").json()["task"], task)
    command = apply_data(request, plan)

    def send(_):
        with closing(TestClient(app)) as same_actor:
            sign_in(same_actor, "chief_engineer")
            response = same_actor.post(BASE + "/apply", json=command)
            assert response.status_code == 200
            return response.json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        result = list(pool.map(send, range(2)))
    assert sorted(item["replayed"] for item in result) == [False, True]
    assert result[0]["items"] == result[1]["items"]
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM audit_events WHERE entity_id=:id AND action='worksheet_update'"),
                           dict(id=TASK)) == 1


def test_one_time_order_rechecks_binding_when_moved(lab):
    engine, _, chief, day, _ = lab
    binding = str(demo_id("assignment-binding"))
    new_day, due = day + timedelta(days=1), day + timedelta(days=3)
    command, first = preview(chief, dict(kind="new", binding_id=binding, planned_start=local(new_day), due_date=str(due)))
    assert chief.post(BASE + "/apply", json=apply_data(command, first)).status_code == 200
    identity = first["items"][0]["task_id"]
    task = chief.get(f"{API}/ui/tasks/{identity}").json()["task"]
    command, second = preview(chief, dict(kind="existing", task_id=identity,
        expected_revision=task["revision"], planned_start=local(due)))
    assert second["can_apply"]
    with engine.begin() as conn:
        conn.execute(text("UPDATE rule_equipment SET valid_to=:day, revision=revision+1 WHERE binding_id=:id"),
                     dict(day=new_day, id=binding))
    assert chief.post(BASE + "/apply", json=apply_data(command, second)).status_code == 409
    assert_same_order(chief.get(f"{API}/ui/tasks/{identity}").json()["task"], task)


def test_move_preview_blocks_calendar_occurrence_collision(lab):
    engine, _, chief, day, tz = lab
    target_day = day + timedelta(days=1)
    entry, deadline = demo_id("assignment-entry"), datetime.combine(target_day + timedelta(days=1), time.min, tz)
    with engine.begin() as conn:
        args = dict(entry=entry, day=target_day, deadline=deadline, task=TASK)
        conn.execute(text("""UPDATE schedule_entries SET regulatory_deadline_on=:day, regulatory_deadline_at=:deadline
            WHERE schedule_entry_id=:entry"""), args)
        conn.execute(text("UPDATE work_orders SET regulatory_deadline_at=:deadline WHERE work_order_id=:task"), args)
        conn.execute(text("""INSERT INTO schedule_entries(site_id,system_id,schedule_plan_id,maintenance_rule_id,
            binding_id,sequence_no,planned_date,earliest_date,regulatory_deadline_on,regulatory_deadline_at)
            SELECT site_id,system_id,schedule_plan_id,maintenance_rule_id,binding_id,sequence_no,:day,
            earliest_date,:day,:deadline FROM schedule_entries WHERE schedule_entry_id=:entry"""), args)
    task = chief.get(f"{API}/ui/tasks/{TASK}").json()["task"]
    _, plan = preview(chief, dict(kind="existing", task_id=TASK, expected_revision=task["revision"],
        planned_start=local(target_day)))
    assert not plan["can_apply"] and "Календарное вхождение" in plan["items"][0]["issue"]


def test_list_pages_search_sql_budget_and_foreign_site(lab):
    engine, _, chief, day, _ = lab
    foreign_site, foreign_system, foreign_order = uuid4(), uuid4(), uuid4()
    month = str(day)[:7]
    statements = []

    def count(_conn, _cursor, sql, _params, _context, _many):
        if sql.lstrip().upper().startswith(("SELECT", "WITH")):
            statements.append(sql)

    def rows(**values):
        statements.clear()
        reply = chief.get(BASE, params=dict(month=month, **values))
        assert reply.status_code == 200, reply.text
        return reply.json(), len(statements)

    event.listen(engine, "before_cursor_execute", count)
    try:
        _, small = rows(q="TEST: строка")
        with engine.begin() as conn:
            conn.execute(text("""INSERT INTO work_orders(site_id,system_id,origin,operation_snapshot,planned_start_at,
                regulatory_deadline_at,required_people_snapshot,norm_hours_snapshot,norm_hours_basis_snapshot)
                SELECT site_id,system_id,'manual',jsonb_build_object('title','TEST: строка №'||n,
                    'data_origin','synthetic_demo'),regulatory_deadline_at-interval '5 hours',
                    regulatory_deadline_at,required_people_snapshot,norm_hours_snapshot,norm_hours_basis_snapshot
                FROM work_orders CROSS JOIN generate_series(1,31) n WHERE work_order_id=:task"""), dict(task=TASK))
            args = dict(site=foreign_site, system=foreign_system, id=foreign_order, task=TASK)
            conn.execute(text("INSERT INTO sites(site_id,name) VALUES (:site,'TEST: вне области')"), args)
            conn.execute(text("INSERT INTO engineering_systems(system_id,site_id,code,name) VALUES (:system,:site,'TEST','TEST')"), args)
            conn.execute(text("""INSERT INTO work_orders(work_order_id,site_id,system_id,origin,operation_snapshot,
                planned_start_at,regulatory_deadline_at,required_people_snapshot,norm_hours_snapshot,norm_hours_basis_snapshot)
                SELECT :id,:site,:system,'manual',jsonb_build_object('title','TEST: строка чужого объекта',
                    'data_origin','synthetic_demo'),regulatory_deadline_at-interval '5 hours',regulatory_deadline_at,
                    required_people_snapshot,norm_hours_snapshot,norm_hours_basis_snapshot
                FROM work_orders WHERE work_order_id=:task"""), args)
        first, large = rows(q="TEST: строка")
        second, _ = rows(q="TEST: строка", offset=25)
        assert small == large and large <= 20
        assert len(first["items"]) == 25 and first["has_more"]
        assert len(second["items"]) == 6 and not second["has_more"]
        assert len({row["task_id"] for row in first["items"] + second["items"]}) == 31
        assert not rows(q="чужого объекта")[0]["items"]
        assert not preview(chief, dict(kind="existing", task_id=str(foreign_order), expected_revision=1, note="TEST"))[1]["can_apply"]
        xlsx = chief.get(BASE + "/export.xlsx", params=dict(month=month, q="TEST: строка"))
        with ZipFile(io.BytesIO(xlsx.content)) as book:
            assert book.read("xl/worksheets/sheet1.xml").count(b"<row ") == 32
    finally:
        event.remove(engine, "before_cursor_execute", count)


def test_assistant_prepares_then_confirms_same_order_table_api(lab, monkeypatch):
    from app.integration import projections
    from tests.backend.test_assistant import confirm, proposal, thread

    engine, _, chief, day, tz = lab

    class ProjectionClock(datetime):
        instant = datetime.combine(day, time(10), tz)

        @classmethod
        def now(cls, tz=None):
            return cls.instant.astimezone(tz) if tz else cls.instant.replace(tzinfo=None)

    monkeypatch.setattr(projections, "datetime", ProjectionClock)
    row = text("SELECT to_jsonb(o)::text FROM work_orders o WHERE work_order_id=:task")
    with engine.connect() as conn:
        persisted = conn.execute(row, {"task": TASK}).scalar_one()
    task = chief.get(f"{API}/ui/tasks/{TASK}").json()["task"]
    request, plan = preview(chief, dict(kind="existing", task_id=TASK,
        expected_revision=task["revision"], note="TEST: окно проверено"))
    record = proposal(chief, thread(chief), "order_table_apply", {"body": apply_data(request, plan)})
    ProjectionClock.instant += timedelta(minutes=1)
    prepared = chief.get(f"{API}/ui/tasks/{TASK}").json()["task"]
    assert prepared["deadlineRemainingMinutes"] == task["deadlineRemainingMinutes"] - 1
    assert_same_order(prepared, task)
    with engine.connect() as conn:
        assert conn.execute(row, {"task": TASK}).scalar_one() == persisted
    result = confirm(chief, record)
    assert result.status_code == 200 and result.json()["status"] == "succeeded"
    after = chief.get(f"{API}/ui/tasks/{TASK}").json()["task"]
    assert after["revision"] == task["revision"] + 1 and after["planningNote"] == "TEST: окно проверено"


def test_v4_worksheet_tools_prepare_real_card_without_writing(lab, monkeypatch):
    from dataclasses import replace
    from tests.backend.test_assistant import confirm, thread
    from tests.backend.test_assistant_tool_agent import send

    _, app, chief, day, _ = lab
    before = chief.get(f"{API}/ui/tasks/{TASK}").json()["task"]
    request = dict(changes=[dict(kind="existing", task_id=TASK, expected_revision=before["revision"],
        note="TEST: правка в чате")], reason="TEST: проверка ТО")

    class Provider:
        def tool_chat(self, messages, tools, tokens):
            names = {spec["function"]["name"] for spec in tools}
            assert {"order_table_read", "order_table_bindings", "order_table_preview", "order_table_export",
                    "propose_order_table_apply"} <= names
            if messages[-1]["role"] != "tool":
                name, args = "order_table_read", {"month": str(day)[:7], "q": TASK}
            else:
                assert TASK in messages[-1]["content"]
                name, args = "propose_order_table_apply", request
            return dict(role="assistant", content="", tool_calls=[dict(id="test", function=dict(name=name, arguments=args))])

    monkeypatch.setitem(app.state._state, "settings", replace(app.state.settings, assistant_agent_version="v4"))
    monkeypatch.setitem(app.state._state, "assistant_provider_factory", Provider)
    view = send(chief, thread(chief), "Уточни примечание указанного наряда в таблице ТО.")
    assert view["turns"][-1]["status"] == "completed"
    action, = view["actions"]
    assert action["tool_name"] == "order_table_apply"
    assert action["before_snapshot"]["preview"]["items"][0]["note"] == "TEST: правка в чате"
    assert_same_order(chief.get(f"{API}/ui/tasks/{TASK}").json()["task"], before)
    assert confirm(chief, action).json()["status"] == "succeeded"
    assert chief.get(f"{API}/ui/tasks/{TASK}").json()["task"]["planningNote"] == "TEST: правка в чате"
