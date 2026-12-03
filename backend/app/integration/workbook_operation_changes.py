"""Review an explicit XLSX change to the text of a configured maintenance operation."""
from datetime import date, datetime
from uuid import NAMESPACE_URL, UUID, uuid5
from zoneinfo import ZoneInfo

from fastapi import Depends, HTTPException, Path, Request, Response
from fastapi.encoders import jsonable_encoder
from pydantic import Field, ValidationError
from sqlalchemy import text

from app.catalog_excel import read_workbook, write_workbook
from app.schemas.management import ServiceConfiguration
from app.security.permissions import permits
from app.security.sessions import authenticate
from app.workbooks import XLSX_MIME
from .management import PREFIX, _edit, save_service, service_configurations
from .registry import catalog_lock
from .workbook_instruction_changes import Preview, _digest, _operation
from .workbooks import BASE, CACHE, lock_book, read_version, require_editor


SHEET = "Правка операции"
COLUMNS = ("A", "B", "C", "D", "E", "F")
HEADERS = ("Оборудование UUID", "Операция UUID", "Привязка UUID", "Ревизия привязки",
           "Версия операции", "Описание операции")
CONFIG = PREFIX + "/equipment/{equipment_id}/service-configurations/{binding_id}/xlsx"
CHANGES = BASE + "/{book_id}/versions/{version}/operation-changes"
RULE_FIELDS = frozenset({
    "methodology_ref", "measurement_requirements", "required_acts", "calendar_pattern", "norm_unit",
    "calendar_basis", "planning_duration_minutes", "duration_basis", "allowed_lead_days",
    "checklist_ids", "checklist_metadata", "operation_metadata",
})


class OperationPreview(Preview):
    effective_from: date


class OperationApply(OperationPreview):
    preview_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    request_id: UUID


def receipt_key(v, request_id):
    return uuid5(NAMESPACE_URL, f"fixrate:workbook-operation:{v.principal.site_id}:{v.principal.user_id}:{request_id}")


def read_receipt(v, identity):
    return v.session.scalar(text("""
        SELECT after_snapshot FROM audit_events
        WHERE site_id=:site AND audit_event_id=:id AND actor_user_id=:actor AND action='xlsx_operation_edit'
    """), {"site": v.principal.site_id, "id": identity, "actor": v.principal.user_id})


def receipt_hash(source, command):
    return _digest([source, command.model_dump(mode="json")])


def _configuration(v, equipment, binding):
    saved = v.one("rule_equipment", binding_id=binding, equipment_id=equipment)
    rule = saved.rule
    parameters = rule.schedule_parameters
    if parameters.get("superseded_binding"):
        raise HTTPException(409, "Версия настройки уже изменилась. Скачайте свежую книгу.")
    if (not (rule.source_ref or "").startswith("configured:") or
            set(parameters) - RULE_FIELDS or set(parameters.get("operation_metadata", {})) - {"code", "title", "instructions"} or
            saved.baseline_runtime_hours is not None or v.session.scalar(text("""
                SELECT count(*) FROM rule_equipment WHERE site_id=:site AND maintenance_rule_id=:rule
            """), {"site": v.principal.site_id, "rule": rule.maintenance_rule_id}) != 1):
        raise HTTPException(422, "Этот регламент нельзя безопасно изменить из XLSX. Используйте исходный процесс согласования.")
    row = next((item for item in service_configurations(v, equipment) if item["binding_id"] == binding), None)
    if row is None or row["pattern"] is None:
        raise HTTPException(422, "Настройка отсутствует или её календарь не подтверждён.")
    return row, rule


def _read_book(v, book_id, version):
    book = read_version(v, book_id, version, include_content=True)
    try:
        rows = read_workbook(bytes(book["content"]))[SHEET]
        number, header = rows[0]
        if number != 1 or tuple(header[k]["value"] for k in COLUMNS) != HEADERS:
            raise ValueError
        used = [(number, cells) for number, cells in rows[1:] if any(c["value"] or c["formula"] for c in cells.values())]
        (number, row), = used
        if any(c["formula"] or key not in COLUMNS and c["value"] for r in (header, row) for key, c in r.items()):
            raise ValueError
        equipment, operation, binding = (UUID(row[key]["value"]) for key in COLUMNS[:3])
        revision = int(row["D"]["value"])
        token, instructions = (row[k]["value"] for k in ("E", "F"))
        if not 1 <= revision <= 2_147_483_647 or len(token) != 64 or not 1 <= len(instructions) <= 10_000:
            raise ValueError
    except (KeyError, IndexError, ValueError):
        raise HTTPException(422, "Загрузите лист «Правка операции» с одной строкой из FixRate, без формул.") from None
    source = dict(book_id=str(book_id), version=version, sha256=book["sha256"], sheet=SHEET, row_number=number)
    return dict(equipment=equipment, operation=operation, binding=binding, revision=revision,
                token=token, instructions=instructions), source


