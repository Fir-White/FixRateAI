"""Insert blank rows into a worksheet while keeping formulas and ranges valid.

Formulas, merges, filters, validations, hyperlinks and defined names shift with
cells; unsupported sheet structures are rejected instead of being damaged.
"""
from __future__ import annotations

from io import BytesIO
import re
from typing import NamedTuple
from xml.dom.minidom import parseString
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from app.catalog_excel import NS, read_workbook
from app.workbook_cells import read_sheet, sheet_parts

MAX_ROW = 1048576
_CELL_TOKEN = re.compile(r"(\$?[A-Z]{1,3}\$?)([1-9][0-9]{0,6})")
_CELL_ADDRESS = re.compile(r"([A-Z]{1,3})([1-9][0-9]{0,6})")
_ROW_TOKEN = re.compile(r"(\$?)([1-9][0-9]{0,6})")
_SHEET_PREFIX = r"(?:'(?:[^']|'')+'|[^\s'!+\-*/^&()<>=,;{}\"%\[\]:\\?#@]+)!"
_CELL = r"\$?[A-Z]{1,3}\$?[1-9][0-9]{0,6}"
_REFERENCE = re.compile(
    rf"(?P<sheet>{_SHEET_PREFIX})?"
    rf"(?:(?P<rows>\$?[1-9][0-9]{{0,6}}:\$?[1-9][0-9]{{0,6}})"
    rf"|(?P<cells>{_CELL}(?::{_CELL})?)"
    rf"|(?P<columns>\$?[A-Z]{{1,3}}:\$?[A-Z]{{1,3}}))"
)


class RowInsertOutcome(NamedTuple):
    content: bytes
    rows: list
    spans: list
    blocks: list[tuple[int, int]]
    edits: dict
    removed: dict
    inserted: dict


def normalize_blocks(blocks):
    """Return stable sorted (before_row, row_count) blocks, validating limits."""
    ordered = []
    for before, count in blocks:
        if not 1 <= int(before) <= MAX_ROW or int(count) < 1:
            raise ValueError("Недопустимая позиция вставки строк.")
        ordered.append((int(before), int(count)))
    if not ordered:
        raise ValueError("Не указаны вставляемые строки.")
    ordered.sort(key=lambda item: item[0])
    return ordered


def _offset(row, blocks):
    return sum(count for before, count in blocks if before <= row)


def shifted_row(row, blocks):
    """Return the row number after inserting all blocks."""
    return int(row) + _offset(int(row), blocks)


def _block_starts(blocks):
    starts, running = [], 0
    for before, count in blocks:
        starts.append(before + running)
        running += count
    return starts

def _children(node, name):
    return [child for child in node.childNodes if child.namespaceURI == NS and child.localName == name]


def _element(document, name):
    prefix = document.documentElement.prefix
    return document.createElementNS(NS, f"{prefix}:{name}" if prefix else name)


def _shift_cell(token, blocks):
    match = _CELL_TOKEN.fullmatch(token)
    if not match:
        return token
    row = int(match.group(2))
    return f"{match.group(1)}{row + _offset(row, blocks)}"


def _shift_cell_range(reference, blocks):
    return ":".join(_shift_cell(part, blocks) for part in reference.split(":"))


def _shift_row_range(token, blocks):
    def replace(match):
        return match.group(1) + str(int(match.group(2)) + _offset(int(match.group(2)), blocks))
    return _ROW_TOKEN.sub(replace, token)


def _shift_reference(match, blocks):
    cells = match.group("cells")
    if cells:
        return _shift_cell_range(cells, blocks)
    rows = match.group("rows")
    if rows:
        return ":".join(_shift_row_range(part, blocks) for part in rows.split(":"))
    return match.group("columns")


def _same_sheet(left, right):
    return bool(left and right) and left.casefold() == right.casefold()


def _unquote_sheet(name):
    name = name.strip()
    if len(name) >= 2 and name[0] == "'" and name[-1] == "'":
        return name[1:-1].replace("''", "'")
    return name


def _boundary_before(char):
    return not (char.isalnum() or char in "_.$']:[")


def _boundary_after(formula, index):
    return index >= len(formula) or not (formula[index].isalnum() or formula[index] in '_."$')


def _shift_formula(formula, blocks, current_sheet, edited_sheet):
    output = []
    index = 0
    while index < len(formula):
        char = formula[index]
        if char == '"':
            end = index + 1
            while end < len(formula):
                if formula[end] == '"':
                    if end + 1 < len(formula) and formula[end + 1] == '"':
                        end += 2
                        continue
                    end += 1
                    break
                end += 1
            output.append(formula[index:end])
            index = end
            continue
        match = _REFERENCE.match(formula, index)
        if (match and (index == 0 or _boundary_before(formula[index - 1]))
                and _boundary_after(formula, match.end())):
            prefix = match.group("sheet")
            target = _unquote_sheet(prefix[:-1]) if prefix else current_sheet
            if _same_sheet(target, edited_sheet):
                output.append((prefix or "") + _shift_reference(match, blocks))
            else:
                output.append(match.group(0))
            index = match.end()
            continue
        output.append(char)
        index += 1
    return "".join(output)


