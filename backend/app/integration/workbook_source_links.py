"""Confirm exact row-to-edition links without interpreting marks or publishing work."""

import json
from datetime import date
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import Depends, HTTPException, Query, Response
from fastapi.encoders import jsonable_encoder
from sqlalchemy import text

from app.schemas.workbook_preparation import SourceRowLinkTarget, SourceRowLinksPreview, SourceRowLinksSave
from .management import _edit
from .registry import lock_registry_catalog
from .workbook_preparation import PREPARATION, Version, _digest, _saved, _source
from .workbook_preparation_source import inspect_source_links
from .workbooks import CACHE, lock_book, read_version, require_editor


LINKS = PREPARATION + "/row-links"
_TARGET_FIELDS = tuple(SourceRowLinkTarget.model_fields)
_CHOICE_FIELDS = """
    SELECT b.binding_id, b.revision AS binding_revision, b.equipment_id, b.maintenance_rule_id,
           r.operation_template_id, r.regulation_edition_id, r.rule_version, d.edition_code,
           e.asset_code,e.name AS asset_name,s.name AS system_name,
           coalesce(nullif(r.schedule_parameters->'operation_metadata'->>'code',''),o.code) AS operation_code,
           coalesce(nullif(r.schedule_parameters->'operation_metadata'->>'title',''),o.title) AS operation_name,
           greatest(b.valid_from, r.active_from, d.effective_from) AS effective_from,
           least(b.valid_to, r.active_until, d.effective_to) AS effective_until
"""
_ELIGIBLE_JOINS = """
    FROM rule_equipment b
    JOIN equipment e USING (site_id,equipment_id)
    JOIN engineering_systems s ON (s.site_id,s.system_id)=(b.site_id,b.system_id)
    JOIN maintenance_rules r ON (r.site_id,r.maintenance_rule_id)=(b.site_id,b.maintenance_rule_id)
    JOIN operation_templates o ON (o.site_id,o.operation_template_id)=(r.site_id,r.operation_template_id)
    JOIN regulation_editions d ON (d.site_id,d.regulation_edition_id)=(r.site_id,r.regulation_edition_id)
    JOIN regulation_documents doc ON (doc.site_id,doc.regulation_document_id)=(d.site_id,d.regulation_document_id)
    WHERE b.site_id=:site AND e.status='active' AND s.is_active AND o.is_active
      AND r.publication_status='published' AND d.is_approved AND doc.source_kind<>'demo'
      AND NOT (r.schedule_parameters ? 'catalog_publication_id')
      AND r.data_origin<>'synthetic_demo' AND coalesce(e.properties->>'data_origin','customer')<>'synthetic_demo'
      AND greatest(b.valid_from, r.active_from, d.effective_from)<=:checked_on
      AND (least(b.valid_to, r.active_until, d.effective_to) IS NULL
           OR :checked_on<=least(b.valid_to, r.active_until, d.effective_to))
"""

_ELIGIBLE = _CHOICE_FIELDS + _ELIGIBLE_JOINS
_NORM_ELIGIBLE = _CHOICE_FIELDS + """
           ,r.norm_hours,r.norm_hours_basis,r.schedule_parameters->>'norm_unit' AS norm_unit,
           r.schedule_parameters->>'methodology_ref' AS methodology_ref,
           doc.regulation_document_id,r.source_ref AS rule_source_ref,d.source_sha256 AS edition_sha256
""" + _ELIGIBLE_JOINS

_CURRENT = """ AND NOT EXISTS (
    SELECT 1 FROM source_workbook_row_links newer
    WHERE (newer.site_id,newer.book_id,newer.version,newer.sheet,newer.source_row)=
          (l.site_id,l.book_id,l.version,l.sheet,l.source_row) AND newer.supersedes_revision=l.revision
)"""


def _scope(v, book_id, version):
    return dict(site=v.principal.site_id, book=book_id, version=version)


def _page(records, offset, limit):
    return dict(items=records[:limit], next_offset=offset+limit if len(records) > limit else None)


def _public_link(row):
    return dict(
        book_id=row["book_id"], version=row["version"], sheet=row["sheet"], row=row["source_row"],
        header_row=row["header_row"], address=row["address"], revision=row["revision"],
        source_sha256=row["source_sha256"], supersedes_revision=row["supersedes_revision"],
        target={key: row[key] for key in _TARGET_FIELDS}, rule_version=row["rule_version"], edition_code=row["edition_code"],
        checked_on=row["checked_on"], reason=row["reason"], author_id=row["author_id"], confirmed_at=row["confirmed_at"],
        **row["provenance"],
    )


