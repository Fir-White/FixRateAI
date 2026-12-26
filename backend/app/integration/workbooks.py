from hashlib import sha256
import json
from time import monotonic
from urllib.parse import quote
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import Depends, File, Form, HTTPException, Path, Query, Response, UploadFile
from psycopg.types.json import Jsonb
from sqlalchemy import text

from app.catalog_excel import MAX_FILE, write_workbook
from app.schemas.catalog import CatalogPreview, CatalogSaved
from app.schemas.workbooks import WorkbookPage, WorkbookType, WorkbookTypeInput, WorkbookVersion, WorkbookVersionDiff
from app.security.permissions import permits
from app.workbook_cells import workbook_diff_page
from app.workbooks import XLSX_MIME, validate_xlsx, workbook_filename
from .catalog_imports import inspect as inspect_catalog, persist_draft, preview_payload
from .management import PREFIX, _audit, _edit, _guard
from .workbook_visibility import lock_source_digest


BASE = PREFIX + "/workbooks"
CACHE = {"Cache-Control": "private, no-store"}
_FIELDS = """b.book_id,b.filename,b.document_type,w.version,w.sha256,w.size_bytes,w.created_by,w.created_at,
    (SELECT full_name FROM users WHERE user_id=w.created_by) AS author_name"""


def require_editor(v):
    # MVP's shared preparation gate does not make a regular engineer the workbook owner/editor.
    if not permits(v.principal.role, "edit_source_workbook"):
        raise HTTPException(403, "Редактировать исходные книги может главный инженер.")


def _read_guard(v):
    _guard(v, "chief_engineer", "engineer", exact=True)


def _not_found(*, headers=None):
    return HTTPException(404, "Исходная книга или версия не найдена.", headers=headers)


def read_version(v, book_id: UUID, version: int, *, include_content: bool = False, include_analysis: bool = False) -> dict:
    fields = _FIELDS + (",w.content,w.schedule_options" if include_content else "")
    table = "source_workbooks" if include_analysis else "shared_source_workbooks"
    found = v.session.execute(text(f"""
        SELECT {fields} FROM {table} b JOIN source_workbook_versions w USING(site_id,book_id)
        WHERE b.site_id=:site AND b.book_id=:book_id AND w.version=:version
    """), dict(site=v.principal.site_id, book_id=book_id, version=version)).mappings().first()
    if found is None:
        raise _not_found()
    return dict(found)


def _checked(filename: str, content: bytes, *, comparison=None, deadline=None) -> tuple[str, dict]:
    if len(content) > MAX_FILE:
        raise HTTPException(413, "Размер книги превышает 5 МиБ.")
    try:
        name = workbook_filename(filename)
        sheets = validate_xlsx(content, comparison=comparison, deadline=deadline)
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    return name, sheets


def _require_populated_workbook(sheets: dict) -> None:
    if not any(cell["value"] or cell["formula"] for rows in sheets.values()
               for _, cells in rows for cell in cells.values()):
        raise HTTPException(422, "В книге Excel нет заполненных ячеек. Добавьте данные и выберите файл снова.")


def _version_diff(book_id, base, target, *, offset, limit, summary_only, deadline, parsed_target=None, scope=None):
    same_bytes = base["sha256"] == target["sha256"]
    try:
        page = workbook_diff_page(bytes(base["content"]), bytes(target["content"]), same_bytes=same_bytes,
                                  offset=offset, limit=limit, summary_only=summary_only, deadline=deadline,
                                  parsed_target=parsed_target, scope=scope)
    except ValueError as error:
        message = "Не удалось сравнить книги Excel." if summary_only else str(error)
        raise HTTPException(422, message, headers=CACHE) from None
    return dict(book_id=book_id, same_bytes=same_bytes, **page,
                base=dict(version=base["version"], sha256=base["sha256"]),
                target=dict(version=target["version"], sha256=target["sha256"]))


def lock_book(v, book_id, *, include_analysis: bool = False):
    where = dict(site=v.principal.site_id, book=book_id)
    table = "source_workbooks" if include_analysis else "shared_source_workbooks"
    if v.session.scalar(text(f"""
        SELECT book_id FROM {table} WHERE site_id=:site AND book_id=:book FOR UPDATE
    """), where) is None:
        raise _not_found()
    return v.session.scalar(text("""
        SELECT max(version) FROM source_workbook_versions WHERE site_id=:site AND book_id=:book
    """), where)


