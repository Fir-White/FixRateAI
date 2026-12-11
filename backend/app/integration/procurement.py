"""Per-site annual equipment list that feeds the procurement plan (issue #9).

The list is intentionally limited to what the annual plan needs: an object
registry link, a printable name, quantity, unit and an optional note. Budget,
supplier and order tracking belong to the later procurement issues.
"""
from __future__ import annotations

from hashlib import sha256
import json
from uuid import UUID

from fastapi import Depends, HTTPException, Path, Response
from sqlalchemy import text

from app.schemas.procurement import ProcurementItemCreate, ProcurementItemEdit
from .management import PREFIX, _audit, _edit, _guard

BASE = PREFIX + "/procurement"
PLAN = BASE + "/plans/{year}"
ITEMS = BASE + "/items"
ITEM = ITEMS + "/{item_id}"
READ_ROLES = ("director", "chief_engineer", "engineer", "dispatcher", "admin")
WRITE_ROLES = ("chief_engineer", "admin")
CACHE = {"Cache-Control": "private, no-store"}
ITEM_SELECT = """
    SELECT i.item_id,i.site_id,i.plan_id,i.equipment_id,i.name,i.quantity,i.unit,i.note,i.revision,
           i.created_at,i.updated_at,e.asset_code AS equipment_asset_code,e.name AS equipment_name
    FROM procurement_items i
    LEFT JOIN equipment e ON e.site_id=i.site_id AND e.equipment_id=i.equipment_id
"""


def _params(v, **extra):
    return {"site": v.principal.site_id, **extra}


def _year(value):
    if not 2000 <= value <= 2100:
        raise HTTPException(422, "Некорректный год плана")
    return value


def _plan(v, year):
    return v.session.execute(text("""
        SELECT plan_id,site_id,year,created_at,updated_at
        FROM procurement_plans WHERE site_id=:site AND year=:year
    """), _params(v, year=year)).mappings().first()


def _ensure_plan(v, year):
    return v.session.execute(text("""
        INSERT INTO procurement_plans(site_id,year,created_by) VALUES (:site,:year,:actor)
        ON CONFLICT (site_id,year) DO UPDATE SET updated_at=procurement_plans.updated_at
        RETURNING plan_id
    """), _params(v, year=year, actor=v.principal.user_id)).scalar_one()


def _touch_plan(v, plan_id):
    v.session.execute(text("""
        UPDATE procurement_plans SET updated_at=now() WHERE site_id=:site AND plan_id=:plan
    """), _params(v, plan=plan_id))


def _item(v, item_id):
    return v.session.execute(text(ITEM_SELECT + """
        WHERE i.site_id=:site AND i.item_id=:item
    """), _params(v, item=item_id)).mappings().first()


def _item_response(row):
    if row is None:
        raise HTTPException(404, "Позиция годового списка не найдена")
    return {
        "item_id": str(row["item_id"]),
        "site_id": str(row["site_id"]),
        "plan_id": str(row["plan_id"]),
        "equipment_id": str(row["equipment_id"]) if row["equipment_id"] else None,
        "equipment_asset_code": row["equipment_asset_code"],
        "equipment_name": row["equipment_name"],
        "name": row["name"],
        "quantity": row["quantity"],
        "unit": row["unit"],
        "note": row["note"],
        "revision": row["revision"],
        "created_at": row["created_at"].isoformat(),
        "updated_at": row["updated_at"].isoformat(),
    }


def _plan_response(v, year):
    plan = _plan(v, year)
    if plan is None:
        return {"site_id": str(v.principal.site_id), "year": year, "plan_id": None,
                "created_at": None, "updated_at": None, "items": [], "total": 0}
    rows = v.session.execute(text(ITEM_SELECT + """
        WHERE i.site_id=:site AND i.plan_id=:plan
        ORDER BY i.created_at, i.item_id
    """), _params(v, plan=plan["plan_id"])).mappings().all()
    return {
        "site_id": str(plan["site_id"]),
        "year": plan["year"],
        "plan_id": str(plan["plan_id"]),
        "created_at": plan["created_at"].isoformat(),
        "updated_at": plan["updated_at"].isoformat(),
        "items": [_item_response(row) for row in rows],
        "total": len(rows),
    }


def _check_equipment(v, equipment_id):
    if equipment_id is None:
        return
    found = v.rows("equipment", equipment_id=equipment_id)
    if not found:
        raise HTTPException(404, "Оборудование не найдено")
    if found[0].status == "retired":
        raise HTTPException(422, "Выведенное из эксплуатации оборудование нельзя добавить в план")


