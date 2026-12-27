"""API + PostgreSQL integration tests for Issue #55: multi-schedule planning, site_load, and export-all.xlsx."""
from io import BytesIO
from uuid import uuid4

import pytest
from openpyxl import Workbook, load_workbook

from app.integration.document_worker import claim, process
from app.integration.site_orders_export import ALL_ORDERS_SHEET, SUMMARY_SHEET
from tests.backend.test_document_analysis_api import BASE
from tests.backend.test_document_registration import registration  # noqa: F401
from tests.backend.test_management import managed  # noqa: F401
from tests.backend.test_runtime_integration import runtime  # noqa: F401
from tests.backend.test_workbooks import workbook_site  # noqa: F401


def _simple_schedule_xlsx(system_title: str, sheet_title: str, op_title: str, day_num: int = 3, hours: float = 1.0) -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.title = sheet_title
    sheet["A1"] = system_title
    for i, label in enumerate(["№", "Наименование операции", "Вид ТО", "Периодичность", "Время на опер. Ч"], 1):
        sheet.cell(3, i, label)
    sheet.cell(2, 6, "Январь 2027")
    for day in range(1, 32):
        sheet.cell(3, 5 + day, day)
    sheet.append(["1.1", op_title, "ТО1", "1/мес", hours, *(["ТО1" if d == day_num else None for d in range(1, 32)])])
    buf = BytesIO()
    book.save(buf)
    return buf.getvalue()


@pytest.mark.parametrize("managed", [True], indirect=True)
def test_multi_schedule_occupancy_total_load_and_export_all(registration, workbook_site, managed):  # noqa: F811
    register, engine, admin, ids = registration

    # 1. Upload & assign Schedule A on day 3.
    raw_a = _simple_schedule_xlsx("Система электроснабжения А", "График_А", "Осмотр щита А", day_num=3, hours=2.0)
    (item_a,) = register(uuid4(), [("schedule_a.xlsx", raw_a)])
    assert process(engine, claim(engine, site_id=ids["site"]), workbook_site[1].state.models)
    plan_a = BASE + "/" + item_a["analysis_id"] + "/training-plan"
    roster_key = admin.chief.get(plan_a).json()["roster_key"]
    assert admin.chief.post(plan_a, json={"action": "calculate", "expected_revision": 0, "request_id": str(uuid4())}).status_code == 200
    assert admin.chief.post(plan_a, json={"action": "approve", "expected_revision": 1, "request_id": str(uuid4())}).status_code == 200
    assert admin.chief.post(plan_a, json={"action": "release", "expected_revision": 2, "request_id": str(uuid4())}).status_code == 200
    assert admin.chief.post(
        plan_a,
        json={"action": "assign", "expected_revision": 3, "roster_key": roster_key, "request_id": str(uuid4())},
    ).status_code == 200

    # 2. Upload Schedule B on the same day 3 -> calculate must respect Schedule A's busy interval and assign cleanly without 409!
    raw_b = _simple_schedule_xlsx("Система вентиляции Б", "График_Б", "Осмотр приточки Б", day_num=3, hours=1.5)
    (item_b,) = register(uuid4(), [("schedule_b.xlsx", raw_b)])
    assert process(engine, claim(engine, site_id=ids["site"]), workbook_site[1].state.models)
    plan_b = BASE + "/" + item_b["analysis_id"] + "/training-plan"

    calc_b = admin.chief.post(plan_b, json={"action": "calculate", "expected_revision": 0, "request_id": str(uuid4())})
    assert calc_b.status_code == 200, calc_b.text
    read_b = admin.chief.get(plan_b).json()
    assert read_b["site_load"]["show_total_row"] is True
    assert read_b["site_load"]["active_schedule_count"] >= 2
    day3 = read_b["site_load"]["days"][2]
    assert day3["assigned_orders_minutes"] == 120
    assert day3["current_minutes"] == 90
    assert day3["total_minutes"] == 210

    assert admin.chief.post(plan_b, json={"action": "approve", "expected_revision": 1, "request_id": str(uuid4())}).status_code == 200
    assert admin.chief.post(plan_b, json={"action": "release", "expected_revision": 2, "request_id": str(uuid4())}).status_code == 200
    assign_b = admin.chief.post(
        plan_b,
        json={"action": "assign", "expected_revision": 3, "roster_key": roster_key, "request_id": str(uuid4())},
    )
    assert assign_b.status_code == 200, assign_b.text

    # 3. Consolidated all-orders export: chief_engineer gets both schedules, executor gets 403.
    resp = admin.chief.get("/api/v1/maintenance/work-orders/export-all.xlsx?month=2027-01")
    assert resp.status_code == 200, resp.text
    wb = load_workbook(BytesIO(resp.content))
    assert wb.active.title == ALL_ORDERS_SHEET
    assert SUMMARY_SHEET in wb.sheetnames
    rows = list(wb[ALL_ORDERS_SHEET].iter_rows(min_row=2, values_only=True))
    titles = {r[9] for r in rows}
    assert {"Осмотр щита А", "Осмотр приточки Б"} <= titles

    if hasattr(admin, "executor"):
        denied = admin.executor.get("/api/v1/maintenance/work-orders/export-all.xlsx")
        assert denied.status_code == 403
