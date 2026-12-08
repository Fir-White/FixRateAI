from datetime import date
import os
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.catalog_excel import write_workbook
from app.integration.schedule_sources import MONTHS
from app.integration.workbook_preparation_source import prepare_schedule
from app.schemas.workbook_preparation import WorkbookPreparationOptions
from tests.backend.test_management import config, equipment, managed
from tests.backend.test_runtime_integration import runtime
from tests.backend.test_workbooks import BASE, MIME, PREFIX, workbook_site


def open_schedule(chief, content):
    result = chief.post(BASE, data={"document_type": "maintenance_schedule"},
                        files={"file": ("Подготовка ППР.xlsx", content, MIME)})
    assert result.status_code == 201, result.text
    return f"{BASE}/{result.json()['book_id']}/versions/1"


def binding_for(admin, ids, day):
    asset = equipment(admin, ids)
    path = f"{PREFIX}/equipment/{asset['equipment_id']}/service-configurations"
    configured = admin.chief.post(path, json=config(day))
    assert configured.status_code in (200, 201), configured.text
    return asset["asset_code"]


def save(chief, path, settings, revision, token=None, request_id=None):
    return chief.post(path, json=dict(settings=settings, expected_revision=revision,
                                      request_id=str(request_id or uuid4()), confirmation_token=token))


def test_preparation_persists_settings_and_publishes_only_selected_marks(workbook_site):
    engine, _, admin, _, ids = workbook_site
    chief = admin.chief
    year = date.today().year + 1
    asset = binding_for(admin, ids, date(year, 1, 3))
    content = write_workbook({"Источник": [
        ["№", "Операция", "Вид ТО", "Периодичность", "Часы", MONTHS[0]],
        [None, None, None, None, None, *range(1, 32)],
        ["1", "Электроснабжение"],
        ["1.1", "Проверка", "ТО2", "1/мес", None, None, None, "день\nночь"],
        ["1.2", "Сверка", "ТО2", "1/мес", None, None, None, "ТО2"],
    ]})
    version = open_schedule(chief, content)
    path = version + "/preparation"
    assert admin.get(path).status_code == 403
    loaded = chief.get(path)
    assert loaded.status_code == 200, loaded.text
    data = loaded.json()
    assert data["revision"] == 0 and data["settings"] is None
    assert data["choices"][0]["asset_code"] == asset
    settings = dict(sheet="Источник", year=year, day_start="09:00", night_start="21:00",
                    confirmed_marks=True, deadline_same_day=True,
                    bindings=[dict(row=4, asset_code=asset, operation_code="WEB-SERVICE")])
    response = chief.post(path + "/preview", json=settings)
    assert response.status_code == 200, response.text
    assert response.json()["confirmation_token"] is None
    assert response.json()["issues"][0]["column"] == "H"
    assert admin.post(path + "/preview", json=settings).status_code == 403
    settings["combined_shift"] = "day"
    preview = chief.post(path + "/preview", json=settings).json()
    assert (preview["added"], preview["unselected"]) == (1, 1), preview
    assert preview["rows"][0]["start"] == f"{year}-01-03T09:00:00"
    draft = save(chief, path, settings, 0)
    assert draft.status_code == 200 and not draft.json()["applied"], draft.text
    assert chief.get(path).json()["settings"]["combined_shift"] == "day"
    assert save(chief, path, settings, 0, preview["confirmation_token"]).status_code == 409
    assert save(chief, path, settings, 1, preview["confirmation_token"]).status_code == 409
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM work_orders WHERE site_id=:site"), ids) == 0
    preview = chief.post(path + "/preview", json=settings).json()
    identity = uuid4()
    result = save(chief, path, settings, 1, preview["confirmation_token"], identity)
    assert result.status_code == 200 and result.json()["applied"], result.text
    assert save(chief, path, settings, 1, preview["confirmation_token"], identity).json() == result.json()
    assert save(chief, path, dict(settings, day_start="10:00"), 1, preview["confirmation_token"], identity).status_code == 409
    with engine.connect() as conn:
        snapshot = conn.scalar(text("SELECT operation_snapshot FROM work_orders WHERE site_id=:site"), ids)
        assert snapshot["workbook_schedule"]["row"] == 4
        assert snapshot["workbook_schedule"]["column"] == "H"
        assert conn.scalar(text("SELECT count(*) FROM schedule_entries WHERE site_id=:site"), ids) == 1
    assert chief.get(version + "/xlsx").content == content
    checked = chief.get(version + "/schedule-check").json()
    assert checked["preparation"]["unselected"] == 1
    assert checked["state"] == "requires_review"
    saved_source = chief.post(version + "/cells", json=dict(
        sheet="Источник", request_id=str(uuid4()), sync_schedule=True))
    assert saved_source.status_code == 200 and saved_source.json()["schedule"]["preparation"]["unselected"] == 1
    assert chief.post(path + "/preview", json=settings).json()["pending"] == 0


