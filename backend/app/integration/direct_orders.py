"""Direct manual work order creation and executor assignment/reassignment."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
import json
import re
from typing import Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text

from app.security.sessions import authenticate, has_role
from .analyst import audit, notify_event
from .assignment import local_time
from .assignments import lock_workers

PREFIX = "/api/v1/maintenance"
OPERATE_ROLES = ("chief_engineer", "engineer", "dispatcher")


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class DirectOrderCreate(StrictInput):
    title: str = Field(min_length=1, max_length=256)
    maintenance_type: Literal["ТО1", "ТО2", "ТО3"] = "ТО1"
    equipment_id: UUID | None = None
    service_target: str | None = Field(default=None, max_length=256)
    executor_id: UUID | None = None
    planned_start_local: datetime
    duration_minutes: int = Field(ge=5, le=1440)
    due_date: date
    instructions: str | None = Field(default=None, max_length=4000)


class DirectAssignCommand(StrictInput):
    expected_revision: int = Field(gt=0)
    executor_id: UUID
    planned_start_local: datetime
    duration_minutes: int = Field(ge=5, le=1440)
    due_date: date | None = None
    reason: str | None = Field(default=None, max_length=1000)


def _require_operator(v, request) -> None:
    current = authenticate(request, v.session, lock=True)
    if (current.user_id, current.site_id, current.role) != (v.principal.user_id, v.principal.site_id, v.principal.role):
        raise HTTPException(403, "Контекст доступа изменился.")
    if not has_role(v.principal.role, OPERATE_ROLES):
        raise HTTPException(403, "Создание и назначение нарядов недоступно для текущей роли.")


def _validate_worker_and_overlap(v, site, executor_id: UUID, start_at: datetime, end_at: datetime, tz: ZoneInfo, exclude_task_id: UUID | None = None) -> int | None:
    db = v.session
    lock_workers(v, {executor_id})
    member = db.execute(
        text("""SELECT u.full_name, m.role, m.is_active, u.is_active AS user_active
            FROM site_memberships m JOIN users u USING(user_id)
            WHERE m.site_id=:site AND m.user_id=:uid"""),
        dict(site=site.site_id, uid=executor_id),
    ).mappings().first()
    if not member or not member["is_active"] or not member["user_active"] or member["role"] != "technician":
        raise HTTPException(422, "Выбранный сотрудник не является активным исполнителем этого объекта.")

    conflict_sql = """
        SELECT a.start_at, a.end_at, o.operation_snapshot->>'code' AS code, o.operation_snapshot->>'title' AS title
        FROM work_assignments a
        JOIN work_orders o USING(site_id, work_order_id)
        WHERE a.user_id = :uid
          AND a.status IN ('assigned', 'active')
          AND o.status NOT IN ('cancelled', 'completed')
          AND (CAST(:exclude AS uuid) IS NULL OR a.work_order_id <> CAST(:exclude AS uuid))
          AND (a.start_at IS NULL OR a.end_at IS NULL OR (a.start_at < :end_at AND a.end_at > :start_at))
        ORDER BY a.start_at NULLS FIRST
        LIMIT 1
    """
    conflict = db.execute(
        text(conflict_sql),
        dict(uid=executor_id, exclude=exclude_task_id, start_at=start_at, end_at=end_at),
    ).mappings().first()
    if conflict:
        c_code = conflict["code"] or "наряд"
        if conflict["start_at"] and conflict["end_at"]:
            s_loc = conflict["start_at"].astimezone(tz).strftime("%d.%m %H:%M")
            e_loc = conflict["end_at"].astimezone(tz).strftime("%H:%M")
            when_txt = f" ({s_loc}–{e_loc})"
        else:
            when_txt = ""
        raise HTTPException(
            409,
            f"{member['full_name']} уже занят на другом задании: {c_code}{when_txt}. Выберите другое время или другого сотрудника.",
        )

    slot = db.scalar(
        text("SELECT slot FROM training_site_workers WHERE site_id=:site AND user_id=:uid"),
        dict(site=site.site_id, uid=executor_id),
    )
    return int(slot) if slot is not None else None


def _next_order_code(db, site_id: UUID, dt: datetime) -> str:
    prefix = f"НР-{dt.year:04d}-{dt.month:02d}-"
    codes = db.scalars(
        text("""SELECT operation_snapshot->>'code' FROM work_orders
            WHERE site_id=:site AND (operation_snapshot->>'code') LIKE :pat"""),
        dict(site=site_id, pat=prefix + "%"),
    ).all()
    max_seq = 0
    for code in codes:
        if not code:
            continue
        m = re.match(r"^" + re.escape(prefix) + r"(\d+)$", code)
        if m:
            max_seq = max(max_seq, int(m.group(1)))
    return f"{prefix}{max_seq + 1:03d}"


def register_routes(app, views):
    @app.post(PREFIX + "/tasks/direct", status_code=201)
    def create_direct_task(payload: DirectOrderCreate, request: Request, v=Depends(views)):
        _require_operator(v, request)
        db = v.session
        site_id = v.principal.site_id
        db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"), dict(key=f"catalog:{site_id}"))
        site = v.one("sites", site_id=site_id)
        tz = ZoneInfo(site.timezone)

        start_at = local_time(payload.planned_start_local, tz)
        end_at = start_at + timedelta(minutes=payload.duration_minutes)
        due_end = datetime(payload.due_date.year, payload.due_date.month, payload.due_date.day, 23, 59, tzinfo=tz)
        if due_end < start_at:
            raise HTTPException(422, "Обязательный срок не может быть раньше даты начала работы.")
        deadline_at = max(end_at, due_end)

        eq = None
        if payload.equipment_id is not None:
            eq_rows = v.rows("equipment", equipment_id=payload.equipment_id)
            if not eq_rows:
                raise HTTPException(404, "Выбранное оборудование не найдено на объекте.")
            eq = eq_rows[0]
            if eq.status != "active":
                raise HTTPException(409, "Выбранное оборудование выведено из эксплуатации.")
            system_id = eq.system_id
            sys_row = v.one("engineering_systems", system_id=system_id)
            target_label = eq.name
        else:
            systems = [s for s in v.rows("engineering_systems") if s.is_active]
            if not systems:
                raise HTTPException(409, "На объекте ещё нет инженерных систем. Создайте систему или загрузите график.")
            sys_row = systems[0]
            system_id = sys_row.system_id
            target_label = payload.service_target or sys_row.name

        slot = None
        if payload.executor_id is not None:
            slot = _validate_worker_and_overlap(v, site, payload.executor_id, start_at, end_at, tz)

        order_code = _next_order_code(db, site_id, start_at)
        order_id = uuid4()
        check_id = uuid4()
        origin_tag = "synthetic_demo" if site.is_training else "customer"
        snapshot = dict(
            direct_order=True,
            data_origin=origin_tag,
            code=order_code,
            title=payload.title,
            maintenance_type=payload.maintenance_type,
            service_target=target_label,
            worksheet_due_date=payload.due_date.isoformat(),
            planning_duration_minutes=payload.duration_minutes,
            duration_basis="manual_operator",
            norm_unit="elapsed_hour",
            earliest_date=start_at.date().isoformat(),
            qualification_ids=[],
            checklist=[
                dict(
                    id=str(check_id),
                    text=f"Выполнить и подтвердить: {payload.title}",
                    answerKind="text",
                    unit=None,
                    required=True,
                    visualVerifiability="not_verifiable",
                    photoRequired=False,
                )
            ],
        )
        if payload.instructions:
            snapshot["instructions"] = payload.instructions
        if site.is_training:
            snapshot["training_segment"] = str(order_id)
        if slot is not None:
            snapshot["training_slot"] = slot

        order_cls = v.models["work_orders"]
        status_val = "assigned" if payload.executor_id else "draft"
        hours_dec = (Decimal(payload.duration_minutes) / Decimal(60)).quantize(Decimal("0.01"))
        order = order_cls(
            site_id=site_id,
            work_order_id=order_id,
            system_id=system_id,
            origin="manual",
            status=status_val,
            priority="normal",
            created_by=v.principal.user_id,
            planned_start_at=start_at,
            planned_end_at=end_at,
            regulatory_deadline_at=deadline_at,
            required_people_snapshot=1,
            norm_hours_snapshot=hours_dec,
            norm_hours_basis_snapshot="per_person",
            operation_snapshot=snapshot,
        )
        db.add(order)
        db.flush()

        if eq is not None:
            db.execute(
                text("""INSERT INTO work_order_equipment(site_id, system_id, work_order_id, equipment_id, asset_snapshot)
                    VALUES (:site, :system, :order_id, :eq_id, CAST(:snap AS jsonb))"""),
                dict(
                    site=site_id,
                    system=system_id,
                    order_id=order_id,
                    eq_id=eq.equipment_id,
                    snap=json.dumps(dict(name=eq.name, asset_code=eq.asset_code, location=eq.location), ensure_ascii=False),
                ),
            )

        if payload.executor_id is not None:
            db.execute(
                text("""INSERT INTO work_assignments(site_id, work_order_id, user_id, assigned_by, start_at, end_at, status, reason)
                    VALUES (:site, :order_id, :uid, :actor, :start_at, :end_at, 'assigned', 'Прямое назначение наряда')"""),
                dict(
                    site=site_id,
                    order_id=order_id,
                    uid=payload.executor_id,
                    actor=v.principal.user_id,
                    start_at=start_at,
                    end_at=end_at,
                ),
            )
            db.flush()
            notify_event(v, order, "assigned", ("executor", "technician"))

        audit(
            v,
            order,
            "create_direct_order",
            dict(
                code=order_code,
                title=payload.title,
                equipment_id=str(payload.equipment_id) if payload.equipment_id else None,
                executor_id=str(payload.executor_id) if payload.executor_id else None,
            ),
        )
        db.commit()
        return v.bundle(order)

    @app.post(PREFIX + "/tasks/{task_id}/direct-assign")
    def direct_assign_task(task_id: UUID, payload: DirectAssignCommand, request: Request, v=Depends(views)):
        _require_operator(v, request)
        db = v.session
        site_id = v.principal.site_id
        order_cls = v.models["work_orders"]
        order = db.scalar(
            select(order_cls)
            .where(order_cls.site_id == site_id, order_cls.work_order_id == task_id)
            .with_for_update()
        )
        if order is None:
            raise HTTPException(404, "Задание не найдено.")
        if order.revision != payload.expected_revision:
            raise HTTPException(409, "Наряд был изменён другим пользователем. Обновите карточку.")
        if order.operation_snapshot.get("catalog_publication_id"):
            raise HTTPException(409, "Наряд выпущен в составе утверждённого регламентного плана. Используйте перенос плана.")
        if order.status not in ("draft", "assigned", "rework"):
            raise HTTPException(409, "Изменить исполнителя можно только до начала работы или при возврате на доработку.")

        site = v.one("sites", site_id=site_id)
        tz = ZoneInfo(site.timezone)
        start_at = local_time(payload.planned_start_local, tz)
        end_at = start_at + timedelta(minutes=payload.duration_minutes)

        snap = dict(order.operation_snapshot)
        if payload.due_date is not None:
            due_end = datetime(payload.due_date.year, payload.due_date.month, payload.due_date.day, 23, 59, tzinfo=tz)
            if due_end < start_at:
                raise HTTPException(422, "Обязательный срок не может быть раньше планового начала работы.")
            deadline_at = max(end_at, due_end)
            snap["worksheet_due_date"] = payload.due_date.isoformat()
        else:
            prev_deadline = order.regulatory_deadline_at
            if prev_deadline is not None and prev_deadline >= end_at:
                deadline_at = prev_deadline
            else:
                deadline_at = end_at
                snap["worksheet_due_date"] = end_at.astimezone(tz).date().isoformat()

        slot = _validate_worker_and_overlap(v, site, payload.executor_id, start_at, end_at, tz, exclude_task_id=task_id)

        db.execute(
            text("""UPDATE work_assignments SET status='cancelled', released_at=now()
                WHERE site_id=:site AND work_order_id=:order_id AND status IN ('assigned', 'active')"""),
            dict(site=site_id, order_id=task_id),
        )
        db.execute(
            text("""INSERT INTO work_assignments(site_id, work_order_id, user_id, assigned_by, start_at, end_at, status, reason)
                VALUES (:site, :order_id, :uid, :actor, :start_at, :end_at, 'assigned', :reason)"""),
            dict(
                site=site_id,
                order_id=task_id,
                uid=payload.executor_id,
                actor=v.principal.user_id,
                start_at=start_at,
                end_at=end_at,
                reason=payload.reason or "Назначение исполнителя инженером",
            ),
        )

        snap["planning_duration_minutes"] = payload.duration_minutes
        if snap.get("direct_order") or (snap.get("earliest_date") and start_at.date().isoformat() < snap["earliest_date"]):
            snap["earliest_date"] = start_at.date().isoformat()
        if "training_segment" in snap:
            if slot is None:
                raise HTTPException(409, "Для этого наряда можно выбрать только исполнителя текущего объекта.")
            snap["training_slot"] = slot
        elif slot is not None:
            snap["training_slot"] = slot

        order.planned_start_at = start_at
        order.planned_end_at = end_at
        order.regulatory_deadline_at = deadline_at
        order.norm_hours_snapshot = (Decimal(payload.duration_minutes) / Decimal(60)).quantize(Decimal("0.01"))
        if order.status == "draft":
            order.status = "assigned"
        order.operation_snapshot = snap
        order.revision += 1
        db.flush()

        # Expire cached read rows in Views so bundle() reads the fresh assignment
        v._task_rows.pop(("work_assignments", "work_order_id"), None)
        v._read_rows.pop("work_assignments", None)
        notify_event(v, order, "assigned", ("executor", "technician"))
        audit(
            v,
            order,
            "direct_assign_order",
            dict(
                executor_id=str(payload.executor_id),
                planned_start=start_at.isoformat(),
                planned_end=end_at.isoformat(),
                due_date=snap.get("worksheet_due_date"),
                reason=payload.reason,
            ),
        )
        db.commit()
        return v.bundle(order)