def record_catalog_source(v, book, import_id, data):
    """Append one explicit historical relation; never infer it from matching SHA."""
    catalog = v.session.execute(text("""SELECT source_sha256,parser_version,source_file,catalog_data
        FROM regulation_catalog_imports WHERE site_id=:site AND import_id=:catalog FOR SHARE"""),
        dict(site=v.principal.site_id, catalog=import_id)).mappings().first()
    checksum = sha256(bytes(book["content"])).hexdigest()
    if (catalog is None or checksum != book["sha256"] or checksum != data["source_sha256"]
            or checksum != catalog["source_sha256"] or data["parser_version"] != catalog["parser_version"]
            or bytes(catalog["source_file"]) != bytes(book["content"])
            or catalog["catalog_data"] != json.loads(json.dumps(data))):
        raise HTTPException(409, "Каталог не соответствует точной версии книги. Повторите проверку.")
    scope = dict(site=v.principal.site_id, catalog=import_id, book=book["book_id"],
                 version=book["version"], sha=checksum, actor=v.principal.user_id)
    inserted = v.session.scalar(text("""INSERT INTO workbook_catalog_sources
        (site_id,import_id,book_id,version,source_sha256,recorded_by)
        VALUES (:site,:catalog,:book,:version,:sha,:actor) ON CONFLICT DO NOTHING RETURNING version"""), scope)
    if inserted is not None:
        _audit(v, "regulation_catalog_imports", import_id, "link_workbook_source", dict(
            book_id=str(book["book_id"]), version=book["version"], sha256=checksum,
            parser_version=catalog["parser_version"]))
    elif v.session.scalar(text("""SELECT source_sha256 FROM workbook_catalog_sources
            WHERE site_id=:site AND import_id=:catalog AND book_id=:book AND version=:version"""), scope) != checksum:
        raise HTTPException(409, "Сохранённое происхождение каталога не совпадает с версией книги.")


def change_type(v, book, kind):
    params = dict(kind=kind, site=v.principal.site_id, book=book["book_id"])
    if (book["document_type"] == "maintenance_schedule" and kind != "maintenance_schedule"
            and v.session.scalar(text("""SELECT schedule_applied_version FROM source_workbooks
                    WHERE site_id=:site AND book_id=:book"""), params) is not None):
        raise HTTPException(409, "График уже связан с календарём. Сохраните тип «График ТО и ППР».")
    v.session.execute(text("""UPDATE source_workbooks SET document_type=:kind,
            schedule_checked_version=NULL,schedule_result=NULL
        WHERE site_id=:site AND book_id=:book"""), params)
    _audit(v, "source_workbooks", book["book_id"], "change_document_type",
           dict(before=book["document_type"], document_type=kind))


def append_version(v, book_id, current, content, checksum, schedule_options=None, *, sheet_count, include_analysis: bool = False):
    """Append under the caller's authorized book lock."""
    lock_source_digest(v, checksum, sharing=True)
    original = read_version(v, book_id, current, include_analysis=include_analysis)
    options = v.session.scalar(text("""SELECT schedule_options FROM source_workbook_versions
        WHERE site_id=:site AND book_id=:book AND version=:version"""),
        dict(site=v.principal.site_id, book=book_id, version=current))
    if schedule_options is None:
        schedule_options = options
    if original["sha256"] == checksum and options == schedule_options:
        v.session.execute(text("""
            UPDATE source_workbook_versions SET sheet_count=:count
            WHERE site_id=:site AND book_id=:book AND version=:version AND sheet_count IS NULL
        """), dict(site=v.principal.site_id, book=book_id, version=current, count=sheet_count))
        return original
    v.session.execute(text("""
        INSERT INTO source_workbook_versions(site_id,book_id,version,sha256,content,created_by,schedule_options,sheet_count)
        VALUES (:site,:book,:version,:sha,:content,:actor,:options,:count)
    """), dict(site=v.principal.site_id, book=book_id, version=current + 1, sha=checksum,
               content=content, actor=v.principal.user_id, options=Jsonb(schedule_options), count=sheet_count))
    _audit(v, "source_workbooks", book_id, "save_version",
           dict(version=current + 1, base_version=current, sha256=checksum))
    return read_version(v, book_id, current + 1, include_analysis=include_analysis)


def store_original(v, filename: str, content: bytes, document_type: WorkbookType | None = None) -> tuple[dict, bool]:
    require_editor(v)
    name, sheets = _checked(filename, content)
    _require_populated_workbook(sheets)
    return _persist_original(v, name, content, sheets, document_type, analysis=False)


