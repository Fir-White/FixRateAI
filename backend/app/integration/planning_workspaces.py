"""A durable context around existing sources; never generates or publishes work."""
from datetime import date
from hashlib import sha256
from io import BytesIO
import json
from time import monotonic
from uuid import UUID, uuid4
from zipfile import ZipFile

from fastapi import Depends, Header, HTTPException, Query, Response
from sqlalchemy import text

from app.schemas.planning_workspaces import WorkspaceCreate, WorkspaceUpdate, WorkspaceCompositionRequest, WorkspaceSelectPlan
from app.security.permissions import has_role, permits
from app.workbook_cells import sheet_parts
from .calendar import _json_value
from .catalog_imports import READ_ROLES
from .draft_plans import EDIT_ROLES
from .management import PREFIX, _audit, _edit, _guard
from .workbooks import lock_book, read_version, require_editor

BASE = PREFIX + "/planning-workspaces"
CACHE = {"Cache-Control": "private, no-store"}
FIELDS = ("title", "period", "system_ids", "source_refs")


def _json(value):
    return json.loads(json.dumps(value, default=_json_value))


def _row(v, identity, *, lock=False):
    row = v.session.execute(text("""SELECT * FROM planning_workspaces
        WHERE site_id=:site AND workspace_id=:id""" + (" FOR UPDATE" if lock else "")),
        dict(site=v.principal.site_id, id=identity)).mappings().first()
    if row is None:
        raise HTTPException(404, "Подготовка обслуживания не найдена")
    return dict(row)


def _period(row):
    if row["period_kind"] is None:
        return None
    return dict(kind=row["period_kind"], year=row["period_year"], month=row["period_month"])


def _source_states(v, refs):
    if not refs:
        return []
    rows = v.session.execute(text("""
        SELECT r.book_id,r.version,w.sha256,b.filename,
          (SELECT max(n.version) FROM shared_source_workbook_versions n
           WHERE n.site_id=:site AND n.book_id=r.book_id) AS newest
        FROM jsonb_to_recordset(CAST(:refs AS jsonb)) AS r(book_id uuid,version integer)
        LEFT JOIN shared_source_workbook_versions w ON w.site_id=:site
          AND w.book_id=r.book_id AND w.version=r.version
        LEFT JOIN shared_source_workbooks b ON b.site_id=:site AND b.book_id=r.book_id
    """), dict(site=v.principal.site_id, refs=json.dumps(refs))).mappings().all()
    current = {(str(row["book_id"]), row["version"]): row for row in rows}
    return [dict(book_id=ref["book_id"], version=ref["version"],
                 filename=current[(ref["book_id"], ref["version"])]["filename"],
                 available=current[(ref["book_id"], ref["version"])]["sha256"] == ref["source_sha256"],
                 newer_version_available=(current[(ref["book_id"], ref["version"])]["newest"] or 0) > ref["version"])
            for ref in refs]


def _selected_plans(v, rows):
    refs=[dict(draft_id=str(row["selected_draft_id"]),revision=row["selected_revision"])
          for row in rows if row.get("selected_draft_id") is not None]
    if not refs:
        return {}
    found=v.session.execute(text("""SELECT d.draft_id,d.revision,d.title,d.starts_on,d.ends_on,
        d.summary->>'total_person_hours' AS total_person_hours,d.validation_snapshot->>'status' AS validation_status,
        (SELECT count(*) FROM draft_publications p WHERE p.site_id=d.site_id
           AND p.draft_id=d.draft_id AND p.revision=d.revision) AS published_count
        FROM jsonb_to_recordset(CAST(:refs AS jsonb)) AS r(draft_id uuid,revision integer)
        JOIN planning_draft_versions d ON d.site_id=:site AND d.draft_id=r.draft_id AND d.revision=r.revision"""),
        dict(site=v.principal.site_id,refs=json.dumps(refs))).mappings()
    return {(str(row["draft_id"]),row["revision"]):dict(row) for row in found}


