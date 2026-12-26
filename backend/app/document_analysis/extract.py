"""Bounded, local evidence over one immutable XLSX version. No formula evaluation."""
from dataclasses import dataclass
from collections import OrderedDict
from threading import Lock
from hashlib import sha256
from io import BytesIO
from posixpath import dirname, basename, normpath, join
from time import monotonic
from xml.etree.ElementTree import ParseError
from zipfile import ZipFile, BadZipFile

from app.catalog_excel import NS, check_workbook_deadline, xml
from app.workbooks import validate_xlsx
from app.workbook_appearance import _styles
from app.workbook_cells import CELL, column_index, sheet_parts


@dataclass(frozen=True, slots=True)
class Cell:
    text: str
    raw: str | None
    source_type: str
    formula: str | None
    cache: str | None
    number_format: tuple[str, str] | None
    style: dict
    comment: str | None


@dataclass(frozen=True, slots=True)
class Sheet:
    state: str
    cells: dict[str, Cell]
    rows: dict[int, dict]
    columns: list[tuple[int, int, bool, int]]
    merges: dict[str, str]
    formula_ranges: tuple[tuple[int, int, int, int], ...]


@dataclass(frozen=True, slots=True)
class Evidence:
    sha256: str
    sheet: str
    address: str
    text: str
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class Document:
    sha256: str
    date_system: str
    sheets: dict[str, Sheet]

    def evidence(self, sheet: str, address: str, text: str, start: int, end: int) -> Evidence:
        page = self.sheets.get(sheet)
        cell = page.cells.get(address) if page else None
        if (not cell or cell.formula is not None or cell.source_type == "e"
                or type(start) is not int or type(end) is not int
                or not 0 <= start < end <= len(cell.text) or cell.text[start:end] != text):
            raise ValueError("Нет буквального подтверждения в исходной ячейке")
        x, y = _coord(address)
        if any(left <= x <= right and top <= y <= bottom
               for left, top, right, bottom in page.formula_ranges):
            raise ValueError("Результат формулы не является буквальным подтверждением")
        return Evidence(self.sha256, sheet, address, text, start, end)


def _coord(value):
    match = CELL.fullmatch(value)
    if not match or column_index(match[1]) > 16384 or int(match[2]) > 1048576:
        raise ValueError("Недопустимая координата Excel")
    return column_index(match[1]), int(match[2])


def _comments(package, path, seen):
    rels = join(dirname(path), "_rels", basename(path) + ".rels")
    if rels not in package.namelist():
        return {}
    comments = {}
    for rel in xml(package.read(rels)):
        if not rel.get("Type", "").endswith("/comments") or rel.get("TargetMode") == "External":
            continue
        target = normpath(join(dirname(path), rel.attrib["Target"])).lstrip("/")
        if not target.startswith("xl/") or target in seen:
            raise ValueError("Неоднозначная ссылка на комментарии")
        seen.add(target)
        for note in xml(package.read(target)).findall(f"{{{NS}}}commentList/{{{NS}}}comment"):
            ref = note.attrib["ref"]
            _coord(ref)
            if ref in comments:
                raise ValueError("Повтор комментария")
            comments[ref] = "".join(child.text or "" for child in note.iter(f"{{{NS}}}t"))
    return comments


def _geometry(root):
    rows, cols, merges = {}, [], {}
    for row in root.findall(f"{{{NS}}}sheetData/{{{NS}}}row"):
        rows[int(row.attrib["r"])] = dict(hidden=row.get("hidden") in ("1", "true"),
                                         level=int(row.get("outlineLevel", 0)))
    for col in root.findall(f"{{{NS}}}cols/{{{NS}}}col"):
        first, last = int(col.attrib["min"]), int(col.attrib["max"])
        if not 1 <= first <= last <= 16384 or len(cols) >= 16384:
            raise ValueError("Недопустимый диапазон столбцов")
        cols.append((first, last, col.get("hidden") in ("1", "true"), int(col.get("outlineLevel", 0))))
    for span in root.findall(f"{{{NS}}}mergeCells/{{{NS}}}mergeCell"):
        ref = span.attrib["ref"]
        anchor, _, last = ref.partition(":")
        x, y = _coord(anchor)
        right, bottom = _coord(last or anchor)
        if (x > right or y > bottom or (right-x+1)*(bottom-y+1) > 200000
                or ref in merges or len(merges) >= 20000):
            raise ValueError("Недопустимое объединение Excel")
        merges[ref] = anchor
    return rows, cols, merges


