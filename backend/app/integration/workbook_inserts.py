"""Helpers that plug middle-row insertion into workbook save orchestration."""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import text

from app.workbook_rows import apply_row_inserts, shifted_row


def plan_row_inserts(command, content, title, rows, spans, *, registered):
    """Shift the worksheet and return (outcome, command with remapped rows)."""
    if not command.inserts:
        return None
    if registered:
        header = rows[0][0] if rows else 1
        if any(item.before_row <= header for item in command.inserts):
            raise HTTPException(422, "Нельзя вставить строку выше заголовка реестра.")
    try:
        outcome = apply_row_inserts(
            content, title, rows, spans,
            [(item.before_row, item.values) for item in command.inserts],
            {item.row: item.values for item in command.edits},
            command.removed,
        )
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    overlap = set(outcome.edits) & set(outcome.inserted)
    if overlap:
        raise HTTPException(422, f"Строка {min(overlap)}: нельзя вставить строку и изменить её как существующую.")
    edits = [event.model_copy(update={"row": shifted_row(event.row, outcome.blocks)})
             for event in command.edits]
    mapped = command.model_copy(update={"edits": edits, "removed": outcome.removed})
    return outcome, mapped


def copy_workbook_links(v, book, base, version, edited_sheet, blocks):
    """Copy base-version registry links, shifting rows of the edited sheet."""
    params = dict(site=v.principal.site_id, book=book, base=base, version=version)
    if not blocks:
        v.session.execute(text("""
            INSERT INTO source_workbook_equipment(site_id,book_id,version,sheet_name,row_number,equipment_id)
            SELECT site_id,book_id,:version,sheet_name,row_number,equipment_id FROM source_workbook_equipment
            WHERE site_id=:site AND book_id=:book AND version=:base
        """), params)
        return
    v.session.execute(text("""
        INSERT INTO source_workbook_equipment(site_id,book_id,version,sheet_name,row_number,equipment_id)
        SELECT site_id,book_id,:version,sheet_name,row_number,equipment_id FROM source_workbook_equipment
        WHERE site_id=:site AND book_id=:book AND version=:base AND sheet_name<>:sheet
    """), params | {"sheet": edited_sheet})
    rows = v.session.execute(text("""
        SELECT row_number,equipment_id FROM source_workbook_equipment
        WHERE site_id=:site AND book_id=:book AND version=:base AND sheet_name=:sheet
    """), params | {"sheet": edited_sheet}).mappings().all()
    if rows:
        v.session.execute(text("""
            INSERT INTO source_workbook_equipment(site_id,book_id,version,sheet_name,row_number,equipment_id)
            VALUES (:site,:book,:version,:sheet,:row,:equipment)
            ON CONFLICT (site_id,book_id,version,sheet_name,row_number)
            DO UPDATE SET equipment_id=EXCLUDED.equipment_id
        """), [dict(site=v.principal.site_id, book=book, version=version, sheet=edited_sheet,
                    row=shifted_row(item["row_number"], blocks), equipment=item["equipment_id"]) for item in rows])
