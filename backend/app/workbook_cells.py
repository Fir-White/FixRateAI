"""Read and update ordinary XLSX cells without rebuilding the workbook."""

import json
import re
from io import BytesIO
from xml.dom.minidom import parseString
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from app.catalog_excel import MAX_FILE, NS, REL, STRING_CELL_TYPES, check_workbook_deadline, column, read_workbook, read_workbook_comparison_cached, xml


CELL = re.compile(r"([A-Z]{1,3})([1-9][0-9]{0,6})")
NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?", re.ASCII)
XML_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def column_index(key):
    result = 0
    for char in key:
        result = result * 26 + ord(char) - 64
    return result


def _literal_value(cell):
    return cell.text if cell.source_type in STRING_CELL_TYPES else cell.raw


def _value_type(cell):
    return "text" if cell.source_type in STRING_CELL_TYPES else cell.source_type


def _cache_key(cache):
    if cache is None:
        return None
    source_type, raw, text = cache
    return source_type, text if source_type == "s" else raw


def _changed_fields(before, after):
    fields = []
    if _literal_value(before) != _literal_value(after):
        fields.append("value")
    typed_by_cache = (before.formula is not None and after.formula is not None
                      and (before.cache is not None or after.cache is not None))
    if not typed_by_cache and _value_type(before) != _value_type(after):
        fields.append("type")
    if before.formula != after.formula:
        fields.append("formula")
    if _cache_key(before.cache) != _cache_key(after.cache):
        fields.append("cache")
    if before.number_format != after.number_format:
        fields.append("number_format")
    return fields


def _diff_items(base, target, base_meta, target_meta, deadline):
    if base_meta["date_system"] != target_meta["date_system"]:
        yield dict(kind="date_system", before=base_meta["date_system"], after=target_meta["date_system"])
    for sheet in sorted(base.keys() | target.keys()):
        check_workbook_deadline(deadline)
        old_sheet, new_sheet = base_meta["sheets"].get(sheet), target_meta["sheets"].get(sheet)
        if old_sheet != new_sheet:
            yield dict(kind="sheet", sheet=sheet, before=old_sheet, after=new_sheet)
        old_rows, new_rows = dict(base.get(sheet, ())), dict(target.get(sheet, ()))
        for row in sorted(old_rows.keys() | new_rows.keys()):
            check_workbook_deadline(deadline)
            old_cells, new_cells = old_rows.get(row, {}), new_rows.get(row, {})
            for index, col in enumerate(sorted(old_cells.keys() | new_cells.keys(), key=lambda key: (len(key), key))):
                if index % 1024 == 0:
                    check_workbook_deadline(deadline)
                old = old_cells[col]["comparison"] if col in old_cells else None
                new = new_cells[col]["comparison"] if col in new_cells else None
                if old == new:
                    continue
                fields = _changed_fields(old, new) if old is not None and new is not None else []
                if old is not None and new is not None and not fields:
                    continue
                yield dict(kind="cell", sheet=sheet, row=row, column=col,
                           sheet_state_before=old_sheet["state"] if old_sheet else None,
                           sheet_state_after=new_sheet["state"] if new_sheet else None,
                           change="added" if old is None else "removed" if new is None else "modified",
                           fields=fields, before=old, after=new)


def _diff_preview(value):
    return None if value is None else dict(text=value[:256], truncated=len(value) > 256)


def _diff_cell_payload(cell):
    if cell is None:
        return None
    formula = cache = number_format = None
    if cell.formula is not None:
        text, kind, ref, index, attrs = cell.formula
        formula = dict(text=_diff_preview(text), type=kind, ref=ref, si=index, attributes=dict(attrs))
    if cell.cache is not None:
        source_type, raw, text = cell.cache
        cache = dict(source_type=source_type, raw=_diff_preview(raw), text=_diff_preview(text))
    if cell.number_format is not None:
        kind, value = cell.number_format
        number_format = dict(kind=kind, value=_diff_preview(value))
    return dict(source_type=cell.source_type, text=_diff_preview(cell.text), raw=_diff_preview(cell.raw),
                formula=formula, cache=cache, number_format=number_format)


