"""BE05 transaction: lock, revalidate the exact proposal, reserve and audit."""
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import json

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select

from app.assignment import AssignmentRequest, select_crew
from app.db.session import service_transaction
from app.schemas.maintenance import Assignment
from app.security.permissions import has_role, permits
from app.security.sessions import SQL_ROLES
from .assignment import _job, _workers
from .calendar import _json_value


def _lock(v, table, *, read=False, **filters):
    cls = v.models[table]
    query = select(cls)
    if hasattr(cls, "site_id"):
        query = query.where(cls.site_id == v.principal.site_id)
    for key, value in filters.items():
        column = getattr(cls, key)
        query = query.where(column.in_(value) if isinstance(value, (set, list)) else column == value)
    return v.session.scalars(query.order_by(*cls.__table__.primary_key.columns)
        .with_for_update(read=read).execution_options(populate_existing=True)).all()


def lock_workers(v, worker_ids, *, actor=False):
    """Every assignment writer acquires the same global user order, then memberships.

    UPDATE on membership also blocks FK inserts of new availability/skills until
    commit. Existing child rows are separately locked before reading their facts.
    """
    identifiers = set(worker_ids) | ({v.principal.user_id} if actor else set())
    for table in ("users", "site_memberships"):
        for identity in sorted(identifiers, key=lambda value: value.int):
            rows = _lock(v, table, user_id=identity, read=identity not in worker_ids)
            if not rows:
                raise HTTPException(404, "Работник не найден в объекте")


def _lock_context(v, order, worker_ids, crew_id, *, worksheet_move=False, exclusive_equipment=False):
    _lock(v, "work_order_equipment", work_order_id=order.work_order_id)
    assets={link.equipment_id for link in v.rows("work_order_equipment", work_order_id=order.work_order_id)}
    if assets:
        _lock(v, "equipment", read=not exclusive_equipment, equipment_id=assets)
    if order.maintenance_rule_id:
        rule = _lock(v, "maintenance_rules", maintenance_rule_id=order.maintenance_rule_id)[0]
        _lock(v, "regulation_editions", read=True, regulation_edition_id=rule.regulation_edition_id)
        _lock(v, "operation_templates", read=True, operation_template_id=rule.operation_template_id)
        _lock(v, "rule_required_skills", read=True, maintenance_rule_id=rule.maintenance_rule_id)
    if order.schedule_entry_id:
        entry = _lock(v, "schedule_entries", read=not worksheet_move, schedule_entry_id=order.schedule_entry_id)[0]
        if entry.binding_id:
            _lock(v, "rule_equipment", read=True, binding_id=entry.binding_id)
    elif binding_id := order.operation_snapshot.get("table_binding_id"):
        _lock(v, "rule_equipment", read=True, binding_id=binding_id)
    if crew_id:
        if not _lock(v, "crews", crew_id=crew_id):
            raise HTTPException(404, "Бригада не найдена")
        _lock(v, "crew_members", read=True, crew_id=crew_id)
    _lock(v, "availability_slots", read=True, user_id=worker_ids)
    if "employee_shift_rules" in v.models.classes:
        _lock(v, "employee_shift_rules", read=True, user_id=worker_ids)
    records = _lock(v, "user_skills", read=True, user_id=worker_ids)
    if records:
        _lock(v, "skills", read=True, skill_id={record.skill_id for record in records})


def _assignment_json(row, order):
    payload = dict(schema_version="maintenance-0.1", data_origin=order.operation_snapshot["data_origin"],
        assignment_id=row.work_assignment_id, task_id=row.work_order_id, executor_id=row.user_id,
        start_at=row.start_at, end_at=row.end_at, qualification_ids=[fact["skill_id"] for fact in row.qualification_snapshot],
        status="active", assigned_by=row.assigned_by)
    return json.loads(Assignment.model_validate_json(json.dumps(payload, default=_json_value)).model_dump_json())


