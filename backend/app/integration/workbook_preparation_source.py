"""Propose explicit work occurrences from selected, confirmed XLSX marks."""

from bisect import bisect_right
from calendar import monthrange
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
import json
import re
from zipfile import ZipFile

from app.catalog_excel import NS, column, read_workbook, xml
from app.schemas.maintenance import CalendarPattern
from app.schemas.workbook_preparation import (
    PreparationCandidate, PreparationMark, PreparationRow, PreparationSection, PreparationSheet,
    WorkbookPreparationOptions,
)
from app.scheduling.recurrence import evenly_spaced_positions, occurrence_dates
from app.workbook_cells import column_index, protected_ranges, sheet_parts

from .schedule_sources import CAPTIONS, MONTHS, _source_sections, heading, hidden_row, location, normalized_columns, value
from .workbook_grid import PORTION, grid_row_start
from .workbook_schedule import ScheduleRow


MAX_GENERATED_ROWS = 5000  # Existing planning limit for a complete draft.
MONTH_NUMBERS = {month: number for number, month in enumerate(MONTHS, 1)}
MONTH_NUMBERS.update({
    "янв": 1, "фев": 2, "мар": 3, "апр": 4, "июн": 6, "июл": 7, "авг": 8,
    "сен": 9, "сент": 9, "окт": 10, "ноя": 11, "дек": 12,
})
FIELD_LABELS = {
    "code": ("код работы", "код операции", "номер", "номер операции"),
    "site": ("объект", "наименование объекта", "здание", "объект обслуживания"),
    "system": ("система", "инженерная система", "наименование системы"),
    "system_code": ("код системы", "код инженерной системы"),
    "equipment": ("оборудование", "наименование оборудования", "название оборудования"),
    "equipment_code": ("инвентарный номер", "инв номер", "код оборудования", "инвентарный код"),
    "equipment_group": ("группа оборудования", "тип оборудования", "категория оборудования"),
    "room": ("помещение", "номер помещения", "расположение", "место установки"),
    "norm": ("норматив трудозатрат", "норматив времени", "норма трудозатрат", "норма чел ч", "норма", "нормо часы"),
    "norm_unit": ("единица нормы", "единица трудозатрат", "единица измерения", "единица"),
    "crew": ("кол во сотрудников", "количество сотрудников", "количество человек", "численность"),
    "part": ("деталь", "детали", "запчасть", "наименование детали", "артикул детали", "запасная часть"),
    "part_quantity": ("кол во деталей", "количество деталей", "количество запчастей", "количество комплектующих"),
    "resource": ("норматив ресурса", "ресурс детали", "назначенный ресурс", "ресурс норматив", "норматив ресурса ч"),
    "actual_runtime": ("фактическая наработка", "текущая наработка", "фактическая наработка ч",
                       "наработка фактическая", "текущая наработка ч"),
}
CONTEXT_FIELDS = ("site", "system", "system_code", "equipment", "equipment_code", "equipment_group", "room")
NUMERIC_FIELDS = {"duration", "norm", "crew", "part_quantity", "resource", "actual_runtime"}
RAW_LIMIT = 1000


def _selected_columns(cells, inferred):
    labels = normalized_columns(cells)
    return {field: col for field, col in inferred.items() if col} | {
        field: matches[0] for field, aliases in FIELD_LABELS.items()
        if len(matches := [col for col, label in labels.items() if label in aliases]) == 1
    }


def _sheet_geometry(worksheet, *, source_merges=None, source_protected=None):
    merges = defaultdict(list)
    hidden = []
    for (left, top, right, bottom), merged in protected_ranges(worksheet):
        if source_protected is not None:
            source_protected.append((left,top,right,bottom))
        if merged and 1 <= left <= right <= 16384 and 1 <= top <= bottom <= 1048576:
            ref = f"{column(left)}{top}:{column(right)}{bottom}"
            merges[column(left)].append((top, bottom, ref))
            if source_merges is not None:
                source_merges.append((left, top, right, bottom, ref))
    for node in worksheet.findall(f"{{{NS}}}cols/{{{NS}}}col"):
        if node.get("hidden") in ("1", "true"):
            hidden.append((int(node.get("min", "0")), int(node.get("max", "0"))))
    return {col: sorted(spans) for col, spans in merges.items()}, hidden


def _hidden_column(col, hidden):
    index = column_index(col)
    return any(left <= index <= right for left, right in hidden)


def _merged_span(merges, row, col):
    spans = merges.get(col, ())
    pos = bisect_right(spans, (row, 1048577)) - 1
    return spans[pos] if pos >= 0 and spans[pos][0] <= row <= spans[pos][1] else None


def _source_cell(by_number, merges, row, col):
    span = _merged_span(merges, row, col)
    if span and not hidden_row(by_number.get(span[0], {})):
        return span[0], by_number.get(span[0], {}).get(col, {}), span[2]
    return row, by_number.get(row, {}).get(col, {}), None


def _lineage(sheet, row, col, cell, rule, span=None):
    raw = cell.get("text", cell.get("value", ""))
    formula = cell.get("formula_text")
    return dict(sheet=sheet, row=row, column=col, address=f"{col}{row}", range=span, raw=raw[:RAW_LIMIT],
                formula=bool(cell.get("formula")), formula_text=formula[:RAW_LIMIT] if formula is not None else None,
                raw_truncated=len(raw) > RAW_LIMIT or len(formula or "") > RAW_LIMIT, rule=rule)


