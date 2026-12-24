"""Real customer workbooks and structural variants; originals are read-only."""
import os
from collections import Counter
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from openpyxl import Workbook, load_workbook
import pytest

from app.document_analysis.source_calendar import source_calendar


def book_bytes(book):
    stream = BytesIO()
    book.save(stream)
    data = stream.getvalue()
    return data, sha256(data).hexdigest()


def monthly_book(rows, *, headers=("№", "Наименование операции", "Вид ТО", "Периодичность", "Время на опер. Ч"),
                 days=31, month="Январь", title="Лист1", extra_headers=()):
    book = Workbook()
    sheet = book.active
    sheet.title = title
    sheet["A1"] = "Система теплоснабжения"
    start_col = len(headers) + len(extra_headers) + 1
    for i, label in enumerate([*headers, *extra_headers]):
        sheet.cell(3, i + 1, label)
    for day in range(1, days + 1):
        sheet.cell(3, start_col + day - 1, day)
    sheet.cell(2, start_col, month)
    for offset, values in enumerate(rows, 4):
        for col, value in enumerate(values, 1):
            if value is not None:
                sheet.cell(offset, col, value)
    return book


def anonymous(plan):
    return {k: v for k, v in plan.items()}


def test_route_group_sums_children_and_reports_overload():
    marks = ["день\nночь"] * 31
    rows = [
        ["1", "Внешний осмотр оборудования", "ТО1", "2/сутки", None, *marks],
        ["1.1", "Кроссовая 1", "ТО1", "2/сутки", 3, *marks],
        ["1.2", "Кроссовая 2", "ТО1", "2/сутки", 3, *marks],
        ["1.3", "Кроссовая 3", "ТО1", "2/сутки", 3, *marks],
        ["2", "Очистка фильтра", "ТО2", "1/мес", None, *(["ТО2"] * 10 + [None] * 21)],
        ["2.1", "Кроссовая 1", "ТО2", "1/мес", 5, *(["ТО2"] * 10 + [None] * 21)],
        ["2.2", "Кроссовая 2", "ТО2", "1/мес", 5, *(["ТО2"] * 10 + [None] * 21)],
        ["2.3", "Кроссовая 3", "ТО2", "1/мес", 5, *(["ТО2"] * 10 + [None] * 21)],
    ]
    data, digest = book_bytes(monthly_book(rows))
    plan = source_calendar(data, digest, training_site=True, timezone="Asia/Yekaterinburg")
    assert [t["row"] for t in plan["tasks"]] == [4, 8]
    first, second = plan["tasks"]
    assert first["end"] == 7 and first["minutes"] == 540
    assert first["group"]["child_rows"] == [5, 6, 7]
    assert first["scope_confirmed"] is False
    assert first["overload"] == {"minutes": 1080.0, "capacity": 880, "deficit": 200.0, "percent": 122.7}
    assert second["end"] == 11 and second["minutes"] == 900
    assert [w["window"] for d in plan["days"] for w in d["jobs"] if w["row"] == 8] == [[1, 10]]
    assert plan["count"] == 63  # 31 days x 2 passes + one monthly window
    assert any("122.7%" in note or "Возможная перегрузка" in note for note in plan["review"])
    assert plan["clarifications"] and any(c["id"] == "overload_scope" for c in plan["clarifications"])


def test_grouped_parent_aggregate_with_children_is_not_doubled():
    book = Workbook()
    sheet = book.active
    sheet.title = "Лист2"
    sheet["B1"] = "Система теплоснабжения"
    sheet["G1"] = "время ч"
    for m in range(1, 13):
        sheet.cell(1, 7 + m, m)
    sheet.append([])
    sheet["A3"] = "1"
    sheet["B3"] = "Тепловой пункт"
    sheet["A4"] = "1.1"
    sheet["B4"] = "Проверка модуля"
    sheet["C4"] = "ТО1"
    sheet["D4"] = "1/день"
    sheet["G4"] = 8
    for m in range(1, 13):
        sheet.cell(4, 7 + m, 8)
    sheet["B5"] = "№1"
    sheet["G5"] = 4
    sheet["B6"] = "№2"
    sheet["G6"] = 4
    sheet["H7"] = "=SUBTOTAL(9,H4:H6)"
    data, digest = book_bytes(book)
    plan = source_calendar(data, digest, training_site=True)
    assert plan["annual"] is True and plan["month"] is None
    ops = [op for op in plan["excluded"] if op["row"] == 4]
    assert len(ops) == 1
    op = ops[0]
    assert op["aggregated_norm"] is True
    assert [p["row"] for p in op["parts"]] == [4, 5, 6]
    assert op["minutes"] == 480  # 8 h, never 8 + 4 + 4
    assert all(e["row"] not in (5, 6) for e in plan["excluded"])
    assert any("учтено один раз" in note for note in plan["review"])


