from io import BytesIO

from app.integration.training_plan_days import DAY_HEADERS, build_day_rows
from app.integration.training_plans import build_export_workbook
from openpyxl import load_workbook


def _source():
    return {
        "month": "2027-01",
        "system": "Электроснабжение",
        "source": "График ТО",
        "sha256": "a" * 64,
        "capacity": 880,
        "reserve": 440,
        "days": [{"date": "2027-01-01"}, {"date": "2027-01-02"}],
        "workers": [{"slot": 1, "name": "Иванов И.И."}, {"slot": 2, "name": "Петров П.П."}],
        "tasks": [
            {"row": 5, "title": "Осмотр ВРУ", "section": "ВРУ-1", "kind": "ТО1", "minutes": 30,
             "parts": [{"row": 5, "title": "Осмотр ВРУ"}, {"row": 6, "title": "Проверка креплений"}]},
            {"row": 8, "title": "Проверка ИБП", "section": "ИБП", "kind": "ТО2", "minutes": 45,
             "parts": [{"row": 8, "title": "Проверка ИБП"}]},
        ],
        "excluded": [],
        "review": [],
    }


def _plan():
    return {
        "month": "2027-01",
        "state": "released",
        "action": "assign",
        "worker_loads": [[30, 0], [0, 30]],
        "unplaced": [],
        "jobs": [
            {"day": 2, "worker": 2, "start": "2027-01-02T09:00", "end": "2027-01-02T09:30",
             "kind": "ТО2", "title": "Проверка ИБП", "period": "день", "minutes": 45,
             "duration": 30, "row": 8, "window": [1, 10], "points": [2, 3],
             "order": "НР-2027-01-002", "locked": False, "offset": 60, "id": "b"},
            {"day": 1, "worker": 1, "start": "2027-01-01T08:15", "end": "2027-01-01T08:45",
             "kind": "ТО1", "title": "Осмотр ВРУ", "period": "день", "minutes": 30,
             "duration": 30, "row": 5, "window": [1, 1], "points": [],
             "order": "НР-2027-01-001", "locked": True, "offset": 15, "id": "a"},
        ],
    }


def test_day_rows_are_sorted_and_carry_date_worker_equipment_points_and_order():
    rows = build_day_rows(_source(), _plan())
    assert rows[0] == DAY_HEADERS
    assert rows[1] == [
        "2027-01-01", 1, "Иванов И.И.", "08:15", "08:45", "ТО1", "Осмотр ВРУ",
        "день", "ВРУ-1", "5, 6", "1-1", 30, 5, "да", "НР-2027-01-001", "Выдан исполнителю",
    ]
    assert rows[2] == [
        "2027-01-02", 2, "Петров П.П.", "09:00", "09:30", "ТО2", "Проверка ИБП",
        "день", "ИБП", "2, 3", "1-10", 45, 8, "нет", "НР-2027-01-002", "Выдан исполнителю",
    ]


def test_day_rows_sort_overnight_after_midnight_by_full_start_and_show_pass():
    source = _source()
    plan = {
        "state": "released",
        "action": "assign",
        "jobs": [
            {"day": 2, "worker": 1, "start": "2027-01-02T08:15", "end": "2027-01-02T08:45",
             "kind": "ТО1", "title": "Утренняя следующей смены", "period": "день", "minutes": 30,
             "row": 5, "window": [1, 2], "points": [], "order": "НР-2"},
            {"day": 1, "worker": 2, "start": "2027-01-02T01:30", "end": "2027-01-02T01:50",
             "kind": "ТО2", "title": "Ночная после полуночи", "period": "ночь", "minutes": 20,
             "row": 8, "window": [1, 2], "points": [], "order": "НР-3"},
            {"day": 1, "worker": 1, "start": "2027-01-01T08:15", "end": "2027-01-01T08:45",
             "kind": "ТО1", "title": "Утренняя первой смены", "period": "день", "minutes": 30,
             "row": 5, "window": [1, 2], "points": [], "order": "НР-1"},
        ],
    }
    rows = build_day_rows(source, plan)[1:]
    assert [row[3] for row in rows] == ["08:15", "01:30", "08:15"]
    assert [row[0] for row in rows] == ["2027-01-01", "2027-01-01", "2027-01-02"]
    assert [row[1] for row in rows] == [1, 1, 2]
    assert [row[7] for row in rows] == ["день", "ночь", "день"]


