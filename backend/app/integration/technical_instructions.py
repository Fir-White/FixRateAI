"""Technological instruction drafts, immutable revision content and source bytes."""
from contextlib import nullcontext
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import PurePath
import re
from urllib.parse import quote
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import Depends, File, Form, HTTPException, Path, Query, Request, Response, UploadFile
from pydantic import ValidationError
from sqlalchemy import text

from app.instruction_files import MAX_INSTRUCTION_BYTES, InstructionFileError, extract_instruction
from app.schemas.technical_instructions import (
    InstructionApproval, InstructionCreate, InstructionDetails, InstructionGenerate, InstructionPage, InstructionRevision,
    InstructionUpload,
)
from .instruction_rag import LIBRARY_ROLES, enqueue_instruction
from .management import PREFIX, _audit, _edit, _guard

BASE = PREFIX + "/technical-instructions"
REVISION = BASE + "/{document_id}/revisions/{revision}"
MANAGE = "manage_instructions"
CACHE = {"Cache-Control": "private, no-store"}
GENERATED_GAP = "Уточнить у инженера: нет подтверждённых сведений для этого раздела."
SUMMARY = """r.document_id,r.revision,r.title,r.description,r.document_type,r.equipment_id,
    r.model,r.manufacturer,r.edition_label,r.effective_from,r.source_ref,r.status,r.extraction_error,
    coalesce(r.original_name,origin.original_name) AS original_name,
    coalesce(r.original_sha256,origin.original_sha256) AS original_sha256,
    r.created_by,r.created_at,r.approved_at,
    ARRAY(SELECT operation_id FROM technical_instruction_operations link
        WHERE link.site_id=r.site_id AND link.document_id=r.document_id AND link.revision=r.revision
        ORDER BY operation_id) AS operation_ids"""
ORIGIN = """LEFT JOIN technical_instruction_revisions origin
    ON origin.site_id=r.site_id AND origin.document_id=r.document_id AND origin.revision=r.original_revision"""


def _not_found():
    return HTTPException(404, "Документ или редакция не найдены.")


def _params(v, document_id=None, **extra):
    return {"site": v.principal.site_id, "document": document_id, **extra}


def _read(v, document_id, revision, *, original=False):
    fields = ",coalesce(r.original_content,origin.original_content) AS content" if original else ",r.parts,r.warnings"
    row = v.session.execute(text(f"""
        SELECT {SUMMARY} {fields} FROM technical_instruction_revisions r {ORIGIN}
        WHERE r.site_id=:site AND r.document_id=:document AND r.revision=:revision
    """), _params(v, document_id, revision=revision)).mappings().first()
    if row is None:
        raise _not_found()
    return dict(row)


def _lock_document(v, document_id, *, create=False):
    params = _params(v, document_id)
    if create:
        v.session.execute(text("""
            INSERT INTO technical_instruction_documents(site_id,document_id) VALUES (:site,:document)
            ON CONFLICT (site_id,document_id) DO NOTHING
        """), params)
    if v.session.scalar(text("""
        SELECT document_id FROM technical_instruction_documents WHERE site_id=:site AND document_id=:document FOR UPDATE
    """), params) is None:
        raise _not_found()
    return v.session.scalar(text("""
        SELECT max(revision) FROM technical_instruction_revisions WHERE site_id=:site AND document_id=:document
    """), params)


def _links(v, command):
    operations = set(v.session.scalars(text("""
        SELECT operation_template_id FROM operation_templates
        WHERE site_id=:site AND is_active AND operation_template_id=ANY(:operations) FOR SHARE
    """), _params(v, operations=command.operation_ids)))
    if operations != set(command.operation_ids):
        raise HTTPException(404, "Часть операций не найдена на текущем объекте.")
    if command.equipment_id is not None and not v.session.scalar(text("""
        SELECT equipment_id FROM equipment
        WHERE site_id=:site AND equipment_id=:equipment AND status<>'retired' FOR SHARE
    """), _params(v, equipment=command.equipment_id)):
        raise HTTPException(404, "Оборудование не найдено.")


