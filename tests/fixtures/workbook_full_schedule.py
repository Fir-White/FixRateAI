"""Generate deterministic XLSX fixtures and an independent calendar oracle.

Run from the repository root with `python -m tests.fixtures.workbook_full_schedule OUTPUT`.
This module neither imports the application nor uses its workbook or calendar parser.
"""

from __future__ import annotations

import argparse
from calendar import monthrange
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet


MONTHS = (
    "Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
    "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь",
)
NIGHT = "23:30"
DAY = "08:00"
NORM = "1.50"
DURATION = 90
XLSX_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
DCTERMS_NS = "{http://purl.org/dc/terms/}"
PROFILES = (
    "six-january", "six-2027", "six-2028", "four-months", "four-annual",
    "five-hybrid", "telemetry", "early-journal",
)


@dataclass(frozen=True)
class WorkbookFixture:
    xlsx: bytes
    manifest: dict


@dataclass(frozen=True)
class Operation:
    token: str
    asset: str
    title: str
    kind: str = "ТО2"
    frequency: str = "1/мес"
    norm: str = NORM
    minutes: int = DURATION

    @property
    def binding(self):
        return {"asset_code": self.asset, "operation_code": self.token}


@dataclass
class Author:
    workbook: Workbook
    year: int
    runs: list[dict] = field(default_factory=list)
    operations: dict[str, dict] = field(default_factory=dict)
    formula_values: dict[tuple[int, str], int] = field(default_factory=dict)

    def add_run(self, sheet: Worksheet, settings: dict, selections: Iterable[tuple[int, Operation]],
                expected: Iterable[dict], *, issues: Iterable[str] = ()):
        chosen = list(selections)
        works = sorted(expected, key=lambda work: (work["start"], work["asset"], work["operation"]))
        for row, operation in chosen:
            self.operations[operation.token] = operation.binding | {
                "title": operation.title, "kind": operation.kind, "hours": operation.norm,
                "duration_minutes": operation.minutes,
            }
        self.runs.append({
            "options": {
                "sheet": sheet.title, "year": self.year, "confirmed_marks": True,
                "deadline_days": 1, "bindings": [{"row": row, **operation.binding} for row, operation in chosen],
                **settings,
            },
            "expected": works,
            "issue_cells": list(issues),
            "count": len(works),
            "person_hours": format(sum((Decimal(work["person_hours"]) for work in works), Decimal()), "f"),
        })


def _expected(operation, day, clock, sheet, address, *, day_offset=0, grace=1):
    actual_day = day + timedelta(days=day_offset)
    start = datetime.combine(actual_day, time.fromisoformat(clock))
    return {
        "day": actual_day.isoformat(), "source_day": day.isoformat(), "start": start.isoformat(),
        "end": (start + timedelta(minutes=operation.minutes)).isoformat(),
        "deadline": (actual_day + timedelta(days=grace)).isoformat(),
        "asset": operation.asset, "operation": operation.token,
        "sheet": sheet.title, "address": address, "person_hours": operation.norm,
    }


def _period(year, month=None):
    first = date(year, month or 1, 1)
    last = date(year, month, monthrange(year, month)[1]) if month else date(year, 12, 31)
    return [first + timedelta(days=index) for index in range((last-first).days + 1)]