def cancel_task(v,task_id,revision,reason):
    if not has_role(v.principal.role,('dispatcher',)):
        raise HTTPException(403,'Отмена задания доступна диспетчеру')
    with service_transaction(v.session):
        order=v.task(task_id,lock=True)
        if order.operation_snapshot.get('catalog_publication_id'):
            raise HTTPException(409,'Изменение опубликованного состава требует нового предложения на утверждение')
        if order.revision!=revision:
            raise HTTPException(409,'REVISION_CONFLICT: обновите задание')
        if order.status not in ('draft','clarification','assigned') or v.rows('work_reports',work_order_id=task_id):
            raise HTTPException(409,'Можно отменить только задание, выполнение которого не началось')
        assigned=_lock(v,'work_assignments',work_order_id=task_id)
        active=[row for row in assigned if row.status not in ('cancelled','declined')]
        lock_workers(v,{row.user_id for row in active},actor=True)
        actor=v.one('users',user_id=v.principal.user_id)
        member=v.one('site_memberships',user_id=v.principal.user_id)
        role=SQL_ROLES.get(member.role)
        if not actor.is_active or not member.is_active or role!=v.principal.role or not has_role(role,('dispatcher',)):
            raise HTTPException(403,'Права диспетчера изменились')
        previous=dict(status=order.status,revision=order.revision)
        now=datetime.now(timezone.utc)
        for row in active:
            row.status='cancelled';row.released_at=now
        order.status='cancelled';order.revision+=1
        if order.schedule_entry_id:
            entry=_lock(v,'schedule_entries',schedule_entry_id=order.schedule_entry_id)[0]
            entry.status='cancelled';entry.revision+=1
        v.session.flush()
        v.repo.add('audit_events',site_id=order.site_id,actor_type='user',actor_user_id=v.principal.user_id,
            entity_type='work_orders',entity_id=task_id,action='cancel',before_snapshot=previous,
            after_snapshot=dict(status=order.status,revision=order.revision,reason=reason,actor_role=role,
                                released_assignment_ids=[str(a.work_assignment_id) for a in active]))
        return v.bundle(order)