@pytest.mark.parametrize(("pattern", "sheet_name", "month", "rows", "recognized"), [
    ("*04.12.26*.xlsx", "Лист1", 1, [(10, "HIJKLMNOPQ", range(1, 11))], 20),
    ("*5 (1).xlsx", "Лист1", 1, [(8, "HIJKL", range(1, 6))], 217),
    ("*4 (1).xlsx", "Лист2", None, [(6, "HI", ((1, 9), (2, 9)))], 14),
    ("*v3.xlsx", "Лист1", 1, [(5, ("S",), (12,)), (6, ("V",), (15,)),
                              (8, ("W",), (16,)), (9, ("AB",), (21,))], 4),
    ("График для ии.xlsx", "Лист1", 10, [(6, "GHIJKLM", range(1, 8))], 6),
])
def test_selected_original_marks_follow_confirmed_test_dates(workbook_site, pattern, sheet_name, month, rows, recognized):
    source_dir = os.environ.get("FIXRATE_CUSTOMER_XLSX_DIR")
    if not source_dir:
        pytest.skip("Set FIXRATE_CUSTOMER_XLSX_DIR to the private acceptance copies")
    source = next(Path(source_dir).glob(pattern))
    engine, _, admin, _, ids = workbook_site
    chief = admin.chief
    content = source.read_bytes()
    version = open_schedule(chief, content)
    path = version + "/preparation"
    loaded = chief.get(path).json()
    sheet = next(item for item in loaded["sheets"] if item["name"] == sheet_name)
    assert all(section["axis"] == ("days" if month else "months") for section in sheet["sections"])
    assert sum(len(section["rows"]) for section in sheet["sections"]) == recognized
    year = date.today().year + 1
    expected = {date(year, *(item if isinstance(item, tuple) else (month, item)))
                for _, _, days in rows for item in days}
    asset = binding_for(admin, ids, min(expected))
    selections = [dict(row=row, asset_code=asset, operation_code="WEB-SERVICE", columns=list(columns))
                  for row, columns, _ in rows]
    settings = dict(sheet=sheet_name, year=year, default_start="09:00",
                    confirmed_marks=True, deadline_same_day=True, bindings=selections)
    if month is None:
        settings["month_day"] = 9
        blocked = chief.post(path + "/preview", json=settings).json()
        assert blocked["confirmation_token"] is None
        selections[0]["mark_overrides"] = {"H": "regular", "I": "regular"}
    preview_response = chief.post(path + "/preview", json=settings)
    assert preview_response.status_code == 200, preview_response.text
    preview = preview_response.json()
    assert preview["total"] == preview["pending"] == len(expected), preview
    assert {date.fromisoformat(item["deadline"]) for item in preview["rows"]} == expected
    applied = save(chief, path, settings, 0, preview["confirmation_token"])
    assert applied.status_code == 200 and applied.json()["applied"], applied.text
    assert chief.get(version + "/xlsx").content == content
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM work_orders WHERE site_id=:site"), ids) == len(expected)
        assert set(conn.scalars(text("SELECT planned_date FROM schedule_entries WHERE site_id=:site"), ids)) == expected
    for month in {day.month for day in expected}:
        calendar = chief.get(PREFIX + "/ui/calendar", params=dict(year=year, month=month))
        assert calendar.status_code == 200, calendar.text
        work = {item["id"]: date.fromisoformat(item["occurrenceDate"]) for item in calendar.json()}
        assert set(work.values()) == {day for day in expected if day.month == month}
        result = chief.get(PREFIX + "/planning/workload", params=dict(year=year, month=month))
        assert result.status_code == 200, result.text
        for day in result.json()["days"]:
            if date.fromisoformat(day["date"]) in work.values():
                counted = [item for item in day["occurrences"]
                           if item["equipment_name"] == "Managed pump" and item["operation_title"] == "Configured maintenance"]
                assert len(counted) == 1
                assert float(counted[0]["person_hours"]) == 2
                assert day["required_workers_lower_bound"] >= 2


