"""Anonymous monthly bytes; no imported catalogue or inferred obligations."""
from calendar import monthrange
from datetime import date

from app.catalog_excel import write_workbook


def monthly_demo_source(day: date) -> tuple[bytes, str]:
    sheet = "Месячный пример"
    days = range(1, monthrange(day.year, day.month)[1] + 1)
    rows = [
        ["TEST ONLY — один месяц, явные правила задаются отдельно"],
        ["Код", "Наименование операции", "Вид ТО", "Периодичность", "Норма", "Деталь", "Наработка",
         f"Месяц {day.month:02d}"],
        [None] * 7 + [date(day.year, day.month, number).isoformat() for number in days],
        ["1", "Внешний осмотр"],
    ]
    for number in (1, 2, 3):
        rows.append([f"1.{number}", f"Точка {number}", "ТО1", "2/сутки", None if number == 1 else 3, None, None]
                    + ["день/ночь" if number == day.day else None for number in days])
    rows.extend([
        ["2", "Проверка в окне", "ТО2", "1/мес", None, None, None]
        + ["ТО2" if number <= 10 else None for number in days],
        ["3", "Контроль отдельных работ", "ТО2", "явно подтверждается отдельно", None, None, None]
        + ["ТО2" if number <= 10 else None for number in days],
        ["4", "Неуточнённая операция", "ТО2", None, None, None, None, "?"],
    ])
    return write_workbook({sheet: rows}), sheet
