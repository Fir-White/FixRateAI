"""Round-trip an explicitly linked instruction through one immutable XLSX version."""
from hashlib import sha256
import json
import re
from uuid import UUID

from fastapi import Depends, HTTPException, Path, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from app.catalog_excel import read_workbook, write_workbook
from app.schemas.technical_instructions import InstructionData, InstructionDetails, InstructionRevision
from app.workbooks import XLSX_MIME
from .management import _edit
from .technical_instructions import REVISION, _lock_document, _params, _persist, _read
from .workbooks import BASE, CACHE, lock_book, read_version, require_editor

SHEET = "Правка инструкции"
HEADERS = ("Операция UUID", "Инструкция UUID", "Ревизия", "Название", "Текст", "Версия операции")
CHANGES = BASE + "/{book_id}/versions/{version}/instruction-changes"
MAX_TEXT = 30_000
CONFLICT = "Данные изменились. Скачайте свежую редакцию и подготовьте новый предпросмотр."


class Preview(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    reason: str = Field(min_length=1, max_length=1_000)


class Apply(Preview):
    preview_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    request_id: UUID


def _digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def _operation(v, operation_id, *, lock=False):
    params = _params(v, operation=operation_id)
    row = v.session.execute(text("""
        SELECT code,title,description,system_id,maintenance_type_id,metadata_revision
        FROM operation_templates WHERE site_id=:site AND operation_template_id=:operation AND is_active
    """ + (" FOR SHARE" if lock else "")), params).mappings().first()
    if row is None:
        raise HTTPException(409, "Операция недоступна. Проверьте привязку инструкции.")
    version = v.session.scalar(text("""
        SELECT max(rule_version) FROM maintenance_rules WHERE site_id=:site AND operation_template_id=:operation
    """), params)
    return _digest([dict(row), version])


def _content(row):
    return "\n\n".join(
        (f"## {part['section']}\n\n" if part["section"] and
         (i == 0 or part["section"] != row["parts"][i - 1]["section"]) else "") + part["text"]
        for i, part in enumerate(row["parts"])
    )


def _parse(book):
    try:
        rows = read_workbook(bytes(book["content"])).get(SHEET)
    except ValueError:
        rows = None
    if not rows or rows[0][0] != 1:
        raise HTTPException(422, "Нужен лист «Правка инструкции» из выгрузки FixRate.")
    columns = ("A", "B", "C", "D", "E", "F")
    header = rows[0][1]
    if tuple(header.get(c, {}).get("value") for c in columns) != HEADERS or any(c["formula"] for c in header.values()):
        raise HTTPException(422, "Не меняйте заголовки листа «Правка инструкции».")
    entries = [(number, cells) for number, cells in rows[1:]
               if any(cell["value"] or cell["formula"] for cell in cells.values())]
    if len(entries) != 1:
        raise HTTPException(422, "Поддерживается ровно одна строка правки. Пустой лист ничего не удаляет.")
    number, cells = entries[0]
    if any(cell["formula"] or key not in columns and cell["value"] for key, cell in cells.items()):
        raise HTTPException(422, "Не используйте формулы или дополнительные колонки в строке правки.")
    try:
        operation, document, revision, title, content, token = (cells[c]["value"] for c in columns)
        if (not re.fullmatch(r"[1-9][0-9]{0,9}", revision) or int(revision) > 2_147_483_647 or
                not 1 <= len(title) <= 240 or not 1 <= len(content) <= MAX_TEXT or
                not re.fullmatch(r"[0-9a-f]{64}", token)):
            raise ValueError
        return dict(operation_id=UUID(operation), document_id=UUID(document), expected_revision=int(revision),
                    title=title, content=content, operation_token=token, row_number=number)
    except (KeyError, ValueError):
        raise HTTPException(422, "Проверьте UUID, редакцию, версию операции, название и текст (до 30 000 символов).") from None


def _book(v, book_id, version):
    book = read_version(v, book_id, version, include_content=True)
    row = _parse(book)
    provenance = {key: str(book[key]) if key == "book_id" else book[key] for key in ("book_id", "version", "sha256")}
    return row, dict(provenance, sheet=SHEET, row_number=row["row_number"])


def _preview(v, imported, source, reason, *, lock=False):
    document, expected, operation = (imported[k] for k in ("document_id", "expected_revision", "operation_id"))
    current = (_lock_document(v, document) if lock else v.session.scalar(text("""
        SELECT max(revision) FROM technical_instruction_revisions WHERE site_id=:site AND document_id=:document
    """), _params(v, document)))
    if current is None:
        raise HTTPException(404, "Инструкция не найдена.")
    if current != expected:
        raise HTTPException(409, CONFLICT)
    row = _read(v, document, expected)
    if operation not in row["operation_ids"] or row["status"] == "archived":
        raise HTTPException(409, CONFLICT)
    if imported["operation_token"] != _operation(v, operation, lock=lock):
        raise HTTPException(409, CONFLICT)
    previous_text = _content(row)
    if len(previous_text) > MAX_TEXT:
        raise HTTPException(422, "Текст не помещается в ячейку XLSX. Отредактируйте его в FixRate.")
    changes = {name: {"before": before, "after": imported[name]}
               for name, before in (("title", row["title"]), ("content", previous_text)) if before != imported[name]}
    if not changes:
        raise HTTPException(422, "В книге нет изменений инструкции.")
    digest = _digest([v.principal.site_id, v.principal.user_id, source, operation, document, expected,
                      row["status"], imported["operation_token"], reason, changes])
    return row, dict(document_id=document, operation_id=operation, equipment_id=row["equipment_id"],
                     expected_revision=expected, title=row["title"], changes=changes, preview_digest=digest, source=source)


def register_routes(app, views):
    @app.get(REVISION + "/xlsx", response_class=Response,
             responses={200: {"content": {XLSX_MIME: {"schema": {"type": "string", "format": "binary"}}}}})
    def export_instruction(document_id: UUID, operation_id: UUID, revision: int = Path(ge=1, le=2_147_483_647),
                           v=Depends(views)):
        require_editor(v)
        row = _read(v, document_id, revision)
        if operation_id not in row["operation_ids"]:
            raise HTTPException(404, "Инструкция не связана с операцией.")
        content = _content(row)
        if len(content) > MAX_TEXT:
            raise HTTPException(422, "Текст не помещается в ячейку XLSX. Отредактируйте его в FixRate.")
        token = _operation(v, operation_id)
        data = write_workbook({SHEET: [HEADERS, (operation_id, document_id, revision, row["title"], content, token)]})
        return Response(data, media_type=XLSX_MIME, headers={
            **CACHE, "X-Content-Type-Options": "nosniff",
            "Content-Disposition": f'attachment; filename="instruction-{document_id}-r{revision}.xlsx"',
        })

    @app.post(CHANGES + "/preview")
    def preview(book_id: UUID, command: Preview, response: Response, version: int = Path(ge=1, le=2_147_483_647),
                v=Depends(views)):
        require_editor(v)
        row, source = _book(v, book_id, version)
        latest = v.session.scalar(text("""
            SELECT max(version) FROM source_workbook_versions WHERE site_id=:site AND book_id=:book
        """), _params(v, book=book_id))
        if version != latest:
            raise HTTPException(409, "Откройте последнюю сохранённую версию книги.")
        response.headers.update(CACHE)
        return _preview(v, row, source, command.reason)[1]

    @app.post(CHANGES + "/apply", response_model=InstructionDetails)
    def apply(book_id: UUID, command: Apply, response: Response, version: int = Path(ge=1, le=2_147_483_647),
              v=Depends(views)):
        require_editor(v)
        row, source = _book(v, book_id, version)
        document = row["document_id"]
        request_hash = _digest(["instruction-xlsx", v.principal.user_id, source, command.model_dump(mode="json")])
        response.headers.update(CACHE)
        with _edit(v, roles=("chief_engineer",), exact_roles=True, permission="edit_source_workbook"):
            latest = lock_book(v, book_id)
            _lock_document(v, document)
            saved = v.session.execute(text("""
                SELECT revision,request_hash FROM technical_instruction_revisions
                WHERE site_id=:site AND document_id=:document AND request_id=:request
            """), _params(v, document, request=command.request_id)).mappings().first()
            if saved:
                if saved["request_hash"] != request_hash:
                    raise HTTPException(409, "Ключ запроса уже использован с другими данными.")
                return _read(v, document, saved["revision"])
            if latest != version:
                raise HTTPException(409, "Откройте последнюю сохранённую версию книги.")
            current, checked = _preview(v, row, source, command.reason, lock=True)
            if command.preview_digest != checked["preview_digest"]:
                raise HTTPException(409, CONFLICT)
            metadata = {key: current[key] for key in InstructionData.model_fields.keys() - {"request_id", "title"}}
            update = InstructionRevision(**metadata, request_id=command.request_id, title=row["title"],
                                         expected_revision=row["expected_revision"],
                                         content=row["content"] if "content" in checked["changes"] else None)
            return _persist(v, update, document, _locked=True, workbook_source={
                "request_hash": request_hash, "provenance": dict(source, reason=command.reason),
            })[0]