_parsed = OrderedDict()
_lock = Lock()


def extract(content: bytes, *, expected_sha256: str, site=None) -> Document:
    if sha256(content).hexdigest() != expected_sha256:
        raise ValueError("SHA-256 исходной версии не совпадает")
    if site is None:
        return _parse(content,expected_sha256)
    key=(str(site),expected_sha256)
    with _lock:
        now=monotonic()
        for expired in [k for k,(until,_,_) in _parsed.items() if until<=now]:
            del _parsed[expired]
        if key in _parsed:
            _parsed.move_to_end(key)
            return _parsed[key][2]
    doc=_parse(content,expected_sha256)
    weight=sum(len(s.cells)+len(s.rows)+len(s.columns)+len(s.merges)+
               sum((len(c.text)+len(c.comment or '')+len(c.formula or ''))//64 for c in s.cells.values())
               for s in doc.sheets.values())
    with _lock:
        if weight<=100000:
            _parsed[key]=(monotonic()+300,weight,doc)
            while len(_parsed)>16 or sum(v[1] for v in _parsed.values())>100000:
                _parsed.popitem(last=False)
    return doc


def _parse(content,expected_sha256):
    deadline = monotonic() + 10
    meta = {}
    pages = validate_xlsx(content, provenance=True, comparison=meta, deadline=deadline, datetime_cells=True)
    result, seen = {}, set()
    try:
        with ZipFile(BytesIO(content)) as package:
            parts = sheet_parts(package)
            if len(set(parts.values())) != len(parts):
                raise ValueError("Повтор XML-листа")
            used = {c["style"] for page in pages.values() for _, row in page for c in row.values() if c["style"]}
            styles = _styles(package, used, include_indent=True)
            for title, path in parts.items():
                check_workbook_deadline(deadline)
                rows, columns, merges = _geometry(xml(package.read(path)))
                notes = _comments(package, path, seen)
                cells = {}
                ranges = set()
                for _, row in pages.pop(title):
                    check_workbook_deadline(deadline)
                    for item in row.values():
                        address = item["address"]
                        c = item["comparison"]
                        if c.formula and c.formula[2]:
                            first, _, last = c.formula[2].partition(":")
                            left, top = _coord(first)
                            right, bottom = _coord(last or first)
                            if left > right or top > bottom:
                                raise ValueError("Некорректный диапазон формулы")
                            ranges.add((left, top, right, bottom))
                        # Evidence is literal source text, never the displayed
                        # interpretation of a numeric Excel date.
                        text = c.text if c.text is not None else (c.raw or "")
                        cache = c.cache[1] if c.cache and c.cache[1] else None
                        cells[address] = Cell(text, c.raw, c.source_type, item["formula_text"], cache,
                                              c.number_format, styles.get(item["style"], {}), notes.pop(address, None))
                for address, note in notes.items():
                    cells[address] = Cell("", None, "blank", None, None, None, {}, note)
                result[title] = Sheet(meta["sheets"][title]["state"], cells, rows, columns, merges,
                                      tuple(sorted(ranges)))
    except (BadZipFile, ParseError, KeyError, IndexError, OverflowError) as exc:
        raise ValueError("Повреждена структура Excel") from exc
    check_workbook_deadline(deadline)
    return Document(expected_sha256, meta["date_system"], result)
