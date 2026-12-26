"""Inspect calendar layouts while keeping source marks separate from confirmed dates."""

from collections import Counter
from decimal import Decimal, InvalidOperation
import re

from app.catalog_import import frequency_hint
from app.workbook_cells import column_index


def heading(value):
    return " ".join(re.findall(r"[а-яa-z0-9]+", value.casefold().replace("ё", "е")))


EXPLICIT = (
    ("код работы", "идентификатор работы", "код наряда"),
    ("инвентарный номер", "инв номер", "код оборудования"),
    ("код операции", "код операции то", "код регламента"),
    ("начало", "плановое начало", "дата и время начала"),
    ("крайний срок", "обязательный срок", "дата крайнего срока"),
    ("план чел ч", "плановые трудозатраты", "плановые человеко часы"),
    ("примечание", "комментарий"),
)
CAPTIONS = {
    "title": ("наименование операции", "наименование работы", "операция то", "работа по то", "описание операции", "операция"),
    "kind": ("вид то", "тип то", "вид обслуживания"),
    "frequency": ("периодичность", "периодичность выполнения", "частота"),
    "duration": ("время на опер ч", "время ч", "продолжительность ч", "длительность ч", "время на операцию ч", "часы"),
    "part": ("деталь", "детали", "запчасть", "комплектующие"),
    "resource": ("наработка часов", "наработка ч", "наработка", "ресурс ч"),
    "crew": ("кол во человек", "численность бригады", "человек", "число исполнителей"),
}
MONTHS = ("январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август",
          "сентябрь", "октябрь", "ноябрь", "декабрь")
MONTH_LABELS = set(MONTHS) | {"янв", "фев", "мар", "апр", "июн", "июл", "авг", "сен", "сент", "окт", "ноя", "дек"}
PURCHASE_HEADINGS = (
    {"позиция", "наименование", "наименование товара", "наименование детали", "комплектующие"},
    {"количество", "кол во", "количество шт"},
    {"цена", "цена руб", "стоимость за единицу", "стоимость", "поставщик"},
)


def value(cells, column):
    return cells.get(column, {}).get("value", "")


def normalized_columns(cells):
    return {column: heading(value(cells, column)) for column in cells}


def purchase_header_column(cells):
    columns = normalized_columns(cells)
    labels = set(columns.values())
    if all(labels & group for group in PURCHASE_HEADINGS):
        return next(col for col, label in columns.items() if label in PURCHASE_HEADINGS[0])
    return None


def hidden_row(cells):
    return bool(cells and next(iter(cells.values())).get("row_hidden"))


def explicit_columns(cells):
    normalized = normalized_columns(cells)
    matches = [tuple(col for col, label in normalized.items() if label in aliases) for aliases in EXPLICIT]
    if any(len(columns) != 1 for columns in matches[:5]) or any(len(columns) > 1 for columns in matches[5:]):
        return None
    return tuple(columns[0] if columns else "" for columns in matches)


