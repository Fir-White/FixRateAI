"""Bounded XLSX interchange using inline strings; formulas are never evaluated."""
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from io import BytesIO
import os
import re
from pathlib import PurePosixPath
from threading import Lock
from time import monotonic
from xml.etree import ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED, BadZipFile

NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
MAX_FILE = 5 * 1024 * 1024
STRING_CELL_TYPES = frozenset({"s", "inlineStr", "str"})
_WORKBOOK_CACHE: OrderedDict = OrderedDict()
_WORKBOOK_CACHE_LOCK = Lock()
_WORKBOOK_CACHE_TTL = 300
_WORKBOOK_CACHE_MAX_WEIGHT = 100_000
_WORKBOOK_CACHE_MAX_ENTRIES = 16
_COMPARISON_CACHE: OrderedDict = OrderedDict()
_COMPARISON_CACHE_TTL = 300
_COMPARISON_CACHE_MAX_WEIGHT = 150_000
_COMPARISON_CACHE_MAX_ENTRIES = 4


@dataclass(frozen=True, slots=True)
class ComparisonCell:
    source_type: str
    text: str | None
    raw: str | None
    formula: tuple[str, str, str | None, str | None, tuple[tuple[str, str], ...]] | None
    cache: tuple[str, str, str | None] | None
    number_format: tuple[str, str] | None


def _literal_string(node):
    """Read plain and rich-text runs, without phonetics or XML indentation."""
    parts = []
    for child in node:
        if child.tag == f"{{{NS}}}t":
            parts.append(child.text or "")
        elif child.tag == f"{{{NS}}}r":
            parts.extend(run.text or "" for run in child.findall(f"{{{NS}}}t"))
    return "".join(parts)


def check_workbook_deadline(deadline):
    if monotonic() >= deadline:
        raise ValueError("Книга Excel обрабатывается слишком долго. Разделите её на несколько файлов.")


def xml(data):
    markup=data.replace(b'\x00',b'').upper()
    if b'<!DOCTYPE' in markup or b'<!ENTITY' in markup: raise ValueError('Недопустимый XML в Excel')
    return ET.fromstring(data)


def column(index):
    result = ''
    while index:
        index, digit = divmod(index-1, 26)
        result = chr(65+digit) + result
    return result