def _public(v, row, *, inspect_sources=True, selected_plans=None):
    editable = permits(v.principal.role, "edit_plan")
    readable_sources = has_role(v.principal.role, ("chief_engineer", "engineer"), exact=True)
    period = _period(row)
    selected=None
    if row.get("selected_draft_id") is not None:
        plans=selected_plans if selected_plans is not None else _selected_plans(v,[row])
        selected=plans.get((str(row["selected_draft_id"]),row["selected_revision"]))
        if selected is not None:
            selected=selected|dict(stale=row["selected_for_revision"]!=row["revision"])
    left = right = None
    if period:
        year, month = period["year"], period["month"]
        left = date(year, month or 1, 1)
        right = (date(year + 1, 1, 1) if period["kind"] == "year" or month == 12
                 else date(year, month + 1, 1))
    refs = row["source_refs"] if readable_sources else []
    states = _source_states(v, refs) if inspect_sources else []
    issues = []
    if not period:
        issues.append(dict(code="PERIOD_REQUIRED", message="Укажите подтверждённый год и период расчёта.",
                           blocks=["composition", "schedule", "publish"]))
    if refs and any(ref.get("rows") is None for ref in refs):
        issues.append(dict(code="SOURCE_SCOPE_REQUIRED", message="Выберите и проверьте точные строки источника.",
                           blocks=["composition", "schedule", "publish"]))
    if any(not state["available"] for state in states):
        issues.append(dict(code="SOURCE_UNAVAILABLE", message="Один из выбранных источников недоступен. Остальную подготовку можно сохранить.",
                           blocks=["composition", "schedule", "publish"]))
    if selected is None:
        issues.append(dict(code="COMPOSITION_NOT_PREPARED",
                        message="Нормативный состав ещё не сформирован. Сохранение подготовки не запускает расчёт и не создаёт задания.",
                        blocks=["composition", "schedule", "publish"]))
    elif selected["stale"]:
        issues.append(dict(code="PREPARATION_CHANGED",message="Подготовка изменена после сохранения этого плана. Сам план сохранён отдельно; для нового состава повторите проверку.",
                           blocks=["composition","schedule","publish"]))
    readiness = {
        "save_preparation": dict(status="ready", allowed=editable, stale=False),
        "select_source": dict(status="ready", allowed=permits(v.principal.role, "edit_source_workbook"), stale=False),
        "select_plan": dict(status="ready" if selected and not selected["stale"] else "blocked",
                            allowed=editable, stale=bool(selected and selected["stale"])),
        "composition": dict(status="ready" if selected and not selected["stale"] else "blocked", allowed=editable, stale=bool(selected and selected["stale"])),
        "schedule": dict(status="blocked", allowed=editable, stale=False),
        "publish": dict(status="blocked", allowed=has_role(v.principal.role, ("chief_engineer",), exact=True), stale=False),
    }
    return _json(dict(workspace_id=row["workspace_id"], site_id=row["site_id"], title=row["title"],
        intent=row["intent"], period=period, date_from=left, date_to_exclusive=right,
        timezone=v.principal.timezone, system_ids=row["system_ids"], revision=row["revision"],
        created_at=row["created_at"], updated_at=row["updated_at"], created_by=row["created_by"],
        source_refs=refs, source_count=len(row["source_refs"]), source_states=states,
        selected_plan=selected, readiness=readiness, issues=issues,
        total_person_hours=selected["total_person_hours"] if selected and not selected["stale"] else None,
        published_count=selected["published_count"] if selected else 0))


