"""Read-only placement of source marks. Not approved obligations or worker assignments."""
from collections import OrderedDict
from copy import deepcopy
import itertools
import json
import re
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from threading import Lock
from time import monotonic

from app.document_analysis.duration_units import (
    cell_to_minutes,
    daily_passes_for_mark,
    is_minutes_header,
    minutes_to_hours_text,
)
from app.document_analysis.extract import _coord, extract
from app.document_analysis.maintenance_kinds import (
    is_tor_kind,
    normalize_maintenance_kind,
    tor_clarification,
    tor_review_note,
)
from app.document_analysis.periodicity import (
    contiguous_window,
    expected_month_range,
    is_daily,
    parse_periodicity,
)

PARSER_VERSION = 6


_MONTH_NAMES = {
    "январь": 1, "января": 1, "январе": 1,
    "февраль": 2, "февраля": 2, "феврале": 2,
    "март": 3, "марта": 3, "марте": 3,
    "апрель": 4, "апреля": 4, "апреле": 4,
    "май": 5, "мая": 5, "мае": 5,
    "июнь": 6, "июня": 6, "июне": 6,
    "июль": 7, "июля": 7, "июле": 7,
    "август": 8, "августа": 8, "августе": 8,
    "сентябрь": 9, "сентября": 9, "сентябре": 9,
    "октябрь": 10, "октября": 10, "октябре": 10,
    "ноябрь": 11, "ноября": 11, "ноябре": 11,
    "декабрь": 12, "декабря": 12, "декабре": 12,
}
_MONTH_TITLES = {
    1: "Январь", 2: "Февраль", 3: "Март", 4: "Апрель",
    5: "Май", 6: "Июнь", 7: "Июль", 8: "Август",
    9: "Сентябрь", 10: "Октябрь", 11: "Ноябрь", 12: "Декабрь",
}
def _column(index):
    name=""
    while index:
        index,letter=divmod(index-1,26)
        name=chr(65+letter)+name
    return name


def operation_readiness(op, marks, *, daily=False, forced_window=None, separate=False):
    """Transfer source marks only. Normative due dates belong to the rule generator."""
    if forced_window:
        windows=[list(forced_window)]
    else:
        windows=[]
        previous=None
        for day,mark in marks:
            if (not separate and not daily and windows and windows[-1][1]==day-1 and mark==previous
                    and mark not in ("день","ночь","день ночь")):
                windows[-1][1]=day
            else:
                windows.append([day,day])
            previous=mark
    reason=op.get("reason")
    missing=[key for key in ("title","kind","frequency","minutes") if not op.get(key)]
    issues=[]
    if not op["title"]:
        issues.append("unrecognized")
    if not op["frequency"]:
        issues.append("frequency")
    if not marks:
        # Absence of marks in the chosen month is informational for a source
        # schedule; only missing frequency/periodicity is a calendar question.
        issues.append("unmarked" if op.get("frequency") and "month_marks" not in op else "calendar")
    if not op["minutes"] and marks:
        issues.append("duration")
    if reason in ("Неоднозначная отметка","Противоречивые отметки","Не указан вид ТО","Не хватает описания или периодичности"):
        issues.append("conflict")
    if reason=="Уточните смысл диапазона":
        issues.append("calendar")
    periodicity=parse_periodicity(op.get("frequency"))
    op.update(normalized_kind=normalize_maintenance_kind(op["kind"]),windows=windows,issues=issues,
              missing=missing,periodicity=periodicity,
              readiness={"recognized": bool(op["title"]),"complete": not missing,
              "calendar": "explicit" if forced_window else
                       "ambiguous" if marks and ("conflict" in issues or "calendar" in issues) else "explicit" if marks else "missing",
              "period": "marked" if marks else "unmarked" if "marks" in op else "unknown","load": bool(op["minutes"]),
              "planning": not reason,"assignment": "needs_roster" if not reason else "blocked","release": False})


def _literal(sheet,key):
    cell=sheet.cells.get(key)
    if not cell or not cell.text or cell.formula is not None or cell.source_type=="e":
        return ""
    x,y=_coord(key)
    if sheet.rows.get(y,{}).get("hidden") or any(low<=x<=high and hidden for low,high,hidden,_ in sheet.columns):
        return ""
    if any(left<=x<=right and top<=y<=bottom for left,top,right,bottom in sheet.formula_ranges):
        return ""
    return " ".join(cell.text.split())


def _number(value):
    if not re.fullmatch(r"\d{1,4}([.,]\d{1,18})?",value):
        raise ValueError("Неоднозначное числовое значение в параметрах графика.")
    return Decimal(value.replace(",","."))