def test_annual_suspicious_text_and_formula_are_preserved():
    book = Workbook()
    sheet = book.active
    sheet["B1"] = "Система теплоснабжения"
    sheet["E1"] = "время ч"
    for m in range(1, 13):
        sheet.cell(1, 7 + m, m)
    sheet["A2"] = "1.1"
    sheet["B2"] = "Контроль"
    sheet["C2"] = "ТО1"
    sheet["D2"] = "1/день"
    sheet["E2"] = 8
    sheet["H2"] = "8+A1:S9"
    sheet["I2"] = "=E2+1"
    data, digest = book_bytes(book)
    plan = source_calendar(data, digest, training_site=True)
    op = next(op for op in plan["excluded"] if op["row"] == 2)
    by_month = {m["month"]: m for m in op["month_marks"]}
    assert by_month[1]["value"] == "8+A1:S9" and by_month[1]["suspicious"] is True
    assert by_month[2]["is_formula"] is True and by_month[2]["formula"] == "E2+1"
    assert any("не преобразовано" in note for note in plan["review"])


def test_monthly_and_annual_sheets_in_one_book_both_survive():
    book = monthly_book([
        ["1", "Ежедневный осмотр", "ТО1", "1/день", 1, *(["ТО1"] * 31)],
    ])
    annual = book.create_sheet("Год")
    annual["B1"] = "Система теплоснабжения"
    annual["E1"] = "время ч"
    for m in range(1, 13):
        annual.cell(1, 7 + m, m)
    annual["A2"] = "1.1"
    annual["B2"] = "Ежедневный осмотр"
    annual["C2"] = "ТО1"
    annual["D2"] = "1/день"
    annual["E2"] = 8
    for m in range(1, 13):
        annual.cell(2, 7 + m, 8)
    data, digest = book_bytes(book)
    plan = source_calendar(data, digest, training_site=True, timezone="UTC")
    assert plan["source"] == "Лист1" and plan["month"] == "2027-01"
    assert len(plan["tasks"]) == 1 and plan["tasks"][0]["minutes"] == 60
    assert plan["other_tables"] and plan["other_tables"][0]["sheet"] == "Год"
    annual_ops = [e for e in plan["excluded"] if e.get("sheet") == "Год"]
    assert len(annual_ops) == 1 and annual_ops[0]["months"] == list(range(1, 13))


def test_norm_hours_and_crew_are_kept_separate_with_group_question():
    book = monthly_book([
        ["1.1", "Контроль параметров", "ТО1", "1/день", 1, 1, *(["ТО1"] * 31)],
        ["1.2", "Чистка узлов", "ТО2", "5/год", 2, 60],
    ], headers=("№", "Наименование операции", "Вид ТО", "Периодичность"),
        extra_headers=("кол-во человек", "Нормо-часы"))
    # monthly_book places headers A-E and extras F-G, while days start at H.
    data, digest = book_bytes(book)
    plan = source_calendar(data, digest, training_site=True, timezone="UTC")
    task = plan["tasks"][0]
    assert task["crew"] == 1 and task["minutes"] == 60
    cleaned = next(e for e in plan["excluded"] if e["row"] == 5)
    # Confirmed customer rule (2026-12-23, #47): values >= 24 (60/48/30) in "Нормо-часы" are minutes.
    assert cleaned["crew"] == 2 and cleaned["minutes"] == 60
    clarification = next(c for c in plan["clarifications"] if c["id"] == "norm_scope")
    assert clarification["source_column"] == "F" and clarification["crew_column"] == "E"
    assert "не умножались" in clarification["detail"]


def test_frequency_mismatch_keeps_source_marks_and_adds_note():
    marks = [None] * 31
    marks[11] = "ТО2"
    book = monthly_book([["1.1", "Контроль индикации", "ТО2", "2/нед", 0.75, *marks]])
    data, digest = book_bytes(book)
    plan = source_calendar(data, digest, training_site=True, timezone="UTC")
    task = plan["tasks"][0]
    assert task["minutes"] == 45
    assert task["frequency_check"] == {"expected": [8, 10], "actual": 1, "matches": False}
    assert [m["value"] for m in task["marks"]] == ["ТО2"]
    assert any("Строка 4" in note and "1" in note for note in plan["review"])


