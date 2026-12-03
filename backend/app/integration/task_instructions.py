"""Authorized instructions for an order, pinned when issued."""
from hashlib import sha256
import json
from typing import Literal
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from app.db.session import service_transaction
from app.security.sessions import SQL_ROLES, authenticate
from ml_service.app.rag import AntiHallucinationGuardrail, Citation, RetrievalQuery
from .technical_instructions import CACHE, _not_found, _params, _read
from .management import PREFIX, _edit, _guard

SNAPSHOT_KEY = "instruction_revisions"
TASK_INSTRUCTIONS = PREFIX + "/tasks/{task_id}/instructions"
CHANGE = PREFIX + "/tasks/{task_id}/instruction-change"
PROPOSALS = CHANGE + "/proposals"
CONFIRM_PERMISSION = "confirm_task_instructions"
PROPOSE_EVENT = "propose_started_instruction_change"
ACCEPT_EVENT = "accept_started_instruction_change"
PROPOSAL_NOTICE_PREFIX = "started-instructions:"
MAX_INSTRUCTIONS = 100
MISSING = ("Для наряда не найден утверждённый документ. Сверьте требования с ответственным инженером. "
           "Отсутствие документа не разрешает выполнять потенциально опасную работу.")
READ_ROLES = ("chief_engineer", "engineer", "executor")


def _scope(order):
    return "frozen" if (SNAPSHOT_KEY in order.operation_snapshot or order.started_at is not None
                        or order.status not in ("draft", "clarification", "assigned")) else "current"


def instruction_lock(v, *, write=False):
    lock = "pg_advisory_xact_lock" if write else "pg_advisory_xact_lock_shared"
    v.session.execute(text(f"SELECT {lock}(hashtextextended(:key,0))"),
                      {"key": f"technical-instructions:{v.principal.site_id}"})


def _check_count(count):
    if count > MAX_INSTRUCTIONS:
        raise HTTPException(409, "Для наряда подходит слишком много инструкций. Уточните привязки и согласуйте набор.")

def applicable(v, operation_id, equipment_ids):
    rows = v.session.execute(text("""
        SELECT * FROM applicable_technical_instructions(:site,:operation,CAST(:equipment_ids AS uuid[]),
            CAST(statement_timestamp() AT TIME ZONE :timezone AS date))
        ORDER BY title,document_id LIMIT :limit
    """), _params(v, operation=operation_id, equipment_ids=equipment_ids,
                  timezone=v.principal.timezone, limit=MAX_INSTRUCTIONS + 1)).mappings().all()
    _check_count(len(rows))
    return [dict(document_id=str(row["document_id"]), revision=row["revision"], title=row["title"],
                 edition_label=row["edition_label"], effective_from=row["effective_from"].isoformat(),
                 equipment_id=str(row["equipment_id"]) if row["equipment_id"] else None)
            for row in rows]


def _applicable(v, order):
    rule = order.rule
    if rule is None:
        return []
    equipment_ids = [asset.equipment_id for asset in v.rows("work_order_equipment", work_order_id=order.work_order_id)]
    return applicable(v, rule.operation_template_id, equipment_ids)


def for_order(v, order):
    state = _scope(order)
    items = _applicable(v, order) if state == "current" else order.operation_snapshot.get(SNAPSHOT_KEY, [])
    _check_count(len(items))
    return {"scope": state, "items": items, "warning": None if items else MISSING}


def freeze_for_issue(v, order):
    if _scope(order) == "current":
        instruction_lock(v)
        order.operation_snapshot = {**order.operation_snapshot, SNAPSHOT_KEY: _applicable(v, order)}
    else:
        _check_count(len(order.operation_snapshot.get(SNAPSHOT_KEY, [])))


def freeze_published(v, task_ids):
    if task_ids:
        instruction_lock(v)
        count = v.session.scalar(text("SELECT pin_issued_instruction_snapshots(:site,CAST(:tasks AS uuid[]))"),
                                 _params(v, tasks=task_ids))
        _check_count(count)


