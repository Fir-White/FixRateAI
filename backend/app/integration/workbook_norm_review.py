"""Review one missing XLSX norm without writing a regulation or normative plan."""

import json
from typing import Annotated
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import Depends, HTTPException, Path, Query, Response
from fastapi.encoders import jsonable_encoder
from sqlalchemy import text

from app.schemas.workbook_preparation import WorkbookNormReviewCommand
from .management import _edit
from .registry import lock_registry_catalog
from .workbook_preparation import Version, _digest
from .workbook_source_links import LINKS, _NORM_ELIGIBLE, _TARGET_FIELDS, _scope
from .workbooks import CACHE, lock_book, read_version, require_editor


NORM_REVIEW = LINKS + "/{row}/norm-review"
Row = Annotated[int, Path(ge=2, le=1_048_576)]
Sheet = Annotated[str, Query(min_length=1, max_length=255)]
LinkRevision = Annotated[int, Query(ge=1, le=2_147_483_647)]
_WHERE = """site_id=:site AND book_id=:book AND version=:version
            AND sheet=:sheet AND source_row=:row AND link_revision=:link_revision"""
_UNFILLED = frozenset({"missing", "blank", "unmapped", "error"})
_UNIT_BASIS = {"person_hour": "total_person_hours", "elapsed_hour": "per_person"}


def _link(v, scope):
    found = v.session.execute(text("""
        SELECT l.*, NOT EXISTS (
            SELECT 1 FROM source_workbook_row_links n
            WHERE (n.site_id,n.book_id,n.version,n.sheet,n.source_row)=
                  (l.site_id,l.book_id,l.version,l.sheet,l.source_row) AND n.supersedes_revision=l.revision
        ) AS current_link
        FROM source_workbook_row_links l
        WHERE l.site_id=:site AND l.book_id=:book AND l.version=:version AND
              l.sheet=:sheet AND l.source_row=:row AND l.revision=:link_revision
    """), scope).mappings().first()
    if found is None:
        raise HTTPException(404, "Подтверждённая связь строки не найдена.", headers=CACHE)
    return found


def _source_fact(link):
    return dict(book_id=link["book_id"], version=link["version"], source_sha256=link["source_sha256"],
                sheet=link["sheet"], row=link["source_row"], link_revision=link["revision"],
                anchor_address=link["address"], norm_source=link["provenance"]["norm_source"])


def _candidate(v, link, binding_id, *, pinned=None, lock=False):
    target = v.session.execute(text(_NORM_ELIGIBLE + """
        AND b.binding_id=:binding AND e.equipment_id=:equipment AND r.operation_template_id=:operation
    """+(" FOR SHARE OF b,e,s,r,o,d,doc" if lock else "")), dict(
        site=link["site_id"], checked_on=link["checked_on"], binding=binding_id,
        equipment=link["equipment_id"], operation=link["operation_template_id"],
    )).mappings().first()
    if target is None or any(str(target[key]) != str(pinned[key]) for key in _TARGET_FIELDS if pinned is not None):
        return None
    value, unit, basis = target["norm_hours"], target["norm_unit"], target["norm_hours_basis"]
    if (value is None or not value.is_finite() or value <= 0 or _UNIT_BASIS.get(unit) != basis
            or not (target["methodology_ref"] or "").strip() or not (target["rule_source_ref"] or "").strip()):
        return None
    evidence = {key:target[key] for key in (*_TARGET_FIELDS, "rule_version", "edition_code","regulation_document_id","asset_code","operation_name",
                                          "methodology_ref","rule_source_ref","edition_sha256","effective_from","effective_until",
                                          "norm_hours_basis")}
    evidence["checked_on"] = link["checked_on"]
    data = jsonable_encoder(dict(value=str(value), unit=unit, scope="per_asset", evidence=evidence))
    return dict(id=_digest(dict(source=_source_fact(link), **data)), **data)


def _records(v, scope, *, history=False, offset=0, recorded_revision=None):
    sql = "SELECT revision,action,previous_candidate,reviewed_candidate,reason,author_id,decided_at FROM source_workbook_norm_reviews WHERE "+_WHERE
    latest = v.session.execute(text(sql+" ORDER BY revision DESC LIMIT 1"), scope).mappings().first()
    records = None
    if history:
        records = [dict(row) for row in v.session.execute(text(sql+" ORDER BY revision OFFSET :offset LIMIT 101"),
                                                         dict(scope, offset=offset)).mappings()]
    elif recorded_revision is not None:
        records = [dict(row) for row in v.session.execute(text(sql+" AND revision=:recorded"),
                                                         dict(scope, recorded=recorded_revision)).mappings()]
    return latest, records


def _current_candidate(v, link, latest, *, lock=False):
    if latest and latest["reviewed_candidate"] is None:
        return None
    if latest:
        recorded = latest["reviewed_candidate"]
        pinned = recorded["evidence"]
        return _candidate(v, link, UUID(pinned["binding_id"]), pinned=pinned, lock=lock)
    return _candidate(v, link, link["binding_id"], pinned=link, lock=lock)


def _receipt(row, source):
    return jsonable_encoder(dict(**row, source=source, affects_normative=False))