def _extract(filename, blob, *, retain_original):
    try:
        result = extract_instruction(filename, blob)
        return dict(title=result.suggested_title, parts=[asdict(part) for part in result.parts],
                    warnings=list(result.warnings), extraction_error=None)
    except InstructionFileError as exc:
        if not retain_original:
            raise HTTPException(422, str(exc)) from None
        return dict(title=None, parts=[], warnings=[], extraction_error=str(exc))


def document_key(v, request_id):
    return uuid5(NAMESPACE_URL, f"fixrate:instruction:{v.principal.site_id}:{v.principal.user_id}:{request_id}")


def _persist(v, command, document_id=None, *, file=None, generation=None, workbook_source=None, _locked=False):
    expected = getattr(command, "expected_revision", None)
    actor = v.principal.user_id
    create = document_id is None
    if create:
        document_id = document_key(v, command.request_id)
    name, blob = file if file else (None, None)
    digest = sha256(blob).hexdigest() if blob is not None else None
    fingerprint = (generation or workbook_source)["request_hash"] if generation or workbook_source else sha256(json.dumps(
        [command.model_dump(mode="json", exclude={"request_id"}), name, digest],
        sort_keys=True, ensure_ascii=False,
    ).encode()).hexdigest()
    content = getattr(command, "content", None)
    extracted = (_extract(name, blob, retain_original=True) if file
                 else _extract("instruction.txt", content.encode(), retain_original=False) if content else None)
    if generation:
        extracted["warnings"].append("Проект подготовлен ИИ. Сверьте исходные документы и уточните незаполненные требования перед утверждением.")

    with (nullcontext() if _locked else _edit(v, roles=("chief_engineer",), exact_roles=True, permission=MANAGE)):
        latest = _lock_document(v, document_id, create=create)
        previous = v.session.execute(text("""
            SELECT request_hash,revision FROM technical_instruction_revisions
            WHERE site_id=:site AND document_id=:document AND request_id=:request_id
        """), _params(v, document_id, request_id=command.request_id)).mappings().first()
        if previous:
            if previous["request_hash"] != fingerprint:
                raise HTTPException(409, "Идентификатор запроса уже использован с другими данными.")
            return _read(v, document_id, previous["revision"]), False
        if latest != expected:
            raise HTTPException(409, "REVISION_CONFLICT: обновите документ перед сохранением.")
        _links(v, command)
        original_revision = None
        if latest is not None and file is None:
            saved = v.session.execute(text("""
                SELECT parts,warnings,extraction_error,original_revision,original_name FROM technical_instruction_revisions
                WHERE site_id=:site AND document_id=:document AND revision=:latest
            """), _params(v, document_id, latest=latest)).mappings().one()
            original_revision = latest if saved["original_name"] is not None else saved["original_revision"]
            if extracted is None:
                extracted = {field: saved[field] for field in ("parts", "warnings", "extraction_error")} | {"title": None}
        revision = (latest or 0) + 1
        fields = command.model_dump(exclude={"request_id", "operation_ids", "title", "content",
                                             "expected_revision", "document_id"})
        result = _params(v, document_id, **fields, revision=revision, request_id=command.request_id,
                         request_hash=fingerprint, title=command.title or extracted["title"] or PurePath(name).stem,
                         parts=json.dumps(extracted["parts"], ensure_ascii=False),
                         warnings=json.dumps(extracted["warnings"], ensure_ascii=False),
                         extraction_error=extracted["extraction_error"], original_name=name,
                         original_sha256=digest, original_content=blob, original_revision=original_revision, actor=actor)
        v.session.execute(text("""
            INSERT INTO technical_instruction_revisions
                (site_id,document_id,revision,request_id,request_hash,title,description,document_type,
                 equipment_id,model,manufacturer,edition_label,effective_from,source_ref,parts,warnings,
                 extraction_error,original_name,original_sha256,original_content,original_revision,created_by)
            VALUES (:site,:document,:revision,:request_id,:request_hash,:title,:description,:document_type,
                    :equipment_id,:model,:manufacturer,:edition_label,:effective_from,:source_ref,
                    CAST(:parts AS jsonb),CAST(:warnings AS jsonb),:extraction_error,
                    :original_name,:original_sha256,:original_content,:original_revision,:actor)
        """), result)
        v.session.execute(text("""
            INSERT INTO technical_instruction_operations(site_id,document_id,revision,operation_id)
            SELECT :site,:document,:revision,id FROM unnest(CAST(:operations AS uuid[])) AS ids(id)
        """), _params(v, document_id, revision=revision, operations=command.operation_ids))
        _audit(v, "technical_instruction_documents", document_id,
               "generate_draft" if generation else "xlsx_draft" if workbook_source else "upload" if file else "save_draft",
               {"revision": revision, "operation_ids": [str(key) for key in command.operation_ids], "original_sha256": digest,
                **({"generation": generation["provenance"]} if generation else {}),
                **({"workbook": workbook_source["provenance"]} if workbook_source else {})})
        return _read(v, document_id, revision), True