def _quantified_days(year, month, count, weekdays, clocks):
    # Open interval labels are computed here from the Gregorian calendar, independent
    # of the runtime's recurrence engine. Dividing the slots into equal fractions
    # specifies the fixture oracle's placement under the agreed distribution policy.
    days = [day for day in _period(year, month) if day.isoweekday() in weekdays]
    candidates = [(day, clock) for day in days for clock in sorted(clocks)]
    return [candidates[index*len(candidates)//count] for index in range(count)]


def _daily(sheet, month, year, operations, *, simple=False, old_hours=False):
    if old_hours:
        labels = ["№", "Наименование операции", "Вид ТО", "Периодичность", "Кол-во человек", "Нормо-часы"]
    else:
        labels = ["№", "Наименование операции", "Вид ТО", "Периодичность",
                  "Время на опер. ч", "Деталь", "Наработка часов"]
    first = len(labels) + 1
    days = monthrange(year, month)[1]
    sheet.append(["Учебный объект", f"График обслуживания {year}"])
    sheet.append([*labels, MONTHS[month-1]])
    if not simple:
        sheet.merge_cells(start_row=sheet.max_row, start_column=first, end_row=sheet.max_row, end_column=first+days-1)
    sheet.append([*[None]*len(labels), *range(1, days+1)])
    sheet.append(["1", "Электроснабжение"])
    selected = []
    for index, (operation, marks) in enumerate(operations, 1):
        extras = [2, 12] if old_hours else [0.75, "DEMO-SPARE", 96]
        sheet.append([
            f"1.{index}", operation.title, operation.kind, operation.frequency, *extras,
            *[marks.get(day) for day in range(1, days+1)],
        ])
        selected.append((sheet.max_row, operation))
    return first, selected


def _monthly(sheet, raw_operations, *, with_cached_formula=False):
    sheet.append(["Учебный объект", "Числовые значения требуют согласования"])
    sheet.append([
        "№", "Наименование операции", "Вид ТО", "Периодичность", "Время на опер. ч",
        "Деталь", "Наработка часов", *MONTHS, "Количество за год",
    ])
    header = sheet.max_row
    selections = []
    for index, (operation, monthly, annual) in enumerate(raw_operations, 1):
        sheet.append([str(index), operation.title, operation.kind, operation.frequency,
                      40, "DEMO-SPARE", 128, *monthly, annual])
        selections.append((sheet.max_row, operation))
    if with_cached_formula:
        sheet["I3"] = "=2+1"
    return header, selections


def _six(author, months):
    sheet = author.workbook.active
    sheet.title = "День и ночь"
    op = Operation("QA-SIX", "QA-EQUIPMENT", "Ежесуточный осмотр", "ТО1", "2/сутки")
    expected, selected = [], []
    for month in months:
        days = _period(author.year, month)
        first, rows = _daily(sheet, month, author.year, [(op, {day.day: "день\nночь" for day in days})])
        row = rows[0][0]
        selected.extend(rows)
        for day in days:
            cell = f"{get_column_letter(first+day.day-1)}{row}"
            expected.extend(_expected(op, day, clock, sheet, cell) for clock in (DAY, NIGHT))
    author.add_run(sheet, {"combined_shift": "both", "day_times": [DAY], "night_times": [NIGHT]},
                   selected, expected)


def _four(author, annual):
    sheet = author.workbook.active
    sheet.title = "Годовой объём" if annual else "Месячная матрица"
    a = Operation("QA-FOUR-A", "QA-POWER", "Регламентное обслуживание", "ТО2", "4/год")
    b = Operation("QA-FOUR-B", "QA-VENT", "Осмотр вентиляции", "ТО3", "1/квартал")
    a_counts = [4, 3, 0, 6, 1, 0, 2, 0, 0, 2, 0, 1]
    b_counts = [2, 0, 2, 0, 0, 2, 0, 0, 3, 0, 0, 2]
    header, selected = _monthly(sheet, [
        (a, a_counts, 13), (b, b_counts, 7),
    ], with_cached_formula=not annual)
    if not annual:
        author.formula_values[1, "I3"] = 3
    weekdays, clocks = (1, 3, 5), (DAY, "15:00")
    expected = []
    for (row, op), monthly, annual_count in zip(selected, (a_counts, b_counts), (13, 7)):
        quantities = [(None, annual_count)] if annual else list(enumerate(monthly, 1))
        for month, count in quantities:
            cell = f"{get_column_letter(20 if month is None else month+7)}{row}"
            for day, clock in _quantified_days(author.year, month, count, weekdays, clocks):
                expected.append(_expected(op, day, clock, sheet, cell))
    author.add_run(sheet, {"regular_times": list(clocks),
        "quantity_rules": [{"header_row": header, "scope": "year" if annual else "month",
                            "annual_column": "T" if annual else None, "weekdays": list(weekdays),
                            "use_cached_formula": not annual}]}, selected, expected)


def _hybrid(author):
    daily = author.workbook.active
    daily.title = "Январь по дням"
    monthly = author.workbook.create_sheet("Месяцы")
    a = Operation("QA-FIVE-A", "QA-MAIN", "Еженедельная диагностика", "ТО1", "1/нед")
    b = Operation("QA-FIVE-B", "QA-INDEPENDENT", "Квартальная диагностика", "ТО3", "1/квартал")
    jan_days = [1, 8, 15, 22, 29]
    first, rows = _daily(daily, 1, author.year, [(a, {day: "ТО1" for day in jan_days})])
    author.add_run(daily, {"regular_times": [DAY]}, rows, [
        _expected(a, date(author.year, 1, day), DAY, daily, f"{get_column_letter(first+day-1)}{rows[0][0]}")
        for day in jan_days
    ])
    a_counts = [5, 2, *[0]*10]
    b_counts = [2, 0, 1, 0, 0, 1, 0, 0, 1, 0, 0, 1]
    header, rows = _monthly(monthly, [(a, a_counts, 7), (b, b_counts, 6)])
    expected = []
    for (row, op), counts in zip(rows, (a_counts, b_counts)):
        for month, count in enumerate(counts, 1):
            if op == a and month == 1:
                continue  # Same obligation as the daily worksheet.
            cell = f"{get_column_letter(month+7)}{row}"
            for day, clock in _quantified_days(author.year, month, count, range(1, 8), (DAY,)):
                expected.append(_expected(op, day, clock, monthly, cell))
    author.add_run(monthly, {"regular_times": [DAY],
        "quantity_rules": [{"header_row": header, "scope": "month"}]}, rows, expected, issues=("H3",))


def _telemetry(author):
    daily = author.workbook.active
    daily.title = "Телеметрия"
    rows = [
        (Operation("QA-TELEMETRY-A", "QA-CONTROLLER", "Сверка журнала", "ТО1", "1/нед"),
         {1: "ТО1", 8: "ТО1", 15: "ТО1", 22: "ТО1", 29: "ТО1"}, (DAY, "12:15", NIGHT)),
        (Operation("QA-TELEMETRY-B", "QA-POWER", "Проверка индикации", "ТО2", "1/мес"),
         {7: "ночь", 19: "ночь", 31: "ночь"}, ("21:15", "23:30")),
        (Operation("QA-TELEMETRY-C", "QA-FAN", "Осмотр датчика", "ТО3", "1/квартал"),
         {3: "день", 4: "уточнить"}, ("08:30", "13:30")),
    ]
    first, selected = _daily(daily, 1, author.year, [(op, marks) for op, marks, _ in rows], simple=True)
    expected = [
        _expected(op, date(author.year, 1, day), clock, daily, f"{get_column_letter(first+day-1)}{row}")
        for (row, _), (op, marks, clocks) in zip(selected, rows)
        for day, mark in marks.items() if mark != "уточнить"
        for clock in clocks
    ]
    overnight_op, overnight_marks, _ = rows[1]
    expected.extend(_expected(overnight_op, date(author.year, 1, day), "02:15", daily,
                              f"{get_column_letter(first+day-1)}{selected[1][0]}", day_offset=1)
                    for day in overnight_marks)
    missing_address = f"{get_column_letter(first+3)}{selected[-1][0]}"
    author.add_run(daily, {"regular_times": list(rows[0][2]), "day_times": list(rows[2][2]),
                           "night_times": list(rows[1][2]), "night_after_midnight_times": ["02:15"]},
                   selected, expected, issues=(missing_address,))


def _journal(author):
    sheet = author.workbook.active
    sheet.title = "Журнал"
    a = Operation("QA-JOURNAL-A", "QA-METER", "Контроль показаний", "ТО1", "1/день")
    b = Operation("QA-JOURNAL-B", "QA-VENT", "Проверка воздухообмена", "ТО2", "5/год")
    marks = ({day.day: "ТО1" for day in _period(author.year, 10)}, {3: "ТО2", 24: "ТО2"})
    first, selected = _daily(sheet, 10, author.year, list(zip((a, b), marks)), old_hours=True)
    expected = [
        _expected(op, date(author.year, 10, day), DAY, sheet, f"{get_column_letter(first+day-1)}{row}")
        for (row, op), marked_days in zip(selected, marks)
        for day in marked_days
    ]
    author.add_run(sheet, {"regular_times": [DAY]}, selected, expected)


def _canonical_xlsx(workbook, formula_values):
    intermediate, output = BytesIO(), BytesIO()
    workbook.save(intermediate)
    with ZipFile(intermediate) as source, ZipFile(output, "w", compression=ZIP_DEFLATED) as target:
        for name in sorted(source.namelist()):
            content = source.read(name)
            if name == "docProps/core.xml":
                core = ElementTree.fromstring(content)
                for field_name in ("created", "modified"):
                    field = core.find(DCTERMS_NS+field_name)
                    field.text = "2026-01-01T00:00:00Z"
                content = ElementTree.tostring(core, encoding="utf-8")
            elif name.startswith("xl/worksheets/sheet") and name.endswith(".xml"):
                number = int(name.removeprefix("xl/worksheets/sheet").removesuffix(".xml"))
                wanted = {address: value for (index, address), value in formula_values.items() if index == number}
                if wanted:
                    sheet = ElementTree.fromstring(content)
                    for cell in sheet.iter(XLSX_NS+"c"):
                        if cell.get("r") in wanted:
                            assert cell.find(XLSX_NS+"f") is not None
                            cell.find(XLSX_NS+"v").text = str(wanted[cell.get("r")])
                    content = ElementTree.tostring(sheet, encoding="utf-8")
            target.writestr(ZipInfo(name, (2026, 1, 1, 0, 0, 0)), content, compress_type=ZIP_DEFLATED)
    return output.getvalue()


def generate(profile: str, *, year: int | None = None) -> WorkbookFixture:
    if profile not in PROFILES:
        raise ValueError(f"Unknown workbook profile: {profile}")
    year = year or (2028 if profile == "six-2028" else 2027)
    workbook = Workbook()
    workbook.properties.creator = "FixRate QA synthetic fixtures"
    author = Author(workbook, year)
    if profile.startswith("six-"):
        _six(author, (1,) if profile == "six-january" else tuple(range(1, 13)))
    elif profile.startswith("four-"):
        _four(author, profile == "four-annual")
    elif profile == "five-hybrid":
        _hybrid(author)
    elif profile == "telemetry":
        _telemetry(author)
    else:
        _journal(author)
    for sheet in workbook:
        for cell in sheet[2]:
            cell.font = Font(bold=True, color="DAE8F2")
            cell.fill = PatternFill("solid", fgColor="254356")
        sheet.column_dimensions["B"].width = 32
    content = _canonical_xlsx(workbook, author.formula_values)
    return WorkbookFixture(content, {
        "profile": profile, "year": year, "sha256": sha256(content).hexdigest(),
        "runs": author.runs, "operations": author.operations,
        "count": sum(run["count"] for run in author.runs),
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--profile", action="append", choices=PROFILES)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    for profile in args.profile or PROFILES:
        result = generate(profile)
        (args.output / f"{profile}.xlsx").write_bytes(result.xlsx)
        (args.output / f"{profile}.expected.json").write_text(
            json.dumps(result.manifest, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
        print(f"{profile}: {result.manifest['count']} expected occurrences")


if __name__ == "__main__":
    main()