def _freeze(value):
    if isinstance(value, dict):
        return [[_freeze(key), _freeze(item)] for key, item in sorted(value.items(), key=lambda pair: repr(pair[0]))]
    if isinstance(value, (list, tuple)):
        return [_freeze(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


_SOURCE_CACHE = OrderedDict()
_SOURCE_CACHE_LOCK = Lock()
_SOURCE_CACHE_TTL = 300
_SOURCE_CACHE_MAX_ENTRIES = 8
_SOURCE_CACHE_MAX_TASKS = 2500


def source_calendar(content, checksum, *, training_site=False, timezone=None, scenario=None, site=None, overrides=None):
    doc = extract(content, expected_sha256=checksum, site=site)
    if not overrides and scenario is None:
        return from_document(doc, training_site=training_site, timezone=timezone, scenario=scenario, overrides=overrides)
    key = (str(site) if site is not None else None, checksum, PARSER_VERSION, bool(training_site), timezone or "",
           json.dumps(_freeze(scenario), sort_keys=True, ensure_ascii=False),
           json.dumps(_freeze(overrides), sort_keys=True, ensure_ascii=False))
    now = monotonic()
    with _SOURCE_CACHE_LOCK:
        for expired in [item for item, (until, _) in _SOURCE_CACHE.items() if until <= now]:
            del _SOURCE_CACHE[expired]
        cached = _SOURCE_CACHE.get(key)
        if cached is not None:
            _SOURCE_CACHE.move_to_end(key)
            return deepcopy(cached[1])
    plan = from_document(doc, training_site=training_site, timezone=timezone, scenario=scenario, overrides=overrides)
    if plan is not None and len(plan.get("tasks") or []) + len(plan.get("excluded") or []) <= _SOURCE_CACHE_MAX_TASKS:
        with _SOURCE_CACHE_LOCK:
            _SOURCE_CACHE[key] = (now + _SOURCE_CACHE_TTL, deepcopy(plan))
            while len(_SOURCE_CACHE) > _SOURCE_CACHE_MAX_ENTRIES:
                _SOURCE_CACHE.popitem(last=False)
    return plan


def _work_list(visible,checksum):
    """A dated calendar cannot be inferred from frequency or an unlabelled number."""
    roles={"работа":"title","работы":"title","наименование операции":"title","наименование работ":"title","операция":"title",
           "вид то":"kind","тип то":"kind","периодичность":"frequency","время, мин":"minutes",
           "длительность, мин":"minutes","трудозатраты, мин":"minutes","время на операцию, мин":"minutes",
           "время, ч":"hours","длительность, ч":"hours","время на опер. ч":"hours",
           "время на операцию, ч":"hours","трудозатраты, ч":"hours"}
    excluded=[]
    for title,sheet in visible:
        columns={}
        rows={}
        for address in sheet.cells:
            _,row=_coord(address)
            rows.setdefault(row,[]).append(address)
        for row in sorted(rows):
            header=[(roles[value],re.sub(r"\d+$","",key)) for key in rows[row]
                    if (value:=_literal(sheet,key).casefold()) in roles]
            if "title" in dict(header) and len(header)>=2:
                columns=dict(header)
                if len(columns)!=len(header) or {"hours","minutes"}<=columns.keys():
                    raise ValueError("Неоднозначная шапка списка работ.")
                continue
            if not columns:
                continue
            addresses={k:f"{col}{row}" for k,col in columns.items()}
            fields={k:_literal(sheet,key) for k,key in addresses.items()}
            if not any(fields.values()) and not any(sheet.cells.get(k) and (
                    sheet.cells[k].formula or sheet.cells[k].source_type=="e") for k in addresses.values()):
                continue
            try:
                minutes=_number(fields.get("minutes",fields.get("hours","")))*(60 if "hours" in fields else 1)
            except ValueError:
                minutes=None
            excluded.append({"row": row,"sheet": title,"addresses": addresses,"title": fields["title"],
                "kind": fields.get("kind"),"frequency": fields.get("frequency"),"minutes": minutes or None,
                "reason": "Нет календарных окон" if minutes and fields["title"] else "Проверьте название и длительность"})
            operation_readiness(excluded[-1],[])
            if len(excluded)>2000:
                raise ValueError("Больше 2000 работ. Список не сокращён.")
    if excluded:
        return _finalize_plan({"sha256": checksum,"source": None,"training": False,"days": [],"tasks": [],"excluded": excluded,
                    "month": None,"capacity": None,"reserve": None,"minutes": None,"count": 0,"overload": 0,
                    "review": [],"clarifications": []}, _work_profile())


def _day_band_length(sheet, day_row, offset, minimum=28):
    count = 0
    while count < 32 and _literal(sheet, f"{_column(offset + count + 1)}{day_row}") == str(count + 1):
        count += 1
    if minimum <= count <= 31 and _literal(sheet, f"{_column(offset + count + 1)}{day_row}") != str(count + 1):
        return count
    return 0


def _flat_grids(visible):
    """One operation per row; the day band and time unit must be explicit."""
    aliases={"работа":"B","операция":"B","наименование операции":"B","наименование работ":"B","вид то":"C",
             "тип то":"C","периодичность":"D","длительность, мин":"E","время, мин":"E","трудозатраты, мин":"E",
             "длительность, ч":"E","время, ч":"E","время на опер. ч":"E","время на операцию, ч":"E",
             "трудозатраты, ч":"E","1":"first"}
    for name,sheet in visible:
        if _literal(sheet,"A1").casefold()!="система" or not _literal(sheet,"B1"):
            continue
        for row in range(2,16):
            keys=[(_column(i),_literal(sheet,f"{_column(i)}{row}").casefold()) for i in range(1,45)]
            matches=[(aliases[value],col) for col,value in keys if value in aliases]
            cols=dict(matches)
            if len(cols)!=5 or len(matches)!=5:
                continue
            first=_coord(cols["first"]+"1")[0]
            if any(_coord(cols[key]+"1")[0]>=first for key in "BCDE"):
                continue
            minutes=dict(keys)[cols["E"]].endswith("мин")
            yield name,sheet,(cols,row,first-1,minutes)


_COLUMN_ROLES = {
    "№": "A", "№ п/п": "A", "пункт": "A", "код": "A",
    "работа": "B", "работы": "B", "операция": "B", "наименование": "B",
    "наименование операции": "B", "наименование работ": "B", "наименование то": "B",
    "вид то": "C", "тип то": "C", "вид обслуживания": "C", "вид работ": "C",
    "периодичность": "D", "частота": "D",
    "время на опер. ч": "E", "время на операцию, ч": "E", "время, ч": "E", "время ч": "E",
    "длительность, ч": "E", "трудозатраты, ч": "E", "норма времени, ч": "E",
    "время, мин": "E", "длительность, мин": "E", "трудозатраты, мин": "E",
    "норма времени, мин": "E", "время на операцию, мин": "E",
    "нормо-часы": "E", "нормо часы": "E", "норма-часы": "E", "нормо-час": "E",
    "кол-во человек": "CREW", "количество человек": "CREW", "кол-во чел.": "CREW",
    "кол-во чел": "CREW", "количество чел.": "CREW", "число человек": "CREW",
    "исполнителей": "CREW", "чел.": "CREW", "чел": "CREW",
    "деталь": "PARTS", "детали": "PARTS", "комплектующие": "PARTS", "комплектующая": "PARTS",
    "наработка часов": "RESOURCE", "наработка": "RESOURCE", "ресурс": "RESOURCE",
    "ресурс часов": "RESOURCE", "наработка, часов": "RESOURCE",
}
_KIND_MARK = re.compile(r"^TO([0-9]{1,2}|[A-ZА-ЯЁ]{1,3})?$")
_FREQUENCY_MARK = re.compile(r"\d+\s*/\s*[A-Za-zА-Яа-яЁё]+")
_DECIMAL = re.compile(r"^\d{1,4}([.,]\d{1,6})?$")


def _label(value):
    return " ".join((value or "").replace("ё", "е").replace("Ё", "Е").casefold().split())


def _find_day_band(sheet):
    for row in range(1, 21):
        for start_col in range(5, 30):
            length = _day_band_length(sheet, row, start_col - 1, minimum=28)
            if length:
                return row, start_col - 1
    return None


def _month_band_length(sheet, header_row, offset):
    count = 0
    while count < 12 and _literal(sheet, f"{_column(offset + count + 1)}{header_row}") == str(count + 1):
        count += 1
    if count == 12 and _literal(sheet, f"{_column(offset + 13)}{header_row}") != "13":
        return 12
    return 0


def _find_month_band(sheet, minimum_row=1):
    """Find an explicit 1..12 month header used by annual schedule forms."""
    for row in range(minimum_row, 41):
        for start_col in range(5, 30):
            if _month_band_length(sheet, row, start_col - 1):
                return row, start_col - 1
    return None


def _column_values(sheet, col, first_row, last_row):
    return [
        (row, _literal(sheet, f"{col}{row}"))
        for row in range(first_row, min(last_row, first_row + 250) + 1)
        if _literal(sheet, f"{col}{row}") != ""
    ]


def _infer_flexible_columns(sheet, day_row, offset, matched):
    """Infer semantic columns only when headers are absent or split across rows.

    The result keeps source values; ambiguous marks remain reviewable instead of
    being treated as facts. Never guess rows outside the explicit day band.
    """
    cols = {role: col for role, col, _ in matched.values()}
    last_row = max((_coord(k)[1] for k, c in sheet.cells.items() if c.text), default=day_row)
    data_rows = range(day_row + 1, min(last_row, day_row + 250) + 1)
    by_col = {}
    for c in range(1, offset + 1):
        letter = _column(c)
        values = [(r, _literal(sheet, f"{letter}{r}")) for r in data_rows]
        nonempty = [(r, value) for r, value in values if value]
        if not nonempty:
            continue
        kind_hits = sum(bool(_KIND_MARK.fullmatch(normalize_maintenance_kind(value))) for _, value in nonempty)
        freq_hits = sum(bool(_FREQUENCY_MARK.search(value)) for _, value in nonempty)
        code_hits = sum(bool(re.fullmatch(r"\d+(\.\d+)+", value)) for _, value in nonempty)
        numeric_hits = sum(bool(_DECIMAL.fullmatch(value.strip())) for _, value in nonempty)
        text_hits = sum(len(value) for _, value in nonempty)
        by_col[letter] = {"kind": kind_hits, "freq": freq_hits, "code": code_hits,
                              "numeric": numeric_hits, "text": text_hits, "values": dict(nonempty)}
    used = set(cols.values())
    if "C" not in cols and by_col:
        candidates = [(info["kind"], letter) for letter, info in by_col.items() if letter not in used]
        if candidates and max(candidates)[0]:
            cols["C"] = max(candidates)[1]
            used.add(cols["C"])
    if "D" not in cols and by_col:
        candidates = [(info["freq"], letter) for letter, info in by_col.items() if letter not in used]
        if candidates and max(candidates)[0]:
            cols["D"] = max(candidates)[1]
            used.add(cols["D"])
    if "A" not in cols and by_col:
        candidates = [(info["code"], letter) for letter, info in by_col.items() if letter not in used]
        if candidates and max(candidates)[0]:
            cols["A"] = max(candidates)[1]
            used.add(cols["A"])
    if "B" not in cols and by_col:
        candidates = [(info["text"], letter) for letter, info in by_col.items() if letter not in used]
        if candidates and max(candidates)[0]:
            cols["B"] = max(candidates)[1]
            used.add(cols["B"])
    if "E" not in cols and by_col:
        candidates = [(info["numeric"], letter) for letter, info in by_col.items() if letter not in used]
        if candidates and max(candidates)[0]:
            cols["E"] = max(candidates)[1]
            used.add(cols["E"])
    return cols


def _flexible_grids(visible, already_matched):
    """Detect single-sheet or reordered-column monthly schedules with an explicit 28..31 day band."""
    for name, sheet in visible:
        if name in already_matched:
            continue
        band = _find_day_band(sheet)
        if not band:
            continue
        day_row, offset = band
        matches = []
        ambiguous = set()
        for r in range(1, day_row + 1):
            for c in range(1, 46):
                raw = _literal(sheet, f"{_column(c)}{r}")
                label = _label(raw)
                role = _COLUMN_ROLES.get(label)
                if not role or c > offset:
                    continue
                if role in ambiguous:
                    continue
                existing = next((item for item in matches if item[0] == role), None)
                if existing:
                    if existing[1] != _column(c):
                        ambiguous.add(role)
                    continue
                matches.append((role, _column(c), raw))
        matches = [item for item in matches if item[0] not in ambiguous]
        matched = {role: (role, col, raw) for role, col, raw in matches}
        cols = _infer_flexible_columns(sheet, day_row, offset, matched)
        if not {"B", "C", "D", "E"} <= cols.keys():
            continue
        # Role headers may be split across rows (e.g. title in row 3, unit in row 4).
        meta_cols = {int(_coord(cols[k] + "1")[0]) for k in ("B", "C", "D", "E")}
        if max(meta_cols) > offset:
            continue
        header_row = day_row
        for r in range(1, day_row + 1):
            for role in ("A", "B", "C", "D", "E"):
                col = cols.get(role)
                if col and _COLUMN_ROLES.get(_label(_literal(sheet, f"{col}{r}"))) == role:
                    header_row = min(header_row, r)
        duration_label = ""
        for r in range(1, day_row + 1):
            value = _literal(sheet, f"{cols['E']}{r}")
            if value:
                duration_label = value
        if not duration_label:
            duration_label = _literal(sheet, f"{cols['E']}{header_row}")
        in_minutes = is_minutes_header(duration_label)
        hierarchical = ("A" in cols) or (day_row > header_row)
        yield name, sheet, (cols, day_row, offset, in_minutes, hierarchical, header_row)
        continue


def _infer_header_period(sheet, max_row, max_col):
    found_month = None
    found_year = None
    for r in range(1, max_row + 1):
        for c in range(1, max_col + 1):
            val = _literal(sheet, f"{_column(c)}{r}")
            if not val:
                continue
            iso = re.search(r"\b(20[2-9]\d)-(0[1-9]|1[0-2])\b", val)
            if iso:
                found_year = found_year or int(iso.group(1))
                found_month = found_month or int(iso.group(2))
            ru_num = re.search(r"\b(0[1-9]|1[0-2])\.(20[2-9]\d)\b", val)
            if ru_num:
                found_month = found_month or int(ru_num.group(1))
                found_year = found_year or int(ru_num.group(2))
            for word in re.findall(r"[А-Яа-яЁё]+", val):
                m = _MONTH_NAMES.get(word.casefold())
                if m and found_month is None:
                    found_month = m
            yr = re.search(r"\b(20[2-9]\d)\b", val)
            if yr and found_year is None:
                found_year = int(yr.group(1))
    return found_month, found_year


def _infer_system_name(sheet, title, layout, header_row):
    if layout and len(layout) == 4:
        return _literal(sheet, "B1")
    if not layout:
        return _literal(sheet, "A2") or title
    if _literal(sheet, "A1").casefold() == "система" and _literal(sheet, "B1"):
        return _literal(sheet, "B1")
    for r in range(1, max(1, header_row) + 1):
        for c in range(1, 10):
            val = _literal(sheet, f"{_column(c)}{r}")
            if not val:
                continue
            if val.casefold().startswith("система:") and val[8:].strip():
                return val[8:].strip()
            if "система" in val.casefold() and "перечень" not in val.casefold():
                return val
    return title


def _undated_works(sheet, cols, day_row, duration_col, in_minutes):
    """Keep explicit schedule rows when the sheet has no month in its header."""
    last_row = max((_coord(k)[1] for k, c in sheet.cells.items() if c.text), default=day_row)
    works = []
    section = _literal(sheet,f"{cols['B']}{day_row}") if "B" in cols and "C" in cols and not _literal(sheet,f"{cols['C']}{day_row}") else ""
    for row in range(day_row + 1, min(last_row, 2000) + 1):
        get = lambda role, current_row=row: _literal(sheet, f"{cols[role]}{current_row}") if role in cols else ""
        title, kind, frequency, volume = get("B"), get("C"), get("D"), get("E")
        if not title:
            continue
        if not kind and not frequency and not volume:
            section = title
            continue
        try:
            minutes = _number(volume) * (1 if in_minutes else 60) if volume else None
        except ValueError:
            minutes = None
        reason = "Не указан месяц в шапке книги — календарь не сформирован"
        if minutes is None:
            reason = "Не указан месяц и не распознана длительность"
        works.append({
            "row": row, "end": row, "title": title, "section": section, "kind": kind, "frequency": frequency,
            "minutes": minutes, "reason": reason, "parts": [], "source": f"{duration_col}{row}",
            "title_cell": f"{cols.get('B', 'B')}{row}", "sheet": None,
        })
        operation_readiness(works[-1],[])
    return works


def _source_cell(sheet, key):
    """Return a literal or a formula with its stored cache, without executing Excel."""
    cell = sheet.cells.get(key)
    if not cell:
        return None
    x, y = _coord(key)
    if sheet.rows.get(y, {}).get("hidden") or any(
            left <= x <= right and hidden for left, right, hidden, _ in sheet.columns):
        return None
    if cell.source_type == "e":
        return {"value": cell.text or "", "error": True}
    if cell.formula is not None:
        return {"value": cell.cache or "", "formula": cell.formula,
                    "cache": cell.cache if cell.cache is not None else None, "is_formula": True}
    if cell.text is None or cell.text == "":
        return None
    return {"value": cell.text}


def _looks_like_formula_range(value):
    return bool(re.search(r"\b[A-ZА-Я]{1,3}\d+\s*:\s*[A-ZА-Я]{1,3}\d+\b", value or ""))


def _grid_layout(sheet, day_row, offset):
    matches, ambiguous = [], set()
    for r in range(1, day_row + 1):
        for c in range(1, 46):
            raw = _literal(sheet, f"{_column(c)}{r}")
            label = _label(raw)
            role = _COLUMN_ROLES.get(label)
            if not role or c > offset or role in ambiguous:
                continue
            existing = next((item for item in matches if item[0] == role), None)
            if existing:
                if existing[1] != _column(c):
                    ambiguous.add(role)
                continue
            matches.append((role, _column(c), raw))
    matches = [item for item in matches if item[0] not in ambiguous]
    matched = {role: (role, col, raw) for role, col, raw in matches}
    cols = _infer_flexible_columns(sheet, day_row, offset, matched)
    if not {"B", "C", "D", "E"} <= cols.keys():
        return None
    meta_cols = {int(_coord(cols[k] + "1")[0]) for k in ("B", "C", "D", "E")}
    if max(meta_cols) > offset:
        return None
    header_row = day_row
    for r in range(1, day_row + 1):
        for role in ("A", "B", "C", "D", "E"):
            col = cols.get(role)
            if col and _COLUMN_ROLES.get(_label(_literal(sheet, f"{col}{r}"))) == role:
                header_row = min(header_row, r)
    duration_label = ""
    for r in range(1, day_row + 1):
        value = _literal(sheet, f"{cols['E']}{r}")
        if value:
            duration_label = value
    if not duration_label:
        duration_label = _literal(sheet, f"{cols['E']}{header_row}")
    in_minutes = is_minutes_header(duration_label)
    hierarchical = ("A" in cols) or (day_row > header_row)
    return cols, day_row, offset, in_minutes, hierarchical, header_row


def _annual_grids(visible, already_matched):
    for name, sheet in visible:
        if name in already_matched:
            continue
        band = _find_month_band(sheet)
        if not band:
            continue
        header_row, offset = band
        layout = _grid_layout(sheet, header_row, offset)
        if layout:
            yield name, sheet, layout


def _annual_rows(title, sheet, layout):
    """Preserve annual 1..12 tables as source facts, formulas and caches.

    Every block with its own 1..12 month header is read separately. Summary and
    derived rows are kept aside, never turned into independent operations.
    """
    cols, first_header, offset, in_minutes, _, _ = layout
    last_row = max((_coord(k)[1] for k in sheet.cells), default=first_header)
    if last_row > 2000:
        raise ValueError("Больше 2000 строк в исходном графике. Расчёт не сокращён.")
    headers = []
    for r in range(1, min(last_row, 80) + 1):
        for start_col in range(5, 30):
            if _month_band_length(sheet, r, start_col - 1):
                headers.append((r, start_col - 1))
                break
    operations, summary_rows, review = [], [], []
    candidate_year = None
    for r in range(1, min(last_row, 10) + 1):
        for c in range(1, 46):
            value = _literal(sheet, f"{_column(c)}{r}")
            year = re.fullmatch(r"(20[2-9]\d)", value or "")
            if year:
                candidate_year = candidate_year or int(year.group(1))
    for block_index, (header_row, off) in enumerate(headers):
        if off != offset:
            continue
        next_header = headers[block_index + 1][0] if block_index + 1 < len(headers) else last_row + 1
        block_end = min(last_row, next_header - 1)
        duration_col = None
        duration_label = ""
        for c in range(1, off + 1):
            label = _literal(sheet, f"{_column(c)}{header_row}")
            low = _label(label)
            if any(token in low for token in ("время", "длительн", "норм", "трудозатрат")):
                duration_col, duration_label = _column(c), label
                break
        if duration_col is None:
            duration_col = cols["E"]
        block_in_minutes = in_minutes or is_minutes_header(duration_label)
        month_hint = ""
        for rr in range(header_row + 1, block_end + 1):
            for c in range(1, 18):
                value = _literal(sheet, f"{_column(c)}{rr}")
                if value and value.casefold().startswith("месяц"):
                    month_hint = value
                    break
            if month_hint:
                break
        section = ""
        last_op = None
        for row in range(header_row + 1, block_end + 1):
            month_marks = []
            formula_summary = False
            for month in range(1, 13):
                key = f"{_column(off + month)}{row}"
                cell = _source_cell(sheet, key)
                if not cell:
                    continue
                formula = cell.get("formula") or ""
                if re.search(r"\b(?:SUBTOTAL|SUM)\s*\(", formula, re.IGNORECASE):
                    formula_summary = True
                if cell.get("value", "") == "" and not formula:
                    continue
                mark = {"month": month, "cell": key, "value": cell["value"]}
                if formula:
                    mark.update(formula=formula, cache=cell.get("cache"), is_formula=True)
                if cell.get("error"):
                    mark["error"] = True
                if _looks_like_formula_range(cell.get("value", "")):
                    mark["suspicious"] = True
                    review.append(
                        f"Лист «{title}», ячейка {key}: значение «{cell['value']}» похоже на "
                        "повреждённую формулу или диапазон. Значение сохранено как текст и не преобразовано."
                    )
                month_marks.append(mark)
            title_value = _literal(sheet, f"{cols.get('B', 'B')}{row}")
            if not title_value:
                if month_marks and (formula_summary or any(m.get("is_formula") for m in month_marks)):
                    summary_rows.append({"row": row, "sheet": title, "sheet_kind": "summary",
                                             "month_marks": month_marks})
                continue
            kind = _literal(sheet, f"{cols.get('C', 'C')}{row}")
            frequency = _literal(sheet, f"{cols.get('D', 'D')}{row}")
            duration_raw = _literal(sheet, f"{duration_col}{row}")
            try:
                minutes = _number(duration_raw) * (1 if block_in_minutes else 60) if duration_raw else None
            except ValueError:
                minutes = None
            code = _literal(sheet, f"{cols.get('A', 'A')}{row}")
            extras = {}
            for c in range(1, off + 1):
                letter = _column(c)
                if letter in {cols.get("A", "A"), cols.get("B", "B"), cols.get("C", "C"),
                              cols.get("D", "D"), duration_col}:
                    continue
                value = _literal(sheet, f"{letter}{row}")
                if value:
                    extras[letter] = value
            if not kind and not frequency and minutes is None:
                if code or last_op is None:
                    section = title_value
                    continue
                # A subordinate row without its own kind/frequency is not a new operation.
                if month_marks:
                    last_op.setdefault("month_marks", []).extend(
                        dict(mark, child_row=row) for mark in month_marks)
                elif duration_raw:
                    last_op.setdefault("children", []).append({
                        "row": row, "title": title_value, "minutes": minutes,
                        "parts": [{"row": row, "title": title_value, "hours": duration_raw}]})
                    last_op.setdefault("parts", []).append(
                        {"row": row, "title": title_value, "hours": duration_raw})
                else:
                    last_op.setdefault("components", []).append({
                        "row": row, "title": title_value, "fields": extras})
                continue
            if not kind and not frequency and minutes is not None and last_op is not None and not code:
                last_op.setdefault("children", []).append({
                    "row": row, "title": title_value, "minutes": minutes,
                    "parts": [{"row": row, "title": title_value, "hours": duration_raw}]})
                last_op.setdefault("parts", []).append(
                    {"row": row, "title": title_value, "hours": duration_raw})
                continue
            op = {
                "row": row, "end": row, "title": title_value, "section": section, "kind": kind,
                "frequency": frequency, "minutes": minutes,
                "reason": "Годовой график: требуется подтвердить месяцы и сроки выполнения",
                "parts": [{"row": row, "title": title_value, "hours": duration_raw or ""}],
                "source": f"{duration_col}{row}", "title_cell": f"{cols.get('B', 'B')}{row}",
                "sheet": title, "month_marks": month_marks,
                "months": [m["month"] for m in month_marks],
                "month_hint": month_hint, "block_header_row": header_row,
                "hours_raw": duration_raw or None,
            }
            if extras:
                op["components"] = [{"row": row, "title": None, "fields": extras}]
            operation_readiness(op, [])
            if "calendar" not in op["issues"]:
                op["issues"].append("calendar")
            op["readiness"].update(
                calendar="annual_ambiguous" if month_marks else "missing",
                period="annual", planning=False, assignment="blocked", release=False,
            )
            operations.append(op)
            last_op = op
    # A duplicated aggregate norm (parent 8 and children 4+4) is counted once.
    for op in operations:
        children = op.get("children") or []
        if not children:
            continue
        child_hours = Decimal(0)
        known = True
        for child in children:
            raw = (child.get("parts") or [{}])[0].get("hours") or ""
            try:
                child_hours += _number(raw)
            except (ValueError, InvalidOperation):
                known = False
        parent_raw = op.get("hours_raw") or ""
        try:
            parent_hours = _number(parent_raw) if parent_raw else None
        except (ValueError, InvalidOperation):
            parent_hours = None
        if known and parent_hours is not None:
            if abs(parent_hours - child_hours) <= Decimal("0.05"):
                op["aggregated_norm"] = True
                review.append(
                    f"Лист «{title}», строки {op['row']}–{children[-1]['row']}: "
                    f"норматив {parent_raw} совпадает с суммой дочерних строк; "
                    "значение учтено один раз, повторного суммирования нет."
                )
            else:
                op["norm_conflict"] = True
                review.append(
                    f"Лист «{title}», строки {op['row']}–{children[-1]['row']}: "
                    f"норматив {parent_raw} и сумма дочерних строк {child_hours} различаются. "
                    "Требуется подтверждение области нормы."
                )
        elif known and parent_hours is None and child_hours:
            op["minutes"] = child_hours * (1 if block_in_minutes else 60)
    if candidate_year is not None:
        review.append(
            f"Лист «{title}» содержит год {candidate_year}. Значения месяцев 1–12 сохранены "
            "как исходные; дневной календарь по ним не формируется без подтверждения."
        )
    else:
        review.append(
            f"Лист «{title}»: год в шапке не найден. Значения месяцев 1–12 сохранены как исходные."
        )
    return {"operations": operations, "summary_rows": summary_rows, "review": review,
                "candidate_year": candidate_year}


def _profile_signature(profile):
    canonical=json.dumps(profile,sort_keys=True,ensure_ascii=False,separators=(",",":"))
    return sha256(canonical.encode()).hexdigest()


def _monthly_profile(sheet, cols, day_row, in_minutes, hierarchical, has_parameters):
    headers={}
    for role in ("B", "C", "D", "E", "CREW", "PARTS", "RESOURCE"):
        col=cols.get(role)
        if not col:
            continue
        label=""
        for r in range(1, max(1, day_row) + 1):
            value=_literal(sheet, f"{col}{r}")
            if value and _COLUMN_ROLES.get(_label(value)) == role:
                label=_label(value)
        headers[role]=label
    return {
        "version": 1, "kind": "monthly_day_grid", "unit": "minutes" if in_minutes else "hours",
        "hierarchical": bool(hierarchical), "parameters": bool(has_parameters), "headers": headers,
    }


def _annual_profile(sheet, layout, duration_header=""):
    cols, header_row, _offset, in_minutes, _, _ = layout
    labels={}
    for role in ("B", "C", "D", "E"):
        col=cols.get(role)
        if not col:
            continue
        label=""
        for r in range(1, header_row + 1):
            value=_literal(sheet, f"{col}{r}")
            if value and _COLUMN_ROLES.get(_label(value)) == role:
                label=_label(value)
        labels[role]=label
    return {"version": 1, "kind": "annual_month_grid",
                "unit": "minutes" if in_minutes else "hours",
                "duration": _label(duration_header), "headers": labels}


def _finalize_plan(plan, profile):
    sheet=plan.get("source")
    clarifications=[c for c in (plan.get("clarifications") or []) if isinstance(c, dict)]
    for item in clarifications:
        item.setdefault("kind", item.get("id"))
        item.setdefault("status", "open")
        item.setdefault("sheet", sheet)
        item.setdefault("blocking", item.get("kind") not in ("unmarked", "recognition"))
        item.setdefault("affected_rows", [])
        if item.get("kind") == "norm_scope" and not item.get("affected_rows"):
            item["affected_rows"] = sorted({
                op["row"] for op in plan.get("tasks", []) + plan.get("excluded", [])
                if (op.get("sheet") or sheet) == sheet and op.get("minutes") is not None
            })
    existing={c.get("id") for c in clarifications}
    grouped={}
    for op in plan.get("tasks", []) + plan.get("excluded", []):
        if op.get("readiness", {}).get("period") == "annual":
            continue
        op_sheet=op.get("sheet") or sheet
        issues=set(op.get("issues") or [])
        reason=op.get("reason") or ""
        kind=None
        if "duration" in issues:
            kind="duration"
        elif "frequency" in issues:
            kind="frequency"
        elif "conflict" in issues or reason in (
                "Противоречивые отметки", "Неоднозначная отметка", "Уточните смысл диапазона"):
            kind="calendar"
        elif "calendar" in issues:
            kind="frequency" if (not op.get("frequency") and not op.get("marks")) else "calendar"
        elif "unrecognized" in issues:
            kind="recognition"
        elif "unmarked" in issues:
            kind="unmarked"
        if kind:
            grouped.setdefault((op_sheet or "", kind), []).append(op)
    definitions={
        "duration": ("Нет длительности", "duration",
                     ["Указать длительность", "Применить к группе", "Отложить"],
                     "Система не подставляет 0 мин. Укажите время, чтобы включить эти работы в расчёт смен."),
        "frequency": ("Не указана периодичность", "periodicity",
                      ["Выбрать периодичность", "Отложить"],
                      "По отметкам нельзя однозначно определить периодичность. Выберите её для этих работ."),
        "calendar": ("Отметки подряд: окно или каждый день?", "window",
                     ["Одно окно в диапазоне", "Самостоятельные отметки", "Отложить"],
                     "Подтвердите: отмеченные подряд числа — это одна работа в этом окне или отдельная работа каждый день?"),
        "recognition": ("Строка требует проверки", "none", ["Отложить"],
                        "Не удалось автоматически разобрать строку. Проверьте её в таблице Excel или пропустите."),
        "unmarked": ("Не запланированы на этот месяц", "none",
                     ["Подтвердить отсутствие отметок", "Отложить"],
                     "В календаре на этот месяц отметок нет — эти работы не включены в расчёт."),
    }
    for (op_sheet, kind), ops in sorted(grouped.items()):
        cid=f"issue:{kind}:{op_sheet}"
        if cid in existing:
            continue
        title, input_kind, options, detail = definitions[kind]
        clarifications.append({
            "id": cid, "kind": kind, "sheet": op_sheet or sheet, "title": title, "input": input_kind,
            "detail": f"{detail} Затронуто записей: {len(ops)}.",
            "affected_rows": sorted({op["row"] for op in ops}),
            "options": options, "status": "open",
            "blocking": kind not in ("unmarked", "recognition"),
            "source_rows": [{"row": op["row"], "title": op.get("title"), "kind": op.get("kind"),
                              "frequency": op.get("frequency"), "section": op.get("section")}
                         for op in ops[:200]],
        })
    plan["clarifications"]=clarifications
    plan["profile"]=profile
    plan["profile_signature"]=_profile_signature(profile) if profile else None
    plan["parser_version"]=PARSER_VERSION
    return plan


def _work_profile(kind="work_list", headers=None):
    return {"version": 1, "kind": kind, "headers": headers or {}}


def _part_hours_text(raw, *, in_minutes, norm_hours_header):
    """Return the hour label for a nested point, converting confirmed minute cells."""
    if in_minutes or not raw:
        return ""
    try:
        minutes, detected = cell_to_minutes(_number(raw), in_minutes=False, norm_hours_header=norm_hours_header)
    except (ValueError, InvalidOperation):
        return raw
    return minutes_to_hours_text(minutes) if detected == "minutes" else raw


def from_document(doc, *, training_site=False, timezone=None, scenario=None, overrides=None):
    checksum=doc.sha256
    visible=[(name,s) for name,s in doc.sheets.items() if s.state=="visible"]
    parameters=[(name,s) for name,s in visible if any(_literal(s,f"A{i}")=="Учитываемый фонд" for i in range(1,101))]
    schedules=[(name,s,None) for name,s in visible if _literal(s,"B3")=="Наименование операции"
               and _literal(s,"D3")=="Периодичность" and _literal(s,"E3").casefold()=="время на опер. ч"
               and (len(parameters)==1 or _day_band_length(s,4,7)>0)]
    schedules.extend(_flat_grids(visible))
    if not parameters:
        schedules.extend(_flexible_grids(visible, {name for name, _, _ in schedules}))
    annual_grids=list(_annual_grids(
        visible, {name for name, _, _ in schedules} | {name for name, _ in parameters}))
    if len(schedules) > 1 and not parameters:
        plans = []
        for name, page, _schedule_layout in schedules:
            subset = {name: page}
            subdoc = type(doc)(doc.sha256, doc.date_system, subset)
            try:
                sub_overrides={k:v for k,v in (overrides or {}).items() if k[0]==name}
                subplan = from_document(subdoc, training_site=training_site,
                                        timezone=timezone, scenario=scenario,
                                        overrides=sub_overrides or None)
            except (ValueError, KeyError, OverflowError):
                continue
            if subplan and subplan.get("source") == name:
                plans.append(subplan)
        if len(plans) >= 2:
            primary = plans[0]
            schedule_names = {name for name, _, _ in schedules}
            others = []
            for sub in plans[1:]:
                for op in list(sub.get("tasks") or []) + list(sub.get("excluded") or []):
                    copied = dict(op)
                    copied.setdefault("sheet", sub.get("source"))
                    if "reason" not in copied:
                        copied["reason"] = (
                            f"Работа из другого календаря книги (лист «{sub.get('source')}», "
                            f"{sub.get('month')})."
                        )
                    primary.setdefault("excluded", []).append(copied)
                primary["review"] = list(primary.get("review") or []) + list(sub.get("review") or [])
                for item in sub.get("clarifications") or []:
                    copied = dict(item)
                    copied["id"] = f"{item.get('id')}::{sub.get('source') or len(others) + 1}"
                    copied["sheet"] = sub.get("source")
                    primary.setdefault("clarifications", []).append(copied)
                others.append({"sheet": sub.get("source"), "type": "monthly", "month": sub.get("month"),
                                   "tasks": len(sub.get("tasks") or []),
                                   "excluded": len(sub.get("excluded") or [])})
            for name, page, annual_layout in annual_grids:
                if name in schedule_names:
                    continue
                annual = _annual_rows(name, page, annual_layout)
                primary.setdefault("excluded", []).extend(annual["operations"])
                primary["review"] = list(primary.get("review") or []) + annual["review"]
                others.append(dict(sheet=name, type="annual", operations=len(annual["operations"]),
                                   summary_rows=len(annual["summary_rows"]),
                                   **({"candidate_year": annual["candidate_year"]}
                                      if annual["candidate_year"] is not None else {})))
            primary.setdefault("other_tables", []).extend(others)
            primary["review"] = list(primary.get("review") or []) + [
                ("В книге найдено несколько календарей. Первый выбран основным; "
                "остальные таблицы сохранены отдельно и не смешаны с его расчётом.")
            ]
            remaining = [(n, s) for n, s in visible
                         if n not in schedule_names and n not in {a[0] for a in annual_grids}]
            extra = _work_list(remaining, checksum)
            if extra:
                primary.setdefault("excluded", []).extend(extra["excluded"])
                primary["review"] = list(primary.get("review") or []) + list(extra.get("review") or [])
            return primary
    if len(schedules)!=1 or len(parameters)>1:
        if not schedules and not parameters and annual_grids:
            excluded, review, summaries, candidate_year = [], [], [], None
            first_title, first_layout = annual_grids[0][0], annual_grids[0][2]
            for name, page, layout in annual_grids:
                annual = _annual_rows(name, page, layout)
                excluded.extend(annual["operations"])
                review.extend(annual["review"])
                summaries.extend(annual["summary_rows"])
                candidate_year = candidate_year or annual["candidate_year"]
            handled = {name for name, _, _ in annual_grids}
            other = _work_list([(n, s) for n, s in visible if n not in handled], checksum)
            if other:
                excluded.extend(other["excluded"])
            first_page = next(page for name, page, _ in annual_grids if name == first_title)
            return _finalize_plan(dict(
                sha256=checksum, source=first_title, parameters="Годовой график",
                roster=None, system=_infer_system_name(first_page, first_title, first_layout, 4),
                capacity=None, reserve=None, days=[], tasks=[], excluded=excluded,
                count=0, minutes=None, training=False,
                timezone=timezone or "Asia/Yekaterinburg", split=[], overload=0,
                review=review, month=None, annual=True, summary_rows=summaries,
                clarifications=[],
                **({"candidate_year": candidate_year} if candidate_year is not None else {}),
            ), _annual_profile(first_page, first_layout))
        base = _work_list(visible, checksum) or {
            "sha256": checksum, "source": None, "training": False, "days": [], "tasks": [],
            "excluded": [], "month": None, "capacity": None, "reserve": None, "minutes": None,
            "count": 0, "overload": 0, "review": [],
        }
        for name, page, layout in annual_grids:
            annual = _annual_rows(name, page, layout)
            base["excluded"].extend(annual["operations"])
            base["review"] = list(base.get("review") or []) + annual["review"]
            if annual["candidate_year"] is not None:
                base.setdefault("candidate_year", annual["candidate_year"])
        return _finalize_plan(base, _work_profile())
    title,sheet,layout=schedules[0]
    if layout is None:
        cols, day_row, offset, in_minutes, hierarchical, header_row = {k:k for k in "ABCDE"}, 4, 7, False, True, 3
    elif len(layout) == 4:
        cols, day_row, offset, in_minutes = layout
        hierarchical, header_row = False, day_row
    else:
        cols, day_row, offset, in_minutes, hierarchical, header_row = layout
    duration_col=cols["E"]
    crew_col=cols.get("CREW")
    parts_col=cols.get("PARTS")
    resource_col=cols.get("RESOURCE")
    review = []
    clarifications = []
    scenario_meta = None
    groups = {}
    duration_header = ""
    norm_hours_header = False
    norm_minutes_rows: list[int] = []
    if layout is not None and len(layout) != 4:
        for r in range(1, day_row + 1):
            value = _literal(sheet, f"{duration_col}{r}")
            if value:
                duration_header = value
        norm_hours_header = "норм" in _label(duration_header)
        if norm_hours_header:
            crew_note = (" Состав исполнителей сохранён отдельно; трудозатраты на состав не пересчитывались."
                         if crew_col else "")
            review.append(
                f"Столбец «{duration_header}» сохранён как исходный норматив; "
                f"основание и область нормы требуют подтверждения.{crew_note}"
            )
            clarifications.append({
                "id": "norm_scope",
                "title": "Смысл столбца норматива",
                "detail": (f"Значения столбца «{duration_header}» сохранены как исходные. "
                        "Трудозатраты и длительность не умножались на число исполнителей. "
                        "Подтвердите, являются ли значения временем на исполнителя, на бригаду или на выполнение."),
                "source_column": duration_col,
                "crew_column": crew_col,
                "options": ["Время на одного исполнителя", "Время на бригаду", "Время на выполнение"],
            })

    if len(parameters) == 1:
        parameter_title,params=parameters[0]
        values={}
        for row in range(1,101):
            label,value,note=(_literal(params,f"{col}{row}") for col in "ABC")
            if not label:
                continue
            if label in values:
                raise ValueError("Параметр графика указан дважды.")
            values[label]=value
            match=re.fullmatch(r"Строки (\d+)[–-](\d+)",label)
            if match:
                if layout:
                    raise ValueError("Составные работы требуют подтверждения границ.")
                start,end=map(int,match.groups())
                duration=re.fullmatch(r"E(\d+)(?::E(\d+))? на (?:весь комплекс|обе проверки) за проход",note)
                if not duration or value!="2 прохода в сутки" or not 5<=start<end<=2000:
                    raise ValueError("Не удалось проверить границы комплекса.")
                first,last=int(duration[1]),int(duration[2] or duration[1])
                if not start<=first<=last<=end or any(start<=other_end for other_end,_,_ in groups.values()):
                    raise ValueError("Проверьте диапазоны времени комплексов.")
                groups[start]=(end,first,last)
        if (values.get(f"Единица {duration_col}")!=("минуты" if in_minutes else "десятичные часы")
                or values.get("Диапазоны ТО")!="одно окно"):
            return _work_list(visible,checksum)
        year,month=int(values["Год"]),int(values["Месяц"])
        start=date(year,month,1)
        days=monthrange(year,month)[1]
        hours,share=_number(values["Учитываемый фонд"]),_number(values["Доля ТО"])
        if not 0<hours<=24 or not 0<share<=1 or values.get("Состав")!="1":
            raise ValueError("Проверьте фонд смены, долю ТО и состав исполнителей.")
        capacity=int((hours*60*share).to_integral_value())
        if (not capacity or any(_literal(sheet,f"{_column(offset+d)}{day_row}")!=str(d) for d in range(1,days+1))
                or _literal(sheet,f"{_column(offset+1+days)}{day_row}")==str(days+1)):
            raise ValueError("Дни графика не совпадают с месяцем в параметрах.")
        shifts=[(n,s) for n,s in visible if _literal(s,"A1")=="Дата начала" and _literal(s,"E1")=="Фонд ТО, ч"]
        if len(shifts)>1:
            raise ValueError("Указано несколько вариантов смен.")
        calendar=[]
        aliases={}
        training=bool(shifts and values.get("Сменный цикл")=="3 условных сотрудника"
                      and values.get("Начало смены")==values.get("Конец смены")=="08:00"
                      and hours==22 and capacity==880 and _literal(shifts[0][1],"B1")=="Сотрудник (условный ID)")
        epoch=date(1904,1,1) if str(doc.date_system)=="1904" else date(1899,12,30)
        for i in range(days):
            day=start+timedelta(days=i)
            slot={"date": day.isoformat(),"minutes": Decimal(0),"jobs": [],"shift": None}
            if shifts:
                roster=shifts[0][1]
                code,begin,finish=(_literal(roster,f"{col}{i+2}") for col in "ACD")
                if code!=str((day-epoch).days) or not begin or not finish or begin!=values.get("Начало смены") or finish!=values.get("Конец смены"):
                    raise ValueError("Даты или границы смен не согласованы с параметрами.")
                fund=roster.cells.get(f"E{i+2}")
                # A stored formula result is only a cross-check; never execute Excel.
                if not fund or abs(_number((fund.cache if fund.formula is not None else _literal(roster,f"E{i+2}")) or "")*60-capacity)>Decimal("0.5"):
                    raise ValueError("Фонд ТО смены не согласован с параметрами.")
                slot["shift"]=f"{begin}–{finish} (+1)"
                if training:
                    token=_literal(roster,f"B{i+2}")
                    slot["worker"]=aliases.setdefault(token,len(aliases)+1) if token else None
            calendar.append(slot)
        plan_timezone = values.get("Часовой пояс")
        roster_title = shifts[0][0] if shifts else None
    else:
        bool(layout is not None and len(layout) != 4)
        days_in_band = _day_band_length(sheet, day_row, offset, 28)
        if not days_in_band:
            return _work_list(visible, checksum)
        header_month, header_year = _infer_header_period(sheet, day_row, offset + days_in_band)
        cfg = scenario or {}
        month = int(cfg["month"]) if cfg.get("month") else header_month
        if not 1 <= (month or 0) <= 12 or days_in_band < 28:
            works = _undated_works(sheet, cols, day_row, duration_col, in_minutes)
            if works:
                annual = days_in_band == 12 and header_year is not None and not header_month
                reason = ("В шапке книги не найден месяц — работы показаны списком без календаря."
                          if days_in_band >= 28 else
                          f"В шапке книги указано только {days_in_band} дн. — календарь не сформирован.")
                if annual:
                    reason = (f"Возможный годовой график на {header_year} год. Подтвердите смысл значений "
                              "в столбцах 1–12. Дневной календарь не сформирован.")
                    for work in works:
                        marks = []
                        for index in range(1, 13):
                            cell = f"{_column(offset+index)}{work['row']}"
                            value = _literal(sheet, cell)
                            if value:
                                marks.append({"month": index, "cell": cell, "value": value})
                        work.update(sheet=title, month_marks=marks,
                                    reason="Требуется уточнить месяцы и сроки выполнения")
                return dict(
                    **({"candidate_year": header_year} if annual else {}),
                    month=None, source=title, parameters="Параметры не указаны",
                    sha256=checksum, system=_infer_system_name(sheet, title, layout, header_row),
                    capacity=None, reserve=None, roster=None, days=[], tasks=[], excluded=works,
                    count=0, minutes=None, training=False,
                    timezone=timezone or "Asia/Yekaterinburg", split=[], overload=0,
                    review=review + [reason],
                )
            return _work_list(visible, checksum)
        year = int(cfg["year"]) if cfg.get("year") else (header_year or 2027)
        if not 2000 <= year <= 2200:
            raise ValueError("Некорректный год в сценарных параметрах.")
        days = monthrange(year, month)[1]
        if days != days_in_band:
            raise ValueError(f"В шапке листа {days_in_band} дн., а в {_MONTH_TITLES[month].lower()} {year} г. — {days} дн. Уточните месяц или год.")
        start = date(year, month, 1)
        hours = _number(str(cfg.get("shift_hours", "22")))
        share = _number(str(cfg.get("to_share", "0.6666666666666666")))
        if not 0 < hours <= 24 or not 0 < share <= 1:
            raise ValueError("Проверьте фонд смены и долю ТО.")
        capacity = int((hours * 60 * share).to_integral_value())
        if not capacity:
            raise ValueError("Доступный фонд ТО смены должен быть больше нуля.")
        begin = str(cfg.get("shift_begin", "08:00"))
        finish = str(cfg.get("shift_end", "08:00"))
        shift_label = f"{begin}–{finish} (+1)" if finish <= begin else f"{begin}–{finish}"
        training = bool(training_site or cfg.get("training"))
        plan_timezone = str(cfg.get("timezone") or timezone or "Asia/Yekaterinburg")
        parameter_title = "Сценарные параметры (не из книги)"
        roster_title = "Доступны все активные сотрудники объекта" if training else None
        shifts = []
        calendar = []
        for i in range(days):
            day = start + timedelta(days=i)
            slot = {"date": day.isoformat(), "minutes": Decimal(0), "jobs": [], "shift": shift_label}
            calendar.append(slot)
        reserve_minutes = int((hours * 60).to_integral_value()) - capacity
        if not header_year and not cfg.get("year"):
            review.append(
                f"В книге найден месяц «{_MONTH_TITLES[month]}», но не указан год — применён сценарный год {year}."
            )
        review.append(
            f"Параметры смены в книге отсутствуют: применён сценарный расчёт ({hours} ч фонд смены, "
            f"{capacity} мин ТО, {reserve_minutes} мин резерв, смена {shift_label}). Не является утверждённой нормой."
        )
        scenario_meta = {
            "unconfirmed": True,
            "year": year,
            "month": month,
            "explicit_year": bool(header_year),
            "shift_hours": str(hours),
            "to_share": str(round(float(share), 4)),
            "shift_begin": begin,
            "shift_end": finish,
        }

    last_row=max((_coord(k)[1] for k,c in sheet.cells.items() if c.text),default=day_row)
    if last_row>2000:
        raise ValueError("Больше 2000 строк в исходном графике. Расчёт не сокращён.")
    tasks,excluded,windows=[],[],[]
    nonstandard_kinds={}
    tor_rows=[]
    tor_kinds=set()
    resource_rows=[]
    grouped_rows=[]
    row=day_row+1
    section=_literal(sheet,f"{cols['B']}{day_row}") if hierarchical and day_row>header_row else ""
    section_cell=f"{cols['B']}{day_row}" if section else None

    def read(col, index):
        mapped = cols.get(col)
        if not mapped:
            return ""
        return _literal(sheet, f"{mapped}{index}")

    def row_marks(index):
        found = []
        for d in range(1, days + 1):
            val = _literal(sheet, f"{_column(offset + d)}{index}")
            if val:
                found.append((d, val))
        return tuple(found)

    while row<=last_row:
        name,kind,frequency=(read(col,row) for col in "BCD")
        ov=(overrides or {}).get((title,row)) or {}
        separate_marks=bool(ov.get("separate_marks"))
        if (name and _label(name) in {"наименование операции", "наименование работ", "работа", "операция"}
                and _day_band_length(sheet, row, offset) == days):
            row += 1
            continue
        if (not kind and hierarchical and not frequency and not read("E",row)
                and (not row_marks(row) or _day_band_length(sheet,row,offset)==days)):
            if name:
                section=name
                section_cell=f"{cols['B']}{row}"
            row+=1
            continue
        end=row
        forced_window=None
        if ov.get("window") is not None:
            try:
                window_value=ov["window"]
                left_day,right_day=int(window_value[0]),int(window_value[1])
                if 1<=left_day<=right_day<=days:
                    forced_window=[left_day,right_day]
            except (TypeError,ValueError,IndexError):
                forced_window=None
        timed_children=[]
        duration_override=None
        aggregated_norm=False
        norm_conflict=False
        group_info=None
        if row in groups:
            end,first,last=groups[row]
            if end>last_row or any(normalize_maintenance_kind(read("C",r))!=normalize_maintenance_kind(kind) or read("D",r)!=frequency for r in range(row,end+1)):
                raise ValueError("В составе комплекса разные виды ТО или периодичность.")
            group_info={"parent_row": row, "child_rows": [r for r in range(row+1,end+1)],
                            "group_type": "operation_complex", "duration_source": "parameters",
                            "execution_mode": "proposed_sequential", "scope_confirmed": False}
        elif hierarchical:
            parent_marks = row_marks(row)
            parent_a = read("A", row)
            same_kind = lambda r, expected_kind=kind: normalize_maintenance_kind(read("C",r)) == normalize_maintenance_kind(expected_kind)
            if kind and frequency and parent_marks:
                k = row + 1
                while k <= last_row:
                    if not read("B", k) or row_marks(k) != parent_marks:
                        break
                    code = read("A", k)
                    prefixed = bool(parent_a and code and code.startswith(parent_a + "."))
                    if code and not prefixed:
                        break
                    if read("C", k) and not same_kind(k):
                        break
                    if read("D", k) and read("D", k) != frequency:
                        break
                    if not prefixed and not read("E", k):
                        break
                    timed_children.append(k)
                    k += 1
            if timed_children:
                end = timed_children[-1]
                first, last = row, end
                Decimal(1) if in_minutes else Decimal(60)
                child_total = Decimal(0)
                child_known = True
                for r in range(row + 1, end + 1):
                    raw = read("E", r)
                    if not raw:
                        child_known = False
                        continue
                    try:
                        val_min, detected_unit = cell_to_minutes(
                            _number(raw), in_minutes=in_minutes, norm_hours_header=norm_hours_header
                        )
                        child_total += val_min
                        if detected_unit == "minutes" and not in_minutes:
                            norm_minutes_rows.append(r)
                    except (ValueError, InvalidOperation):
                        child_known = False
                parent_raw = read("E", row)
                try:
                    parent_total = (
                        cell_to_minutes(
                            _number(parent_raw), in_minutes=in_minutes, norm_hours_header=norm_hours_header
                        )[0]
                        if parent_raw
                        else None
                    )
                except (ValueError, InvalidOperation):
                    parent_total = None
                if parent_total is not None:
                    if child_total and abs(parent_total - child_total) <= Decimal("0.05"):
                        duration_override = child_total
                        aggregated_norm = True
                        review.append(
                            f"Строки {row}–{end}: норматив родительской строки совпадает с суммой "
                            "дочерних строк; значение учтено один раз."
                        )
                    elif child_total:
                        duration_override = child_total
                        norm_conflict = True
                        review.append(
                            f"Строки {row}–{end}: норматив родительской строки и сумма дочерних строк "
                            "различаются. Для расчёта принята сумма дочерних строк, требуется подтверждение."
                        )
                    else:
                        duration_override = parent_total
                elif child_total:
                    duration_override = child_total
                if not child_known:
                    review.append(
                        f"Строки {row}–{end}: у части дочерних строк отсутствует длительность; "
                        "учтена только известная часть."
                    )
                group_info = {
                    "parent_row": row,
                    "child_rows": timed_children,
                    "group_type": "operation_with_points",
                    "duration_source": "child_rows",
                    "execution_mode": "proposed_sequential",
                    "scope_confirmed": False,
                }
                if not child_known:
                    group_info["missing_child_duration"] = [r for r in timed_children if not read("E", r)]
            else:
                base_marks = parent_marks if (not read("E", row) and kind and frequency) else ()
                check_end = row
                if base_marks:
                    while (check_end < last_row
                           and read("A", check_end + 1)
                           and read("B", check_end + 1)
                           and normalize_maintenance_kind(read("C", check_end + 1)) == normalize_maintenance_kind(kind)
                           and read("D", check_end + 1) == frequency
                           and not read("E", check_end + 1)
                           and row_marks(check_end + 1) == base_marks):
                        check_end += 1
                if (check_end > row
                        and check_end < last_row
                        and not read("A", check_end + 1)
                        and read("B", check_end + 1)
                        and normalize_maintenance_kind(read("C", check_end + 1)) == normalize_maintenance_kind(kind)
                        and read("D", check_end + 1) in ("", frequency)
                        and read("E", check_end + 1)
                        and not row_marks(check_end + 1)):
                    end = check_end + 1
                    while (end < last_row and not read("A", end + 1)
                           and read("B", end + 1) and normalize_maintenance_kind(read("C", end + 1)) == normalize_maintenance_kind(kind)):
                        end += 1
                    first, last = check_end + 1, end
                    group_info = {
                        "parent_row": row, "child_rows": list(range(row, end + 1)),
                        "group_type": "operation_with_points_and_checks",
                        "duration_source": "mixed_rows" if read("E", row) else "child_rows",
                        "execution_mode": "proposed_sequential", "scope_confirmed": False,
                    }
                    review.append(
                        f"Строки {row}–{end}: подпункты {row}–{check_end} объединены с перечнем точек "
                        f"{first}–{last} в единый комплекс за проход (время не умножалось)."
                    )
                else:
                    while (end < last_row and not read("A", end + 1)
                           and read("B", end + 1) and normalize_maintenance_kind(read("C", end + 1)) == normalize_maintenance_kind(kind)):
                        end += 1
                    first, last = (row if read("E", row) or row == end else row + 1), end
                    if end > row:
                        group_info = {
                            "parent_row": row,
                            "child_rows": [r for r in range(row + 1, end + 1)],
                            "group_type": "operation_with_points",
                            "duration_source": "mixed_rows" if read("E", row) else "child_rows",
                            "execution_mode": "proposed_sequential", "scope_confirmed": False,
                        }
        else:
            first, last = row, end

        if ov.get("frequency") is not None:
            frequency=str(ov["frequency"])
        raw_kind_before_override = kind
        if ov.get("kind") is not None:
            kind = str(ov["kind"]).strip()
        if kind and not ov.get("exclude_nonstandard"):
            if is_tor_kind(kind):
                tor_rows.append(row)
                tor_kinds.add(kind)
            elif normalize_maintenance_kind(kind) not in ("TO1", "TO2", "TO3"):
                nonstandard_kinds.setdefault(kind, []).append(row)

        labels=[{
            "row": r,
            "title": read("B", r),
            "hours": _part_hours_text(read("E", r), in_minutes=in_minutes, norm_hours_header=norm_hours_header),
        } for r in range(row, end+1)]
        marks=[]
        conflicting=False
        for d in range(1,days+1):
            col=_column(offset+d)
            marked={_literal(sheet,f"{col}{r}") for r in range(row,end+1)}-{""}
            if kind and marked and all(normalize_maintenance_kind(v)==normalize_maintenance_kind(kind) for v in marked):
                marked={kind}
            if len(marked)>1:
                conflicting=True
            if marked:
                marks.append((d,min(marked)))
        reason=None
        if row in groups:
            missing=sorted(set(range(1,days+1))-{d for d,mark in marks if mark=="день ночь"})
            if missing:
                review.append(f"Строка {row}: нет двух подтверждённых проходов за числа "
                              f"{', '.join(map(str,missing))}. Учтены только отметки книги.")
        periodicity = parse_periodicity(frequency)
        daily = is_daily(periodicity)
        if ov.get("exclude_nonstandard"):
            reason = "Оставлено вне планового графика (ремонт)"
        elif is_tor_kind(kind):
            reason = "Требует уточнения вида ТО (ТОР/ТОр)"
        elif conflicting and not forced_window:
            reason="Противоречивые отметки"
        elif not kind:
            reason="Не указан вид ТО"
        elif not marks and not frequency:
            reason="Не указаны периодичность и отметки на месяц"
        elif not marks:
            reason="Нет отметок на месяц"
        elif not name or not frequency or any(not x["title"] for x in labels):
            reason="Не хватает описания или периодичности"
        elif not forced_window and any(mark not in ("день ночь","ночь","день","одно окно") and mark != kind
                 and mark != raw_kind_before_override
                 and normalize_maintenance_kind(mark) != normalize_maintenance_kind(kind)
                 and normalize_maintenance_kind(mark) != normalize_maintenance_kind(raw_kind_before_override)
                 for _,mark in marks):
            reason="Неоднозначная отметка"
        if duration_override is not None:
            duration = duration_override
        else:
            try:
                total_min = Decimal(0)
                for r in range(first, last + 1):
                    val_min, detected_unit = cell_to_minutes(
                        _number(read("E", r)), in_minutes=in_minutes, norm_hours_header=norm_hours_header
                    )
                    total_min += val_min
                    if detected_unit == "minutes" and not in_minutes:
                        norm_minutes_rows.append(r)
                duration = total_min
            except (ValueError,InvalidOperation):
                duration=None
        if ov.get("minutes") is not None:
            try:
                override_minutes=Decimal(str(ov["minutes"]))
                duration=override_minutes if override_minutes>0 else None
            except (ValueError,InvalidOperation):
                pass
        if not forced_window and any(mark=="одно окно" for _,mark in marks) and (daily or not frequency or
                not all(mark=="одно окно" for _,mark in marks) or len(marks)!=marks[-1][0]-marks[0][0]+1):
            reason="Противоречивые отметки"
        if not forced_window and not separate_marks and not reason and not daily and any(b[0]==a[0]+1 and b[1]==a[1] and a[1] not in ("день","ночь","день ночь","одно окно")
                for a,b in itertools.pairwise(marks)) and not parameters and not contiguous_window(periodicity):
            reason="Уточните смысл диапазона"
        if not duration:
            duration=None
        if not duration and not reason:
            reason="Нет однозначной длительности"
        crew = None
        crew_raw = ""
        if crew_col:
            crew_raw = read("CREW", row) or next((read("CREW", r) for r in range(row, end + 1) if read("CREW", r)), "")
            if crew_raw:
                try:
                    crew_number = _number(crew_raw)
                    if crew_number > 0 and crew_number == crew_number.to_integral_value():
                        crew = int(crew_number)
                except (ValueError, InvalidOperation):
                    crew = None
        components = []
        if parts_col or resource_col:
            for r in range(row, end + 1):
                component = read("PARTS", r) if parts_col else ""
                resource = read("RESOURCE", r) if resource_col else ""
                if not component and not resource:
                    continue
                items = [item.strip() for item in re.split(r"[,;\n]+", component) if item.strip()] if component else []
                components.append({
                    "row": r, "title": read("B", r), "component": component, "items": items,
                    "resource": resource, "resource_basis": "unknown",
                    "resource_note": "Исходное значение сохранено; не является фактической наработкой.",
                })
        if any(c.get("resource") for c in components):
            resource_rows.extend(range(row, end + 1))
        address=f"{duration_col}{first}:{duration_col}{last}"
        extra = {"periodicity": periodicity, "crew": crew, "crew_raw": crew_raw or None,
                     "components": components, "aggregated_norm": aggregated_norm,
                     "norm_conflict": norm_conflict}
        if forced_window:
            extra["forced_window"]=list(forced_window)
        if ov:
            extra["manual_override"]=True
        if group_info:
            extra.update(group=group_info, scope_confirmed=False)
            grouped_rows.append({"row": row, "end": end, "title": name})
        if reason:
            excluded.append(dict(row=row,end=end,title=name,section=section,reason=reason,kind=kind,frequency=frequency,
                                 minutes=duration,parts=labels,source=address,title_cell=f"{cols['B']}{row}", **extra))
        else:
            weekly_note = False
            if frequency=="1/нед" and any(b[0]-a[0]!=7 for a,b in itertools.pairwise(marks)):
                review.append(f"Строка {row}: указано раз в неделю, но интервалы отличаются от 7 дней. "
                              f"Сохранены числа из книги: {', '.join(str(d) for d,_ in marks)}.")
                weekly_note = True
            task=dict(row=row,end=end,title=name,section=section,kind=kind,frequency=frequency,
                      minutes=duration,parts=labels,source=address,title_cell=f"{cols['B']}{row}",
                      marks=[{"column": _column(offset+d),"value": mark} for d,mark in marks], **extra)
            tasks.append(task)
            if forced_window:
                passes=[]
                for _,mark in marks:
                    periods = daily_passes_for_mark(mark, periodicity) if daily else (
                        mark.split() if mark in ("день ночь","ночь","день") else []
                    )
                    for p in periods:
                        passes.append({"row": row,"period": p,"window": list(forced_window),"minutes": duration})
                windows.extend(passes or [{"row": row,"period": "окно","window": list(forced_window),"minutes": duration}])
            else:
                for d,mark in marks:
                    if mark in ("день ночь","ночь","день"):
                        for period in mark.split():
                            windows.append({"row": row,"period": period,"window": [d,d],"minutes": duration})
                    elif daily:
                        for period in daily_passes_for_mark(mark, periodicity):
                            windows.append({"row": row,"period": period,"window": [d,d],"minutes": duration})
                    elif (not separate_marks and (contiguous_window(periodicity) or mark == "одно окно") and windows
                          and windows[-1]["row"]==row and windows[-1]["period"]=="окно"
                          and windows[-1]["window"][1]==d-1):
                        windows[-1]["window"][1]=d
                    else:
                        windows.append({"row": row,"period": "окно","window": [d,d],"minutes": duration})
            # Informational comparison of the source marks with its stated frequency.
            if marks and periodicity.get("basis") == "fixed" and not any(
                    mark in ("день", "ночь", "день ночь") for _, mark in marks):
                executions = 0
                previous = None
                for d, mark in marks:
                    if daily:
                        executions += len(daily_passes_for_mark(mark, periodicity))
                    elif (contiguous_window(periodicity) and previous and previous[0] == d - 1
                            and previous[1] == mark):
                        pass
                    else:
                        executions += 1
                    previous = (d, mark)
                bounds = expected_month_range(periodicity, days)
                if bounds:
                    matches = bounds[0] <= executions <= bounds[1]
                    task["frequency_check"] = {"expected": list(bounds), "actual": executions, "matches": matches}
                    if not matches and not weekly_note:
                        review.append(
                            f"Строка {row}: по периодичности «{frequency}» в месяце ожидалось "
                            f"{bounds[0]}–{bounds[1]} выполнений, в книге — {executions}. "
                            "Сохранены исходные отметки."
                        )
        op=excluded[-1] if reason else tasks[-1]
        op.update(section_cell=section_cell,marks=[{"column": _column(offset+d),"value": value} for d,value in marks])
        operation_readiness(op,marks,daily=daily,forced_window=forced_window,separate=separate_marks)
        if forced_window or separate_marks:
            op["readiness"]["calendar"]="explicit"
        row=end+1

    for raw_kind, kind_rows in nonstandard_kinds.items():
        unique_rows = sorted(set(kind_rows))
        review.append(
            f"Строки {', '.join(map(str, unique_rows))}: нестандартный вид обслуживания «{raw_kind}» "
            f"— требует подтверждения классификации ТО."
        )
        clarifications.append({
            "id": f"issue:maintenance_kind:{raw_kind}:{title}",
            "kind": "maintenance_kind",
            "sheet": title,
            "title": f"Нестандартный код «{raw_kind}»",
            "input": "choice",
            "detail": (f"Код «{raw_kind}» не относится к стандартным ТО1/ТО2/ТО3 — система не классифицирует "
                    f"его автоматически. Выберите, как учитывать эти строки. Затронуто записей: {len(unique_rows)}."),
            "affected_rows": unique_rows,
            "options": ["Плановое ТО1", "Плановое ТО2", "Плановое ТО3", "Оставить вне графика (ремонт)"],
            "status": "open",
            "blocking": True,
        })
    if tor_rows:
        review.append(tor_review_note(tor_kinds, tor_rows))
        clarifications.append(tor_clarification(tor_kinds, tor_rows, title))
    if norm_minutes_rows:
        review.append(
            f"Строки {', '.join(map(str, sorted(set(norm_minutes_rows))))}: значения ≥24 в столбце "
            f"«{duration_header}» учтены в минутах по подтверждённому правилу заказчика (23.12.2026); "
            "значения <24 — как часы."
        )
    if resource_rows:
        review.append(
            f"Строки {', '.join(map(str, sorted(set(resource_rows))))}: значения наработки/ресурса "
            "сохранены как исходные. Это не фактическая наработка оборудования и не подтверждённый "
            "предельный ресурс."
        )

    # Fixed passes first. A contiguous ТО band is one job, not one per marked cell.
    split=[]
    for job in sorted(windows,key=lambda j:(j["window"][1]-j["window"][0],-j["minutes"],j["row"])):
        left,right=job["window"]
        target=min(calendar[left-1:right],key=lambda d:d["minutes"])
        if left<right and target["minutes"]+job["minutes"]>capacity:
            task=next(t for t in tasks if t["row"]==job["row"])
            parts=[p for p in task["parts"] if p["hours"]]
            # Only propose a cut between whole, separately timed points of one complex.
            if len(parts)>1 and sum(_number(p["hours"])*60 for p in parts)==job["minutes"]:
                pending=parts[:]
                segments=[]
                for day in calendar[left-1:right]:
                    chunk=Decimal(0)
                    rows=[]
                    while pending:
                        minutes=_number(pending[0]["hours"])*60
                        if not minutes or day["minutes"]+chunk+minutes>capacity:
                            break
                        chunk+=minutes
                        rows.append(pending.pop(0)["row"])
                    if rows:
                        segments.append((day,dict(job,minutes=chunk,points=rows)))
                if not pending:
                    for day,segment in segments:
                        day["jobs"].append(segment)
                        day["minutes"]+=segment["minutes"]
                    split.append(job["row"])
                    continue
        target["jobs"].append(job)
        target["minutes"]+=job["minutes"]

    # Compare each work's own daily load with the scenario fund without changing durations.
    own_loads = {}
    for day_index, day in enumerate(calendar, 1):
        for job in day["jobs"]:
            key = (job["row"], day_index)
            own_loads[key] = own_loads.get(key, Decimal(0)) + Decimal(str(job["minutes"]))
    overloads = []
    for task in tasks:
        peak = max((value for (r, _), value in own_loads.items() if r == task["row"]), default=Decimal(0))
        if peak > capacity:
            deficit = peak - Decimal(capacity)
            percent = (peak * 100 / Decimal(capacity)).quantize(Decimal("0.1"))
            task["overload"] = {"minutes": float(peak), "capacity": capacity,
                                    "deficit": float(deficit), "percent": float(percent)}
            overloads.append(task)
    if overloads:
        details = []
        for task in overloads[:10]:
            o = task["overload"]
            details.append(
                f"строки {task['row']}–{task['end']}: до {o['minutes']:g} мин в день "
                f"({o['percent']:g}% фонда, дефицит {o['deficit']:g} мин)"
            )
        suffix = " и другие" if len(overloads) > 10 else ""
        review.append(
            "Возможная перегрузка (длительности не изменялись): " + "; ".join(details) + suffix +
            ". Проверьте область норматива, число проходов и допустимость исполнения."
        )
        clarifications.append({
            "id": "overload_scope",
            "title": "Работа превышает фонд смены",
            "detail": ("Время по строке превышает дневной фонд планового ТО (880 мин). "
                    "Система не меняла норму — подтвердите, относится ли время "
                    "к одному проходу, ко всему маршруту за сутки или к каждой точке."),
            "affected_rows": [task["row"] for task in overloads],
            "options": ["Норматив на один проход", "Норматив на весь маршрут", "Норматив на каждую точку", "Уточнить позже"],
        })
    if grouped_rows:
        clarifications.append({
            "id": "group_scope",
            "title": "Комплекс / обход: как считать время",
            "detail": ("Длительность собрана из дочерних точек обхода. "
                    "Подтвердите, что сумма относится к одному общему последовательному проходу, "
                    "а не к каждой точке отдельно."),
            "affected_rows": [item["row"] for item in grouped_rows],
            "options": ["Один последовательный проход", "Отдельные самостоятельные работы", "Уточнить позже"],
        })

    excluded_sheets = {title} | ({ parameters[0][0] } if parameters else set()) | {x[0] for x in shifts}
    other_tables = []
    annual_handled = set()
    for name, page, annual_layout in annual_grids:
        if name in excluded_sheets:
            continue
        annual = _annual_rows(name, page, annual_layout)
        excluded.extend(annual["operations"])
        review.extend(annual["review"])
        annual_handled.add(name)
        table = {"sheet": name, "type": "annual", "operations": len(annual["operations"]),
                     "summary_rows": len(annual["summary_rows"])}
        if annual["candidate_year"] is not None:
            table["candidate_year"] = annual["candidate_year"]
        other_tables.append(table)
    other=_work_list([(n,s) for n,s in visible if n not in excluded_sheets | annual_handled],checksum)
    if other:
        excluded.extend(other["excluded"])
        review.extend(other.get("review") or [])
    result = {
        "fields": {"duration": duration_col,"frequency": cols.get("D"),"kind": cols.get("C"),
                    "crew": crew_col,"parts": parts_col,"resource": resource_col,
                    "unit": "minutes" if in_minutes else "hours","days": [_column(offset+d) for d in range(1,days+1)]},
        "month": start.isoformat()[:7],
        "source": title,
        "parameters": parameter_title,
        "sha256": checksum,
        "system": _infer_system_name(sheet, title, layout, header_row),
        "capacity": capacity,
        "reserve": hours*60-capacity,
        "roster": roster_title,
        "days": calendar,
        "tasks": tasks,
        "excluded": excluded,
        "count": len(windows),
        "minutes": sum(d["minutes"] for d in calendar),
        "training": training,
        "timezone": plan_timezone,
        "split": split,
        "review": review,
        "clarifications": clarifications,
        "overload": sum(d["minutes"]>capacity for d in calendar),
    }
    if other_tables:
        result["other_tables"] = other_tables
    if scenario_meta:
        result["scenario"] = scenario_meta
    return _finalize_plan(
        result, _monthly_profile(sheet, cols, day_row, in_minutes, hierarchical, layout is None))
