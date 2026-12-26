from io import BytesIO
from pathlib import PureWindowsPath
from xml.etree.ElementTree import ParseError
from xml.etree.ElementTree import tostring
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile

from app.catalog_excel import MAX_FILE, REL, check_workbook_deadline, read_workbook, xml


XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
CONNECTIONS = "xl/connections.xml"


def workbook_filename(filename: str) -> str:
    name = "".join(char for char in PureWindowsPath(filename).name if ord(char) >= 32 and ord(char) != 127)
    stem, extension = PureWindowsPath(name).stem, PureWindowsPath(name).suffix
    if extension.lower() == ".xls":
        raise ValueError("Откройте книгу в Excel и сохраните её в формате XLSX.")
    if extension.lower() == ".xlsm":
        raise ValueError("Загрузите копию книги в формате XLSX без макросов.")
    if extension.lower() != ".xlsx" or not stem:
        raise ValueError("Загрузите книгу в формате .xlsx.")
    return stem[:251] + ".xlsx"


def validate_xlsx(content: bytes, *, comparison=None, deadline=None, provenance=False, datetime_cells=False) -> dict:
    if not content or len(content) > MAX_FILE:
        raise ValueError("Размер книги должен быть от 1 байта до 5 МиБ.")
    if content.startswith(bytes.fromhex("D0CF11E0A1B11AE1")):
        raise ValueError("Сохраните незашифрованную копию книги в формате XLSX и загрузите её.")
    sheets = read_workbook(content, comparison=comparison, deadline=deadline,
                           provenance=provenance, datetime_cells=datetime_cells)
    if not sheets:
        raise ValueError("В книге Excel нет листов.")
    try:
        with ZipFile(BytesIO(content)) as package:
            names = set(package.namelist())
            types = xml(package.read("[Content_Types].xml"))
            ns = "{http://schemas.openxmlformats.org/package/2006/content-types}"
            overrides = [part.get("ContentType") for part in types.findall(ns+"Override")
                         if part.get("PartName", "").lower() == "/xl/workbook.xml"]
            defaults = [part.get("ContentType") for part in types.findall(ns+"Default")
                        if part.get("Extension", "").lower() == "xml"]
            if (overrides or defaults) != [XLSX_MIME+".main+xml"] or any(
                    marker in part.get("ContentType", "").lower()
                    for part in types for marker in ("macroenabled", "macrosheet", "vbaproject")):
                raise ValueError("Книга не является XLSX без макросов.")
            root = xml(package.read("_rels/.rels"))
            if not any(element.get("Type") == REL + "/officeDocument" and
                       element.get("Target") in ("xl/workbook.xml", "/xl/workbook.xml") for element in root):
                raise ValueError("В архиве не найдена основная книга XLSX.")
            for member in package.namelist():
                if deadline is not None:
                    check_workbook_deadline(deadline)
                lowered = member.lower()
                if (lowered.startswith(("xl/externallinks/", "xl/querytables/", "xl/embeddings/", "xl/model/"))
                        or lowered == CONNECTIONS and member != CONNECTIONS):
                    raise ValueError("Внешние подключения и встроенные объекты в Excel не поддерживаются.")
                if CONNECTIONS in names and lowered.startswith("xl/pivotcache/"):
                    raise ValueError("Книга содержит сводные таблицы с потенциальной зависимостью от внешних данных.")
                if lowered.endswith(".rels"):
                    identifiers = set()
                    for element in xml(package.read(member)):
                        identity = element.get("Id")
                        if not identity or identity in identifiers:
                            raise ValueError("Неоднозначный идентификатор связи Excel")
                        identifiers.add(identity)
                        if element.get("TargetMode", "").lower() == "external":
                            raise ValueError("Внешние ссылки в книге Excel не поддерживаются.")
                        if element.get("Type") == f"{REL}/connections" and (
                                member != "xl/_rels/workbook.xml.rels"
                                or element.get("Target") not in {"connections.xml", "/"+CONNECTIONS}
                                or CONNECTIONS not in names):
                            raise ValueError("Не удалось безопасно отключить подключения к данным.")
    except (BadZipFile, ParseError, KeyError, OSError, RuntimeError) as error:
        raise ValueError("Не удалось проверить структуру книги Excel.") from error
    if deadline is not None:
        check_workbook_deadline(deadline)
    return sheets


def has_connections(content: bytes) -> bool:
    with ZipFile(BytesIO(content)) as package:
        return CONNECTIONS in package.namelist()


def editor_workbook(content: bytes) -> bytes:
    """Remove standalone workbook data connections from the editor copy only."""
    with ZipFile(BytesIO(content)) as source:
        if CONNECTIONS not in source.namelist():
            return content
        result = BytesIO()
        with ZipFile(result, "w", ZIP_DEFLATED) as target:
            for name in source.namelist():
                if name == CONNECTIONS:
                    continue
                data = source.read(name)
                if name in ("[Content_Types].xml", "xl/_rels/workbook.xml.rels"):
                    tree = xml(data)
                    for node in list(tree):
                        if node.get("PartName") == "/" + CONNECTIONS or node.get("Type") == f"{REL}/connections":
                            tree.remove(node)
                    data = tostring(tree, encoding="utf-8", xml_declaration=True)
                target.writestr(name, data)
    return result.getvalue()