def read_workbook(data, *, provenance=False, max_file=MAX_FILE, datetime_cells=False, include_formula_text=False,
                  sheet_states=None, comparison=None, deadline=None):
    """Populate comparison metadata only on request; normal readers keep their existing values."""
    if not data or len(data) > max_file: raise ValueError(f'Размер Excel должен быть от 1 байта до {max_file//1048576} МиБ')
    parse_deadline = monotonic() + int(os.environ.get("FIXRATE_XLSX_PARSE_SECONDS", "10"))
    deadline = parse_deadline if deadline is None else min(deadline, parse_deadline)
    try:
        with ZipFile(BytesIO(data)) as archive:
            files = archive.infolist()
            max_members = int(os.environ.get("FIXRATE_XLSX_MAX_MEMBERS", "200"))
            max_unpacked = int(os.environ.get("FIXRATE_XLSX_MAX_UNPACKED_BYTES", str(20 * 1024 * 1024)))
            if comparison is not None:
                max_members = min(max_members, 200)
                max_unpacked = min(max_unpacked, 20 * 1024 * 1024)
            if len(files) > max_members or sum(f.file_size for f in files) > max_unpacked or len({f.filename for f in files}) != len(files):
                raise ValueError('Слишком большой или неоднозначный архив Excel')
            if any('vbaproject' in f.filename.lower() or f.flag_bits & 1 for f in files): raise ValueError('Макросы и зашифрованные книги не поддерживаются')
            shared, literal_shared = [], []
            book=xml(archive.read('xl/workbook.xml'))
            workbook_sheets = book.findall(f'{{{NS}}}sheets/{{{NS}}}sheet')
            names = [sheet.attrib['name'] for sheet in workbook_sheets]
            if len(set(names)) != len(names):
                raise ValueError('Повтор названия листа')
            properties=book.find(f'{{{NS}}}workbookPr')
            calendar1904=properties is not None and properties.attrib.get('date1904') in ('1','true')
            number_formats = []
            if comparison is not None:
                if len(names) > 200 or any(len(name) > 255 for name in names):
                    raise ValueError("Слишком много листов или слишком длинное имя листа для сравнения.")
                comparison.update(date_system="1904" if calendar1904 else "1900", sheets={})
            date_styles=set()
            if 'xl/styles.xml' in archive.namelist():
                styles=xml(archive.read('xl/styles.xml'))
                custom={int(e.attrib['numFmtId']):e.attrib['formatCode'] for e in styles.findall(f'{{{NS}}}numFmts/{{{NS}}}numFmt')}
                inherited = (styles.findall(f'{{{NS}}}cellStyleXfs/{{{NS}}}xf') if comparison is not None else ())
                for index,style in enumerate(styles.findall(f'{{{NS}}}cellXfs/{{{NS}}}xf')):
                    if comparison is not None and index % 256 == 0:
                        check_workbook_deadline(deadline)
                    number=int(style.attrib.get('numFmtId','0'))
                    code=re.sub(r'"[^"\\]*(?:\\.[^"\\]*)*"|\[[^]]*\]|\\.', '', custom.get(number,'')).lower()
                    if number in (14,15,16,17,22) or 'y' in code or 'd' in code:date_styles.add(index)
                    if comparison is not None:
                        if style.get("applyNumberFormat") in {"0", "false"} or "numFmtId" not in style.attrib:
                            parent = int(style.get("xfId", "0"))
                            if 0 <= parent < len(inherited):
                                number = int(inherited[parent].get("numFmtId", "0"))
                        number_formats.append(("custom", custom[number]) if number in custom else
                                              ("builtin", str(number)) if 0 <= number < 164 else None)
            if 'xl/sharedStrings.xml' in archive.namelist():
                strings = xml(archive.read('xl/sharedStrings.xml')).findall(f'{{{NS}}}si')
                if comparison is not None:
                    for index, si in enumerate(strings):
                        if index % 256 == 0:
                            check_workbook_deadline(deadline)
                        shared.append("".join(si.itertext()))
                        literal_shared.append(_literal_string(si))
                else:
                    shared = [''.join(si.itertext()) for si in strings]
                del strings
            links = {e.attrib['Id']: e.attrib['Target'] for e in xml(archive.read('xl/_rels/workbook.xml.rels')) if e.attrib.get('TargetMode') != 'External'}
            sheets = {}
            count = 0
            cell_count = 0
            text_size = 0
            for position, sheet in enumerate(workbook_sheets, 1):
                if comparison is not None:
                    check_workbook_deadline(deadline)
                    state = sheet.get("state", "visible")
                    if state not in {"visible", "hidden", "veryHidden"}:
                        raise ValueError("Неизвестное состояние видимости листа Excel.")
                    comparison["sheets"][sheet.attrib["name"]] = dict(position=position, state=state)
                if sheet_states is not None:
                    sheet_states[sheet.attrib["name"]] = sheet.attrib.get("state", "visible") != "visible"
                target = links[sheet.attrib[f'{{{REL}}}id']]
                target = target.lstrip('/') if target.startswith('/') else 'xl/' + target
                if '..' in PurePosixPath(target).parts: raise ValueError('Недопустимая ссылка на лист')
                rows = []
                seen_rows = set()
                for row in xml(archive.read(target)).findall(f'{{{NS}}}sheetData/{{{NS}}}row'):
                    check_workbook_deadline(deadline)
                    row_number = int(row.attrib['r'])
                    if row_number in seen_rows or not 1 <= row_number <= 1048576:
                        raise ValueError('Неоднозначный номер строки Excel')
                    seen_rows.add(row_number)
                    count += 1
                    if count > 5000: raise ValueError('В книге допускается не более 5000 строк')
                    cells = {}
                    for cell in row.findall(f'{{{NS}}}c'):
                        cell_count += 1
                        if cell_count % 1024 == 0:
                            check_workbook_deadline(deadline)
                        if cell_count > 200000: raise ValueError('Слишком много ячеек в Excel')
                        address = cell.attrib['r']
                        match = re.fullmatch(r'([A-Z]{1,3})([1-9][0-9]{0,6})', address)
                        if match is None or int(match[2]) != row_number:
                            raise ValueError('Некорректный адрес ячейки Excel')
                        key = match[1]
                        if comparison is not None and len(key) == 3 and key > "XFD":
                            raise ValueError("Некорректный адрес ячейки Excel")
                        if key in cells: raise ValueError('Повтор адреса ячейки Excel')
                        value = cell.findtext(f'{{{NS}}}v', '')
                        raw_value = value
                        shared_index = None
                        if cell.attrib.get('t') == 's':
                            shared_index = int(value)
                            if not 0 <= shared_index < len(shared):
                                raise ValueError("Некорректная ссылка на строку Excel")
                            value = shared[shared_index]
                        elif cell.attrib.get('t') == 'inlineStr': value = ''.join(cell.find(f'{{{NS}}}is').itertext())
                        elif value and cell.attrib.get('t','n')=='n' and int(cell.attrib.get('s','0')) in date_styles:
                            serial=Decimal(value)
                            if not serial.is_finite() or serial<0 or serial>=2958466:raise ValueError('Некорректная дата Excel')
                            if not calendar1904 and int(serial)==60:raise ValueError('Excel содержит несуществующую дату 1900-02-29')
                            base=datetime(1904,1,1) if calendar1904 else datetime(1899,12,31) if serial<60 else datetime(1899,12,30)
                            value=((base+timedelta(seconds=round(serial*86400))).isoformat() if datetime_cells
                                   else (base+timedelta(days=float(serial))).date().isoformat())
                        if len(value) > 32767: raise ValueError('Слишком длинное значение в Excel')
                        text_size += len(value)
                        if text_size > max_unpacked:
                            raise ValueError("Слишком большой объём текста в книге Excel")
                        formula=cell.find(f'{{{NS}}}f')
                        cells[key] = dict(value=value.strip(), formula=formula is not None)
                        if include_formula_text or provenance:
                            cells[key]["formula_text"] = (formula.text or "") if formula is not None else None
                        if provenance:
                            cell_type=cell.attrib.get('t','n')
                            cells[key].update(address=address, text=value if cell_type in ('s','inlineStr') else raw_value,
                                raw_value=raw_value, cell_type=cell_type, style=cell.attrib.get('s'))
                            if row.get("hidden") in ("1", "true"):
                                cells[key]["row_hidden"] = True
                        if comparison is not None:
                            cells[key]["comparison"] = _comparison_cell(
                                cell, formula, number_formats, literal_shared[shared_index] if shared_index is not None else None)
                    rows.append((row_number, cells))
                sheets[sheet.attrib['name']] = rows
            if comparison is not None:
                check_workbook_deadline(deadline)
            return sheets
    except (BadZipFile, KeyError, IndexError, AttributeError, InvalidOperation, ET.ParseError, TypeError, OSError,
            RuntimeError, OverflowError, ValueError) as error:
        if isinstance(error, ValueError): raise
        raise ValueError('Не удалось прочитать XLSX. Используйте шаблон реестра без пароля и макросов.') from None