def save_assignment(v, task_id, command, crew_id=None, *, worksheet_move=False, workbook_move=False):
    """Own the auth-started transaction; never return success before commit."""
    if not has_role(v.principal.role,("dispatcher",)):
        raise HTTPException(403, "Действие недоступно для текущей роли")
    with (nullcontext() if worksheet_move else service_transaction(v.session)):
        order = v.task(task_id, lock=True)
        if order.operation_snapshot.get('catalog_publication_id') and not (worksheet_move and workbook_move):
            raise HTTPException(409,'Перенос утверждённого назначения требует нового предложения на утверждение')
        if order.revision != command.expected_revision:
            raise HTTPException(409, "REVISION_CONFLICT: обновите данные и повторите подбор")
        ids = set(command.executor_ids)
        if len(ids) != len(command.executor_ids):
            raise HTTPException(422, "Исполнитель указан несколько раз")
        if len(ids) != order.required_people_snapshot:
            raise HTTPException(409, "INSUFFICIENT_CAPACITY: нужен полный состав бригады")
        begin, end = command.start_at.astimezone(timezone.utc), command.end_at.astimezone(timezone.utc)
        if end <= begin or end - begin > timedelta(days=32) or any(value.second or value.microsecond for value in (begin, end)):
            raise HTTPException(422, "Нужен положительный интервал в целых минутах не более 32 суток")
        if not command.reason.strip():
            raise HTTPException(422, "Укажите основание назначения")
        previous = _lock(v, "work_assignments", work_order_id=task_id)
        active = [row for row in previous if row.status not in ("cancelled", "declined")]
        lock_workers(v, ids | {row.user_id for row in active}, actor=True)
        _lock(v, "sites", read=True, site_id=v.principal.site_id)
        actor = v.one("users", user_id=v.principal.user_id)
        membership = v.one("site_memberships", user_id=v.principal.user_id)
        role = SQL_ROLES.get(membership.role)
        if (not actor.is_active or not membership.is_active or role != v.principal.role
                or not has_role(role, ("dispatcher",)) or not v.one("sites").is_active):
            raise HTTPException(403, "Доступ диспетчера отозван")
        if worksheet_move:
            if not permits(role, "order_table") or (workbook_move and not permits(role, "edit_source_workbook")) or v.one("sites").timezone != v.principal.timezone:
                raise HTTPException(403, "Перенос в таблице подтверждает главный инженер")
            if (order.status != "assigned" or order.started_at or v.rows("work_reports", work_order_id=task_id)
                    or {row.user_id for row in active} != ids
                    or any(row.crew_id != crew_id or row.status != "assigned" for row in active)):
                raise HTTPException(409, "Наряд, состав или его выполнение изменились. Проверьте перенос заново")
        _lock_context(v, order, ids, crew_id, worksheet_move=worksheet_move, exclusive_equipment=True)
        # Reads after potentially waiting for locks must not reuse ORM identity-cache facts.
        v.session.expire_all()
        handoff=order.status in ("in_progress","rework")
        if handoff and not permits(role, "approve_exception"):
            raise HTTPException(403,"Переназначение начатой работы требует отдельного согласования")
        context = _job(v, order, workbook_move=workbook_move)
        if context["status"] != "ready":
            raise HTTPException(409, f"{context['code']}: {context['explanation']}")
        if end - begin != timedelta(minutes=context["durationMinutes"]):
            raise HTTPException(409, "DURATION_CONFLICT: длительность предложения расходится с заданием")
        now = datetime.now(timezone.utc)
        from .draft_resources import ensure_equipment_free
        ensure_equipment_free(v, order, begin, end, now, published_only=not workbook_move)
        workers = _workers(v, order, begin, end, now, ids)
        crews = []
        if crew_id:
            crew = v.one("crews", crew_id=crew_id)
            crews = [dict(crew_id=crew.crew_id, site_id=crew.site_id, name=crew.name, active=crew.is_active,
                members=[dict(worker_id=m.user_id, valid_from=m.valid_from, valid_to=m.valid_to)
                         for m in v.rows("crew_members", crew_id=crew_id)])]
        payload = dict(schema_version="maintenance-0.1", data_origin=context["dataOrigin"], task_id=task_id,
            site_id=order.site_id, expected_revision=order.revision, timezone=context["timezone"], as_of=now,
            window=dict(start_at=begin, end_at=end), earliest_at=context["earliestAt"], deadline_at=context["deadlineAt"],
            duration_minutes=context["durationMinutes"], duration_basis=context["durationBasis"],
            crew_size=context["crewSize"], qualification_ids=context["qualificationIds"], workers=workers, crews=crews, crew_id=crew_id)
        try:
            selection = select_crew(AssignmentRequest.model_validate_json(json.dumps(payload, default=_json_value)))
        except ValidationError:
            raise HTTPException(409, "INVALID_PERSISTED_INPUT: уточните доступность и допуски") from None
        if (not selection.command or set(selection.command.executor_ids) != ids
                or selection.command.start_at.astimezone(timezone.utc) != begin
                or selection.command.end_at.astimezone(timezone.utc) != end):
            raise HTTPException(409, "INSUFFICIENT_CAPACITY: состав или интервал больше недоступны; повторите подбор")
        before = dict(status=order.status, revision=order.revision, start_at=_json_value(order.planned_start_at) if order.planned_start_at else None,
            end_at=_json_value(order.planned_end_at) if order.planned_end_at else None,
            assignment_ids=[str(row.work_assignment_id) for row in active])
        for row in active:
            row.status, row.released_at = "cancelled", now
        v.session.flush()  # Release the partial unique keys before inserting the new generation.
        assigned = []
        for worker in sorted(workers, key=lambda item: item["worker_id"].int):
            facts = [dict(skill_id=str(q["skill_id"]), verified_at=_json_value(q["verified_at"]),
                          valid_until=_json_value(q["valid_until"]) if q["valid_until"] else None,
                          validity_required=q["validity_required"]) for q in worker["qualifications"] if str(q["skill_id"]) in context["qualificationIds"]]
            assigned.append(v.repo.add("work_assignments", site_id=order.site_id, work_order_id=task_id,
                user_id=worker["worker_id"], crew_id=crew_id, assigned_by=v.principal.user_id, assigned_at=now,
                start_at=begin, end_at=end, qualification_snapshot=facts, reason=command.reason.strip(), status="assigned"))
        if not handoff:
            from .task_instructions import freeze_for_issue
            freeze_for_issue(v, order)
        order.status, order.planned_start_at, order.planned_end_at = "rework" if handoff else "assigned", begin, end
        if handoff:
            for report in v.rows("work_reports",work_order_id=task_id):
                if report.status=="draft": report.status="reviewed"
            order.exception_context=dict(order.exception_context,handoff=dict(reason=command.reason,by=str(v.principal.user_id),at=now.isoformat()))
        order.revision += 1
        v.session.flush()
        assignments = [_assignment_json(row, order) for row in assigned]
        v.repo.add("audit_events", site_id=order.site_id, actor_type="user", actor_user_id=v.principal.user_id,
            entity_type="work_orders", entity_id=task_id, action="assign", before_snapshot=before,
            after_snapshot=dict(status=order.status, revision=order.revision, assignments=assignments,
                                crew_id=str(crew_id) if crew_id else None, reason=command.reason.strip(), actor_role=v.principal.role))
        from .analyst import notify_event
        notify_event(v,order,"rescheduled" if worksheet_move else "assigned",("executor","technician"))
        result = dict(**v.bundle(order), assignments=assignments)
    return result