def _text_node(node):
    return next((child for child in node.childNodes if child.nodeType == child.TEXT_NODE), None)


def _shift_text(node, blocks, current_sheet, edited_sheet):
    text = _text_node(node)
    if text is None:
        return False
    before = text.data
    after = _shift_formula(before, blocks, current_sheet, edited_sheet)
    if after == before:
        return False
    text.data = after
    return True


def _rewrite_formulas(root, blocks, current_sheet, edited_sheet):
    changed = False
    for formula in list(root.getElementsByTagNameNS(NS, "f")):
        changed = _shift_text(formula, blocks, current_sheet, edited_sheet) or changed
        if formula.hasAttribute("ref") and _same_sheet(current_sheet, edited_sheet):
            before = formula.getAttribute("ref")
            after = _shift_cell_range(before, blocks)
            if after != before:
                formula.setAttribute("ref", after)
                changed = True
    for tag in ("formula", "formula1", "formula2"):
        for node in list(root.getElementsByTagNameNS(NS, tag)):
            changed = _shift_text(node, blocks, current_sheet, edited_sheet) or changed
    return changed


def _shift_attribute(root, tag, attribute, shift):
    for node in root.getElementsByTagNameNS(NS, tag):
        if node.hasAttribute(attribute):
            before = node.getAttribute(attribute)
            after = shift(before)
            if after != before:
                node.setAttribute(attribute, after)


def _shift_sqref(value, blocks):
    return " ".join(_shift_cell_range(part, blocks) for part in value.split())


def _shift_row_breaks(root, blocks):
    for container in root.getElementsByTagNameNS(NS, "rowBreaks"):
        for node in _children(container, "brk"):
            try:
                number = int(node.getAttribute("id"))
            except ValueError:
                continue
            if number >= 1:
                shifted = number + _offset(number, blocks)
                if shifted <= MAX_ROW:
                    node.setAttribute("id", str(shifted))


def _check_spans(root, blocks):
    for tag, message in (("mergeCell", "Нельзя вставить строку внутрь объединённых ячеек."),
                         ("f", "Нельзя вставить строку внутрь формулы массива или общей формулы.")):
        for node in root.getElementsByTagNameNS(NS, tag):
            reference = node.getAttribute("ref")
            if not reference:
                continue
            first, _, last = reference.partition(":")
            head, tail = _CELL_ADDRESS.fullmatch(first), _CELL_ADDRESS.fullmatch(last or first)
            if not head or not tail:
                if tag == "mergeCell":
                    raise ValueError("Повреждён диапазон объединённых ячеек.")
                continue
            top, bottom = int(head.group(2)), int(tail.group(2))
            if any(top < before <= bottom for before, _count in blocks):
                raise ValueError(message)


def _ensure_supported(root):
    if root.getElementsByTagNameNS(NS, "sheetProtection"):
        raise ValueError("Лист защищён: вставка строк недоступна.")
    for tag in ("tableParts", "drawing", "legacyDrawing", "oleObjects", "controls"):
        if root.getElementsByTagNameNS(NS, tag):
            raise ValueError("Вставка строк недоступна: на листе есть таблица или графический объект.")


def _shift_sheet_rows(root, blocks):
    containers = _children(root, "sheetData")
    if not containers:
        raise ValueError("Лист не содержит таблицу данных Excel.")
    sheet_data = containers[0]
    original = _children(sheet_data, "row")
    nodes = []
    used = set()
    for row in original:
        try:
            old = int(row.getAttribute("r"))
        except ValueError:
            raise ValueError("Повреждён номер строки Excel.") from None
        new = old + _offset(old, blocks)
        if new > MAX_ROW:
            raise ValueError("На листе больше нет места для новых строк.")
        row.setAttribute("r", str(new))
        for cell in _children(row, "c"):
            match = _CELL_ADDRESS.fullmatch(cell.getAttribute("r"))
            if not match or int(match.group(2)) != old:
                raise ValueError("Повреждён адрес ячейки Excel.")
            cell.setAttribute("r", f"{match.group(1)}{new}")
        nodes.append((new, row))
        used.add(new)
    document = root.ownerDocument
    for start, (_before, count) in zip(_block_starts(blocks), blocks):
        for step in range(count):
            number = start + step
            if number > MAX_ROW or number in used:
                raise ValueError("На листе больше нет места для новых строк.")
            row = _element(document, "row")
            row.setAttribute("r", str(number))
            nodes.append((number, row))
            used.add(number)
    for row in original:
        sheet_data.removeChild(row)
    for _number, row in sorted(nodes, key=lambda item: item[0]):
        sheet_data.appendChild(row)
    return used


def _update_dimension(root, row_numbers):
    dimensions = root.getElementsByTagNameNS(NS, "dimension")
    if not dimensions or not row_numbers:
        return
    parts = dimensions[0].getAttribute("ref").split(":")
    first = _CELL_ADDRESS.fullmatch(parts[0])
    last = _CELL_ADDRESS.fullmatch(parts[-1])
    if first and last:
        dimensions[0].setAttribute("ref", f"{first.group(1)}{min(row_numbers)}:{last.group(1)}{max(row_numbers)}")