def read_workbook_cached(data, *, scope=None, provenance=False, include_formula_text=False, datetime_cells=False):
    """Read-only bounded cache for immutable workbook content; callers never mutate the result."""
    if not isinstance(data, (bytes, bytearray)):
        return read_workbook(data, provenance=provenance, include_formula_text=include_formula_text,
                             datetime_cells=datetime_cells)
    key = (str(scope) if scope is not None else None, sha256(data).hexdigest(),
           provenance, include_formula_text, datetime_cells)
    now = monotonic()
    with _WORKBOOK_CACHE_LOCK:
        expired = [item for item, (until, _, _) in _WORKBOOK_CACHE.items() if until <= now]
        for item in expired:
            del _WORKBOOK_CACHE[item]
        cached = _WORKBOOK_CACHE.get(key)
        if cached is not None:
            _WORKBOOK_CACHE.move_to_end(key)
            return cached[2]
    sheets = read_workbook(data, provenance=provenance, include_formula_text=include_formula_text,
                           datetime_cells=datetime_cells)
    weight = sum(len(cells) + 1 for rows in sheets.values() for _, cells in rows)
    with _WORKBOOK_CACHE_LOCK:
        if weight <= _WORKBOOK_CACHE_MAX_WEIGHT:
            _WORKBOOK_CACHE[key] = (now + _WORKBOOK_CACHE_TTL, weight, sheets)
            while (len(_WORKBOOK_CACHE) > _WORKBOOK_CACHE_MAX_ENTRIES
                   or sum(item[1] for item in _WORKBOOK_CACHE.values()) > _WORKBOOK_CACHE_MAX_WEIGHT):
                _WORKBOOK_CACHE.popitem(last=False)
    return sheets


def read_workbook_comparison_cached(data, *, scope=None, deadline=None):
    """Read-only comparison parse cache for immutable workbook bytes."""
    if not isinstance(data, (bytes, bytearray)):
        meta = {}
        return read_workbook(data, comparison=meta, deadline=deadline), meta
    key = (str(scope) if scope is not None else None, sha256(data).hexdigest())
    now = monotonic()
    with _WORKBOOK_CACHE_LOCK:
        for item in [entry for entry, (until, _, _) in _COMPARISON_CACHE.items() if until <= now]:
            del _COMPARISON_CACHE[item]
        cached = _COMPARISON_CACHE.get(key)
        if cached is not None:
            _COMPARISON_CACHE.move_to_end(key)
            sheets, meta = cached[2]
            check_workbook_deadline(deadline) if deadline is not None else None
            return sheets, meta
    meta = {}
    sheets = read_workbook(data, comparison=meta, deadline=deadline)
    weight = sum(len(cells) + 1 for rows in sheets.values() for _, cells in rows) * 2
    with _WORKBOOK_CACHE_LOCK:
        if weight <= _COMPARISON_CACHE_MAX_WEIGHT:
            _COMPARISON_CACHE[key] = (now + _COMPARISON_CACHE_TTL, weight, (sheets, meta))
            while (len(_COMPARISON_CACHE) > _COMPARISON_CACHE_MAX_ENTRIES
                   or sum(item[1] for item in _COMPARISON_CACHE.values()) > _COMPARISON_CACHE_MAX_WEIGHT):
                _COMPARISON_CACHE.popitem(last=False)
    return sheets, meta