def test_manual_source_on_empty_site_and_duplicate_books(workbook_site):
    engine, _, admin, _, ids = workbook_site
    chief = admin.chief
    year = date.today().year + 1
    source = {"Исходный": [["Обозначение", "Что сделать", 3, 4],
                          ["1", "Проверка", "ТО2", "уточнить"]]}
    original = write_workbook(source)
    path = open_schedule(chief, original) + "/preparation"
    response = chief.get(path)
    assert response.status_code == 200, response.text
    assert response.json()["source_sheets"] == ["Исходный"]
    assert not response.json()["sheets"] and not response.json()["choices"]
    manual = dict(header_row=1, title_column="B", calendar_start_column="C", calendar_end_column="D",
                  axis="days", month=1, columns={"code": "A"})
    setup = chief.post(path + "/source", json=dict(sheet="Исходный", manual=manual))
    assert setup.status_code == 200, setup.text
    row = setup.json()["sheets"][0]["sections"][0]["rows"][0]
    assert [(mark["address"], mark["kind"]) for mark in row["marks"]] == [
        ("C2", "regular"), ("D2", "unsupported"),
    ]
    settings = dict(sheet="Исходный", manual=manual, year=year, default_start="09:00",
                    confirmed_marks=True, deadline_same_day=True,
                    bindings=[dict(row=2, asset_code="MISSING", operation_code="WEB-SERVICE")])
    unknown = chief.post(path + "/preview", json=settings).json()
    assert not unknown["confirmation_token"]
    assert {item["column"] for item in unknown["issues"]} == {"C", "D"}
    settings["bindings"][0]["asset_code"] = binding_for(admin, ids, date(year, 1, 3))
    preview = chief.post(path + "/preview", json=settings).json()
    assert preview["pending"] == 1 and preview["issue_count"] == 1, preview
    applied = save(chief, path, settings, 0, preview["confirmation_token"])
    assert applied.status_code == 200, applied.text
    assert chief.get(path).json()["settings"]["manual"]["title_column"] == "B"
    duplicate_content = write_workbook({**source, "Примечание": [["Копия графика"]]})
    duplicate = open_schedule(chief, duplicate_content) + "/preparation"
    conflict = chief.post(duplicate + "/preview", json=settings).json()
    assert conflict["pending"] == 0 and conflict["confirmation_token"] is None
    assert any("существует календарное вхождение" in item["message"] for item in conflict["issues"]), conflict
    monthly = open_schedule(chief, write_workbook({"Исходный": [
        ["Код", "Как обслуживать", 1], ["1", "Проверка", "ТО2"],
    ]})) + "/preparation"
    monthly_mapping = dict(manual, axis="months", month=None, calendar_end_column="C")
    clash = chief.post(monthly + "/preview", json=dict(settings, manual=monthly_mapping, month_day=7)).json()
    assert clash["pending"] == 0 and clash["confirmation_token"] is None
    assert any("другого вида графика" in item["message"] for item in clash["issues"]), clash
    moved = chief.post(path.removesuffix("/preparation") + "/cells", json=dict(
        sheet="Исходный", request_id=str(uuid4()), edits=[
            dict(row=2, values={"C": "", "D": "ТО2"})
        ]))
    assert moved.status_code == 200 and moved.json()["workbook"]["version"] == 2, moved.text
    updated = path.replace("/versions/1/", "/versions/2/")
    lost = chief.post(updated + "/preview", json=settings).json()
    assert not lost["confirmation_token"]
    assert any("исчезла ранее опубликованная отметка" in item["message"] for item in lost["issues"])
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM work_orders WHERE site_id=:site"), ids) == 1


@pytest.mark.parametrize(("year", "month", "day", "expected_start", "expected_deadline"), [
    (2027, 2, 29, None, None),
    (2028, 2, 29, "2028-02-29T23:00:00", "2028-03-01"),
    (2027, 12, 31, "2027-12-31T23:00:00", "2028-01-01"),
])
def test_confirmed_deadlines_at_month_and_year_boundaries(year, month, day, expected_start, expected_deadline):
    data = write_workbook({"Даты": [
        ["Код", "Операция", "Вид ТО", "Периодичность", MONTHS[month-1]],
        [None, None, None, None, *range(1, 32)],
        ["1", "Проверка", "ТО2", "1/мес", *[None]*(day-1), "ночь"],
    ]})
    options = WorkbookPreparationOptions.model_validate(dict(
        sheet="Даты", year=year, confirmed_marks=True, night_start="23:00", deadline_days=1,
        bindings=[dict(row=3, asset_code="TEST-ASSET", operation_code="TEST-OP")],
    ))
    rows, issues = prepare_schedule(data, options)
    if expected_start is None:
        assert not rows and "нет в этом месяце" in issues[0]["message"]
    else:
        assert not issues
        assert [(row.start.isoformat(), row.due.isoformat()) for row in rows] == [(expected_start, expected_deadline)]