def _validate_sources(v, refs):
    if not refs:
        return
    require_editor(v)
    deadline=monotonic()+10
    for book in sorted({UUID(ref["book_id"]) for ref in refs}, key=str):
        lock_book(v, book)
    for ref in refs:
        saved = read_version(v, UUID(ref["book_id"]), ref["version"], include_content=True)
        content = bytes(saved["content"])
        if saved["sha256"] != ref["source_sha256"] or sha256(content).hexdigest() != ref["source_sha256"]:
            raise HTTPException(409, "Выбранная версия источника не соответствует SHA. Перечитайте источник.")
        if ref["sheet"] is not None:
            try:
                with ZipFile(BytesIO(content)) as package:
                    found = ref["sheet"] in sheet_parts(package)
            except (ValueError, KeyError):
                raise HTTPException(422, "Не удалось прочитать лист выбранной версии") from None
            if not found:
                raise HTTPException(422, "Лист не найден в выбранной версии источника")
        if ref["rows"] is not None:
            from .workbook_source_scope import read_confirmed_source_scope
            read_confirmed_source_scope(v,ref,deadline=deadline)


def _validate_systems(v, systems):
    if not systems:
        return
    found = v.session.scalars(text("""SELECT system_id FROM engineering_systems
        WHERE site_id=:site AND system_id=ANY(CAST(:ids AS uuid[]))
        ORDER BY system_id FOR KEY SHARE"""), dict(site=v.principal.site_id, ids=systems)).all()
    if {str(value) for value in found} != set(systems):
        raise HTTPException(422, "Выбранная инженерная система недоступна на текущем объекте")


