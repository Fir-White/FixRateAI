"""Evidence-backed registry row checks extracted from the document worker."""
from __future__ import annotations

from app.workbook_cells import CELL


def _registry_columns(document, title, sheet):
    from .workbook_grid import FIELDS, REQUIRED

    if sheet.state != "visible" or sheet.rows.get(1, {}).get("hidden") or sheet.merges:
        return {}
    found = {}
    for address, cell in sheet.cells.items():
        match = CELL.fullmatch(address)
        # Origin-bearing tables must pass the full verified-row path, never the legacy matcher.
        if cell.text == "Происхождение" or (match and match[2] != "1" and cell.text in REQUIRED):
            return {}
        if not match or match[2] != "1" or cell.text not in REQUIRED | {"ID здания", "Серийный номер", "Система"}:
            continue
        field = FIELDS[cell.text]
        if field in found:
            return {}
        try:
            document.evidence(title, address, cell.text, 0, len(cell.text))
        except ValueError:
            return {}
        found[field] = match[1]
    return found if all(FIELDS[label] in found for label in REQUIRED) else {}


def _registry_basis(document, title, sheet, columns, address, target):
    from app.workbook_cells import column_index

    col, row = CELL.fullmatch(address).groups()
    if (col != columns.get("asset_code") or row == "1" or sheet.rows.get(int(row), {}).get("hidden")
            or any(first <= column_index(c) <= last for first, last, hidden, _ in sheet.columns if hidden
                   for c in columns.values())):
        return None
    values = {}
    for field, c in columns.items():
        cell = sheet.cells.get(c + row)
        if field == "serial_number" and (not cell or not cell.text):
            continue
        if not cell or not cell.text:
            return None
        document.evidence(title, c + row, cell.text, 0, len(cell.text))
        values[field] = cell.text
    if "site_id" in values and values["site_id"] != str(target["site_id"]):
        return {"foreign_site": True}
    if any(value != target[field] for field, value in values.items()
           if field != "site_id" and (field != "serial_number" or target[field])):
        return {"conflict": True}
    return {"row": int(row), "columns": columns, "equipment_id": str(target["equipment_id"]), "revision": target["revision"]}