def _sheet_identity(workbook, title):
    for index, node in enumerate(workbook.getElementsByTagNameNS(NS, "sheet")):
        if node.getAttribute("name") == title:
            return index, node.getAttribute("sheetId")
    return -1, None


def _rewrite_defined_names(workbook, blocks, title, index):
    changed = False
    for node in list(workbook.getElementsByTagNameNS(NS, "definedName")):
        current = title if node.getAttribute("localSheetId") == str(index) else None
        changed = _shift_text(node, blocks, current, title) or changed
    return changed



def _rewrite_calc_chain(xml_data, blocks, sheet_id):
    document = parseString(xml_data)
    changed = False
    current_sheet = None
    for node in document.getElementsByTagNameNS(NS, "c"):
        if node.hasAttribute("i"):
            current_sheet = node.getAttribute("i")
        if current_sheet != sheet_id or not node.hasAttribute("r"):
            continue
        match = _CELL_ADDRESS.fullmatch(node.getAttribute("r"))
        if not match:
            continue
        row = int(match.group(2))
        shifted = row + _offset(row, blocks)
        if shifted != row:
            node.setAttribute("r", f"{match.group(1)}{shifted}")
            changed = True
    return document.toxml(encoding="utf-8") if changed else None


def _write_archive(source, replacements):
    result = BytesIO()
    with ZipFile(result, "w", ZIP_DEFLATED) as target:
        for entry in source.infolist():
            info = ZipInfo(entry.filename, entry.date_time)
            if info.is_dir():
                info.external_attr = (0o40775 << 16) | 0x10
            target.writestr(info, replacements.get(entry.filename, source.read(entry)), compress_type=ZIP_DEFLATED)
    return result.getvalue()


def insert_worksheet_rows(content, title, blocks):
    """Return new XLSX bytes with blank rows inserted before the given rows."""
    blocks = normalize_blocks(blocks)
    with ZipFile(BytesIO(content)) as source:
        parts = sheet_parts(source)
        if title not in parts:
            raise ValueError("Лист Excel не найден.")
        edited_member = parts[title]
        edited = parseString(source.read(edited_member))
        _ensure_supported(edited.documentElement)
        _check_spans(edited.documentElement, blocks)
        numbers = _shift_sheet_rows(edited.documentElement, blocks)
        _rewrite_formulas(edited.documentElement, blocks, title, title)
        for tag in ("mergeCell", "autoFilter", "hyperlink", "sortState", "sortCondition"):
            _shift_attribute(edited.documentElement, tag, "ref", lambda value: _shift_cell_range(value, blocks))
        for tag in ("conditionalFormatting", "dataValidation", "ignoredError", "protectedRange"):
            _shift_attribute(edited.documentElement, tag, "sqref", lambda value: _shift_sqref(value, blocks))
        _shift_row_breaks(edited.documentElement, blocks)
        _update_dimension(edited.documentElement, numbers)
        replacements = {edited_member: edited.toxml(encoding="utf-8")}
        for sheet_title, member in parts.items():
            if member == edited_member:
                continue
            sheet = parseString(source.read(member))
            if _rewrite_formulas(sheet.documentElement, blocks, sheet_title, title):
                replacements[member] = sheet.toxml(encoding="utf-8")
        workbook = parseString(source.read("xl/workbook.xml"))
        index, sheet_id = _sheet_identity(workbook.documentElement, title)
        if index < 0:
            raise ValueError("Лист Excel не найден.")
        if _rewrite_defined_names(workbook.documentElement, blocks, title, index):
            replacements["xl/workbook.xml"] = workbook.toxml(encoding="utf-8")
        calc_chain = "xl/calcChain.xml"
        if sheet_id and calc_chain in source.namelist():
            patched_chain = _rewrite_calc_chain(source.read(calc_chain), blocks, sheet_id)
            if patched_chain is not None:
                replacements[calc_chain] = patched_chain
        return _write_archive(source, replacements)


def apply_row_inserts(content, title, rows, spans, operations, edits, removed):
    """Insert blocks, remap existing edits/removals and return new XLSX state."""
    items = sorted(((int(before), list(values)) for before, values in operations), key=lambda item: item[0])
    blocks = normalize_blocks([(before, len(values)) for before, values in items])
    known = {number for number, _cells in rows}
    if (set(edits) | set(removed)) - known:
        raise ValueError("Строка больше не существует в этой версии.")
    updated = insert_worksheet_rows(content, title, blocks)
    sheets = read_workbook(updated, provenance=True)
    new_rows, new_spans = read_sheet(updated, sheets, title)
    mapped_edits = {shifted_row(row, blocks): values for row, values in edits.items()}
    mapped_removed = {shifted_row(row, blocks): token for row, token in removed.items()}
    inserted = {}
    for start, (_before, values_list) in zip(_block_starts(blocks), items):
        for index, values in enumerate(values_list):
            if values:
                inserted[start + index] = values
    return RowInsertOutcome(updated, new_rows, new_spans, blocks, mapped_edits, mapped_removed, inserted)