def test_leap_february_and_decimal_comma():
    book = monthly_book([
        ["1.1", "Осмотр", "ТО1", "1/нед", "0,5", *(["ТО1"] * 29)],
    ], days=29, month="Февраль 2028")
    data, digest = book_bytes(book)
    plan = source_calendar(data, digest, training_site=True, timezone="UTC")
    assert plan["month"] == "2028-02" and len(plan["days"]) == 29
    assert float(plan["tasks"][0]["minutes"]) == 30.0
    # February 2027 has 28 days, so a 29-day day band is rejected with a clear error.
    bad = monthly_book([["1.1", "Осмотр", "ТО1", "1/нед", 1]], days=29, month="Февраль 2027")
    bad_data, bad_digest = book_bytes(bad)
    with pytest.raises(ValueError, match="29 дн"):
        source_calendar(bad_data, bad_digest, training_site=True, timezone="UTC")


def test_repeated_header_inside_one_sheet_is_skipped():
    rows = [["1.1", "Осмотр", "ТО1", "1/день", 1, *(["ТО1"] * 31)]]
    book = monthly_book(rows)
    sheet = book.active
    # Second block below an empty row with its own repeated header.
    sheet.cell(7, 2, "Наименование операции")
    sheet.cell(7, 3, "Вид ТО")
    sheet.cell(7, 4, "Периодичность")
    sheet.cell(7, 5, "Время на опер. Ч")
    for day in range(1, 32):
        sheet.cell(7, 5 + day, day)
    sheet.cell(8, 1, "2.1")
    sheet.cell(8, 2, "Второй осмотр")
    sheet.cell(8, 3, "ТО2")
    sheet.cell(8, 4, "1/мес")
    sheet.cell(8, 5, 2)
    for day in (5, 6, 7):
        sheet.cell(8, 5 + day, "ТО2")
    data, digest = book_bytes(book)
    plan = source_calendar(data, digest, training_site=True, timezone="UTC")
    titles = [t["title"] for t in plan["tasks"]]
    assert titles == ["Осмотр", "Второй осмотр"]
    assert [float(t["minutes"]) for t in plan["tasks"]] == [60.0, 120.0]
    assert plan["tasks"][1]["windows"] == [[5, 7]]


def test_two_monthly_calendars_in_one_book_are_not_mixed():
    book = monthly_book([["1.1", "Осмотр", "ТО1", "1/день", 1, *(["ТО1"] * 31)]], month="Январь")
    second = book.create_sheet("Февраль")
    second["A1"] = "Система вентиляции"
    for i, label in enumerate(["№", "Наименование операции", "Вид ТО", "Периодичность", "Время на опер. Ч"], 1):
        second.cell(3, i, label)
    second.cell(2, 6, "Февраль 2027")
    for day in range(1, 29):
        second.cell(3, 5 + day, day)
    second["A4"], second["B4"], second["C4"], second["D4"], second["E4"] = "1.1", "Контроль", "ТО2", "1/нед", 2
    for day in (4, 11, 18, 25):
        second.cell(4, 5 + day, "ТО2")
    data, digest = book_bytes(book)
    plan = source_calendar(data, digest, training_site=True, timezone="UTC")
    assert plan["source"] == "Лист1" and plan["month"] == "2027-01"
    assert len(plan["tasks"]) == 1 and float(plan["tasks"][0]["minutes"]) == 60.0
    other = next(t for t in plan["other_tables"] if t["sheet"] == "Февраль")
    assert other["type"] == "monthly" and other["month"] == "2027-02" and other["tasks"] == 1
    foreign = [e for e in plan["excluded"] if e.get("sheet") == "Февраль"]
    assert len(foreign) == 1 and float(foreign[0]["minutes"]) == 120.0


def test_structural_variations_keep_semantics():
    """Renamed sheet, shifted table, blank rows and reordered columns."""
    book = Workbook()
    sheet = book.active
    sheet.title = "Другой лист"
    sheet["B2"] = "Система: Вентиляция"
    sheet["C4"] = "Периодичность"
    sheet["D4"] = "Длительность, мин"
    sheet["E4"] = "Вид ТО"
    sheet["F4"] = "Наименование работ"
    sheet["G4"] = "Февраль 2027"
    for day in range(1, 29):
        sheet.cell(5, 6 + day, day)
    sheet["C6"] = "1/нед"
    sheet["D6"] = 30
    sheet["E6"] = "ТО1"
    sheet["F6"] = "Осмотр установки"
    for day in (3, 10, 17, 24):
        sheet.cell(6, 6 + day, "ТО1")
    data, digest = book_bytes(book)
    plan = source_calendar(data, digest, training_site=True, timezone="UTC")
    assert plan["month"] == "2027-02" and len(plan["days"]) == 28
    assert plan["tasks"][0]["minutes"] == 30 and plan["count"] == 4