def _persist_original(v, name, content, sheets, document_type, *, analysis):
    """Analysis owns an outer batch transaction and must not link rows implicitly."""
    if document_type is None:
        document_type = ("registry" if "Оборудование" in sheets else
                         "maintenance_schedule" if "Работы" in sheets else
                         "parts" if "Детали" in sheets else "other")
    params = dict(site=v.principal.site_id, actor=v.principal.user_id, name=name, sha=sha256(content).hexdigest(),
                  document_type=document_type)
    with _edit(v, roles=("chief_engineer",), exact_roles=True, permission="edit_source_workbook",
               _owns_transaction=not analysis):
        # Both entry points compete for the same original. Never wait for a
        # parent book lock here: existing editors take book before digest.
        lock_source_digest(v, params["sha"], sharing=False)
        book_id = v.session.scalar(text("""
            INSERT INTO source_workbooks (site_id,filename,original_sha256,document_type,analysis_only)
            SELECT :site,:name,:sha,:document_type,:analysis
            WHERE NOT EXISTS (SELECT 1 FROM source_workbooks WHERE site_id=:site AND original_sha256=:sha)
            ON CONFLICT (site_id,original_sha256) DO NOTHING
            RETURNING book_id
        """), dict(params, analysis=analysis))
        inserted = book_id is not None
        if inserted:
            v.session.execute(text("""
                INSERT INTO source_workbook_versions (site_id,book_id,version,sha256,content,created_by,sheet_count)
                VALUES (:site,:book_id,1,:sha,:content,:actor,:count)
            """), dict(params, book_id=book_id, content=content, count=len(sheets)))
            _audit(v, "source_workbooks", book_id, "upload", {"version": 1, "sha256": params["sha"], "document_type": document_type})
            if not analysis:
                from .workbook_grid import link_registry_rows
                link_registry_rows(v, book_id, 1, sheets)
        else:
            book_id = v.session.scalar(text("""
                SELECT book_id FROM source_workbooks WHERE site_id=:site AND original_sha256=:sha
            """), params)
            if book_id is None:
                raise HTTPException(409, "Книгу удалили во время загрузки. Повторите загрузку.")
        if analysis:
            if inserted:
                return dict(book_id=book_id, version=1, sha256=params["sha"]), inserted
            latest_ver = v.session.scalar(text("""
                SELECT max(version) FROM source_workbook_versions
                WHERE site_id=:site AND book_id=:book
            """), dict(params, book=book_id)) or 1
            if latest_ver == 1:
                return dict(book_id=book_id, version=1, sha256=params["sha"]), inserted
            next_ver = latest_ver + 1
            v.session.execute(text("""
                INSERT INTO source_workbook_versions (site_id,book_id,version,sha256,content,created_by,sheet_count)
                VALUES (:site,:book_id,:ver,:sha,:content,:actor,:count)
            """), dict(params, book_id=book_id, ver=next_ver, content=content, count=len(sheets)))
            _audit(v, "source_workbooks", book_id, "reupload", {"version": next_ver, "sha256": params["sha"], "document_type": document_type})
            return dict(book_id=book_id, version=next_ver, sha256=params["sha"]), True
        latest = 1 if inserted else v.session.scalar(text("""SELECT max(version) FROM source_workbook_versions
            WHERE site_id=:site AND book_id=:book"""), dict(params, book=book_id))
        return read_version(v, book_id, latest), inserted