def test_day_rows_fall_back_for_unlabelled_worker_and_draft_state():
    source = {
        "days": [{"date": "2027-01-03"}],
        "workers": [],
        "tasks": [{"row": 7, "title": "Осмотр", "kind": "ТО1"}],
    }
    plan = {
        "state": "draft",
        "action": "calculate",
        "jobs": [{"day": 1, "worker": 1, "start": "2027-01-03T10:00", "end": "2027-01-03T10:20",
                  "row": 7, "title": "Осмотр", "kind": "ТО1", "window": [1, 2], "minutes": 20,
                  "duration": 20, "period": "день"}],
    }
    row = build_day_rows(source, plan)[1]
    assert row[:5] == ["2027-01-03", 1, "Сотрудник 1", "10:00", "10:20"]
    assert row[7] == "день" and row[8] == ""
    assert row[10] == "1-2" and row[11] == 20 and row[12] == 7
    assert row[13] == "нет" and row[14] == "" and row[15] == "Черновик"


def test_export_workbook_has_first_printable_day_sheet_and_keeps_other_sheets():
    source = _source()
    plan = _plan()
    raw = build_export_workbook(source, plan, revision=2)
    workbook = load_workbook(BytesIO(raw))
    assert workbook.sheetnames[0] == "По дням"
    assert workbook.active.title == "По дням"
    assert "График" not in workbook.sheetnames
    sheet = workbook["По дням"]
    assert [cell.value for cell in sheet[1]] == DAY_HEADERS
    assert sheet.freeze_panes == "A2"
    assert sheet.auto_filter.ref
    assert sheet.page_setup.orientation == "landscape"
    assert int(sheet.page_setup.paperSize) == int(sheet.PAPERSIZE_A4)
    assert [sheet.cell(2, col).value for col in range(1, 8)] == [
        "2027-01-01", 1, "Иванов И.И.", "08:15", "08:45", "ТО1", "Осмотр ВРУ",
    ]
    assert sheet.cell(2, 8).value == "день"
    assert sheet.cell(2, 14).value == "да"
    assert {"По дням", "Календарь ТО", "Смены", "Основание", "Наряды ТО"} <= set(workbook.sheetnames)


def test_export_calendar_has_equipment_and_orders_have_friendly_dates():
    workbook = load_workbook(BytesIO(build_export_workbook(_source(), _plan(), revision=2)))
    calendar = workbook["Календарь ТО"]
    assert [cell.value for cell in calendar[3]][:7] == [
        "№", "Наименование операции", "Оборудование / раздел", "Вид ТО", "Периодичность",
        "Время на опер. Ч", 1,
    ]
    tasks = {row[1]: row for row in calendar.iter_rows(min_row=4, values_only=True)}
    assert tasks["Осмотр ВРУ"][2] == "ВРУ-1"
    assert tasks["Проверка ИБП"][2] == "ИБП"

    orders = workbook["Наряды ТО"]
    assert [cell.value for cell in orders[1]][:5] == [
        "Наряд ТО", "Дата", "Сотрудник", "Начало", "Окончание",
    ]
    order_rows = list(orders.iter_rows(min_row=2, values_only=True))
    first_order = next(row for row in order_rows if row[0] == "НР-2027-01-001")
    assert list(first_order[:5]) == ["НР-2027-01-001", "2027-01-01", "Иванов И.И.", "08:15", "08:45"]


def test_export_basis_explains_scenarios_assumptions_and_missing_tor():
    workbook = load_workbook(BytesIO(build_export_workbook(_source(), _plan(), revision=2)))
    rows = {row[0]: row[1] for row in workbook["Основание"].iter_rows(values_only=True) if row[0]}
    assert rows["Версия плана"] == "v2"
    assert "Минуты по Excel" in rows["Минуты в плане"]
    assert "округляется вверх" in rows["Минуты в плане"]
    assert "Предварительный сценарный расчёт" in rows["Статус расчёта"]
    assert "требуют подтверждения после тренировки" in rows["Статус расчёта"]
    assert "реальные смены, выходные" in rows["Исполнители и смены"]
    assert "Возможна неравномерная загрузка" in rows["Исполнители и смены"]
    assert "строки ТОР отсутствуют" in rows["ТОР в текущей книге"]
    assert "ТО1, ТО2" in rows["ТОР в текущей книге"]

    with_tor = _source()
    with_tor["tasks"].append({"row": 9, "title": "Ремонт", "section": "ВРУ-1", "kind": "ТОР",
                              "minutes": 60})
    tor_book = load_workbook(BytesIO(build_export_workbook(with_tor, _plan(), revision=2)))
    tor_rows = {row[0]: row[1] for row in tor_book["Основание"].iter_rows(values_only=True) if row[0]}
    assert "найдены коды ТОР" in tor_rows["ТОР в текущей книге"]