def _checked_links(v, book, scope, command, *, lock=False):
    if command.source_sha256 != book["sha256"]:
        raise HTTPException(409, "Версия источника изменилась. Выберите сохранённую книгу заново.")
    try:
        anchors = inspect_source_links(bytes(book["content"]), sheet=command.sheet, manual=command.manual)
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    if lock:
        lock_registry_catalog(v.session, scope["site"])
    targets = v.session.execute(text(_ELIGIBLE + """
        AND b.binding_id=ANY(CAST(:bindings AS uuid[])) ORDER BY b.binding_id
    """ + (" FOR SHARE OF b,e,s,r,o,d,doc" if lock else "")), dict(
        site=scope["site"], checked_on=command.checked_on, bindings=sorted({row.target.binding_id for row in command.rows}),
    )).mappings()
    by_id = {row["binding_id"]: row for row in targets}
    existing = dict(v.session.execute(text("""
        SELECT l.source_row,l.revision FROM source_workbook_row_links l
        WHERE l.site_id=:site AND l.book_id=:book AND l.version=:version AND l.sheet=:sheet
          AND l.source_row=ANY(CAST(:rows AS int[]))
    """+_CURRENT), dict(scope, sheet=command.sheet, rows=[row.row for row in command.rows])).all())
    links, issues = [], []
    for row in sorted(command.rows, key=lambda value: value.row):
        source = anchors.get((row.header_row, row.row, row.address))
        target = by_id.get(row.target.binding_id)
        if source is None:
            code, message = "source_anchor", "Строка и ячейка не совпадают с видимой операцией исходного листа."
        elif target is None or any(target[key] != getattr(row.target, key) for key in _TARGET_FIELDS):
            code, message = "target_changed", "Выбранная редакция недоступна на дату сверки или изменилась."
        elif row.supersedes_revision != existing.get(row.row):
            code, message = "link_changed", "Ссылка строки изменилась. Сначала сверьте сохранённое сопоставление."
        else:
            links.append(dict(row=row.row, header_row=row.header_row, target=row.target.model_dump(),
                              supersedes_revision=row.supersedes_revision, rule_version=target["rule_version"],
                              edition_code=target["edition_code"], **source))
            continue
        issues.append(dict(code=code, message=message, sheet=command.sheet, row=row.row, address=row.address))
    return links, issues