def _normalized(field, supplied):
    if field in NUMERIC_FIELDS:
        decimal = supplied.replace(",", ".")
        if re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,8})?", decimal):
            return decimal
    if field == "norm_unit":
        normalized = heading(supplied)
        return {"чел ч": "person_hour", "чел час": "person_hour", "человеко часы": "person_hour",
                "час": "elapsed_hour", "ч": "elapsed_hour", "часы": "elapsed_hour"}.get(normalized, supplied)
    return supplied


def _candidate(field, name, row, col, cell, rule, span=None, *, normalized=None):
    raw = cell.get("value", "")
    if not col or not (raw or cell.get("formula")):
        return None
    resolved = _normalized(field, raw) if normalized is None else normalized
    return PreparationCandidate(field=field, value=resolved[:RAW_LIMIT],
                                **_lineage(name, row, col, cell, rule, span))


def _mark_kind(cells, col):
    cell = cells[col]
    raw = cell["value"]
    if cell.get("formula") or cell.get("cell_type") == "e":
        return "unsupported"
    normalized = " ".join(raw.casefold().split())
    if re.fullmatch(r"(?:день(?: |\s*/\s*)ночь|ночь(?: |\s*/\s*)день)", normalized):
        return "combined"
    if normalized == "день":
        return "day"
    if normalized == "ночь":
        return "night"
    if re.fullmatch(r"то\s*(?:[123]|р)|1(?:[.,]0+)?", normalized):
        return "regular"
    return "unsupported"


def _calendar_value(raw, axis):
    if raw.isascii() and raw.isdecimal():
        return int(raw), None
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:T00:00:00)?", raw):
        try:
            dt = date.fromisoformat(raw[:10])
        except ValueError:
            return None, None
        return (dt.month if axis == "months" else dt.day), dt
    if axis == "months":
        return MONTH_NUMBERS.get(heading(raw)), None
    return None, None


def _header_context(name, rows, merges, start, header, calendar):
    names = {label: field for field in CONTEXT_FIELDS for label in FIELD_LABELS[field]}
    context = {}
    for number, cells in rows[max(0, start - 2):header]:
        if hidden_row(cells):
            continue
        for col, cell in cells.items():
            caption, fact = cell["value"], ""
            match = re.fullmatch(r"([^:—]+)\s*[:—]\s*(.+)", cell["value"])
            if match:
                caption, fact = match.groups()
            elif match := re.fullmatch(r"(?i)(система|объект)\s+(.+)", cell["value"]):
                caption, fact = match.groups()
            field = names.get(heading(caption))
            if not field:
                continue
            where = col if fact else column(column_index(col) + 1)
            origin = cells.get(where, {})
            candidate = _candidate(field, name, number, where, origin, "explicit_header_context",
                                   (span[2] if (span := _merged_span(merges, number, where)) else None),
                                   normalized=fact or None)
            if candidate is not None:
                context[field] = candidate
    if calendar:
        calendar_col = calendar[0]
        for number, cells in reversed(rows[max(0, start - 2):header + 1]):
            cell = cells.get(calendar_col, {})
            raw = cell.get("value", "")
            if re.fullmatch(r"20[0-9]{2}", raw) and "plan_year" not in context and not cell.get("formula"):
                context["plan_year"] = _candidate("plan_year", name, number, calendar_col, cell, "calendar_year_label")
            month = MONTH_NUMBERS.get(heading(raw))
            if month and "plan_month" not in context and not cell.get("formula"):
                context["plan_month"] = _candidate("plan_month", name, number, calendar_col, cell, "calendar_month_label",
                                                  normalized=str(month))
    return context