@pytest.fixture(scope="module")
def customer_dir():
    value = os.environ.get("FIXRATE_CUSTOMER_XLSX_DIR")
    if not value:
        pytest.skip("FIXRATE_CUSTOMER_XLSX_DIR is not configured; customer workbooks stay local")
    return Path(value)


def customer_file(directory, prefix, suffix=".xlsx"):
    key = "".join(prefix.split()).lower()
    matches = [path for path in directory.iterdir()
               if "".join(path.name.split()).lower().startswith(key) and path.name.lower().endswith(suffix)]
    if not matches:
        pytest.skip(f"Customer workbook {prefix}* not found")
    return matches[0]


def read_plan(path):
    data = path.read_bytes()
    return source_calendar(data, sha256(data).hexdigest(), training_site=True,
                           timezone="Asia/Yekaterinburg")


def test_real_graph_for_ai(customer_dir):
    plan = read_plan(customer_file(customer_dir, "График для ии"))
    assert plan["month"] == "2027-10" and plan["scenario"]["explicit_year"] is False
    assert len(plan["tasks"]) == 3 and len(plan["excluded"]) == 3
    assert plan["count"] == 93 and float(plan["minutes"]) == 5580
    assert [t["crew"] for t in plan["tasks"]] == [1, 1, 1]
    assert [t["minutes"] for t in plan["tasks"]] == [60, 60, 60]
    assert [e["row"] for e in plan["excluded"]] == [9, 10, 11]
    assert any(c["id"] == "norm_scope" for c in plan["clarifications"])
    assert all(e["issues"] == ["unmarked"] for e in plan["excluded"])


def test_real_annual_v4_and_v5(customer_dir):
    v4 = read_plan(customer_file(customer_dir, "для гигачата   4"))
    assert v4["annual"] is True and v4["candidate_year"] == 2027
    assert len(v4["excluded"]) == 14
    row6 = next(e for e in v4["excluded"] if e["row"] == 6)
    assert len(row6["month_marks"]) == 12
    first_mark = row6["month_marks"][0]
    assert first_mark["cell"] == "H6" and first_mark["is_formula"] and first_mark["formula"] == "G6*F6"
    assert first_mark["cache"] == "0"
    row8 = next(e for e in v4["excluded"] if e["row"] == 8)
    assert row8["aggregated_norm"] is True and row8["minutes"] == 480
    assert [p["row"] for p in row8["parts"]] == [8, 9, 10]

    v5 = read_plan(customer_file(customer_dir, "для гигачата    5"))
    assert v5["source"] == "Лист1" and v5["month"] == "2027-01"
    assert v5["tasks"] == [] and len(v5["excluded"]) == 231
    monthly = [e for e in v5["excluded"] if not e.get("sheet")]
    annual = [e for e in v5["excluded"] if e.get("sheet") == "Лист2"]
    assert len(monthly) == 217 and len(annual) == 14
    assert sum(1 for e in monthly if e.get("marks")) == 51
    assert sum(1 for e in monthly if not e.get("marks")) == 166
    marks = Counter(m["value"] for e in monthly for m in e.get("marks", []))
    assert marks == {"день ночь": 899, "ночь": 155, "ТО2": 175, "ТО3": 42, "ТО1": 4}
    assert sum(marks.values()) == 1275
    assert v5["other_tables"][0]["sheet"] == "Лист2"
    suspicious = next(e for e in annual if e["row"] == 6)
    assert any(m["cell"] == "I6" and m.get("suspicious") and m["value"] == "8+A6:S33"
               for m in suspicious["month_marks"])
    assert any("I6" in note for note in v5["review"])
    assert next(e for e in annual if e["row"] == 8)["aggregated_norm"] is True
    # Absence of marks is informational, not a calendar error for these rows.
    by_issues = Counter(tuple(e.get("issues", [])) for e in monthly)
    assert by_issues[("unmarked",)] == 166
    assert by_issues[("duration",)] == 51