def _approve(v, document_id, expected):
    with _edit(v, roles=("chief_engineer",), exact_roles=True, permission=MANAGE):
        if _lock_document(v, document_id) != expected:
            raise HTTPException(409, "REVISION_CONFLICT: утвердить можно только последнюю редакцию.")
        current = _read(v, document_id, expected)
        if current["status"] == "approved":
            return current
        if current["status"] != "draft":
            raise HTTPException(409, "Утвердить можно только черновик.")
        if not current["parts"] or current["extraction_error"]:
            raise HTTPException(422, "Отредактируйте текст инструкции перед утверждением.")
        if all(part["text"] == GENERATED_GAP for part in current["parts"]):
            raise HTTPException(422, "Заполните проект инструкции проверенными сведениями перед утверждением.")
        from .task_instructions import instruction_lock
        instruction_lock(v, write=True)
        v.session.execute(text("""
            UPDATE technical_instruction_revisions
            SET status='approved',approved_by=:actor,approved_at=now(),
                effective_from=coalesce(effective_from,CAST(now() AT TIME ZONE :timezone AS date))
            WHERE site_id=:site AND document_id=:document AND revision=:revision
        """), _params(v, document_id, revision=expected, actor=v.principal.user_id, timezone=v.principal.timezone))
        enqueue_instruction(v, document_id, expected)
        _audit(v, "technical_instruction_documents", document_id, "approve", {"revision": expected})
        return _read(v, document_id, expected)


def _archive(v, document_id, revision, expected):
    with _edit(v, roles=("chief_engineer",), exact_roles=True, permission=MANAGE):
        if _lock_document(v, document_id) != expected:
            raise HTTPException(409, "REVISION_CONFLICT: обновите документ перед архивацией.")
        row = _read(v, document_id, revision)
        if row["status"] == "archived":
            return row
        from .task_instructions import instruction_lock
        instruction_lock(v, write=True)
        v.session.execute(text("""
            UPDATE technical_instruction_revisions SET status='archived'
            WHERE site_id=:site AND document_id=:document AND revision=:revision
        """), _params(v, document_id, revision=revision))
        _audit(v, "technical_instruction_documents", document_id, "archive", {"revision": revision})
        return _read(v, document_id, revision)