def _section(name, rows, layout, start, end, geometry, *, manual=None, subject="schedule", link_norm_columns=None):
    axis, columns, calendar, header, first, header_row, _ = layout
    merges, hidden_columns = geometry
    by_number = dict(rows)
    title_col = columns["title"]
    if _hidden_column(title_col, hidden_columns):
        return None
    header_cells = rows[header][1]
    period_row, period_cells = rows[first]
    split_headers = period_cells | {col: cell for col, cell in header_cells.items() if cell["value"]}
    aliases = dict(manual.columns) if manual else _selected_columns(split_headers, columns)
    if not manual and axis != "operations" and "code" not in aliases and column_index(title_col) > 1:
        preceding = column(column_index(title_col) - 1)
        if value(header_cells, preceding).strip() in ("", "№", "№ п/п"):
            aliases["code"] = preceding
    if not manual:
        duration_col = aliases.get("duration", "")
        if heading(value(split_headers, duration_col)) in FIELD_LABELS["norm"]:
            aliases.pop("duration", None)
        resource_col = aliases.get("resource", "")
        if heading(value(header_cells, resource_col)) not in FIELD_LABELS["resource"]:
            aliases.pop("resource", None)
            if resource_col and resource_col != aliases.get("actual_runtime"):
                aliases["usage_unclassified"] = resource_col
    aliases = {key: col for key, col in aliases.items() if key != "title" and not _hidden_column(col, hidden_columns)}
    raw_context = _header_context(name, rows, merges, start, header, calendar)
    if axis == "days" and period_row != header_row and not hidden_row(period_cells):
        context = heading(value(period_cells, title_col))
        role = ("system" if context.startswith("система ") else
                "equipment_group" if context.startswith(("сплитсистем", "мультисплитсистем", "холодильные машины")) else None)
        if role and role not in raw_context:
            raw_context[role] = _candidate(role, name, period_row, title_col, period_cells[title_col], "calendar_header_context")
    found_month = raw_context.get("plan_month")
    found_year = raw_context.get("plan_year")
    month = int(found_month.value) if axis == "days" and found_month else None
    year = int(found_year.value) if found_year else None
    periods = []
    bound = 31 if axis == "days" else 12
    calendar_dates = set()
    for index, col in enumerate(calendar):
        cell = period_cells.get(col, {})
        period, parsed_date = _calendar_value(cell.get("value", ""), axis)
        if manual and manual.period_start is not None:
            period = manual.period_start + index
            parsed_date = None
        if _hidden_column(col, hidden_columns) or period is None or not 1 <= period <= bound or (
            cell.get("formula") and (manual is None or manual.period_start is None)
        ):
            if manual:
                raise ValueError(f"Укажите однозначный период для календарной колонки {col}.")
            continue
        if parsed_date:
            calendar_dates.add((parsed_date.year, parsed_date.month))
        periods.append((col, period))
    if manual and len({period for _, period in periods}) != len(periods):
        raise ValueError("В выбранном календарном диапазоне повторяются периоды.")
    if axis != "operations" and not periods:
        return None
    if axis == "days" and calendar_dates:
        if len(calendar_dates) != 1:
            raise ValueError("Для дневного блока выберите даты одного месяца.")
        year, month = next(iter(calendar_dates))
    if manual and manual.month:
        if month and manual.month != month:
            raise ValueError("Указанный месяц отличается от заголовка календарного блока.")
        month = manual.month
    period_candidates = [
        _candidate("period", name, period_row, col, period_cells.get(col, {}), "calendar_period_header",
                   normalized=str(period))
        for col, period in periods
    ]
    section_title = next((value(cells, title_col) for _, cells in reversed(rows[start:header])
                          if value(cells, title_col) and not hidden_row(cells)), "")
    if subject in ("equipment", "parts"):
        name_field = "equipment" if subject == "equipment" else "part"
    else:
        name_field = "operation"
    scope_context = [candidate for field, candidate in raw_context.items() if field in CONTEXT_FIELDS]
    header_unit = None
    norm_col = aliases.get("norm", "")
    if link_norm_columns is not None and subject in ("schedule", "operations"):
        titles = {col for col, label in normalized_columns(split_headers).items()
                  if label in CAPTIONS["title"] and not _hidden_column(col, hidden_columns)}
        if manual or len(titles | {title_col}) == 1:
            link_norm_columns[header_row] = (norm_col if norm_col and norm_col not in calendar
                                             and column_index(norm_col) <= 16384 else "")
    if heading(value(split_headers, norm_col)) == "норма чел ч" and "norm_unit" not in aliases:
        unit_row = header_row if value(header_cells, norm_col) else period_row
        header_unit = _candidate("norm_unit", name, unit_row, norm_col, split_headers[norm_col],
                                 "unit_in_norm_header", normalized="person_hour")
    group, parents, operations = None, {}, []
    data_start = manual.first_data_row if manual and manual.first_data_row is not None else max(header_row, period_row) + 1
    grid_start = grid_row_start(name, rows)
    for index in range(header + 1, end):
        number, cells = rows[index]
        if number < data_start or hidden_row(cells) or (manual and manual.last_data_row and number > manual.last_data_row):
            continue
        if not cells:
            continue
        title = value(cells, title_col).strip()
        if not title:
            continue
        kind = value(cells, aliases.get("kind", "")).strip()
        frequency = value(cells, aliases.get("frequency", "")).strip()
        rule = "manual_column" if manual else "recognized_header"
        if subject == "schedule" and not manual and not (kind or frequency):
            if not any(value(cells, aliases.get(field, "")) for field in (
                "part", "resource", "usage_unclassified", "actual_runtime", "duration", "norm"
            )):
                group = _candidate("group", name, number, title_col, cells[title_col], "source_group_heading")
                parents.clear()
            continue
        code = value(cells, aliases.get("code", "")).strip()[:120]
        parent_code, dot, _ = code.rpartition(".")
        group_candidate = parents.get(parent_code, group) if dot else group
        if code:
            parents[code] = _candidate("group", name, number, title_col, cells[title_col],
                                       "source_operation_hierarchy")
        candidates = [_candidate(name_field, name, number, title_col, cells[title_col], rule,
                                 (span[2] if (span := _merged_span(merges, number, title_col)) else None))]
        for field, col in aliases.items():
            if field == name_field and col == title_col:
                continue
            origin, cell, span = _source_cell(by_number, merges, number, col) if field in CONTEXT_FIELDS else (
                number, cells.get(col, {}), None
            )
            field_rule = "merged_context" if span and origin != number else (
                "ambiguous_usage_caption" if field == "usage_unclassified" else rule
            )
            if candidate := _candidate(field, name, origin, col, cell, field_rule, span):
                candidates.append(candidate)
        if group_candidate and "room" not in aliases and re.match(
            r"^(?:кроссовая|серверная|щитовая|помещение|этаж)\s+(?:№\s*)?[0-9]+\b", title, re.I
        ):
            candidates.append(_candidate("room", name, number, title_col, cells[title_col], "source_hierarchy_room"))
        candidates.extend(candidate for candidate in scope_context
                          if all(item is None or item.field != candidate.field for item in candidates))
        candidates.extend(candidate for candidate in (group_candidate, header_unit) if candidate is not None)
        marks = [
            PreparationMark(
                period=period, value=value(cells, col)[:160],
                kind="unsupported" if (span := _merged_span(merges, number, col)) else _mark_kind(cells, col),
                cell_type=cells[col].get("cell_type"),
                **_lineage(name, number, col, cells[col], "merged_calendar_mark" if span else
                           "calendar_formula" if cells[col].get("formula") else
                           "manual_calendar_mark" if manual else "source_calendar_mark",
                           span[2] if span else None),
            )
            for col, period in periods
            if col in cells and (value(cells, col).strip() or cells[col].get("formula"))
        ]
        shown_hours = value(cells, aliases.get("duration") or aliases.get("norm", ""))
        operations.append(PreparationRow(
            row=number, column=title_col, offset=(index - grid_start) // PORTION * PORTION, code=code, title=title[:300],
            group=group_candidate.value[:300] if group_candidate else "", kind=kind[:80], frequency=frequency[:160],
            source_hours=shown_hours[:120], marks=marks, candidates=[candidate for candidate in candidates if candidate],
        ))
    if not operations:
        return None
    return PreparationSection(header_row=header_row, title=section_title[:300], axis=axis,
                              month=month, year=year, subject=subject, manual=manual is not None, rows=operations,
                              candidates=list(raw_context.values()) + [candidate for candidate in period_candidates if candidate])