def location(message, sheet, number=None, column=None, index=0):
    return dict(message=message, sheet=sheet, row=number, column=column, offset=index // 100 * 100)


def _columns(normalized):
    return {key: next((col for col, label in normalized.items() if label in aliases), "")
            for key, aliases in CAPTIONS.items()}


def _number_run(cells, end):
    """A run starts at 1 and follows its physical columns."""
    numbers = sorted(((column_index(col), col, cell["value"]) for col, cell in cells.items()),
                     key=lambda item: item[0])
    for start, (index, _, number) in enumerate(numbers):
        if number != "1":
            continue
        cols = []
        for position, col, item in numbers[start:]:
            if position != index + len(cols) or item != str(len(cols) + 1):
                break
            cols.append(col)
            if len(cols) == end:
                return cols
    return []


def _layout(rows, start=0):
    """Find labels and calendar axes from the cells, including split headers."""
    for index in range(start, len(rows)):
        number, cells = rows[index]
        if hidden_row(cells):
            continue
        labels = normalized_columns(cells)
        columns = _columns(labels)
        month_columns = [col for col, label in labels.items() if label in MONTH_LABELS]
        month = next(iter(month_columns), None)
        if columns["title"] and (columns["frequency"] or columns["kind"]):
            if not month and index:
                month = next((col for col, label in normalized_columns(rows[index - 1][1]).items()
                              if label in MONTH_LABELS), None)
            if month:
                for following, (day_row, day_cells) in enumerate(rows[index + 1:index + 4], index + 1):
                    days = _number_run(day_cells, 28)
                    if days and days[0] == month:
                        first = column_index(days[0])
                        days.extend(col for col in day_cells if value(day_cells, col) in ("29", "30", "31") and
                                    column_index(col) == first + int(value(day_cells, col)) - 1)
                        following_cols = _columns(normalized_columns(day_cells))
                        columns = {key: field or following_cols[key] for key, field in columns.items()}
                        return "days", columns, days, index, following, number, day_row
            if month_columns:
                return "months", columns, month_columns, index, index, number, number
            return "operations", columns, [], index, index, number, number
        months = _number_run(cells, 12) if columns["duration"] else []
        if months:
            next_columns = _columns(normalized_columns(rows[index + 1][1])) if index + 1 < len(rows) else {}
            columns = {key: field or next_columns.get(key, "") for key, field in columns.items()}
            first_data = next((row for _, row in rows[index + 1:index + 8] if _kind_column(row)), {})
            columns["kind"] = _kind_column(first_data)
            columns["frequency"] = next((col for col, cell in first_data.items()
                                         if known_frequency(cell["value"])), "")
            columns["title"] = next((col for col, label in labels.items()
                                     if label.startswith("система ") or label.startswith("наименование ")), "")
            if columns["title"]:
                return "months", columns, months, index, index, number, number
    return None


def _kind_column(cells):
    return next((col for col, cell in cells.items() if re.fullmatch(r"то\s*(?:[123]\*?|р)", cell["value"], re.I)), "")


def known_frequency(value):
    compact = re.sub(r"\s+", "", value.casefold())
    compact = compact.replace("/вквартал", "/квар").replace("/квартал", "/квар").replace("/месяц", "/мес")
    if frequency_hint(compact)["kind"] != "unknown":
        return True
    if frequency_hint(value)["kind"] != "unknown":
        return True
    return bool(re.fullmatch(r"[1-9]\d*/(?:сутки|день|дн|нед|неделю|мес|квар|год)", compact))


def _numeric_issue(raw, positive=False, integer=False):
    if not raw:
        return False
    normalized = re.sub(r"\s+(?:ч|час\w*|чел\w*)\.?$", "", raw.casefold())
    normalized = re.sub(r"\s", "", normalized).replace(",", ".")
    if not re.fullmatch(r"[+-]?\d{1,12}(?:\.\d{1,8})?", normalized):
        return True
    try:
        value = Decimal(normalized)
    except InvalidOperation:
        return True
    return not value.is_finite() or value < 0 or (positive and value == 0) or (integer and value % 1 != 0)


def _inspect_sections(sections, confirmed_year):
    summaries, issues, row_issues = [], [], []
    headers = {}
    for sheet, rows, layout, start, end in sections:
        kind, columns, calendar, header_index, first, header_row, calendar_row = layout
        stats = Counter()
        notes, formula_notes = [], []
        year_labels = {int(value(cells, col)) for _, cells in rows[start:header_index + 1]
                       for col in calendar[:1] if re.fullmatch(r"20\d{2}", value(cells, col))}
        year = next(iter(year_labels)) if len(year_labels) == 1 else confirmed_year if not year_labels else None
        for index in range(start, end):
            number, cells = rows[index]
            if hidden_row(cells):
                continue
            stats["formulas"] += sum(cell["formula"] for cell in cells.values())
            for col, cell in cells.items():
                if cell["formula"] and (cell.get("cell_type") == "e" or not cell["value"]):
                    stats["formula_checks"] += 1
                    if len(formula_notes) < 3:
                        formula_notes.append(location("В формуле нет пригодного сохранённого результата. Сверьте её в Excel.",
                                                      sheet, number, col, index))
            if index <= first:
                continue
            title, type_code, frequency = (value(cells, columns[key]) for key in ("title", "kind", "frequency"))
            if not title:
                continue
            if not type_code and not frequency:
                if value(cells, columns["part"]) or value(cells, columns["resource"]):
                    stats["details"] += 1
                    stats["resource"] += bool(value(cells, columns["resource"]))
                elif value(cells, columns["duration"]) or re.match(r"^(?:№\s*\d|помещ|кроссов)", title, re.I):
                    stats["nested"] += 1
                else:
                    stats["groups"] += 1
                continue
            stats["operations"] += 1
            stats["frequencies"] += known_frequency(frequency)
            stats["details"] += bool(value(cells, columns["part"]))
            stats["resource"] += bool(value(cells, columns["resource"]))
            if re.match(r"^(?:помещ|кроссов|серверн|этаж\s+\d)", title, re.I):
                stats["nested"] += 1
            for col in calendar:
                cell = cells.get(col, {})
                mark = cell.get("value", "")
                if mark or cell.get("formula"):
                    stats["marks"] += 1
                    stats["day_night"] += bool(re.search(r"\bдень\b.*\bночь\b", mark, re.I | re.S))
            if not type_code and columns["kind"]:
                notes.append(location("Заполните вид ТО.", sheet, number, columns["kind"], index))
            if not known_frequency(frequency) and columns["frequency"]:
                notes.append(location("Уточните периодичность операции.", sheet, number, columns["frequency"], index))
            if columns["duration"] and not value(cells, columns["duration"]):
                stats["missing_duration"] += 1
                notes.append(location("Укажите длительность или подтвердите, что она приведена для вложенных строк.", sheet,
                                      number, columns["duration"], index))
            elif _numeric_issue(value(cells, columns["duration"]), positive=True):
                notes.append(location("Укажите положительную длительность в часах.", sheet, number, columns["duration"], index))
            if _numeric_issue(value(cells, columns["crew"]), positive=True, integer=True):
                notes.append(location("Укажите целое положительное число исполнителей.", sheet, number, columns["crew"], index))
            if _numeric_issue(value(cells, columns["resource"])):
                notes.append(location("Уточните значение и единицу наработки детали.", sheet, number, columns["resource"], index))
        if not stats["operations"]:
            continue
        headers.setdefault(sheet, (header_row, columns["title"], header_index))
        stats["calendar_columns"] = len(calendar)
        stats["rows"] = end - start
        summaries.append(dict(sheet=sheet, axis=kind, year=year, header_row=header_row, **{key: stats[key] for key in (
            "rows", "groups", "operations", "nested", "frequencies", "calendar_columns", "marks", "day_night",
            "details", "resource", "formulas", "formula_checks", "missing_duration")}))
        issues.append(location("Для записи в календарь укажите подтверждённые коды оборудования и операций, даты начала и крайние сроки.",
                               sheet, header_row, columns["title"], header_index))
        if calendar:
            if kind == "months":
                wording = "Уточните, что означают месячные значения и формулы: объём работ, часы или допустимые окна."
            else:
                wording = "Уточните смысл отметок по дням."
                if stats["day_night"]:
                    wording += " Для «день/ночь» нужны согласованные часы смен."
            if year is None:
                issues.append(location("Укажите год графика.", sheet, calendar_row, calendar[0], first) |
                              {"code": "missing_year"})
            issues.append(location(wording, sheet, calendar_row, calendar[0], first))
        if stats["resource"]:
            issues.append(location("Уточните, что указано для детали: фактическая наработка или норматив ресурса.",
                                   sheet, header_row, columns["resource"] or columns["part"], header_index))
        row_issues.extend(formula_notes + notes)
    return summaries, issues + row_issues, headers


def _source_sections(sheets):
    for sheet, rows in sheets.items():
        start = 0
        layout = _layout(rows)
        while layout is not None:
            following = _layout(rows, layout[4] + 1)
            end = following[3] if following else len(rows)
            yield sheet, rows, layout, start, end
            start, layout = end, following


def inspect_sources(sheets, confirmed_year=None):
    """Collect calendar tables, findings and the first recognized heading per sheet."""
    tables, issues, headers = _inspect_sections(_source_sections(sheets), confirmed_year)
    by_sheet = {}
    for table in tables:
        sheet = table["sheet"]
        section = {field: table[field] for field in ("axis", "year", "header_row", "operations")}
        if sheet not in by_sheet:
            by_sheet[sheet] = {**table, "sections": [section]}
            continue
        summary = by_sheet[sheet]
        summary["sections"].append(section)
        if summary["year"] != table["year"]:
            summary["year"] = None
        for field, count in table.items():
            if field not in section or field == "operations":
                if isinstance(count, int):
                    summary[field] += count
    return list(by_sheet.values()), issues, headers