def register_routes(app, views):
    @app.get(NORM_REVIEW)
    def read_review(book_id: UUID, version: Version, row: Row, sheet: Sheet, link_revision: LinkRevision, response: Response,
                    replacement_binding_id: UUID | None = None, history: bool = False,
                    recorded_revision: int | None = Query(None, ge=1, le=2_147_483_647),
                    offset: int = Query(0, ge=0, le=100_000), v=Depends(views)):
        require_editor(v)
        book = read_version(v, book_id, version)
        scope = dict(_scope(v, book_id, version), sheet=sheet, row=row, link_revision=link_revision)
        link = _link(v, scope)
        source = _source_fact(link)
        latest, records = _records(v, scope, history=history, offset=offset, recorded_revision=recorded_revision)
        candidate = None
        latest_version = v.session.scalar(text("""
            SELECT max(version) FROM source_workbook_versions WHERE site_id=:site AND book_id=:book
        """), scope)
        status = "UNKNOWN"
        if not link["current_link"] or latest_version != version or book["document_type"] != "maintenance_schedule":
            status = "HISTORICAL"
        elif source["norm_source"]["state"] not in _UNFILLED:
            status = "NOT_APPLICABLE"
        else:
            current = _current_candidate(v, link, latest)
            if replacement_binding_id is None:
                candidate = current
            elif current and current["evidence"]["binding_id"] != str(replacement_binding_id):
                candidate = _candidate(v, link, replacement_binding_id)
        response.headers.update(CACHE)
        result = dict(source=source, decision_revision=latest["revision"] if latest else 0,
                      last_decision=_receipt(latest, source) if latest else None,
                      status="CANDIDATE" if candidate else status, candidate=candidate, affects_normative=False)
        if history:
            result.update(history=[_receipt(record, source) for record in records[:100]],
                          next_offset=offset+100 if len(records)>100 else None)
        elif recorded_revision is not None:
            result["recorded_decision"] = _receipt(records[0], source) if records else None
        return result

    @app.post(NORM_REVIEW)
    def save_review(book_id: UUID, version: Version, row: Row, sheet: Sheet, link_revision: LinkRevision, command: WorkbookNormReviewCommand,
                    response: Response, v=Depends(views)):
        require_editor(v)
        response.headers.update(CACHE)
        actor = v.principal.user_id
        scope = dict(_scope(v, book_id, version), sheet=sheet, row=row, link_revision=link_revision)
        identity = uuid5(NAMESPACE_URL, f"fixrate:norm-review:{scope['site']}:{actor}:{book_id}:{command.request_id}")
        digest = _digest(dict(version=version, sheet=sheet, row=row, link_revision=link_revision, command=command.model_dump(mode="json")))
        with _edit(v, roles=("chief_engineer",), exact_roles=True, permission="edit_source_workbook"):
            latest_version = lock_book(v, book_id)
            if previous := v.rows("audit_events", audit_event_id=identity):
                result = previous[0].after_snapshot
                if result["digest"] != digest:
                    raise HTTPException(409, "Ключ повтора уже использован для другого решения.")
                return result["response"]
            if latest_version != version:
                raise HTTPException(409, "Версия источника изменилась.")
            if read_version(v, book_id, version)["document_type"] != "maintenance_schedule":
                raise HTTPException(409, "Тип книги изменился. Решение не записано.")
            link = _link(v, scope)
            if not link["current_link"]:
                raise HTTPException(409, "Подтверждённая связь строки заменена.")
            if link["provenance"]["norm_source"]["state"] not in _UNFILLED:
                raise HTTPException(409, "Сверка пробела недоступна для этой ячейки.")
            previous, _ = _records(v, scope)
            current_revision = previous["revision"] if previous else 0
            if command.expected_revision != current_revision:
                raise HTTPException(409, "Решение изменилось. Сверьте историю.")
            lock_registry_catalog(v.session, scope["site"])
            current = _current_candidate(v, link, previous, lock=True)
            if current is None or current["id"] != command.candidate_id:
                raise HTTPException(409, "Подтверждаемое основание недоступно или изменилось.")
            selected = current if command.action == "accept" else None
            if command.action == "correct":
                selected = _candidate(v, link, command.replacement_binding_id, lock=True)
                if selected is None or selected["id"] == current["id"] or selected["id"] != command.replacement_candidate_id:
                    raise HTTPException(409, "Альтернативное основание недоступно или изменилось.")
            saved = v.session.execute(text("""
                INSERT INTO source_workbook_norm_reviews(site_id,book_id,version,sheet,source_row,link_revision,
                    revision,action,previous_candidate,reviewed_candidate,reason,author_id)
                VALUES (:site,:book,:version,:sheet,:row,:link_revision,:revision,:action,CAST(:previous AS jsonb),
                    CAST(:selected AS jsonb),:reason,:actor)
                RETURNING revision,action,previous_candidate,reviewed_candidate,reason,author_id,decided_at
            """), dict(scope, revision=current_revision+1, action=command.action, previous=json.dumps(current, ensure_ascii=False),
                       selected=json.dumps(selected, ensure_ascii=False) if selected else None, reason=command.reason, actor=actor)).mappings().one()
            receipt = _receipt(saved, _source_fact(link))
            v.repo.add("audit_events", audit_event_id=identity, site_id=scope["site"], actor_type="user",
                       actor_user_id=actor, entity_type="source_workbooks", entity_id=book_id,
                       action="review_workbook_norm", after_snapshot=dict(digest=digest, response=receipt))
            return receipt