def _noncalendar_layouts(rows):
    for index, (number, cells) in enumerate(rows):
        if hidden_row(cells):
            continue
        labels = normalized_columns(cells)
        aliases = _selected_columns(cells, {})
        if aliases.get("part") and any(aliases.get(field) for field in (
            "equipment_code", "resource", "actual_runtime", "part_quantity"
        )):
            title_col, subject = aliases["part"], "parts"
        elif aliases.get("equipment_code") and (
            title_col := aliases.get("equipment") or next(
                (col for col, label in labels.items() if label in ("название", "наименование")), None
            )
        ):
            subject = "equipment"
        else:
            continue
        yield ("operations", aliases | {"title": title_col}, [], index, index, number, number), subject


def _section_layouts(name, rows):
    layouts = {layout[3]: (layout, start, "schedule" if layout[0] != "operations" else "operations")
               for _, _, layout, start, _ in _source_sections({name: rows})}
    for layout, subject in _noncalendar_layouts(rows):
        if layout[3] not in layouts:
            layouts[layout[3]] = layout, layout[3], subject
    return layouts


def _automatic_sections(name, rows, geometry, *, link_norm_columns=None):
    layouts = _section_layouts(name, rows)
    headers = sorted(layouts)
    sections = []
    for i, header in enumerate(headers):
        layout, start, subject = layouts[header]
        end = headers[i + 1] if i + 1 < len(headers) else len(rows)
        if section := _section(name, rows, layout, start, end, geometry, subject=subject,
                               link_norm_columns=link_norm_columns):
            sections.append(section)
    return sections


def _manual_section(name, rows, geometry, manual, *, link_norm_columns=None):
    positions = {number: index for index, (number, _) in enumerate(rows)}
    heading_row, period_row = manual.header_row, manual.period_row or manual.header_row
    for number in (heading_row, period_row):
        if number not in positions or not rows[positions[number]][1] or hidden_row(rows[positions[number]][1]):
            raise ValueError(f"Строка {number} отсутствует или скрыта. Выберите видимый заголовок.")
    start = manual.first_data_row or max(heading_row, period_row) + 1
    last = max(positions, default=0)
    if start > last or (manual.last_data_row is not None and manual.last_data_row > last):
        raise ValueError("Указанный диапазон строк выходит за пределы данных листа.")
    hidden = geometry[1]
    mapped = set(manual.columns.values()) | {manual.title_column}
    calendar = []
    if manual.axis != "operations":
        left, right = map(column_index, (manual.calendar_start_column, manual.calendar_end_column))
        max_span = 31 if manual.axis == "days" else 12
        if not 1 <= left <= right <= 16384 or right - left + 1 > max_span:
            raise ValueError(f"Укажите от 1 до {max_span} соседних календарных колонок.")
        calendar = [column(index) for index in range(left, right + 1)]
        if mapped.intersection(calendar):
            raise ValueError("Колонки данных и календаря не должны пересекаться.")
    visible_columns = {col for _, cells in rows if not hidden_row(cells) for col in cells}
    for col in [*sorted(mapped), *calendar]:
        if col not in visible_columns or _hidden_column(col, hidden):
            raise ValueError(f"Колонка {col} отсутствует или скрыта. Выберите видимую колонку.")
    layouts = _section_layouts(name, rows) if link_norm_columns is not None else {}
    if manual.axis != "operations":
        subject = "schedule"
    elif (recognized := layouts.get(positions[heading_row])) \
            and recognized[2] in ("schedule", "operations") and recognized[0][1]["title"] == manual.title_column:
        subject = "operations"
    elif manual.columns.get("part"):
        subject = "parts"
    elif manual.columns.get("equipment") or manual.columns.get("equipment_code"):
        subject = "equipment"
    else:
        subject = "operations"
    header = positions[heading_row]
    layout = (manual.axis, {"title": manual.title_column}, calendar, header, positions[period_row], heading_row, period_row)
    end = min((index for index in layouts if index>header), default=len(rows))
    section = _section(name, rows, layout, 0, end, geometry, manual=manual, subject=subject,
                       link_norm_columns=link_norm_columns)
    if not section:
        raise ValueError("В выбранных строках нет названий. Проверьте колонку и границы данных.")
    return section