def _comparison_cell(cell, formula, number_formats, shared_text):
    source_type = cell.get("t", "n")
    raw = cell.findtext(f"{{{NS}}}v")
    literal = (shared_text if source_type == "s" else
               _literal_string(cell.find(f"{{{NS}}}is")) if source_type == "inlineStr" else
               raw if source_type == "str" else None)
    style = int(cell.get("s", "0"))
    number_format = (number_formats[style] if 0 <= style < len(number_formats) else
                     ("builtin", "0") if not number_formats and style == 0 else None)
    if len(source_type) > 32:
        raise ValueError("Тип ячейки Excel слишком длинный для сравнения.")
    if formula is None:
        return ComparisonCell(source_type, literal, raw, None, None, number_format)
    kind, ref, index = formula.get("t", "normal"), formula.get("ref"), formula.get("si")
    attrs = tuple(sorted((key, value) for key, value in formula.attrib.items() if key not in {"t", "ref", "si"}))
    if (len(kind) > 32 or len(ref or "") > 255 or len(index or "") > 32 or len(attrs) > 20
            or any(len(key) > 64 or len(value) > 255 for key, value in attrs)):
        raise ValueError("Атрибуты формулы Excel слишком длинные для сравнения.")
    cache = (source_type, raw, literal) if raw is not None else None
    return ComparisonCell(source_type, None, None, (formula.text or "", kind, ref, index, attrs), cache, number_format)


def table(rows):
    if not rows: return []
    headers = {key: cell['value'] for key, cell in rows[0][1].items() if cell['value']}
    if len(set(headers.values())) != len(headers): raise ValueError('Повторяющиеся заголовки колонок')
    result = []
    for number, cells in rows[1:]:
        if any(cell['formula'] for cell in cells.values()): raise ValueError(f'Строка {number}: замените формулы подтверждёнными значениями')
        values = {header: cells.get(key, {}).get('value', '') for key, header in headers.items()}
        if any(values.values()): result.append((number, values))
    return result


def write_workbook(sheets):
    buffer = BytesIO()
    with ZipFile(buffer, 'w', ZIP_DEFLATED) as archive:
        types = ET.Element('Types', xmlns='http://schemas.openxmlformats.org/package/2006/content-types')
        ET.SubElement(types, 'Default', Extension='rels', ContentType='application/vnd.openxmlformats-package.relationships+xml')
        ET.SubElement(types, 'Default', Extension='xml', ContentType='application/xml')
        ET.SubElement(types, 'Override', PartName='/xl/workbook.xml', ContentType='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml')
        # Declare namespaces on these documents, independently of ElementTree's
        # process-wide prefix registry (also used by other XLSX libraries).
        workbook = ET.Element('workbook', {'xmlns': NS, 'xmlns:r': REL})
        sheet_nodes = ET.SubElement(workbook, 'sheets')
        links = ET.Element('Relationships', xmlns='http://schemas.openxmlformats.org/package/2006/relationships')
        for index, (name, rows) in enumerate(sheets.items(), 1):
            ET.SubElement(types, 'Override', PartName=f'/xl/worksheets/sheet{index}.xml', ContentType='application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml')
            ET.SubElement(sheet_nodes, 'sheet', {'name': name, 'sheetId': str(index), 'r:id': f'rId{index}'})
            ET.SubElement(links, 'Relationship', Id=f'rId{index}', Type=REL+'/worksheet', Target=f'worksheets/sheet{index}.xml')
            sheet = ET.Element('worksheet', xmlns=NS); content = ET.SubElement(sheet, 'sheetData')
            for number, values in enumerate(rows, 1):
                row = ET.SubElement(content, 'row', r=str(number))
                for col, value in enumerate(values, 1):
                    cell = ET.SubElement(row, 'c', r=f'{column(col)}{number}', t='inlineStr')
                    text = ET.SubElement(ET.SubElement(cell, 'is'), 't')
                    text.text = '' if value is None else str(value)
            archive.writestr(f'xl/worksheets/sheet{index}.xml', ET.tostring(sheet, encoding='utf-8', xml_declaration=True))
        archive.writestr('xl/workbook.xml', ET.tostring(workbook, encoding='utf-8', xml_declaration=True))
        archive.writestr('xl/_rels/workbook.xml.rels', ET.tostring(links, encoding='utf-8', xml_declaration=True))
        archive.writestr('[Content_Types].xml', ET.tostring(types, encoding='utf-8', xml_declaration=True))
        archive.writestr('_rels/.rels', f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="{REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
    return buffer.getvalue()