def register_routes(app, views):
    @app.get(BASE + "/schedules")
    def schedules(response: Response, q: str = Query("", max_length=120), kind: WorkbookType | None = None,
                  offset: int = Query(0, ge=0, le=1_000_000), v=Depends(views)):
        purchase_view = v.principal.role == "director" and kind == "procurement_plan"
        if not purchase_view:
            _read_guard(v)
        response.headers.update(CACHE)
        rows = v.session.execute(text("""
            WITH deleted_catalogs AS MATERIALIZED (
              SELECT jsonb_array_elements_text(after_snapshot->'catalog_ids')::uuid AS id
              FROM audit_events
              WHERE site_id=:site AND entity_type='source_workbooks' AND action='delete' AND NOT :purchase_view
            ), graphs AS (
              SELECT b.book_id,NULL::uuid AS catalog_id,b.filename,b.document_type,w.version,w.created_at,
                     w.sheet_count,w.schedule_options,
                     CASE WHEN b.schedule_checked_version=w.version THEN b.schedule_result->>'starts_on' END AS starts_on,
                     CASE WHEN b.schedule_checked_version=w.version THEN b.schedule_result->>'ends_on' END AS ends_on,
                     CASE WHEN b.document_type<>'maintenance_schedule' THEN 'source_only'
                          WHEN b.schedule_checked_version=w.version AND b.schedule_result->>'state'='update_failed'
                            THEN 'update_failed'
                          WHEN b.schedule_checked_version=w.version AND b.schedule_result ? 'preparation'
                            AND b.schedule_result->>'state'='requires_review' THEN 'requires_review'
                          WHEN b.schedule_applied_version=w.version THEN
                            CASE WHEN EXISTS (SELECT 1 FROM source_workbook_schedule_rows sr
                              JOIN work_orders o USING(site_id,work_order_id)
                              LEFT JOIN schedule_entries e USING(site_id,schedule_entry_id)
                              WHERE sr.site_id=b.site_id AND sr.book_id=b.book_id
                                AND (o.revision<>sr.order_revision OR e.revision IS DISTINCT FROM sr.entry_revision))
                            THEN 'requires_review' ELSE 'current' END
                          WHEN b.schedule_checked_version=w.version THEN coalesce(b.schedule_result->>'state','unchecked')
                          ELSE 'unchecked' END AS state
              FROM shared_source_workbooks b
              JOIN LATERAL (SELECT version,created_at,sheet_count,schedule_options FROM source_workbook_versions
                  WHERE site_id=b.site_id AND book_id=b.book_id ORDER BY version DESC LIMIT 1) w ON true
              WHERE b.site_id=:site AND (NOT :purchase_view OR (
                b.document_type='procurement_plan' AND b.schedule_checked_version=w.version
                AND b.schedule_result ? 'procurement'))
              UNION ALL
              SELECT NULL,c.import_id,c.filename,'maintenance_schedule',NULL,c.created_at,NULL,'{}'::jsonb,NULL,NULL,'unchecked'
              FROM regulation_catalog_imports c WHERE c.site_id=:site AND NOT :purchase_view AND NOT EXISTS (
                 SELECT 1 FROM shared_source_workbook_versions x WHERE x.site_id=c.site_id AND x.sha256=c.source_sha256)
                AND NOT EXISTS (SELECT 1 FROM deleted_catalogs d WHERE d.id=c.import_id)
            ), filtered AS (
              SELECT * FROM graphs WHERE (CAST(:kind AS text) IS NULL OR document_type=:kind)
                AND (:needle='' OR strpos(lower(filename COLLATE pg_catalog.pg_unicode_fast),:needle)>0)
            )
            SELECT count(*) AS total, coalesce((SELECT jsonb_agg(
                (to_jsonb(page) - 'schedule_options') || jsonb_build_object('systems', (
                    SELECT coalesce(jsonb_agg(s.name ORDER BY s.name,s.system_id),'[]'::jsonb)
                    FROM engineering_systems s
                    WHERE s.site_id=:site AND NOT :purchase_view AND EXISTS (
                        SELECT 1 FROM jsonb_each(coalesce(page.schedule_options->'sheets','{}'::jsonb)) AS choices
                        WHERE choices.value->>'system_id'=s.system_id::text
                          AND choices.value->>'included' IS DISTINCT FROM 'false'
                    )
                )) ORDER BY page.created_at DESC,page.filename,coalesce(page.book_id,page.catalog_id))
                FROM (SELECT * FROM filtered ORDER BY created_at DESC,filename,coalesce(book_id,catalog_id)
                      LIMIT 25 OFFSET :offset) page),'[]'::jsonb) AS items FROM filtered
            """), dict(site=v.principal.site_id, kind=kind, needle=q.strip().lower(), offset=offset,
                       purchase_view=purchase_view)).mappings().one()
        return dict(items=rows["items"], total=rows["total"], site=v.one("sites").name)

    @app.get(BASE + "/schedule-template")
    def schedule_template(v=Depends(views)):
        _read_guard(v)
        from .workbook_schedule import SCHEDULE_HEADERS, SCHEDULE_SHEET

        name = quote("Шаблон графика ППР.xlsx", safe="")
        return Response(write_workbook({SCHEDULE_SHEET: [SCHEDULE_HEADERS]}), media_type=XLSX_MIME, headers={
            **CACHE, "Content-Disposition": f"attachment; filename*=UTF-8''{name}",
        })

    @app.get(BASE + "/{book_id}/versions/{version}/schedule-check")
    def schedule_check(book_id: UUID, response: Response, version: int = Path(ge=1, le=2_147_483_647),
                       document_type: WorkbookType | None = None, v=Depends(views)):
        from .workbook_schedule import check_schedule

        response.headers.update(CACHE)
        if v.principal.role == "director" and document_type == "procurement_plan":
            result = v.session.scalar(text("""SELECT b.schedule_result FROM shared_source_workbooks b
                WHERE b.site_id=:site AND b.book_id=:book AND b.document_type='procurement_plan'
                AND b.schedule_checked_version=:version AND b.schedule_result ? 'procurement'
                AND :version=(SELECT max(w.version) FROM source_workbook_versions w
                    WHERE w.site_id=b.site_id AND w.book_id=b.book_id)"""),
                dict(site=v.principal.site_id, book=book_id, version=version))
            if result is None:
                raise _not_found()
            return dict(state="source_only", issue_count=result["issue_count"], procurement=result["procurement"])
        _read_guard(v)
        book = read_version(v, book_id, version, include_content=True)
        kind = document_type or book["document_type"]
        result = check_schedule(v, book_id, bytes(book["content"]), kind, book["schedule_options"])
        previous = v.session.execute(text("""SELECT schedule_checked_version,schedule_applied_version,schedule_result,
            CASE WHEN schedule_result ? 'preparation' THEN EXISTS (
                SELECT 1 FROM source_workbook_schedule_rows sr
                JOIN work_orders o USING(site_id,work_order_id)
                LEFT JOIN schedule_entries e USING(site_id,schedule_entry_id)
                WHERE sr.site_id=b.site_id AND sr.book_id=b.book_id
                  AND (o.revision<>sr.order_revision OR e.revision IS DISTINCT FROM sr.entry_revision)
            ) ELSE false END AS preparation_stale
            FROM source_workbooks b WHERE site_id=:site AND book_id=:book"""),
            dict(site=v.principal.site_id, book=book_id)).mappings().first()
        if previous is None:
            raise _not_found()
        saved_result = previous["schedule_result"] or {}
        if (kind == book["document_type"] and previous["schedule_checked_version"] == version
                and "preparation" in saved_result):
            pending = saved_result["preparation"]["unselected"] or saved_result["preparation"].get("issues", 0)
            stale = previous["preparation_stale"]
            result.update({key: saved_result[key] for key in
                           ("recognized", "added", "changed", "starts_on", "ends_on", "preparation")})
            result["state"] = "requires_review" if pending or stale else "current"
            issues = (saved_result["issues"] + result["issues"]) if pending else []
            if stale:
                issues.insert(0, dict(sheet="График ППР", row=None, column=None, offset=0,
                                      message="Часть нарядов изменилась после публикации. Сверьте актуальное состояние."))
            result.update(issues=issues[:100], issue_count=len(issues))
            return result
        if (kind == book["document_type"] and previous["schedule_checked_version"] == version
                and saved_result.get("state") == "update_failed"):
            result["state"] = "update_failed"
            result["issues"] = (saved_result["issues"] + result["issues"])[:100]
            result["issue_count"] += saved_result["issue_count"]
        if (result["state"] == "ready" and result["pending"] == 0 and kind == book["document_type"] and
                previous["schedule_applied_version"] == version):
            result["state"] = "current"
            if previous["schedule_checked_version"] == version and previous["schedule_result"]:
                result.update({key: previous["schedule_result"][key] for key in ("added", "changed")})
        return result

    @app.get(BASE, response_model=WorkbookPage)
    def list_workbooks(response: Response, offset: int = Query(0, ge=0, le=1_000_000), v=Depends(views)):
        _read_guard(v)
        response.headers.update(CACHE)
        params = dict(site=v.principal.site_id, offset=offset)
        items = v.session.execute(text(f"""
            SELECT {_FIELDS}
            FROM (SELECT * FROM shared_source_workbooks WHERE site_id=:site
                  ORDER BY created_at DESC,book_id LIMIT 25 OFFSET :offset) b
            JOIN LATERAL (SELECT version,sha256,size_bytes,created_by,created_at FROM source_workbook_versions
                          WHERE site_id=b.site_id AND book_id=b.book_id ORDER BY version DESC LIMIT 1) w ON true
            ORDER BY b.created_at DESC,b.book_id
        """), params).mappings().all()
        total = v.session.scalar(text("SELECT count(*) FROM shared_source_workbooks WHERE site_id=:site"), params)
        return dict(items=[dict(row) for row in items], total=total)

    @app.post(BASE, status_code=201, response_model=WorkbookVersion)
    def upload_workbook(response: Response, file: UploadFile = File(...),
                        document_type: WorkbookType | None = Form(None), v=Depends(views)):
        require_editor(v)
        result, inserted = store_original(v, file.filename or "", file.file.read(MAX_FILE + 1),document_type)
        response.headers.update(CACHE)
        if not inserted:
            response.status_code = 200
            response.headers["X-FixRate-Workbook-Duplicate"] = "1"
        return result

    @app.post(BASE + "/from-catalog/{catalog_id}", status_code=201, response_model=WorkbookVersion)
    def open_catalog(catalog_id: UUID, response: Response, v=Depends(views)):
        require_editor(v)
        found = v.session.execute(text("""
            SELECT filename,source_file FROM regulation_catalog_imports
            WHERE site_id=:site AND import_id=:catalog_id
        """), dict(site=v.principal.site_id, catalog_id=catalog_id)).mappings().first()
        if found is None:
            raise HTTPException(404, "Каталог не найден.")
        result, inserted = store_original(v, found["filename"], bytes(found["source_file"]),"maintenance_schedule")
        response.headers.update(CACHE)
        if not inserted:
            response.status_code = 200
        return result

    @app.post(BASE + "/from-registry", status_code=201, response_model=WorkbookVersion)
    def open_registry(response: Response, v=Depends(views)):
        require_editor(v)
        from .registry_excel import workbook_export

        result, inserted = store_original(v, "Реестр оборудования.xlsx", workbook_export(v),"registry")
        response.headers.update(CACHE)
        if not inserted:
            response.status_code = 200
        return result

    @app.get(BASE + "/{book_id}/versions", response_model=WorkbookPage)
    def list_versions(book_id: UUID, response: Response, offset: int = Query(0, ge=0, le=1_000_000), v=Depends(views)):
        _read_guard(v)
        response.headers.update(CACHE)
        params = dict(site=v.principal.site_id, book_id=book_id, offset=offset)
        total = v.session.scalar(text("""
            SELECT count(*) FROM shared_source_workbook_versions WHERE site_id=:site AND book_id=:book_id
        """), params)
        if not total:
            raise _not_found()
        items = v.session.execute(text(f"""
            SELECT {_FIELDS} FROM shared_source_workbooks b JOIN source_workbook_versions w USING(site_id,book_id)
            WHERE b.site_id=:site AND b.book_id=:book_id ORDER BY w.version DESC LIMIT 25 OFFSET :offset
        """), params).mappings().all()
        if not items and offset < total:
            raise _not_found()
        return dict(items=[dict(row) for row in items], total=total)

    @app.delete(BASE + "/{book_id}", status_code=204)
    def delete_workbook(book_id: UUID, expected_version: int = Query(ge=1, le=2_147_483_647), v=Depends(views)):
        require_editor(v)
        scope = dict(site=v.principal.site_id, book=book_id)
        with _edit(v, roles=("chief_engineer",), exact_roles=True, permission="edit_source_workbook"):
            try:
                current = lock_book(v, book_id)
            except HTTPException as error:
                if error.status_code != 404 or not v.session.scalar(text("""
                    SELECT 1 FROM audit_events WHERE site_id=:site AND entity_type='source_workbooks'
                      AND entity_id=:book AND action='delete' AND after_snapshot->>'version'=:version LIMIT 1
                """), dict(scope, version=str(expected_version))):
                    raise
                return Response(status_code=204, headers=CACHE)
            if current != expected_version:
                raise HTTPException(409, "Книга изменилась. Обновите список и подтвердите удаление ещё раз.")
            if v.session.scalar(text("""SELECT 1 FROM workbook_analysis_runs
                    WHERE site_id=:site AND book_id=:book LIMIT 1"""), scope):
                raise HTTPException(409, "DOCUMENT_ANALYSIS: книга используется как источник анализа. Удаление недоступно.")
            book = read_version(v, book_id, current)
            catalog_ids = v.session.scalars(text("""
                SELECT c.import_id FROM regulation_catalog_imports c
                WHERE c.site_id=:site AND EXISTS (SELECT 1 FROM source_workbook_versions w
                  WHERE w.site_id=:site AND w.book_id=:book AND w.sha256=c.source_sha256)
            """), scope).all()
            v.session.execute(text("DELETE FROM source_workbooks WHERE site_id=:site AND book_id=:book"), scope)
            _audit(v, "source_workbooks", book_id, "delete", dict(version=current, filename=book["filename"],
                   catalog_ids=list(map(str, catalog_ids))))
        return Response(status_code=204, headers=CACHE)

    @app.patch(BASE + "/{book_id}/type", response_model=WorkbookVersion)
    def set_document_type(book_id: UUID, command: WorkbookTypeInput, response: Response, v=Depends(views)):
        require_editor(v)
        response.headers.update(CACHE)
        with _edit(v, roles=("chief_engineer",), exact_roles=True, permission="edit_source_workbook"):
            current = lock_book(v, book_id)
            book = read_version(v, book_id, current)
            previous = book["document_type"]
            if previous == command.document_type:
                return book
            if previous != command.expected_type:
                raise HTTPException(409, "Тип документа уже был изменён.")
            change_type(v, book, command.document_type)
            return read_version(v, book_id, current)

    @app.get(BASE + "/{book_id}/versions/{version}/diff", response_model=WorkbookVersionDiff)
    def diff_versions(book_id: UUID, response: Response, version: int = Path(ge=1, le=2_147_483_647),
                      base_version: int = Query(ge=1, le=2_147_483_647), offset: int = Query(0, ge=0, le=401_000),
                      limit: int = Query(50, ge=1, le=100), summary_only: bool = Query(False), v=Depends(views)):
        _read_guard(v)
        rows = v.session.execute(text("""
            SELECT version,sha256,content FROM shared_source_workbook_versions
            WHERE site_id=:site AND book_id=:book AND version IN (:base,:target)
        """), dict(site=v.principal.site_id, book=book_id, base=base_version, target=version)).mappings()
        versions = {row["version"]: row for row in rows}
        if base_version not in versions or version not in versions:
            raise _not_found(headers=CACHE)
        response.headers.update(CACHE)
        return _version_diff(book_id, versions[base_version], versions[version], offset=offset, limit=limit,
                             summary_only=summary_only, deadline=monotonic() + 10, scope=v.principal.site_id)

    @app.post(BASE + "/{book_id}/versions/from-file/preview", response_model=WorkbookVersionDiff)
    def preview_file(book_id: UUID, response: Response, file: UploadFile = File(...),
                     expected_version: int = Form(ge=1, le=2_147_483_647), offset: int = Query(0, ge=0, le=401_000),
                     limit: int = Query(50, ge=1, le=100), summary_only: bool = Query(False), v=Depends(views)):
        require_editor(v)
        _guard(v, "chief_engineer", exact=True, permission="edit_source_workbook")
        base = v.session.execute(text("""
            SELECT latest.version AS latest_version, b.version,b.sha256,b.content
            FROM (SELECT version FROM shared_source_workbook_versions
                  WHERE site_id=:site AND book_id=:book ORDER BY version DESC LIMIT 1) latest
            LEFT JOIN source_workbook_versions b ON b.site_id=:site AND b.book_id=:book
                AND b.version=:expected AND latest.version=:expected
        """), dict(site=v.principal.site_id, book=book_id, expected=expected_version)).mappings().first()
        if base is None:
            raise _not_found(headers=CACHE)
        if base["latest_version"] != expected_version:
            raise HTTPException(409, "Версия книги уже изменилась. Проверьте последнюю версию.", headers=CACHE)
        deadline = monotonic() + 10
        content = file.file.read(MAX_FILE + 1)
        target = dict(version=None, sha256=sha256(content).hexdigest(), content=content)
        comparison = {} if target["sha256"] != base["sha256"] else None
        try:
            _, sheets = _checked(file.filename or "", content, comparison=comparison, deadline=deadline)
            _require_populated_workbook(sheets)
        except HTTPException as error:
            message = "Не удалось проверить файл Excel." if summary_only and error.status_code == 422 else error.detail
            raise HTTPException(error.status_code, message, headers=CACHE) from None
        response.headers.update(CACHE)
        return _version_diff(book_id, base, target, offset=offset, limit=limit, summary_only=summary_only, deadline=deadline,
                             parsed_target=(sheets, comparison) if comparison is not None else None,
                             scope=v.principal.site_id)

    @app.post(BASE + "/{book_id}/versions/from-file", status_code=201, response_model=WorkbookVersion)
    def append_file(book_id: UUID, response: Response, file: UploadFile = File(...),
                    expected_version: int = Form(ge=1, le=2_147_483_647),
                    idempotency_key: UUID = Form(...), v=Depends(views)):
        require_editor(v)
        content = file.file.read(MAX_FILE + 1)
        _, sheets = _checked(file.filename or "", content)
        checksum = sha256(content).hexdigest()
        response.headers.update(CACHE)
        intent = dict(base_version=expected_version, sha256=checksum)
        identity = uuid5(NAMESPACE_URL, f"fixrate:workbook-file:{v.principal.site_id}:{v.principal.user_id}:{book_id}:{idempotency_key}")
        with _edit(v, roles=("chief_engineer",), exact_roles=True, permission="edit_source_workbook"):
            current = lock_book(v, book_id)
            previous = v.rows("audit_events", audit_event_id=identity)
            if previous:
                event = previous[0].after_snapshot
                if event["intent"] != intent:
                    raise HTTPException(409, "Ключ повторной записи использован с другим файлом или версией.")
                response.status_code = 200
                return read_version(v, book_id, event["version"])
            if current != expected_version:
                raise HTTPException(409, "Версия книги уже изменилась. Проверьте последнюю версию.")
            _require_populated_workbook(sheets)
            result = append_version(v, book_id, current, content, checksum, sheet_count=len(sheets))
            if result["version"] != current:
                from .workbook_grid import link_registry_rows

                link_registry_rows(v, book_id, result["version"], sheets)
            if result["version"] == current:
                response.status_code = 200
            v.repo.add("audit_events", audit_event_id=identity, site_id=v.principal.site_id, actor_type="user",
                       actor_user_id=v.principal.user_id, entity_type="source_workbooks", entity_id=book_id,
                       action="save_from_file", after_snapshot=dict(intent=intent, version=result["version"]))
            return result

    @app.get(BASE + "/{book_id}/versions/{version}/xlsx")
    def download_workbook(book_id: UUID, version: int = Path(ge=1, le=2_147_483_647),
                          include_analysis: bool = Query(False), v=Depends(views)):
        _read_guard(v)
        row = read_version(v, book_id, version, include_content=True, include_analysis=include_analysis)
        filename = row["filename"] if version == 1 else f"{row['filename'][:-5]}-v{version}.xlsx"
        return Response(bytes(row["content"]), media_type=XLSX_MIME, headers={
            **CACHE, "X-Content-Type-Options": "nosniff",
            "Content-Disposition": f"""attachment; filename="workbook.xlsx"; filename*=UTF-8''{quote(filename, safe="")}""",
        })

    @app.get(BASE + "/{book_id}/versions/{version}", response_model=WorkbookVersion)
    def version_details(book_id: UUID, response: Response, version: int = Path(ge=1, le=2_147_483_647),
                        include_analysis: bool = Query(False), v=Depends(views)):
        _read_guard(v)
        response.headers.update(CACHE)
        return read_version(v, book_id, version, include_analysis=include_analysis)

    @app.post(BASE + "/{book_id}/versions/{version}/catalog", status_code=201, response_model=CatalogSaved)
    def catalog_from_version(book_id: UUID, response: Response, version: int = Path(ge=1, le=2_147_483_647), v=Depends(views)):
        require_editor(v)
        row = read_version(v, book_id, version, include_content=True)
        content = bytes(row["content"])
        data = inspect_catalog(content)
        with _edit(v, roles=("chief_engineer",), exact_roles=True, permission="edit_source_workbook"):
            lock_book(v, book_id)
            exact = read_version(v, book_id, version, include_content=True)
            if (bytes(exact["content"]) != content or exact["sha256"] != sha256(content).hexdigest()
                    or data["source_sha256"] != exact["sha256"]):
                raise HTTPException(409, "Версия книги изменилась. Повторите проверку каталога.")
            result = persist_draft(v, exact["filename"], content, data)
            record_catalog_source(v, exact, result["import_id"], data)
        response.headers.update(CACHE)
        if result["already_saved"]:
            response.status_code = 200
        return result

    @app.get(BASE + "/{book_id}/versions/{version}/catalog/preview", response_model=CatalogPreview)
    def preview_catalog_from_version(book_id: UUID, response: Response, version: int = Path(ge=1, le=2_147_483_647),
                                     v=Depends(views)):
        _read_guard(v)
        row = read_version(v, book_id, version, include_content=True)
        response.headers.update(CACHE)
        return preview_payload(v, inspect_catalog(bytes(row["content"])))

    @app.post(BASE + "/{book_id}/versions/{version}/restore", status_code=201)
    def restore_version(book_id: UUID, response: Response, version: int = Path(ge=1, le=2_147_483_647),
                        include_analysis: bool = Query(True), v=Depends(views)):
        require_editor(v)
        response.headers.update(CACHE)
        site, actor = v.principal.site_id, v.principal.user_id
        with _edit(v, roles=("chief_engineer",), exact_roles=True, permission="edit_source_workbook"):
            latest = lock_book(v, book_id)
            src = read_version(v, book_id, version, include_content=True, include_analysis=include_analysis)
            content = bytes(src["content"])
            next_ver = latest + 1
            v.session.execute(text("""
                INSERT INTO source_workbook_versions (site_id,book_id,version,sha256,content,created_by,sheet_count)
                VALUES (:site,:book_id,:ver,:sha,:content,:actor,:count)
            """), dict(site=site, book_id=book_id, ver=next_ver, sha=src["sha256"],
                       content=content, actor=actor, count=src["sheet_count"]))
            _audit(v, "source_workbooks", book_id, "restore",
                   {"from_version": version, "to_version": next_ver, "sha256": src["sha256"]})
        return dict(book_id=str(book_id), version=next_ver, sha256=src["sha256"])