def inspect_preparation(content, *, sheet=None, manual=None):
    """Read supported source blocks without changing the stored XLSX."""
    return _inspect_source(content, sheet=sheet, manual=manual)


def inspect_source_links(content, *, sheet, manual=None, deadline=None) -> dict[tuple[int, int, str], dict]:
    """Return coordinates and cell states, not values or planning decisions."""
    facts = {}
    _inspect_source(content, sheet=sheet, manual=manual, link_facts=facts, deadline=deadline)
    return facts


def inspect_mark_evidence(content, *, sheet, manual, coordinates, deadline):
    """Return only explicit literal mark evidence; never produce schedule rows."""
    facts = {}
    if manual and manual.axis == "operations":
        manual = None  # The exact anchor must independently match a recognized calendar block.
    _inspect_source(content, sheet=sheet, manual=manual, mark_facts=facts,
                    mark_coordinates=coordinates, deadline=deadline)
    return facts


def _mark_evidence(rows, sections, coordinates, protected, hidden_columns):
    cells_by_row = dict(rows)
    choices = defaultdict(list)
    for section in sections:
        if section.axis != "days" or section.subject not in ("schedule","operations"):
            continue
        period_cells = {(candidate.column,candidate.value):candidate for candidate in section.candidates
                        if candidate.field=="period"}
        for operation in section.rows:
            anchor = f"{operation.column}{operation.row}"
            for mark in operation.marks:
                key = (section.header_row,operation.row,anchor,mark.address)
                if key not in coordinates:
                    continue
                header = period_cells.get((mark.column,str(mark.period)))
                cell = cells_by_row[operation.row][mark.column]["comparison"]
                if header is None or mark.formula or mark.raw_truncated or cell.text is None:
                    continue
                if not re.fullmatch(r"то\s*[123]",cell.text.strip().casefold()):
                    continue
                x = column_index(mark.column)
                if _hidden_column(mark.column,hidden_columns) or any(
                        left<=x<=right and (top<=operation.row<=bottom or top<=header.row<=bottom)
                        for left,top,right,bottom in protected):
                    continue
                raw_header = cells_by_row[header.row][mark.column]
                if raw_header["formula"] or raw_header["cell_type"] in ("e","b"):
                    continue
                period, explicit_day = _calendar_value(raw_header["value"],"days")
                if period!=mark.period:
                    continue
                choices[key].append(dict(raw=cell.text,cell_type=cell.source_type,element="calendar_mark",
                                         observed_on=explicit_day,period_address=header.address,
                                         deadline_on=None,placement=None))
    return {key:items[0] for key,items in choices.items() if len(items)==1}


def _link_facts(rows, sections, norm_columns, source_merges, *, excluded_rows=()):
    cells_by_row = dict(rows)
    projected_merges = {}
    def spans_for(col):
        if col not in projected_merges:
            index = column_index(col)
            spans = sorted((top, bottom, ref) for left, top, right, bottom, ref in source_merges
                           if left <= index <= right)
            ambiguous = any(previous[1] >= following[0] for previous, following in zip(spans, spans[1:]))
            projected_merges[col] = None if index > 16384 or ambiguous else {col: spans}
        return projected_merges[col]

    for section in sections:
        if section.header_row not in norm_columns or section.header_row in excluded_rows:
            continue
        norm_col = norm_columns[section.header_row]
        for row in section.rows:
            if row.row in excluded_rows:
                continue
            col = row.column
            merges = spans_for(col)
            if merges is None:
                continue
            cells = cells_by_row[row.row]
            anchor = cells[col]
            address = anchor["address"]
            span = _merged_span(merges, row.row, col)
            if anchor["formula"] or anchor["cell_type"] == "e" or (span and span[2].split(":")[0] != address):
                continue
            cell = cells.get(norm_col)
            norm_source = dict(address=f"{norm_col}{row.row}" if norm_col else None)
            if not norm_col:
                norm_source["state"] = "unmapped"
            elif (norm_merges := spans_for(norm_col)) is None:
                norm_source["state"] = "ambiguous"
            elif norm_span := _merged_span(norm_merges, row.row, norm_col):
                norm_source.update(state="merged", range=norm_span[2], anchor=norm_span[2].split(":")[0])
            else:
                norm_source["state"] = ("missing" if cell is None else "formula" if cell["formula"] else
                                        "error" if cell["cell_type"] == "e" else "literal" if cell["text"] != "" else "blank")
            yield (section.header_row, row.row, address), dict(
                address=address, rule="manual_column" if section.manual else "recognized_header",
                range=span[2] if span else None,
                norm_source=norm_source,
            )