def _fingerprint(command):
    payload = {
        "equipment_id": str(command.equipment_id) if command.equipment_id else None,
        "name": command.name,
        "quantity": format(command.quantity, "f"),
        "unit": command.unit,
        "note": command.note,
    }
    return sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _duplicate(v, plan_id, equipment_id, *, exclude=None):
    if equipment_id is None:
        return None
    return v.session.execute(text("""
        SELECT item_id FROM procurement_items
        WHERE site_id=:site AND plan_id=:plan AND equipment_id=:equipment AND item_id<>:exclude
    """), _params(v, plan=plan_id, equipment=str(equipment_id),
                  exclude=str(exclude) if exclude else "00000000-0000-0000-0000-000000000000")).scalar()


def register_routes(app, views):
    @app.get(PLAN, summary="Годовой список оборудования объекта")
    def procurement_plan_read(year: int = Path(ge=2000, le=2100), response: Response = None,
                              v=Depends(views)):
        _guard(v, *READ_ROLES)
        response.headers.update(CACHE)
        return _plan_response(v, _year(year))

    @app.get(ITEM, summary="Позиция годового списка оборудования")
    def procurement_item_read(item_id: UUID, response: Response = None, v=Depends(views)):
        _guard(v, *READ_ROLES)
        response.headers.update(CACHE)
        return _item_response(_item(v, item_id))

    @app.post(PLAN + "/items", status_code=201, summary="Добавить позицию в годовой список")
    def procurement_item_create(year: int, command: ProcurementItemCreate,
                                response: Response = None, v=Depends(views)):
        _year(year)
        with _edit(v, roles=WRITE_ROLES, exact_roles=True, permission="edit_procurement"):
            plan_id = _ensure_plan(v, year)
            _check_equipment(v, command.equipment_id)
            fingerprint = _fingerprint(command)
            previous = v.session.execute(text("""
                SELECT item_id,request_sha256 FROM procurement_items
                WHERE site_id=:site AND plan_id=:plan AND idempotency_key=:key
            """), _params(v, plan=plan_id, key=command.idempotency_key)).mappings().first()
            if previous:
                if previous["request_sha256"] != fingerprint:
                    raise HTTPException(409, "IDEMPOTENCY_KEY_REUSED: ключ запроса уже использован с другими данными")
                response.status_code = 200
                return _item_response(_item(v, previous["item_id"]))
            if _duplicate(v, plan_id, command.equipment_id):
                raise HTTPException(409, "ENTRY_ALREADY_EXISTS: это оборудование уже есть в годовом списке")
            item_id = v.session.execute(text("""
                INSERT INTO procurement_items
                    (site_id,plan_id,equipment_id,name,quantity,unit,note,request_sha256,idempotency_key,created_by,updated_by)
                VALUES (:site,:plan,:equipment,:name,:quantity,:unit,:note,:fingerprint,:key,:actor,:actor)
                RETURNING item_id
            """), _params(v, plan=plan_id, equipment=command.equipment_id, name=command.name,
                          quantity=command.quantity, unit=command.unit, note=command.note,
                          fingerprint=fingerprint, key=command.idempotency_key,
                          actor=v.principal.user_id)).scalar_one()
            _touch_plan(v, plan_id)
            _audit(v, "procurement_items", item_id, "create", {
                "year": year, "name": command.name, "unit": command.unit,
                "quantity": str(command.quantity), "equipment_id": str(command.equipment_id) if command.equipment_id else None,
            })
            return _item_response(_item(v, item_id))

    @app.patch(ITEM, summary="Изменить позицию годового списка")
    def procurement_item_update(item_id: UUID, command: ProcurementItemEdit,
                                response: Response = None, v=Depends(views)):
        with _edit(v, roles=WRITE_ROLES, exact_roles=True, permission="edit_procurement"):
            row = v.session.execute(text("""
                SELECT * FROM procurement_items WHERE site_id=:site AND item_id=:item FOR UPDATE
            """), _params(v, item=item_id)).mappings().first()
            if row is None:
                raise HTTPException(404, "Позиция годового списка не найдена")
            if row["revision"] != command.expected_revision:
                raise HTTPException(409, "REVISION_CONFLICT: данные изменились; обновите форму")
            _check_equipment(v, command.equipment_id)
            if _duplicate(v, row["plan_id"], command.equipment_id, exclude=item_id):
                raise HTTPException(409, "ENTRY_ALREADY_EXISTS: это оборудование уже есть в годовом списке")
            v.session.execute(text("""
                UPDATE procurement_items
                SET equipment_id=:equipment,name=:name,quantity=:quantity,unit=:unit,note=:note,
                    revision=revision+1,updated_by=:actor,updated_at=now()
                WHERE site_id=:site AND item_id=:item
            """), _params(v, item=item_id, equipment=command.equipment_id, name=command.name,
                          quantity=command.quantity, unit=command.unit, note=command.note,
                          actor=v.principal.user_id))
            _touch_plan(v, row["plan_id"])
            _audit(v, "procurement_items", item_id, "update", {
                "revision": command.expected_revision + 1, "name": command.name,
                "unit": command.unit, "quantity": str(command.quantity),
                "equipment_id": str(command.equipment_id) if command.equipment_id else None,
            })
            return _item_response(_item(v, item_id))