def workbook_diff_page(base, target, *, same_bytes, offset, limit, summary_only, deadline, parsed_target=None, scope=None):
    check_workbook_deadline(deadline)
    result = dict(offset=offset, limit=limit, total=0, items=[], next_offset=None)
    if same_bytes:
        return result
    if parsed_target is not None:
        before, base_meta = read_workbook_comparison_cached(base, scope=scope, deadline=deadline)
        after, target_meta = parsed_target
    else:
        before, base_meta = read_workbook_comparison_cached(base, scope=scope, deadline=deadline)
        after, target_meta = read_workbook_comparison_cached(target, scope=scope, deadline=deadline)
    # Reserve room for response metadata and JSON delimiters on top of the items.
    remaining = 256 * 1024 - 1024
    page_full = summary_only
    for index, item in enumerate(_diff_items(before, after, base_meta, target_meta, deadline)):
        result["total"] = index + 1
        if page_full or index < offset:
            continue
        if item["kind"] == "cell":
            item["before"] = _diff_cell_payload(item["before"])
            item["after"] = _diff_cell_payload(item["after"])
        size = len(json.dumps(item, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) + 1
        if size > remaining:
            page_full = True
            continue
        result["items"].append(item)
        remaining -= size
        page_full = len(result["items"]) >= limit
    check_workbook_deadline(deadline)
    end = offset + len(result["items"])
    if not summary_only and end < result["total"]:
        result["next_offset"] = end
    return result


def sheet_parts(package):
    book = xml(package.read("xl/workbook.xml"))
    links = {node.get("Id"): node.get("Target") for node in xml(package.read("xl/_rels/workbook.xml.rels"))}
    result = {}
    for sheet in book.findall(f"{{{NS}}}sheets/{{{NS}}}sheet"):
        target = links[sheet.get(f"{{{REL}}}id")]
        result[sheet.get("name")] = target[1:] if target.startswith("/") else "xl/" + target
    return result


def _coordinates(address):
    col, row = CELL.fullmatch(address).groups()
    return column_index(col), int(row)


def _range(reference):
    first, _, last = reference.partition(":")
    return (*_coordinates(first), *_coordinates(last or first))


def protected_ranges(worksheet):
    for node in worksheet.findall(f"{{{NS}}}mergeCells/{{{NS}}}mergeCell"):
        yield _range(node.get("ref")), True
    for node in worksheet.findall(f"{{{NS}}}sheetData/{{{NS}}}row/{{{NS}}}c/{{{NS}}}f"):
        if node.get("ref"):
            yield _range(node.get("ref")), False


class ProtectionIndex:
    """Answer per-row protection/merge queries once instead of rescanning all spans per cell."""
    def __init__(self, spans, rows=()):
        self.spans = spans
        self.full = any(left <= 1 and top <= 1 and right >= 16384 and bottom >= 1048576
                        and not allow_first for (left, top, right, bottom), allow_first in spans)
        self._by_row = {}
        if self.full:
            return
        ordered = sorted(set(rows))
        sorted_spans = sorted(spans, key=lambda item: (item[0][1], item[0][0]))
        active, index = [], 0
        for row in ordered:
            while index < len(sorted_spans) and sorted_spans[index][0][1] <= row:
                active.append(sorted_spans[index])
                index += 1
            active = [item for item in active if item[0][3] >= row]
            self._by_row[row] = active

    def _active(self, row):
        if row in self._by_row:
            return self._by_row[row]
        return [item for item in self.spans if item[0][1] <= row <= item[0][3]]

    def is_protected(self, col, row):
        if self.full:
            return True
        index = column_index(col) if isinstance(col, str) else int(col)
        for (left, top, right, bottom), allow_first in self._active(row):
            if left <= index <= right and top <= row <= bottom and (not allow_first or (index, row) != (left, top)):
                return True
        return False

    def covers_row(self, row):
        if self.full:
            return True
        return any(top <= row <= bottom for (_, top, _, bottom), _ in self._active(row))


def cell_is_protected(col, row, spans):
    index = column_index(col)
    for (left, top, right, bottom), allow_first in spans:
        if left <= index <= right and top <= row <= bottom and (not allow_first or (index, row) != (left, top)):
            return True
    return False


def read_sheet(content, sheets, title):
    rows = sheets[title]
    with ZipFile(BytesIO(content)) as package:
        worksheet = xml(package.read(sheet_parts(package)[title]))
    return rows, sheet_protection(worksheet)


def sheet_protection(worksheet):
    spans = list(protected_ranges(worksheet))
    if worksheet.find(f"{{{NS}}}sheetProtection") is not None:
        spans.append(((1, 1, 16384, 1048576), False))
    return spans


def _children(node, name):
    return [child for child in node.childNodes if child.namespaceURI == NS and child.localName == name]


def _element(document, name):
    prefix = document.documentElement.prefix
    return document.createElementNS(NS, f"{prefix}:{name}" if prefix else name)


def _sheet_title(title):
    if not title or len(title) > 31 or re.search(r"[\\/*?:\[\]]", title) or XML_CONTROL.search(title) or title.strip("' ").strip() != title:
        raise ValueError("Название листа должно содержать от 1 до 31 символа без служебных знаков Excel.")


def simple_sheet_actions(package, title, parts, worksheet=None):
    """Limit structural changes to standalone worksheets with no references to update."""
    fixed = {"xl/workbook.xml", "xl/_rels/workbook.xml.rels", "[Content_Types].xml", "_rels/.rels",
             "xl/styles.xml", "xl/theme/theme1.xml", "xl/sharedStrings.xml"}
    if title not in parts or set(package.namelist()) - fixed - set(parts.values()):
        return False
    root = xml(package.read("xl/workbook.xml"))
    if any(node.tag not in {f"{{{NS}}}{name}" for name in ("sheets", "workbookPr", "calcPr")} for node in root):
        return False
    if any(node.get("state", "visible") != "visible" for node in root.findall(f"{{{NS}}}sheets/{{{NS}}}sheet")):
        return False
    safe_nodes = {f"{{{NS}}}{name}" for name in ("sheetData", "dimension", "sheetViews", "sheetFormatPr", "cols", "mergeCells", "pageMargins")}
    for member in parts.values():
        sheet = worksheet if member == parts[title] and worksheet is not None else xml(package.read(member))
        if any(node.tag not in safe_nodes for node in sheet) or sheet.find(f".//{{{NS}}}f") is not None:
            return False
    return True


def change_sheet_structure(content, title, new_title=None):
    result = BytesIO()
    book_xml = "xl/workbook.xml"
    rel_xml = "xl/_rels/workbook.xml.rels"
    types_xml = "[Content_Types].xml"
    with ZipFile(BytesIO(content)) as source:
        parts = sheet_parts(source)
        if not simple_sheet_actions(source, title, parts) or (new_title is None and len(parts) < 2):
            raise ValueError("Структуру этого листа нельзя изменить в редакторе.")
        deleted = None
        if new_title is not None:
            _sheet_title(new_title)
            if new_title.casefold() in {name.casefold() for name in parts if name != title}:
                raise ValueError("Лист с таким названием уже существует.")
            if new_title == title:
                return content
        with parseString(source.read(book_xml)) as document:
            sheets = _children(document.documentElement, "sheets")[0]
            node = next(node for node in _children(sheets, "sheet") if node.getAttribute("name") == title)
            relation = node.getAttributeNS(REL, "id")
            if new_title is None:
                sheets.removeChild(node)
                deleted = parts[title]
            else:
                node.setAttribute("name", new_title)
            replacements = {book_xml: document.toxml(encoding="utf-8")}
        if deleted:
            for name, element, attr, value in ((rel_xml, "Relationship", "Id", relation),
                                                 (types_xml, "Override", "PartName", "/" + deleted)):
                data = source.read(name)
                xml(data)
                with parseString(data) as document:
                    root = document.documentElement
                    for node in root.getElementsByTagNameNS(root.namespaceURI, element):
                        if node.getAttribute(attr) == value:
                            root.removeChild(node)
                    replacements[name] = document.toxml(encoding="utf-8")
        with ZipFile(result, "w", ZIP_DEFLATED) as target:
            for entry in source.namelist():
                if entry != deleted:
                    target.writestr(entry, replacements[entry] if entry in replacements else source.read(entry))
    return result.getvalue()


def add_sheet(content, title):
    _sheet_title(title)
    result = BytesIO()
    with ZipFile(BytesIO(content)) as source:
        parts = sheet_parts(source)
        if title.casefold() in {name.casefold() for name in parts}:
            raise ValueError("Лист с таким названием уже существует.")
        book_xml = "xl/workbook.xml"
        rel_xml = "xl/_rels/workbook.xml.rels"
        types_xml = "[Content_Types].xml"
        workbook = xml(source.read(book_xml))
        protection = workbook.find(f"{{{NS}}}workbookProtection")
        if protection is not None and protection.get("lockStructure") in {"1", "true"}:
            raise ValueError("Структура этой книги защищена.")
        sheet_id = max(int(sheet.get("sheetId")) for sheet in workbook.findall(f"{{{NS}}}sheets/{{{NS}}}sheet")) + 1
        member = f"xl/worksheets/fixrate-{sheet_id}.xml"
        while member in source.namelist():
            sheet_id += 1
            member = f"xl/worksheets/fixrate-{sheet_id}.xml"
        relationships = xml(source.read(rel_xml))
        relation = f"rIdFixRate{sheet_id}"
        ids = {node.get("Id") for node in relationships}
        while relation in ids:
            relation += "x"

        def append_node(data, namespace, name, attributes):
            xml(data)
            with parseString(data) as document:
                prefix = document.documentElement.prefix
                node = document.createElementNS(namespace, f"{prefix}:{name}" if prefix else name)
                for key, value in attributes.items():
                    node.setAttribute(key, value)
                document.documentElement.appendChild(node)
                return document.toxml(encoding="utf-8")

        with parseString(source.read(book_xml)) as document:
            node = _element(document, "sheet")
            node.setAttribute("name", title)
            node.setAttribute("sheetId", str(sheet_id))
            node.setAttribute("xmlns:r", REL)
            node.setAttributeNS(REL, "r:id", relation)
            _children(document.documentElement, "sheets")[0].appendChild(node)
            patched_book = document.toxml(encoding="utf-8")
        replacements = {
            book_xml: patched_book,
            rel_xml: append_node(source.read(rel_xml), relationships.tag.partition("}")[0][1:], "Relationship",
                                 dict(Id=relation, Type=REL+"/worksheet", Target=member.removeprefix("xl/"))),
            types_xml: append_node(source.read(types_xml), "http://schemas.openxmlformats.org/package/2006/content-types", "Override",
                                   dict(PartName="/"+member, ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml")),
        }
        with ZipFile(result, "w", ZIP_DEFLATED) as target:
            for entry in source.namelist():
                target.writestr(entry, replacements[entry] if entry in replacements else source.read(entry))
            target.writestr(member, f'<worksheet xmlns="{NS}"><sheetData/></worksheet>')
    return result.getvalue()


def _set_cell(document, cell, value, as_number):
    for name in ("v", "is"):
        for child in _children(cell, name):
            cell.removeChild(child)
    if as_number and len(value) <= 128 and NUMBER.fullmatch(value):
        if cell.hasAttribute("t"):
            cell.removeAttribute("t")
        target = _element(document, "v")
        cell.insertBefore(target, cell.firstChild)
    else:
        cell.setAttribute("t", "inlineStr")
        inline = _element(document, "is")
        cell.insertBefore(inline, cell.firstChild)
        target = _element(document, "t")
        target.setAttribute("xml:space", "preserve")
        inline.appendChild(target)
    target.appendChild(document.createTextNode(value))


def patch_sheet(content, title, sheet_rows, spans, updates, added, removed=(), *, validate_result=True):
    """Patch one ordered sheet, appending after its last physical row.

    The save service validates the complete XLSX before storing a version and can
    defer validation to that boundary.
    """
    known = dict(sheet_rows)
    next_row = max(known, default=0) + 1
    if next_row + len(added) - 1 > 1048576:
        raise ValueError("На листе больше нет места для новых строк.")
    if (set(updates) | set(removed)) - known.keys():
        raise ValueError("Строка больше не существует в этой версии.")
    for number in removed:
        if any(cell["formula"] for cell in known[number].values()) or any(
                top <= number <= bottom for (_, top, _, bottom), _ in spans):
            raise ValueError(f"Строка {number}: формулы, объединения или защита листа.")
    candidates = dict(updates) | {next_row + i: values for i, values in enumerate(added)}
    changes = {}
    for number, values in candidates.items():
        existing = known.get(number, {})
        edited = {}
        for col, value in values.items():
            old = existing.get(col, {})
            if column_index(col) > 16384 or XML_CONTROL.search(value):
                raise ValueError(f"{col}{number}: недопустимое значение или колонка.")
            if old.get("formula") or cell_is_protected(col, number, spans):
                raise ValueError(f"{col}{number}: формула или защищённая ячейка.")
            # Compare literal strings with whitespace, but keep the serial behind a displayed date.
            key = "text" if old.get("cell_type") in {"s", "inlineStr", "str"} else "value"
            if old.get(key) != value:
                edited[col] = value
        if edited or number >= next_row:
            changes[number] = edited
    result = BytesIO()
    with ZipFile(BytesIO(content)) as source:
        member = sheet_parts(source)[title]
        with parseString(source.read(member)) as document:
            root = document.documentElement
            containers = _children(root, "sheetData")
            if not containers:
                raise ValueError("Лист не содержит таблицу данных Excel.")
            sheet_data = containers[0]
            by_number = {int(row.getAttribute("r")): row for row in _children(sheet_data, "row")}
            for number in removed:
                sheet_data.removeChild(by_number[number])
            for number, values in sorted(changes.items()):
                row = by_number.get(number)
                if row is None:
                    row = _element(document, "row")
                    row.setAttribute("r", str(number))
                    sheet_data.appendChild(row)
                by_column = {CELL.fullmatch(cell.getAttribute("r"))[1]: cell for cell in _children(row, "c")}
                if row.hasAttribute("spans"):
                    row.removeAttribute("spans")
                for col, value in values.items():
                    cell = by_column.get(col)
                    if cell is None:
                        cell = _element(document, "c")
                        cell.setAttribute("r", f"{col}{number}")
                        following = next((item for key, item in by_column.items()
                                          if column_index(key) > column_index(col)), None)
                        row.insertBefore(cell, following or next(iter(_children(row, "extLst")), None))
                        by_column = dict(sorted((by_column | {col: cell}).items(), key=lambda pair: column_index(pair[0])))
                    old = known.get(number, {}).get(col, {})
                    is_number = old.get("cell_type") == "n" and old.get("raw_value") == old.get("value")
                    _set_cell(document, cell, value, is_number)
            dimensions = _children(root, "dimension")
            if dimensions and changes:
                left, top, right, bottom = _range(dimensions[0].getAttribute("ref"))
                touched = [(column_index(col), number) for number, values in changes.items() for col in values]
                if touched:
                    cols, rows = zip(*touched)
                    first = f"{column(min(left, *cols))}{min(top, *rows)}"
                    last = f"{column(max(right, *cols))}{max(bottom, *rows)}"
                    dimensions[0].setAttribute("ref", first if first == last else f"{first}:{last}")
            patched = document.toxml(encoding="utf-8") if changes or removed else None
        if patched is not None:
            with ZipFile(result, "w", ZIP_DEFLATED) as target:
                for entry in source.infolist():
                    # A repeat of the same patch must not change the checksum through ZIP timestamps.
                    info = ZipInfo(entry.filename, entry.date_time)
                    if info.is_dir():
                        info.external_attr = (0o40775 << 16) | 0x10
                    target.writestr(info, patched if entry.filename == member else source.read(entry), compress_type=ZIP_DEFLATED)
    data = content if patched is None else result.getvalue()
    if validate_result or not data or len(data) > MAX_FILE:
        read_workbook(data)
    return data