def _registry_rows(name, rows):
    layouts = _section_layouts(name, rows)
    headers = sorted(layouts)
    return {number
            for start, end in zip(headers, headers[1:] + [len(rows)])
            if layouts[start][2] in ("equipment", "parts")
            for number, _ in rows[start:end]}


def _inspect_source(content, *, sheet, manual, link_facts=None, mark_facts=None, mark_coordinates=(), deadline=None):
    sheet_states = {}
    comparison = {"sheets":{}} if mark_facts is not None else None
    workbook = read_workbook(content, datetime_cells=True, provenance=True, sheet_states=sheet_states,
                             comparison=comparison,deadline=deadline)
    if manual and (sheet not in workbook or sheet_states.get(sheet)):
        raise ValueError("Выберите существующий видимый лист книги.")
    sections = {}
    with ZipFile(BytesIO(content)) as package:
        parts = sheet_parts(package)
        for name, rows in workbook.items():
            if sheet_states[name] or (name != sheet and (link_facts is not None or mark_facts is not None or (sheet and not manual))):
                continue
            norm_columns = {} if link_facts is not None else None
            source_merges = [] if link_facts is not None else None
            source_protected = [] if mark_facts is not None else None
            try:
                geometry = _sheet_geometry(xml(package.read(parts[name])), source_merges=source_merges,source_protected=source_protected)
            except (TypeError, AttributeError, ValueError):
                raise ValueError("Не удалось прочитать скрытые и объединённые области листа.") from None
            result = ([_manual_section(name, rows, geometry, manual, link_norm_columns=norm_columns)]
                      if manual and name == sheet else
                      _automatic_sections(name, rows, geometry, link_norm_columns=norm_columns))
            if link_facts is not None:
                excluded_rows = _registry_rows(name, rows) if manual else ()
                link_facts.update(_link_facts(rows, result, norm_columns, source_merges, excluded_rows=excluded_rows))
            if mark_facts is not None:
                mark_facts.update(_mark_evidence(rows,result,mark_coordinates,source_protected,geometry[1]))
            if result:
                sections[name] = result
    return [PreparationSheet(name=name, sections=items) for name, items in sections.items()]


def _identity(sheet, source, keys, axis, year, period, *, slot=1, quantity_ordinal=None):
    code = source.code or source.title
    row_identity = code if keys[code] == 1 else (code, source.row)
    identity = (sheet, row_identity, axis, year, period)
    if quantity_ordinal is not None:
        identity += ("quantity", quantity_ordinal)
    elif slot != 1:
        identity += ("execution", slot)
    payload = json.dumps(identity, ensure_ascii=False)
    return "xlsx:" + sha256(payload.encode()).hexdigest()


def _period_date(section, mark, options):
    month = section.month or options.month
    if section.axis == "days" and month is None:
        raise ValueError("Укажите месяц дневного графика.")
    if section.axis == "months" and options.month_day is None:
        raise ValueError("Укажите день месяца для подтверждённой отметки.")
    if section.axis == "months":
        month, day = mark.period, options.month_day
    else:
        day = mark.period
    try:
        return date(options.year, month, day)
    except ValueError:
        raise ValueError("Указанного дня нет в этом месяце.") from None


def _clocks(options, kind):
    supplied, fallback, message = {
        "day": (options.day_times, options.day_start, "Укажите время выполнения для дневной смены."),
        "night": (options.night_times, options.night_start, "Укажите время выполнения для ночной смены."),
        "regular": (options.regular_times, options.default_start, "Укажите время выполнения для обычных отметок."),
    }[kind]
    starts = [(0, time.fromisoformat(clock)) for clock in supplied or ([fallback] if fallback else [])]
    if kind == "night":
        starts.extend((1, time.fromisoformat(clock)) for clock in options.night_after_midnight_times)
    if not starts:
        raise ValueError(message)
    return tuple(sorted(starts))


def _start_times(mark, options, override):
    kind = override or mark.kind
    if kind == "skip":
        raise ValueError("Отметка исключена инженером из публикации.")
    if kind == "unsupported":
        raise ValueError("Значение или формула требует отдельной сверки. Работа не подготовлена.")
    if kind == "combined":
        if not options.combined_shift:
            raise ValueError("Уточните, какие выполнения означает эта отметка «день/ночь».")
        if options.combined_shift == "both":
            clocks = _clocks(options, "day") + _clocks(options, "night")
            if len(set(clocks)) != len(clocks):
                raise ValueError("Начала самостоятельных выполнений в разных сменах должны различаться.")
            return tuple(sorted(clocks))
        kind = options.combined_shift
    return _clocks(options, kind)


def _quantity_rules(sheet, options):
    sections = {section.header_row: section for section in sheet.sections}
    valid = {}
    for rule in options.quantity_rules:
        section = sections.get(rule.header_row)
        if not section or section.subject not in ("operations", "schedule"):
            raise ValueError("Блок правила количества отсутствует на выбранном листе.")
        if rule.scope == "month" and section.axis != "months":
            raise ValueError("Месячное количество можно применить только к блоку месяцев.")
        if rule.scope == "year" and (
            section.axis == "days" or any(candidate.field == "period" and candidate.column == rule.annual_column
                                           for candidate in section.candidates)
        ):
            raise ValueError("Выберите отдельную колонку годового итога, вне календарных колонок.")
        valid[rule.header_row] = rule
    return valid