def test_real_gigachat_6_groups_and_components(customer_dir):
    plan = read_plan(customer_file(customer_dir, "для гигачата     6"))
    assert plan["month"] == "2027-01"
    assert len(plan["tasks"]) == 5 and plan["excluded"] == []
    assert [(t["row"], t["end"]) for t in plan["tasks"]] == [(5, 8), (9, 12), (13, 16), (17, 20), (21, 24)]
    assert [t["minutes"] for t in plan["tasks"]] == [540, 900, 1800, 3600, 7200]
    first = plan["tasks"][0]
    assert first["overload"] == {"minutes": 1080.0, "capacity": 880, "deficit": 200.0, "percent": 122.7}
    assert first["group"]["child_rows"] == [6, 7, 8]
    windows = {t["row"]: t["windows"] for t in plan["tasks"]}
    assert windows[9] == [[1, 10]]
    assert windows[13] == [[11, 17]]
    assert windows[17] == [[18, 24]]
    assert windows[21] == [[25, 31]]
    components = {t["row"]: t["components"] for t in plan["tasks"]}
    assert [(c["component"], c["resource"]) for c in components[13]] == [("насос", "2160")] * 3
    assert [(c["component"], c["resource"]) for c in components[17]] == [("помпа", "4320")] * 3
    assert [(c["component"], c["resource"]) for c in components[21]] == [("насос 1", "8640")] * 3
    assert plan["count"] == 66
    assert any("наработки/ресурса" in note for note in plan["review"])


def test_real_el_gor_keeps_all_operations_and_windows(customer_dir):
    plan = read_plan(customer_file(customer_dir, "График для проверки 12.12.26"))
    assert plan["month"] == "2027-01" and plan["source"] == "Эл Гор"
    assert len(plan["tasks"]) == 12 and len(plan["excluded"]) == 30
    assert plan["count"] == 169 and float(plan["minutes"]) == 17020.20
    annual = next(e for e in plan["excluded"] if e["row"] == 69)
    assert annual["section_cell"] == "B4" and annual["issues"] == ["unmarked"]
    assert sum(1 for e in plan["excluded"] if e.get("issues") == ["unmarked"]) == 25
    for row, window in ((117, [[10, 31]]), (118, [[5, 15]]), (128, [[10, 31]])):
        op = next(e for e in plan["excluded"] if e["row"] == row)
        assert op["minutes"] is None and op["windows"] == window
    missing = next(e for e in plan["excluded"] if e["row"] == 136)
    assert "frequency" in missing["issues"] and "calendar" in missing["issues"]
    weekly = next(t for t in plan["tasks"] if t["row"] == 139)
    assert weekly["windows"] == [[5, 5], [13, 13], [21, 21]]
    assert weekly["frequency_check"]["matches"] is False
    groups = {(t["row"], t["end"]): float(t["minutes"]) for t in plan["tasks"]}
    assert groups[(5, 21)] == 194.4
    assert groups[(22, 35)] == 288.0
    assert groups[(54, 68)] == 277.2
    assert groups[(78, 90)] == 720
    assert groups[(120, 122)] == 99.6
    assert groups[(133, 134)] == 15.0
    assert groups[(139, 140)] == 30.0


def test_real_electrics_v3(customer_dir):
    plan = read_plan(customer_file(customer_dir, "График обслуживания — электрика и телеметрия-v3"))
    assert len(plan["tasks"]) == 4 and plan["excluded"] == []
    assert [t["row"] for t in plan["tasks"]] == [5, 6, 8, 9]
    assert [float(t["minutes"]) for t in plan["tasks"]] == [45.0, 90.0, 45.0, 90.0]
    by_row = {t["row"]: t for t in plan["tasks"]}
    assert by_row[5]["marks"] == [{"column": "S", "value": "ТО2"}]
    assert by_row[5]["frequency_check"]["matches"] is False
    assert by_row[8]["frequency_check"]["matches"] is False
    assert by_row[6]["frequency_check"]["matches"] is True
    assert all(t["crew"] is None for t in plan["tasks"])


def test_real_variants_preserve_semantics(customer_dir):
    source = customer_file(customer_dir, "График для проверки 12.12.26")
    original = read_plan(source)
    book = load_workbook(source)
    sheet = book["Эл Гор"]
    sheet.title = "Другое имя"
    # Add an empty row at the top and shift the table down by two rows.
    sheet.insert_rows(1, 2)
    derived, digest = book_bytes(book)
    plan = source_calendar(derived, digest, training_site=True, timezone="Asia/Yekaterinburg")
    assert plan["source"] == "Другое имя"
    assert len(plan["tasks"]) == len(original["tasks"])
    assert plan["count"] == original["count"]
    assert float(plan["minutes"]) == float(original["minutes"])
    # Original customer bytes stay untouched.
    assert sha256(source.read_bytes()).hexdigest() != digest
