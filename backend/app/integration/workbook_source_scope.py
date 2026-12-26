"""Resolve the complete explicit row scope, without interpreting dates or norms."""
from hashlib import sha256
import json
from time import monotonic
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import text
from app.catalog_excel import check_workbook_deadline

from app.schemas.workbook_preparation import PreparationManualMapping
from .workbook_preparation_source import inspect_source_links
from .workbook_source_links import _CURRENT, _public_link
from .workbooks import read_version, require_editor


def read_confirmed_source_scope(v, ref, *, deadline=None):
    require_editor(v)
    deadline=deadline if deadline is not None else monotonic()+10
    if not ref["sheet"] or not ref["rows"] or len(ref["rows"]) > 300:
        raise HTTPException(422, "Выберите точный лист и от 1 до 300 строк источника.")
    book_id=UUID(ref["book_id"])
    book=read_version(v,book_id,ref["version"],include_content=True)
    content=bytes(book["content"])
    if book["document_type"] != "maintenance_schedule":
        raise HTTPException(422, "Для нормативного состава выберите график ТО и ППР.")
    if book["sha256"] != ref["source_sha256"] or sha256(content).hexdigest() != ref["source_sha256"]:
        raise HTTPException(409, "SHA выбранной версии источника изменился. Повторите выбор.")
    rows=v.session.execute(text("""SELECT l.* FROM source_workbook_row_links l
        WHERE l.site_id=:site AND l.book_id=:book AND l.version=:version AND l.sheet=:sheet
          AND l.source_row=ANY(CAST(:rows AS int[]))""" + _CURRENT + " ORDER BY l.source_row"),
        dict(site=v.principal.site_id,book=book_id,version=ref["version"],sheet=ref["sheet"],rows=ref["rows"])).mappings().all()
    found={row["source_row"] for row in rows}
    if found != set(ref["rows"]) or len(rows) != len(ref["rows"]):
        missing=sorted(set(ref["rows"])-found)
        raise HTTPException(409, f"Нет однозначной подтверждённой связи для строк: {', '.join(map(str,missing[:20]))}. Проверьте весь выбранный состав.")
    layouts={}
    for row in rows:
        if row["source_sha256"] != ref["source_sha256"]:
            raise HTTPException(409, f"Строка {row['source_row']}: связь относится к другой версии источника.")
        raw=row["provenance"].get("manual")
        key=json.dumps(raw,sort_keys=True)
        if key not in layouts:
            try:
                check_workbook_deadline(deadline)
                manual=PreparationManualMapping.model_validate(raw) if raw is not None else None
                layouts[key]=inspect_source_links(content,sheet=ref["sheet"],manual=manual,deadline=deadline)
                check_workbook_deadline(deadline)
            except ValueError:
                raise HTTPException(422, "Не удалось проверить сохранённую раскладку выбранных строк.") from None
        anchor=(row["header_row"],row["source_row"],row["address"])
        if anchor not in layouts[key]:
            raise HTTPException(409, f"Строка {row['source_row']}: координаты не совпадают с операцией исходного листа.")
    return [_public_link(row) for row in rows]