def _annual_cells(content, sheet):
    rows = dict(read_workbook(content, datetime_cells=True, provenance=True)[sheet])
    with ZipFile(BytesIO(content)) as package:
        worksheet = xml(package.read(sheet_parts(package)[sheet]))
    merges, hidden = _sheet_geometry(worksheet)
    return rows, merges, hidden


def _annual_mark(annual, sheet, source, quantity):
    rows, merges, hidden = annual
    col = quantity.annual_column
    if _hidden_column(col, hidden):
        raise ValueError("Колонка годового итога скрыта.")
    if any(candidate.column == col and candidate.row == source.row and candidate.field not in ("group", "period")
           for candidate in source.candidates):
        raise ValueError("Колонка годового итога уже относится к другому полю строки.")
    if _merged_span(merges, source.row, col):
        raise ValueError("Проверьте объединённую ячейку годового количества.")
    cell = rows.get(source.row, {}).get(col, {})
    return PreparationMark(
        period=1, value=cell.get("value", "")[:160], kind="unsupported", cell_type=cell.get("cell_type"),
        **_lineage(sheet, source.row, col, cell, "annual_quantity_column"),
    )


def _count(mark, rule):
    if mark.range or mark.raw_truncated or mark.cell_type in ("b", "e"):
        raise ValueError("В выбранной ячейке нет надёжного значения количества.")
    if mark.formula and not rule.use_cached_formula:
        raise ValueError("Сохранённый результат формулы требует явного разрешения в правиле блока.")
    raw = mark.value.strip().replace(",", ".")
    message = "Укажите целое неотрицательное количество либо исключите эту ячейку из выбора."
    if not re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?(?:[Ee][+-]?[0-9]{1,6})?", raw):
        raise ValueError(message)
    amount = Decimal(raw)
    if amount < 0 or amount != amount.to_integral_value():
        raise ValueError(message)
    if amount > MAX_GENERATED_ROWS:
        raise ValueError(f"За один раз доступно до {MAX_GENERATED_ROWS} работ.")
    return int(amount)


@lru_cache(maxsize=256)
def _allowed_dates(first, last, weekdays, excluded_dates):
    pattern = CalendarPattern(frequency="day", anchor_date=first, weekdays=list(weekdays),
                              excluded_dates=list(excluded_dates))
    return tuple(occurrence_dates(pattern, first, last))


def _quantity_allocations(mark, rule, options, override, binding, quantity_slots):
    if override == "skip":
        raise ValueError("Отметка исключена инженером из публикации.")
    if rule.scope == "month":
        month = mark.period
        lower, upper = date(options.year, month, 1), date(options.year, month, monthrange(options.year, month)[1])
    else:
        lower, upper = date(options.year, 1, 1), date(options.year, 12, 31)
    count = 1 if override else _count(mark, rule)
    if count == 0:
        return ()
    clocks = _clocks(options, override or "regular")
    days = _allowed_dates(lower, upper, tuple(sorted(rule.weekdays)), tuple(sorted(rule.excluded_dates)))
    sources = {
        (nominal + timedelta(days=offset), clock, slot): nominal
        for nominal in days for slot, (offset, clock) in enumerate(clocks, 1)
    }
    available, retained = sorted(sources), {}
    if quantity_slots is not None:
        available, retained = quantity_slots(binding, mark.column, sources, options)
    if any(ordinal > count or slot not in available for ordinal, slot in retained.items()):
        raise ValueError("Новое правило затрагивает опубликованные выполнения. Сверьте их в календаре.")
    size = len(available)
    if count > size:
        raise ValueError(f"Для {count} выполнений доступны {size} подтверждённых слотов. Уточните график работы.")
    retained_slots = set(retained.values())
    remaining = [slot for slot in available if slot not in retained_slots]
    extra = iter(remaining[pos] for pos in evenly_spaced_positions(len(remaining), count - len(retained)))
    placements = [retained[ordinal] if ordinal in retained else next(extra) for ordinal in range(1, count + 1)]
    return [(datetime.combine(day, clock), slot, sources[day, clock, slot]) for day, clock, slot in placements]


def _build_rows(options, binding, source, mark, slots, axis, period, keys, *, quantity=False):
    result = []
    hours = format(binding.planned_hours, "f") if binding.planned_hours is not None else None
    for index, (start, slot, source_day) in enumerate(slots, 1):
        deadline = start.date() + timedelta(days=options.deadline_days or 0)
        if deadline.year > 2099:
            raise ValueError("Крайний срок выходит за пределы поддерживаемого года.")
        result.append(ScheduleRow(
            number=source.row, offset=source.offset,
            key=_identity(options.sheet, source, keys, axis, options.year, period, slot=slot,
                          quantity_ordinal=index if quantity else None),
            asset=binding.asset_code, operation=binding.operation_code, start=start,
            due=deadline, hours=hours, note="", sheet=options.sheet,
            columns=(source.column, source.column, source.column, mark.column, mark.column, source.column, source.column),
            system_id=None, source_column=mark.column, source_axis=axis,
            source_operation=source.code or source.title, execution_slot=slot, source_day=source_day,
            quantity_ordinal=index if quantity else None,
        ))
    return result