class InstructionChangeConfirm(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    expected_revision: int = Field(strict=True, gt=0)
    preview_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    request_id: UUID
    reason: str = Field(min_length=1, max_length=1000)


class StartedInstructionConsent(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    expected_revision: int = Field(strict=True, gt=0)
    execution_id: UUID


class StartedInstructionProposal(StartedInstructionConsent):
    request_id: UUID
    reason: str = Field(min_length=1, max_length=1000)
    preview_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


def _digest(payload):
    return sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _change_preview(v, order):
    if (order.status != "assigned" or order.started_at is not None
            or v.rows("work_reports", work_order_id=order.work_order_id)):
        raise HTTPException(409, "Можно заменить инструкции только в назначенном, ещё не начатом наряде.")
    if SNAPSHOT_KEY not in order.operation_snapshot:
        raise HTTPException(409, "У наряда нет закреплённого набора инструкций.")
    before = order.operation_snapshot[SNAPSHOT_KEY]
    after = _applicable(v, order)
    result = dict(task_id=str(order.work_order_id), expected_revision=order.revision, before=before, after=after,
                  can_apply=before != after)
    return {**result, "preview_digest": _digest(result)}


def _confirm_change(v, task_id, command, request):
    _guard(v, "chief_engineer", exact=True, permission=CONFIRM_PERMISSION)
    from .assignments import _lock
    with service_transaction(v.session):
        order = v.task(task_id, lock=True)
        assignments = _lock(v, "work_assignments", work_order_id=task_id)
        workers = {row.user_id for row in assignments if row.status not in ("cancelled", "declined")}
        # The notification FK must not lock a recipient after equipment is locked.
        with _edit(v, workers=workers, roles=("chief_engineer",), exact_roles=True,
                   permission=CONFIRM_PERMISSION, _owns_transaction=False):
            principal = v.principal
            current = authenticate(request, v.session, lock=True)
            if (current.user_id, current.site_id, current.role) != (principal.user_id, principal.site_id, principal.role):
                raise HTTPException(403, "Контекст доступа изменился")
            identity = uuid5(NAMESPACE_URL, f"fixrate:task-instructions:{principal.site_id}:{task_id}:{principal.user_id}:{command.request_id}")
            request_hash = _digest(command.model_dump(mode="json"))
            saved = v.session.scalar(text("""
                SELECT after_snapshot FROM audit_events
                WHERE site_id=:site AND audit_event_id=:id AND action='confirm_instruction_change'
                  AND actor_user_id=:actor AND entity_type='work_orders' AND entity_id=:task
            """), _params(v, id=identity, actor=principal.user_id, task=task_id))
            if saved:
                if saved["request_hash"] != request_hash:
                    raise HTTPException(409, "Ключ повтора уже использован с другими данными.")
                return {"task_id": str(task_id), "revision": saved["revision"], "items": saved["instructions"]}
            # Applicable equipment/model may also change while the preview is open.
            assets = {row.equipment_id for row in _lock(v, "work_order_equipment", work_order_id=task_id)}
            if assets:
                _lock(v, "equipment", read=True, equipment_id=assets)
            instruction_lock(v)
            preview = _change_preview(v, order)
            if (command.expected_revision != order.revision or command.preview_digest != preview["preview_digest"]
                    or not preview["can_apply"]):
                raise HTTPException(409, "Инструкции или наряд изменились. Проверьте новый предпросмотр.")
            order.operation_snapshot = {**order.operation_snapshot, SNAPSHOT_KEY: preview["after"]}
            order.revision += 1
            v.repo.add("audit_events", audit_event_id=identity, site_id=order.site_id,
                       actor_type="user", actor_user_id=principal.user_id, entity_type="work_orders", entity_id=task_id,
                       action="confirm_instruction_change",
                       before_snapshot={"revision": command.expected_revision, "instructions": preview["before"]},
                       after_snapshot={"revision": order.revision, "instructions": preview["after"],
                                       "reason": command.reason, "request_hash": request_hash})
            from .analyst import notify_event
            notify_event(v, order, "instructions_changed", ("executor", "technician"))
            return {"task_id": str(task_id), "revision": order.revision, "items": preview["after"]}


def _draft(v, order, command=None):
    report = max(v.rows("work_reports", work_order_id=order.work_order_id),
                 key=lambda r: r.revision_no, default=None)
    if (order.status != "in_progress" or report is None or report.status != "draft"
            or (command and (order.revision != command.expected_revision or report.work_report_id != command.execution_id))):
        raise HTTPException(409, "Наряд или текущая попытка изменились.")
    return report


def _started_preview(v, order, report):
    if SNAPSHOT_KEY not in order.operation_snapshot:
        raise HTTPException(409, "У наряда нет закреплённого набора инструкций.")
    before = order.operation_snapshot[SNAPSHOT_KEY]
    after = _applicable(v, order)
    _check_count(len(before))
    result = dict(task_id=str(order.work_order_id), execution_id=str(report.work_report_id),
                  expected_revision=order.revision, before=before, after=after, can_apply=before != after)
    return {**result, "preview_digest": _digest(result)}


def _lock_started_sources(v, task_id):
    from .assignments import _lock
    assets = {row.equipment_id for row in _lock(v, "work_order_equipment", work_order_id=task_id)}
    if assets:
        _lock(v, "equipment", read=True, equipment_id=assets)
    instruction_lock(v)


def _same_actor(v, request):
    current = authenticate(request, v.session, lock=True)
    original = v.principal
    if (current.user_id, current.site_id, current.role) != (original.user_id, original.site_id, original.role):
        raise HTTPException(403, "Контекст доступа изменился")


def _started_event(v, task_id, identity, action):
    return v.session.scalar(text("""
        SELECT after_snapshot FROM audit_events
        WHERE site_id=:site AND entity_type='work_orders' AND entity_id=:task AND action=:action AND audit_event_id=:id
    """), _params(v, task=task_id, action=action, id=identity))


def _accept_key(identity):
    return uuid5(NAMESPACE_URL, f"fixrate:started-instructions:consent:{identity}")


def _propose_started(v, task_id, command, request):
    _guard(v, "chief_engineer", exact=True, permission=CONFIRM_PERMISSION)
    from .assignments import _lock
    with service_transaction(v.session):
        order = v.task(task_id, lock=True)
        principal = v.principal
        identity = uuid5(NAMESPACE_URL, f"fixrate:started-instructions:{principal.site_id}:{task_id}:{principal.user_id}:{command.request_id}")
        request_hash = _digest(command.model_dump(mode="json"))
        existing = _started_event(v, task_id, identity, PROPOSE_EVENT)
        if existing:
            _same_actor(v, request)
            if existing["request_hash"] != request_hash:
                raise HTTPException(409, "Ключ повтора уже использован с другими данными.")
            return existing["proposal"]
        report = _draft(v, order, command)
        author = report.submitted_by
        assignments = _lock(v, "work_assignments", work_order_id=task_id)
        if not any(row.user_id == author and row.status not in ("cancelled", "declined") for row in assignments):
            raise HTTPException(409, "Автор черновика больше не назначен на наряд.")
        with _edit(v, workers={author}, roles=("chief_engineer",), exact_roles=True,
                   permission=CONFIRM_PERMISSION, _owns_transaction=False):
            _same_actor(v, request)
            member = v.one("site_memberships", user_id=author)
            if not member.is_active or SQL_ROLES.get(member.role) != "executor" or not v.one("users", user_id=author).is_active:
                raise HTTPException(409, "Автор черновика больше не является действующим исполнителем.")
            _lock_started_sources(v, task_id)
            preview = _started_preview(v, order, report)
            if not preview["can_apply"] or command.preview_digest not in (None, preview["preview_digest"]):
                raise HTTPException(409, "Нет изменений или предпросмотр инструкций устарел.")
            value = {**preview, "proposal_id": str(identity), "status": "pending", "reason": command.reason}
            v.repo.add("audit_events", audit_event_id=identity, site_id=order.site_id, actor_type="user",
                       actor_user_id=principal.user_id, entity_type="work_orders", entity_id=task_id,
                       action=PROPOSE_EVENT, after_snapshot=dict(proposal=value, author_id=str(author), request_hash=request_hash))
            v.repo.add("maintenance_notifications", site_id=order.site_id, user_id=author, work_order_id=task_id,
                       event_key=f"{PROPOSAL_NOTICE_PREFIX}{identity}", message="Предложено изменение инструкций начатого ТО")
            return value


def _confirm_started(v, task_id, proposal_id, command, request):
    _guard(v, "executor", exact=True)
    with service_transaction(v.session):
        # This is the same row lock as submit/save/start. Do not check revision before it.
        order = v.task(task_id, lock=True)
        _same_actor(v, request)
        stored = _started_event(v, task_id, proposal_id, PROPOSE_EVENT)
        if not stored or stored["author_id"] != str(v.principal.user_id):
            raise HTTPException(404, "Предложение не найдено")
        proposal = stored["proposal"]
        if (proposal["expected_revision"], proposal["execution_id"]) != (command.expected_revision, str(command.execution_id)):
            raise HTTPException(409, "Подтверждение относится к другой ревизии или попытке.")
        saved = _started_event(v, task_id, _accept_key(proposal_id), ACCEPT_EVENT)
        if saved:
            return saved
        report = _draft(v, order, command)
        if report.submitted_by != v.principal.user_id:
            raise HTTPException(403, "Только автор текущего черновика может подтвердить изменение.")
        _lock_started_sources(v, task_id)
        preview = _started_preview(v, order, report)
        if preview["preview_digest"] != proposal["preview_digest"] or not preview["can_apply"]:
            raise HTTPException(409, "Инструкции изменились после предложения. Согласуйте новый набор.")
        order.operation_snapshot = {**order.operation_snapshot, SNAPSHOT_KEY: proposal["after"]}
        order.revision += 1
        receipt = {**proposal, "status": "confirmed", "revision": order.revision}
        v.repo.add("audit_events", audit_event_id=_accept_key(proposal_id), site_id=order.site_id, actor_type="user",
                   actor_user_id=v.principal.user_id, entity_type="work_orders", entity_id=task_id, action=ACCEPT_EVENT,
                   before_snapshot=dict(revision=command.expected_revision, instructions=proposal["before"]), after_snapshot=receipt)
        return receipt


def _started_proposals(v, order, proposal_id):
    rows = v.session.execute(text("""
        SELECT audit_event_id,after_snapshot FROM audit_events
        WHERE site_id=:site AND entity_type='work_orders' AND entity_id=:task AND action=:action
          AND (CAST(:id AS uuid) IS NULL OR audit_event_id=:id)
          AND (CAST(:author AS text) IS NULL OR after_snapshot->>'author_id'=:author)
        ORDER BY occurred_at DESC,audit_event_id DESC LIMIT 20
    """), _params(v, task=order.work_order_id, action=PROPOSE_EVENT, id=proposal_id,
                  author=str(v.principal.user_id) if v.principal.role == "executor" else None)).all()
    if not rows:
        return {"items": []}
    receipts = {row.audit_event_id: row.after_snapshot for row in v.session.execute(text("""
        SELECT audit_event_id,after_snapshot FROM audit_events
        WHERE site_id=:site AND entity_type='work_orders' AND entity_id=:task AND action=:action
          AND audit_event_id=ANY(CAST(:keys AS uuid[]))
    """), _params(v, task=order.work_order_id, action=ACCEPT_EVENT,
                  keys=[_accept_key(row.audit_event_id) for row in rows])).all()}
    current = None
    author = None
    if order.status == "in_progress" and any(
            _accept_key(row.audit_event_id) not in receipts
            and row.after_snapshot["proposal"]["expected_revision"] == order.revision for row in rows):
        report = max(v.rows("work_reports", work_order_id=order.work_order_id), key=lambda r: r.revision_no, default=None)
        if report is not None and report.status == "draft" and SNAPSHOT_KEY in order.operation_snapshot:
            current = _started_preview(v, order, report)["preview_digest"]
            author = str(report.submitted_by)
    return {"items": [
        receipts.get(_accept_key(row.audit_event_id)) or {
            **row.after_snapshot["proposal"],
            "status": "pending" if (row.after_snapshot["proposal"]["preview_digest"] == current
                                    and row.after_snapshot["author_id"] == author) else "stale",
        } for row in rows
    ]}

def _search_documents(v, task_id, instructions, search):
    if not instructions["items"]:
        return AntiHallucinationGuardrail.evaluate(search, []).model_copy(update={
            "context_text": MISSING, "limitations": [MISSING],
        })
    query, limit = search.query, search.top_k
    rows = v.session.execute(text("""
        WITH selected AS (
            SELECT document_id,revision
            FROM jsonb_to_recordset(CAST(:items AS jsonb)) AS i(document_id uuid,revision integer)
        ), query AS (
            SELECT lower(:query) AS literal,websearch_to_tsquery('russian',:query) AS lexemes
        )
        SELECT r.document_id,r.revision,r.title,p.part->>'text' AS snippet,
            p.part->>'section' AS section,p.part->>'page' AS page,
            ts_rank_cd(to_tsvector('russian',concat_ws(' ',r.title,p.part->>'section',p.part->>'text')),query.lexemes)
                + CASE WHEN strpos(lower(concat_ws(' ',p.part->>'section',p.part->>'text')),query.literal)>0
                       THEN 2.0 ELSE 0 END AS score
        FROM selected JOIN technical_instruction_revisions r USING(document_id,revision)
        CROSS JOIN LATERAL jsonb_array_elements(r.parts) WITH ORDINALITY AS p(part,nr)
        CROSS JOIN query
        WHERE r.site_id=:site AND r.approved_at IS NOT NULL
        ORDER BY score DESC,p.nr,r.document_id LIMIT :limit
    """), _params(v, items=json.dumps(instructions["items"], ensure_ascii=False), query=query, limit=limit)).mappings().all()
    citations = []
    for row in rows:
        location = TASK_INSTRUCTIONS.format(task_id=task_id) + f"/{row['document_id']}"
        if row["page"]:
            location += f"#page={row['page']}"
        section = row["section"] or (f"Страница {row['page']}" if row["page"] else row["title"])
        snippet = row["snippet"]
        if len(snippet) > 1800:
            match = snippet.casefold().find(query.casefold())
            start = max(0, match - 450)
            snippet = ("… " if start else "") + snippet[start:start + 1800] + " …"
        citations.append(Citation(
            document_id=str(row["document_id"]), document_title=row["title"], source_revision=str(row["revision"]),
            section_title=section, section_path=section, source_ref=location, snippet=snippet,
            relevance_score=float(row["score"]),
        ))
    result = AntiHallucinationGuardrail.evaluate(search, citations)
    if rows and not any(row["score"] > 0 for row in rows):
        result = result.model_copy(update={"limitations": [
            "Точного совпадения не найдено; показаны фрагменты применимых документов.",
            *result.limitations,
        ]})
    return result


def search_for_task(v, task_id, query, limit):
    _guard(v, *READ_ROLES, exact=True)
    order = v.task(task_id)
    search = RetrievalQuery(query=query, top_k=limit, site_id=str(v.principal.site_id), user_role=v.principal.role)
    result = _search_documents(v, task_id, for_order(v, order), search).model_dump(mode="json")
    snapshot = order.operation_snapshot
    description, version = snapshot.get("instructions"), snapshot.get("operation_version")
    if order.maintenance_rule_id is not None and type(version) is int and version > 0 and isinstance(description, str) and description.strip():
        if len(description) > 1800:
            start = max(0, description.lower().find(query.lower()) - 450)
            end = start + 1800
            description = ("… " if start else "") + description[start:end] + (" …" if end < len(description) else "")
        result["operation_context"] = {
            "title": snapshot.get("title") or "Операция наряда", "rule_version": version,
            "text": description, "source_ref": PREFIX + f"/ui/tasks/{task_id}",
        }
        result["limitations"].append("Описание операции взято из снимка этого наряда и не заменяет утверждённую инструкцию, нормы или требования безопасности.")
    return result


def register_routes(app, views):
    @app.get(CHANGE)
    def preview_instruction_change(task_id: UUID, response: Response, v=Depends(views)):
        _guard(v, "chief_engineer", exact=True, permission=CONFIRM_PERMISSION)
        response.headers.update(CACHE)
        return _change_preview(v, v.task(task_id))

    @app.post(CHANGE + "/confirm")
    def confirm_instruction_change(task_id: UUID, command: InstructionChangeConfirm, request: Request,
                                   response: Response, v=Depends(views)):
        response.headers.update(CACHE)
        return _confirm_change(v, task_id, command, request)

    @app.get(PROPOSALS + "/preview")
    def preview_started_instruction_change(task_id: UUID, response: Response, v=Depends(views)):
        _guard(v, "chief_engineer", exact=True, permission=CONFIRM_PERMISSION)
        response.headers.update(CACHE)
        order = v.task(task_id)
        return _started_preview(v, order, _draft(v, order))

    @app.post(PROPOSALS, status_code=201)
    def propose_started_instruction_change(task_id: UUID, command: StartedInstructionProposal, request: Request,
                                           response: Response, v=Depends(views)):
        response.headers.update(CACHE)
        return _propose_started(v, task_id, command, request)

    @app.get(PROPOSALS)
    def list_started_instruction_changes(task_id: UUID, response: Response, proposal_id: UUID | None = None, v=Depends(views)):
        _guard(v, *READ_ROLES, exact=True)
        response.headers.update(CACHE)
        return _started_proposals(v, v.task(task_id), proposal_id)

    @app.post(PROPOSALS + "/{proposal_id}/confirm")
    def confirm_started_instruction_change(task_id: UUID, proposal_id: UUID, command: StartedInstructionConsent,
                                          request: Request, response: Response, v=Depends(views)):
        response.headers.update(CACHE)
        return _confirm_started(v, task_id, proposal_id, command, request)

    @app.get(TASK_INSTRUCTIONS)
    def list_task_instructions(task_id: UUID, response: Response, v=Depends(views)):
        _guard(v, *READ_ROLES, exact=True)
        response.headers.update(CACHE)
        return for_order(v, v.task(task_id))

    @app.get(TASK_INSTRUCTIONS + "/{document_id}")
    def read_task_instruction(task_id: UUID, document_id: UUID, response: Response, proposal_id: UUID | None = None,
                              side: Literal["before", "after"] | None = None, v=Depends(views)):
        _guard(v, *READ_ROLES, exact=True)
        response.headers.update(CACHE)
        order = v.task(task_id)
        if (proposal_id is None) != (side is None):
            raise HTTPException(422, "Укажите предложение и сторону сравнения вместе.")
        if proposal_id is None:
            items = for_order(v, order)["items"]
        else:
            stored = _started_event(v, task_id, proposal_id, PROPOSE_EVENT)
            if not stored or (v.principal.role == "executor" and stored["author_id"] != str(v.principal.user_id)):
                raise _not_found()
            items = stored["proposal"][side]
        item = next((item for item in items if item["document_id"] == str(document_id)), None)
        if item is None:
            raise _not_found()
        row = _read(v, document_id, item["revision"])
        return {key: row[key] for key in ("document_id", "revision", "title", "edition_label", "effective_from",
                                          "parts", "warnings", "source_ref")}