def _preview(v, imported, source, command):
    equipment, operation, binding = (imported[k] for k in ("equipment", "operation", "binding"))
    row, rule = _configuration(v, equipment, binding)
    if row["operation_id"] != operation or row["revision"] != imported["revision"] or imported["token"] != _operation(v, operation):
        raise HTTPException(409, "Операция изменилась после выгрузки. Скачайте свежую книгу.")
    if row["enabled"] and not permits(v.principal.role, "approve_exception"):
        raise HTTPException(403, "Изменение утверждённого регламента требует отдельного согласования.")
    local_today = datetime.now(ZoneInfo(v.principal.timezone)).date()
    if command.effective_from < max(local_today, row["valid_from"]):
        raise HTTPException(422, "Новая редакция не может вступить в силу задним числом.")
    if imported["instructions"] == row["instructions"]:
        raise HTTPException(422, "Описание операции не изменилось.")
    if v.session.scalar(text("""
        SELECT EXISTS (
            SELECT 1 FROM work_orders o LEFT JOIN schedule_entries e USING(site_id,schedule_entry_id)
            WHERE o.site_id=:site AND o.maintenance_rule_id=:rule AND o.status<>'cancelled' AND (
                (e.binding_id=:binding AND e.regulatory_deadline_on>=:effective)
                OR o.status IN ('in_progress','in_review','rework_required')
                OR (e.schedule_entry_id IS NULL AND o.status IN ('draft','assigned','clarification'))
            )
        )
    """), {"site": v.principal.site_id, "rule": rule.maintenance_rule_id, "effective": command.effective_from,
           "binding": binding}):
        raise HTTPException(409, "Новая редакция затрагивает выданные работы. Сначала согласуйте изменение нарядов.")
    fields = {key: row[key] for key in ServiceConfiguration.model_fields.keys() & row.keys()}
    try:
        edited = ServiceConfiguration.model_validate({
            **fields, "expected_revision": imported["revision"], "instructions": imported["instructions"],
            "valid_from": command.effective_from,
        })
    except ValidationError:
        raise HTTPException(422, "Выбранная дата или описание несовместимы с текущим регламентом.") from None
    diff = dict(
        operation_id=str(operation), equipment_id=str(equipment), binding_id=str(binding), title=row["title"],
        rule_version=row["rule_version"], effective_from=command.effective_from.isoformat(), enabled=row["enabled"],
        instructions={"before": row["instructions"], "after": edited.instructions}, source=source,
    )
    digest = _digest([v.principal.site_id, v.principal.user_id, imported["token"], diff, command.reason, edited.model_dump(mode="json")])
    return edited, dict(diff, preview_digest=digest)


def register_routes(app, views):
    @app.get(CONFIG, response_class=Response,
             responses={200: {"content": {XLSX_MIME: {"schema": {"type": "string", "format": "binary"}}}}})
    def export(equipment_id: UUID, binding_id: UUID, v=Depends(views)):
        require_editor(v)
        row, _ = _configuration(v, equipment_id, binding_id)
        operation = row["operation_id"]
        token = _operation(v, operation)
        if len(row["instructions"]) > 10_000:
            raise HTTPException(422, "Описание превышает лимит для редактирования в XLSX.")
        content = write_workbook({SHEET: [HEADERS, (equipment_id, operation, binding_id, row["revision"], token, row["instructions"])]})
        return Response(content, media_type=XLSX_MIME, headers={
            **CACHE, "X-Content-Type-Options": "nosniff", "Content-Disposition": 'attachment; filename="operation.xlsx"',
        })

    @app.post(CHANGES + "/preview")
    def preview(book_id: UUID, command: OperationPreview, response: Response, version: int = Path(ge=1, le=2_147_483_647),
                v=Depends(views)):
        require_editor(v)
        data, source = _read_book(v, book_id, version)
        latest = v.session.scalar(text("""
            SELECT max(version) FROM source_workbook_versions WHERE site_id=:site AND book_id=:book
        """), {"site": v.principal.site_id, "book": book_id})
        if latest != version:
            raise HTTPException(409, "Откройте последнюю версию книги.")
        response.headers.update(CACHE)
        return _preview(v, data, source, command)[1]

    @app.post(CHANGES + "/apply")
    def apply(book_id: UUID, command: OperationApply, response: Response, request: Request,
              version: int = Path(ge=1, le=2_147_483_647), v=Depends(views)):
        require_editor(v)
        data, source = _read_book(v, book_id, version)
        principal = v.principal
        receipt = receipt_key(v, command.request_id)
        request_hash = receipt_hash(source, command)
        response.headers.update(CACHE)
        with _edit(v, roles=("chief_engineer",), exact_roles=True, permission="edit_source_workbook"):
            checked = authenticate(request, v.session, lock=True)
            if (checked.user_id, checked.site_id, checked.role) != (principal.user_id, principal.site_id, principal.role):
                raise HTTPException(403, "Контекст доступа изменился")
            latest = lock_book(v, book_id)
            catalog_lock(v)
            saved = read_receipt(v, receipt)
            if saved:
                if saved["request_hash"] != request_hash:
                    raise HTTPException(409, "Ключ повтора уже использован с другими данными.")
                return saved["response"]
            if latest != version:
                raise HTTPException(409, "Откройте последнюю версию книги.")
            edited, checked_preview = _preview(v, data, source, command)
            if command.preview_digest != checked_preview["preview_digest"]:
                raise HTTPException(409, "Предпросмотр устарел. Проверьте описание и дату снова.")
            saved_row = save_service(v, data["equipment"], edited, data["binding"], _locked=True)
            result = {**saved_row, "operation_id": str(saved_row["operation_id"]), "binding_id": str(saved_row["binding_id"])}
            v.repo.add("audit_events", audit_event_id=receipt, site_id=principal.site_id, actor_type="user",
                       actor_user_id=principal.user_id, entity_type="rule_equipment", entity_id=saved_row["binding_id"],
                       action="xlsx_operation_edit", after_snapshot={
                           "request_hash": request_hash, "source": source, "reason": command.reason,
                           "response": jsonable_encoder(result),
                       })
            return result