def prepare_schedule(content, options: WorkbookPreparationOptions, *, sheets=None, quantity_slots=None,
                     reserve_rows=None):
    """Make only explicitly confirmed occurrences; errors remain tied to source cells."""
    available = sheets
    if available is None or (options.manual and not any(
        source.name == options.sheet and any(section.manual for section in source.sections) for source in available
    )):
        available = inspect_preparation(content, sheet=options.sheet, manual=options.manual)
    source_sheet = next((sheet for sheet in available if sheet.name == options.sheet), None)
    if not source_sheet:
        return [], [location("Выберите лист с распознанным дневным или месячным графиком.", options.sheet)]
    deadline_confirmed = options.deadline_same_day or options.deadline_days is not None
    if not (options.year and options.confirmed_marks and deadline_confirmed):
        issues = [location(message, options.sheet) for present, message in (
            (options.year, "Укажите год графика."),
            (options.confirmed_marks, "Подтвердите правила преобразования выбранных отметок и количеств в выполнения."),
            (deadline_confirmed, "Подтвердите крайний срок относительно дня начала."),
        ) if not present]
        return [], issues
    if not options.bindings:
        return [], [location("Сопоставьте хотя бы одну строку с оборудованием и операцией.", options.sheet)]
    try:
        rules = _quantity_rules(source_sheet, options)
    except ValueError as error:
        return [], [location(str(error), options.sheet)]
    annual = _annual_cells(content, options.sheet) if any(rule.scope == "year" for rule in rules.values()) else None
    source_rows = {row.row: (section, row) for section in source_sheet.sections for row in section.rows}
    keys = Counter(row.code or row.title for _, row in source_rows.values())
    result, issues, quantities = [], [], []

    def append(rows):
        result.extend(rows)
        if reserve_rows:
            reserve_rows(rows)

    def too_many():
        return [], [location(f"За один раз подготовьте до {MAX_GENERATED_ROWS} работ. Сократите выбор отметок.",
                             options.sheet)]

    for binding in options.bindings:
        if binding.row not in source_rows:
            issues.append(location("Строка больше не относится к распознанному графику.", options.sheet))
            continue
        section, source = source_rows[binding.row]
        quantity = rules.get(section.header_row)
        annual_rule = quantity is not None and quantity.scope == "year"
        if annual_rule and (binding.columns or binding.mark_overrides):
            issues.append(location("Для годового итога уберите отдельный выбор месячных отметок.",
                                   options.sheet, source.row, quantity.annual_column, source.offset))
            continue
        if annual_rule:
            try:
                marks = (_annual_mark(annual, options.sheet, source, quantity),)
            except ValueError as error:
                issues.append(location(str(error), options.sheet, source.row, quantity.annual_column, source.offset))
                continue
        else:
            marks = source.marks
        if not marks:
            issues.append(location("В строке нет календарных отметок.", options.sheet,
                                   source.row, source.column, source.offset))
            continue
        columns = set(binding.columns or ())
        if (columns | set(binding.mark_overrides)) - {mark.column for mark in marks}:
            issues.append(location("Выбранная отметка в текущей строке отсутствует.", options.sheet,
                                   source.row, source.column, source.offset))
            continue
        marks = [mark for mark in marks if not columns or mark.column in columns]
        if len({mark.period for mark in marks}) != len(marks):
            issues.append(location("Для строки указано несколько календарных колонок одного периода.",
                                   options.sheet, source.row, source.column, source.offset))
            continue
        for mark in marks:
            try:
                override = binding.mark_overrides.get(mark.column)
                if quantity:
                    quantities.append((binding, source, mark, quantity, override))
                    continue
                axis = section.axis
                day = _period_date(section, mark, options)
                period = (day.month, mark.period) if axis == "days" else (mark.period,)
                slots = [(datetime.combine(day + timedelta(days=offset), clock), slot, day)
                         for slot, (offset, clock) in enumerate(_start_times(mark, options, override), 1)]
                prepared = _build_rows(options, binding, source, mark, slots, axis, period, keys)
            except ValueError as error:
                issues.append(location(str(error), options.sheet, source.row, mark.column, source.offset))
                continue
            append(prepared)
            if len(result) > MAX_GENERATED_ROWS:
                return too_many()
    def period_key(item):
        binding, _, mark, rule, _ = item
        return binding.asset_code, binding.operation_code, rule.scope, mark.period

    repeated = Counter(map(period_key, quantities))
    for item in sorted(quantities, key=lambda item: (item[1].row, item[2].period)):
        binding, source, mark, rule, override = item
        try:
            if repeated[period_key(item)] > 1:
                raise ValueError("В нескольких строках указано количество для одной операции, оборудования и периода.")
            axis = "years" if rule.scope == "year" else "months"
            period = () if rule.scope == "year" else (mark.period,)
            slots = _quantity_allocations(mark, rule, options, override, binding, quantity_slots)
            prepared = _build_rows(options, binding, source, mark, slots, axis, period, keys, quantity=True)
        except ValueError as error:
            issues.append(location(str(error), options.sheet, source.row, mark.column, source.offset))
            continue
        append(prepared)
        if len(result) > MAX_GENERATED_ROWS:
            return too_many()
    return result, issues