def register_routes(app, views):
    @app.get(BASE, response_model=InstructionPage)
    def list_documents(response: Response, operation_id: UUID | None = None,
                       offset: int = Query(default=0, ge=0, le=1_000_000), v=Depends(views)):
        _guard(v, *LIBRARY_ROLES, exact=True)
        response.headers.update(CACHE)
        rows = v.session.execute(text(f"""
            SELECT {SUMMARY} FROM (
                SELECT DISTINCT ON (document_id) *
                FROM technical_instruction_revisions WHERE site_id=:site
                ORDER BY document_id,revision DESC
            ) r {ORIGIN}
            WHERE CAST(:operation AS uuid) IS NULL OR EXISTS (
                SELECT 1 FROM technical_instruction_operations i
                WHERE i.site_id=r.site_id AND i.document_id=r.document_id AND i.revision=r.revision
                AND i.operation_id=:operation
            ) ORDER BY r.created_at DESC,r.document_id LIMIT 26 OFFSET :offset
        """), _params(v, operation=operation_id, offset=offset)).mappings().all()
        return dict(items=[dict(row) for row in rows[:25]], has_more=len(rows) == 26)

    @app.post(BASE, response_model=InstructionDetails, status_code=201)
    def create_document(command: InstructionCreate, response: Response, v=Depends(views)):
        _guard(v, "chief_engineer", permission=MANAGE, exact=True)
        result, created = _persist(v, command)
        response.headers.update(CACHE)
        response.status_code = 201 if created else 200
        return result

    @app.post(BASE + "/generate", response_model=InstructionDetails, status_code=201)
    def generate_document(command: InstructionGenerate, request: Request, response: Response, v=Depends(views)):
        from .instruction_generator import generate
        result, created = generate(v, command, request)
        response.headers.update(CACHE)
        response.status_code = 201 if created else 200
        return result

    @app.post(BASE + "/upload", response_model=InstructionDetails, status_code=201)
    def upload_document(response: Response, metadata: str = Form(..., max_length=10_000),
                        file: UploadFile = File(...), v=Depends(views)):
        _guard(v, "chief_engineer", permission=MANAGE, exact=True)
        try:
            command = InstructionUpload.model_validate_json(metadata)
        except ValidationError:
            raise HTTPException(422, "Проверьте параметры документа и связанные операции.") from None
        name = (file.filename or "").strip()
        if (not re.fullmatch(r'[^/\\\x00-\x1f\x7f]{1,240}', name)
                or PurePath(name).suffix.lower() not in (".txt", ".pdf", ".docx", ".xlsx")):
            raise HTTPException(422, "Укажите имя файла PDF, DOCX, TXT или XLSX.")
        blob = file.file.read(MAX_INSTRUCTION_BYTES + 1)
        if len(blob) > MAX_INSTRUCTION_BYTES:
            raise HTTPException(413, "Размер документа превышает 5 МиБ.")
        if not blob:
            raise HTTPException(422, "Файл пуст.")
        result, created = _persist(v, command, command.document_id, file=(name, blob))
        response.headers.update(CACHE)
        response.status_code = 201 if created else 200
        return result

    @app.get(BASE + "/{document_id}/revisions", response_model=InstructionPage)
    def list_revisions(document_id: UUID, response: Response,
                       offset: int = Query(default=0, ge=0, le=1_000_000), v=Depends(views)):
        _guard(v, *LIBRARY_ROLES, exact=True)
        response.headers.update(CACHE)
        rows = v.session.execute(text(f"""
            SELECT {SUMMARY} FROM technical_instruction_revisions r {ORIGIN}
            WHERE r.site_id=:site AND r.document_id=:document ORDER BY r.revision DESC LIMIT 26 OFFSET :offset
        """), _params(v, document_id, offset=offset)).mappings().all()
        if not rows and not offset:
            raise _not_found()
        return dict(items=[dict(row) for row in rows[:25]], has_more=len(rows) == 26)

    @app.post(BASE + "/{document_id}/revisions", response_model=InstructionDetails, status_code=201)
    def save_revision(document_id: UUID, command: InstructionRevision, response: Response, v=Depends(views)):
        _guard(v, "chief_engineer", permission=MANAGE, exact=True)
        result, created = _persist(v, command, document_id)
        response.headers.update(CACHE)
        response.status_code = 201 if created else 200
        return result

    @app.get(REVISION, response_model=InstructionDetails)
    def get_revision(document_id: UUID, response: Response, revision: int = Path(ge=1), v=Depends(views)):
        _guard(v, *LIBRARY_ROLES, exact=True)
        response.headers.update(CACHE)
        return _read(v, document_id, revision)

    @app.get(REVISION + "/original")
    def download_original(document_id: UUID, revision: int = Path(ge=1), v=Depends(views)):
        _guard(v, *LIBRARY_ROLES, exact=True)
        row = _read(v, document_id, revision, original=True)
        if row["content"] is None:
            raise _not_found()
        return Response(bytes(row["content"]), media_type="application/octet-stream", headers={
            **CACHE, "X-Content-Type-Options": "nosniff",
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(row['original_name'], safe='')}",
        })

    @app.post(BASE + "/{document_id}/approve", response_model=InstructionDetails)
    def approve_revision(document_id: UUID, command: InstructionApproval, response: Response, v=Depends(views)):
        response.headers.update(CACHE)
        return _approve(v, document_id, command.expected_revision)

    @app.post(REVISION + "/archive", response_model=InstructionDetails)
    def archive_revision(document_id: UUID, command: InstructionApproval, response: Response,
                         revision: int = Path(ge=1), v=Depends(views)):
        response.headers.update(CACHE)
        return _archive(v, document_id, revision, command.expected_revision)