def _write(v, command, identity, response):
    operation = "create" if identity is None else "update"
    values = command.model_dump(mode="json")
    if identity is not None:
        values = {key:value for key,value in values.items() if key in command.model_fields_set}
    fingerprint = sha256(json.dumps(dict(operation=operation, workspace_id=str(identity) if identity else None,
        command=values), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
    args = dict(site=v.principal.site_id, actor=v.principal.user_id, operation=operation,
                request_id=command.request_id)
    with _edit(v, roles=EDIT_ROLES, exact_roles=True, permission="edit_plan"):
        # Removing the final reference also requires workbook rights on replay.
        if values.get("source_refs") or (identity is not None and "source_refs" in values):
            require_editor(v)
        v.session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                          dict(key=f"planning-workspace:{args['site']}:{args['actor']}:{operation}:{command.request_id}"))
        receipt = v.session.execute(text("""SELECT * FROM planning_workspace_commands
            WHERE site_id=:site AND actor_user_id=:actor AND operation=:operation AND request_id=:request_id"""),
            args).mappings().first()
        if receipt:
            if receipt["request_sha256"] != fingerprint:
                raise HTTPException(409, "Этот ключ повтора уже использован для другого запроса")
            response.status_code = receipt["response_status"]
            return _public(v, receipt["response_snapshot"])
        old = _row(v, identity) if identity else None
        prepared = dict(title=old["title"], period=_period(old), system_ids=_json(old["system_ids"]),
                        source_refs=old["source_refs"]) if old else {}
        prepared.update({key: values[key] for key in FIELDS if key in values})
        source_changed = old is None or prepared["source_refs"] != old["source_refs"]
        if source_changed:
            previous_refs = old["source_refs"] if old else []
            _validate_sources(v, [ref for ref in prepared["source_refs"] if ref not in previous_refs])
        _validate_systems(v, prepared["system_ids"])
        if old:
            current = _row(v, identity, lock=True)
            if current["revision"] != command.expected_revision:
                raise HTTPException(409, dict(code="WORKSPACE_REVISION_CONFLICT",
                    message="Подготовка изменена другим запросом. Перечитайте сохранённую версию.",
                    current_revision=current["revision"]))
            old_fields = dict(title=current["title"], period=_period(current),
                              system_ids=_json(current["system_ids"]), source_refs=current["source_refs"])
            changed = prepared != old_fields
        else:
            changed = True
            identity = uuid4()
        if changed:
            period = prepared["period"]
            params = dict(site=v.principal.site_id, actor=v.principal.user_id, id=identity,
                title=prepared["title"], kind=period["kind"] if period else None,
                year=period["year"] if period else None, month=period.get("month") if period else None,
                systems=prepared["system_ids"], sources=json.dumps(prepared["source_refs"]))
            if old:
                v.session.execute(text("""UPDATE planning_workspaces SET title=:title,
                    period_kind=:kind,period_year=:year,period_month=:month,
                    system_ids=CAST(:systems AS uuid[]),source_refs=CAST(:sources AS jsonb),
                    revision=revision+1,updated_by=:actor,updated_at=clock_timestamp()
                    WHERE site_id=:site AND workspace_id=:id"""), params)
            else:
                v.session.execute(text("""INSERT INTO planning_workspaces
                    (workspace_id,site_id,title,intent,period_kind,period_year,period_month,
                     system_ids,source_refs,created_by,updated_by)
                    VALUES (:id,:site,:title,:intent,:kind,:year,:month,CAST(:systems AS uuid[]),
                            CAST(:sources AS jsonb),:actor,:actor)"""), params | dict(intent=values["intent"]))
        saved = _row(v, identity)
        if changed:
            _audit(v, "planning_workspaces", identity, operation, dict(
                revision=saved["revision"], fields=list(prepared), source_count=len(saved["source_refs"])))
        status = 201 if operation == "create" else 200
        v.session.execute(text("""INSERT INTO planning_workspace_commands
            (site_id,actor_user_id,operation,workspace_id,request_id,request_sha256,response_snapshot,response_status)
            VALUES (:site,:actor,:operation,:workspace,:request_id,:digest,CAST(:snapshot AS jsonb),:status)"""),
            args | dict(workspace=identity, digest=fingerprint, snapshot=json.dumps(_json(saved)), status=status))
        response.status_code = status
        return _public(v, saved)


def register_routes(app, views):
    @app.post(BASE + "/{workspace_id}/selected-plan")
    def select_workspace_plan(workspace_id: UUID, command: WorkspaceSelectPlan, response: Response, v=Depends(views)):
        from .workspace_selection import select_plan
        response.headers.update(CACHE)
        return select_plan(v,workspace_id,command,response)

    @app.post(BASE + "/{workspace_id}/composition-preview")
    def preview_composition(workspace_id: UUID, command: WorkspaceCompositionRequest,
                            response: Response, v=Depends(views)):
        from .workspace_composition import snapshot_composition
        response.headers.update(CACHE)
        return snapshot_composition(v,workspace_id,command)

    @app.get(BASE)
    def list_workspaces(response: Response, limit: int = Query(25, ge=1, le=25),
                        offset: int = Query(0, ge=0, le=1000000), v=Depends(views)):
        _guard(v, *READ_ROLES)
        response.headers.update(CACHE)
        args = dict(site=v.principal.site_id, limit=limit, offset=offset)
        rows = v.session.execute(text("""SELECT * FROM planning_workspaces WHERE site_id=:site
            ORDER BY updated_at DESC,workspace_id LIMIT :limit OFFSET :offset"""), args).mappings().all()
        total = v.session.scalar(text("SELECT count(*) FROM planning_workspaces WHERE site_id=:site"), args)
        selected=_selected_plans(v,[dict(row) for row in rows])
        return dict(items=[_public(v, dict(row), inspect_sources=False,selected_plans=selected) for row in rows],
                    total=total, limit=limit, offset=offset)

    @app.get(BASE + "/{workspace_id}")
    def read_workspace(workspace_id: UUID, response: Response, v=Depends(views)):
        _guard(v, *READ_ROLES)
        response.headers.update(CACHE)
        return _public(v, _row(v, workspace_id))

    @app.post(BASE, status_code=201)
    def create_workspace(command: WorkspaceCreate, response: Response, v=Depends(views),
                         x_expected_site_id: UUID | None = Header(default=None)):
        response.headers.update(CACHE)
        if x_expected_site_id is not None and x_expected_site_id != v.principal.site_id:
            raise HTTPException(409, "Объект изменился. Обновите страницу перед созданием подготовки.")
        return _write(v, command, None, response)

    @app.patch(BASE + "/{workspace_id}")
    def update_workspace(workspace_id: UUID, command: WorkspaceUpdate, response: Response, v=Depends(views)):
        response.headers.update(CACHE)
        return _write(v, command, workspace_id, response)
