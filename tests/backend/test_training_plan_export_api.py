from decimal import Decimal
from io import BytesIO
from uuid import uuid4

from app.scheduling.training_plan import validate
from openpyxl import load_workbook

from tests.backend.test_document_analysis_api import BASE
from tests.backend.test_document_calendar import calendar_book
from tests.backend.test_document_registration import registration  # noqa: F401
from tests.backend.test_management import managed  # noqa: F401
from tests.backend.test_runtime_integration import runtime  # noqa: F401
from tests.backend.test_workbooks import workbook_site  # noqa: F401


def test_export_endpoint_returns_day_sheet_with_workers_and_orders(registration, monkeypatch):  # noqa: F811
    from app.integration import training_plans

    register, _engine, admin, _ids = registration
    task_row = {}

    def fake_optimize_partial(calendar, prior=()):
        task = next(t for t in calendar["tasks"] if t.get("minutes"))
        task_row["row"] = task["row"]
        windows = task.get("windows") or [[1, len(calendar["days"])]]
        day = int(windows[0][0])
        job = {
            "id": "fake-job", "row": task["row"], "period": "день", "window": list(windows[0]),
            "minutes": task["minutes"], "duration": int(Decimal(str(task["minutes"]))),
            "offset": 0, "day": day, "worker": 1, "locked": False,
        }
        jobs, loads = validate(calendar, [job])
        return jobs, loads, []

    monkeypatch.setattr(training_plans, "optimize_partial", fake_optimize_partial)
    stream = BytesIO()
    calendar_book().save(stream)
    item, = register(uuid4(), [("export.xlsx", stream.getvalue())])
    path = BASE + "/" + item["analysis_id"] + "/training-plan"
    created = admin.chief.post(path, json={"action": "calculate", "expected_revision": 0, "request_id": str(uuid4())})
    assert created.status_code == 200, created.text
    exported = admin.chief.get(path + "/export.xlsx?revision=1")
    assert exported.status_code == 200, exported.text
    workbook = load_workbook(BytesIO(exported.content))
    assert workbook.active.title == "По дням"
    assert "График" not in workbook.sheetnames
    rows = list(workbook["По дням"].iter_rows(values_only=True))
    assert rows[0][:8] == ("Дата", "Смена", "Сотрудник", "Начало", "Окончание", "Вид ТО", "Работа", "Проход")
    assert rows[1][0] == "2027-01-01" and rows[1][1] == 1
    assert rows[1][2] and rows[1][5] and rows[1][6]
    assert rows[1][7] in ("день", "ночь", "окно")
    assert rows[1][11] > 0
    assert rows[1][12] == task_row["row"]
    basis = {row[0]: row[1] for row in workbook["Основание"].iter_rows(values_only=True) if row[0]}
    assert "Предварительный сценарный расчёт" in basis["Статус расчёта"]
    assert "реальные смены, выходные" in basis["Исполнители и смены"]
    assert "строки ТОР отсутствуют" in basis["ТОР в текущей книге"]
    assert "Оборудование / раздел" in [cell.value for cell in workbook["Календарь ТО"][3]]