def register_routes(app, views):
    @app.get(LINKS)
    def list_links(book_id: UUID, version: Version, response: Response,
                   sheet: str | None = Query(None, min_length=1, max_length=255), checked_on: date | None = None,
                   q: str = Query("", max_length=120), history: bool = False,
                   recorded_revision: int | None = Query(None, ge=1, le=2_147_483_647),
                   rows: list[int] | None = Query(None, max_length=300),
                   offset: int = Query(0, ge=0, le=100_000), limit: int = Query(25, ge=1, le=100), v=Depends(views)):
        require_editor(v)
        response.headers.update(CACHE)
        scope = _scope(v, book_id, version)
        if (checked_on is None) == (sheet is None):
            raise HTTPException(422, "Выберите лист для истории или дату для поиска редакций.", headers=CACHE)
        if rows and (history or recorded_revision or checked_on or offset or any(not 2<=row<=1_048_576 for row in rows)):
            raise HTTPException(422, "Для выбранных строк доступно только чтение действующих связей.", headers=CACHE)
        revision, _ = _saved(v, scope)
        if checked_on is not None:
            _source(v, book_id, version, include_content=False)
            choices = v.session.execute(text("""
                SELECT * FROM (""" + _ELIGIBLE + """) editions
                WHERE :q='' OR strpos(lower(concat_ws(' ',asset_code,asset_name,system_name,
                    operation_code,operation_name,edition_code)),lower(:q))>0
                ORDER BY asset_code,operation_code,rule_version,binding_id OFFSET :offset LIMIT :limit
            """), dict(site=scope["site"], checked_on=checked_on, q=q.strip(), offset=offset, limit=limit+1)).mappings()
            return dict(revision=revision, **_page([dict(row) for row in choices], offset, limit))
        read_version(v, book_id, version)
        records = v.session.execute(text("""
            SELECT l.* FROM source_workbook_row_links l
            WHERE l.site_id=:site AND l.book_id=:book AND l.version=:version AND l.sheet=:sheet
        """ + (" AND l.revision=:recorded" if recorded_revision else "" if history else _CURRENT)
            + (" AND l.source_row=ANY(CAST(:rows AS int[]))" if rows else "") + """
            ORDER BY l.source_row,l.revision DESC OFFSET :offset LIMIT :limit
        """), dict(scope, sheet=sheet, offset=offset, limit=len(rows) if rows else limit+1,
                  recorded=recorded_revision, rows=rows)).mappings()
        found = [_public_link(row) for row in records]
        return dict(revision=revision, **_page(found, offset, len(rows) if rows else limit))

    @app.post(LINKS + "/preview")
    def preview_links(book_id: UUID, version: Version, command: SourceRowLinksPreview, response: Response, v=Depends(views)):
        require_editor(v)
        book = _source(v, book_id, version)
        scope = _scope(v, book_id, version)
        latest = v.session.scalar(text("""
            SELECT max(version) FROM source_workbook_versions WHERE site_id=:site AND book_id=:book
        """), scope)
        if latest != version:
            raise HTTPException(409, "Версия книги изменилась. Откройте актуальную версию.", headers=CACHE)
        revision, _ = _saved(v, scope)
        if revision != command.expected_revision:
            raise HTTPException(409, "Сопоставление изменилось. Сверьте сохранённые ссылки.", headers=CACHE)
        links, issues = _checked_links(v, book, scope, command)
        response.headers.update(CACHE)
        return dict(source_sha256=book["sha256"], revision=revision, can_confirm=not issues, links=links, issues=issues)

    @app.post(LINKS)
    def save_links(book_id: UUID, version: Version, command: SourceRowLinksSave, response: Response, v=Depends(views)):
        require_editor(v)
        response.headers.update(CACHE)
        scope = _scope(v, book_id, version)
        actor = v.principal.user_id
        identity = uuid5(NAMESPACE_URL, f"fixrate:source-row-links:{scope['site']}:{actor}:{book_id}:{command.request_id}")
        digest = _digest(dict(version=version, command=command.model_dump(mode="json")))
        with _edit(v, roles=("chief_engineer",), exact_roles=True, permission="edit_source_workbook"):
            latest = lock_book(v, book_id)
            if previous := v.rows("audit_events", audit_event_id=identity):
                snapshot = previous[0].after_snapshot
                if snapshot["digest"] != digest:
                    raise HTTPException(409, "Этот запрос уже использован для другого сопоставления.")
                return snapshot["response"]
            if latest != version:
                raise HTTPException(409, "Версия книги изменилась. Откройте актуальную версию.")
            book = _source(v, book_id, version)
            revision, _ = _saved(v, scope)
            if revision != command.expected_revision:
                raise HTTPException(409, "Сопоставление изменилось. Сверьте сохранённые ссылки.")
            links, issues = _checked_links(v, book, scope, command, lock=True)
            if issues:
                issue = issues[0]
                raise HTTPException(422 if issue["code"] == "source_anchor" else 409,
                                    f"Строка {issue['row']}: {issue['message']}")
            next_revision = revision + 1
            v.session.execute(text("""
                INSERT INTO source_workbook_preparations(site_id,book_id,version,revision,settings,updated_by)
                VALUES (:site,:book,:version,:revision,'{}'::jsonb,:actor)
                ON CONFLICT (site_id,book_id,version) DO UPDATE SET revision=EXCLUDED.revision
            """), dict(scope, revision=next_revision, actor=actor))
            common = dict(scope, revision=next_revision, sheet=command.sheet, sha256=command.source_sha256,
                          checked_on=command.checked_on, reason=command.reason, actor=actor)
            v.session.execute(text("""
                INSERT INTO source_workbook_row_links (
                    site_id,book_id,version,sheet,source_row,header_row,address,revision,supersedes_revision,
                    source_sha256,provenance,binding_id,binding_revision,equipment_id,operation_template_id,
                    maintenance_rule_id,regulation_edition_id,rule_version,edition_code,checked_on,reason,author_id)
                VALUES (:site,:book,:version,:sheet,:row,:header_row,:address,:revision,:supersedes_revision,
                    :sha256,CAST(:provenance AS jsonb),:binding_id,:binding_revision,:equipment_id,:operation_template_id,
                    :maintenance_rule_id,:regulation_edition_id,:rule_version,:edition_code,:checked_on,:reason,:actor)
            """), [dict(common, **link["target"], row=link["row"], header_row=link["header_row"], address=link["address"],
                        supersedes_revision=link["supersedes_revision"], rule_version=link["rule_version"],
                        edition_code=link["edition_code"], provenance=json.dumps(dict(
                            rule=link["rule"], range=link["range"], norm_source=link["norm_source"],
                            manual=command.manual.model_dump(mode="json") if command.manual else None))) for link in links])
            recorded = v.session.execute(text("""
                SELECT * FROM source_workbook_row_links WHERE site_id=:site AND book_id=:book AND version=:version
                AND sheet=:sheet AND revision=:revision ORDER BY source_row
            """), common).mappings()
            receipt = jsonable_encoder(dict(applied=False, revision=next_revision, confirmed_count=len(links),
                                            links=[_public_link(row) for row in recorded]))
            v.repo.add("audit_events", audit_event_id=identity, site_id=scope["site"], actor_type="user",
                       actor_user_id=actor, entity_type="source_workbooks", entity_id=book_id,
                       action="confirm_source_row_links", after_snapshot=dict(digest=digest, response=receipt))
            return receipt
