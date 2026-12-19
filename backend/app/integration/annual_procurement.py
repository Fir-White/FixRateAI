"""Annual procurement planning: annual list (#9), order dates (#10), suppliers & budget (#11), order & partial receipt (#21)."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Literal
from uuid import UUID, uuid4

from fastapi import Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from app.security.sessions import authenticate, has_role

PREFIX = "/api/v1/maintenance/annual-procurement"
PROCUREMENT_ROLES = ("director", "chief_engineer")


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SupplierCreate(StrictBody):
    name: str = Field(min_length=1, max_length=256)
    inn: str | None = Field(default=None, max_length=32)
    contact: str | None = Field(default=None, max_length=256)
    note: str | None = Field(default=None, max_length=1000)


class AnnualItemCreate(StrictBody):
    plan_year: int = Field(ge=2024, le=2100)
    source_kind: Literal["director_plan", "ppr", "resource_replacement"] = "director_plan"
    title: str = Field(min_length=1, max_length=256)
    equipment_id: UUID | None = None
    equipment_name: str | None = Field(default=None, max_length=256)
    needed_month: int = Field(ge=1, le=12)
    needed_by: date | None = None
    lead_time_days: int = Field(default=14, ge=0, le=365)
    quantity: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    unit: str = Field(default="шт.", min_length=1, max_length=32)
    unit_price: Decimal = Field(ge=0, max_digits=14, decimal_places=2)
    supplier_id: UUID | None = None
    related_work_code: str | None = Field(default=None, max_length=64)
    note: str | None = Field(default=None, max_length=1000)


class PlaceOrderBody(StrictBody):
    supplier_id: UUID | None = None
    ordered_qty: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    unit_price: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    note: str | None = Field(default=None, max_length=1000)


class ReceiveBody(StrictBody):
    received_qty: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    note: str | None = Field(default=None, max_length=1000)


def ensure_tables(db) -> None:
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS procurement_suppliers (
            supplier_id UUID PRIMARY KEY,
            site_id UUID NOT NULL REFERENCES sites(site_id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            inn TEXT,
            contact TEXT,
            note TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """))
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS annual_procurement_items (
            item_id UUID PRIMARY KEY,
            site_id UUID NOT NULL REFERENCES sites(site_id) ON DELETE CASCADE,
            plan_year INTEGER NOT NULL,
            source_kind TEXT NOT NULL CHECK (source_kind IN ('director_plan', 'ppr', 'resource_replacement')),
            title TEXT NOT NULL,
            equipment_id UUID,
            equipment_name TEXT,
            needed_month INTEGER NOT NULL CHECK (needed_month BETWEEN 1 AND 12),
            needed_by DATE NOT NULL,
            lead_time_days INTEGER NOT NULL DEFAULT 14,
            order_by DATE NOT NULL,
            quantity NUMERIC(12, 2) NOT NULL,
            unit TEXT NOT NULL DEFAULT 'шт.',
            unit_price NUMERIC(14, 2) NOT NULL DEFAULT 0,
            supplier_id UUID REFERENCES procurement_suppliers(supplier_id) ON DELETE SET NULL,
            status TEXT NOT NULL DEFAULT 'planned' CHECK (status IN ('planned', 'ordered', 'partially_received', 'received')),
            ordered_qty NUMERIC(12, 2) NOT NULL DEFAULT 0,
            ordered_amount NUMERIC(14, 2) NOT NULL DEFAULT 0,
            ordered_at TIMESTAMPTZ,
            received_qty NUMERIC(12, 2) NOT NULL DEFAULT 0,
            received_at TIMESTAMPTZ,
            related_work_code TEXT,
            note TEXT,
            created_by UUID,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """))


def _require_procurement_role(v, request: Request) -> None:
    current = authenticate(request, v.session, lock=False)
    if not has_role(current.role, PROCUREMENT_ROLES):
        raise HTTPException(403, "Доступ к плану закупок и бюджету открыт только Руководителю и Главному инженеру.")


def _serialize_item(row: dict, suppliers_by_id: dict[str, dict]) -> dict:
    qty = Decimal(str(row["quantity"]))
    price = Decimal(str(row["unit_price"]))
    received = Decimal(str(row["received_qty"]))
    ordered_qty = Decimal(str(row["ordered_qty"]))
    ordered_amount = Decimal(str(row["ordered_amount"]))
    planned_budget = (qty * price).quantize(Decimal("0.01"))
    deficit = max(Decimal("0"), qty - received)
    sup = suppliers_by_id.get(str(row["supplier_id"])) if row.get("supplier_id") else None
    return dict(
        id=str(row["item_id"]),
        planYear=int(row["plan_year"]),
        sourceKind=row["source_kind"],
        title=row["title"],
        equipmentId=str(row["equipment_id"]) if row.get("equipment_id") else None,
        equipmentName=row.get("equipment_name") or "",
        neededMonth=int(row["needed_month"]),
        neededBy=row["needed_by"].isoformat(),
        leadTimeDays=int(row["lead_time_days"]),
        orderBy=row["order_by"].isoformat(),
        quantity=float(qty),
        unit=row["unit"],
        unitPrice=float(price),
        plannedBudget=float(planned_budget),
        supplierId=str(row["supplier_id"]) if row.get("supplier_id") else None,
        supplierName=sup["name"] if sup else None,
        status=row["status"],
        orderedQty=float(ordered_qty),
        orderedAmount=float(ordered_amount),
        orderedAt=row["ordered_at"].isoformat() if row.get("ordered_at") else None,
        receivedQty=float(received),
        receivedAt=row["received_at"].isoformat() if row.get("received_at") else None,
        deficitQty=float(deficit),
        relatedWorkCode=row.get("related_work_code"),
        note=row.get("note"),
    )


def register_routes(app, views):
    @app.get(PREFIX)
    def list_annual_procurement(request: Request, year: int = Query(2027, ge=2024, le=2100), v=Depends(views)):
        _require_procurement_role(v, request)
        db = v.session
        ensure_tables(db)
        site_id = v.principal.site_id

        sup_rows = db.execute(
            text("SELECT * FROM procurement_suppliers WHERE site_id=:site ORDER BY name"),
            dict(site=site_id),
        ).mappings().all()
        suppliers = [
            dict(
                id=str(r["supplier_id"]),
                name=r["name"],
                inn=r["inn"],
                contact=r["contact"],
                note=r["note"],
            )
            for r in sup_rows
        ]
        sup_by_id = {s["id"]: s for s in suppliers}

        item_rows = db.execute(
            text("""SELECT * FROM annual_procurement_items
                WHERE site_id=:site AND plan_year=:year
                ORDER BY needed_month, order_by, title"""),
            dict(site=site_id, year=year),
        ).mappings().all()
        items = [_serialize_item(dict(r), sup_by_id) for r in item_rows]

        total_budget = sum(i["plannedBudget"] for i in items)
        ordered_total = sum(i["orderedAmount"] for i in items)
        deficit_items = sum(1 for i in items if i["deficitQty"] > 0 and i["status"] != "received")
        partial_items = sum(1 for i in items if i["status"] == "partially_received")
        by_month: dict[int, dict] = {}
        for i in items:
            m = i["neededMonth"]
            bucket = by_month.setdefault(m, dict(month=m, items=0, plannedBudget=0.0, orderedAmount=0.0, deficitItems=0))
            bucket["items"] += 1
            bucket["plannedBudget"] = round(bucket["plannedBudget"] + i["plannedBudget"], 2)
            bucket["orderedAmount"] = round(bucket["orderedAmount"] + i["orderedAmount"], 2)
            if i["deficitQty"] > 0:
                bucket["deficitItems"] += 1

        return dict(
            year=year,
            siteId=str(site_id),
            siteName=v.principal.site_name,
            role=v.principal.role,
            suppliers=suppliers,
            items=items,
            summary=dict(
                totalItems=len(items),
                totalBudget=round(total_budget, 2),
                orderedAmount=round(ordered_total, 2),
                deficitItems=deficit_items,
                partialItems=partial_items,
                byMonth=[by_month[m] for m in sorted(by_month)],
            ),
        )

    @app.post(PREFIX + "/suppliers", status_code=201)
    def create_supplier(payload: SupplierCreate, request: Request, v=Depends(views)):
        _require_procurement_role(v, request)
        db = v.session
        ensure_tables(db)
        sid = uuid4()
        db.execute(
            text("""INSERT INTO procurement_suppliers(supplier_id, site_id, name, inn, contact, note)
                VALUES (:id, :site, :name, :inn, :contact, :note)"""),
            dict(id=sid, site=v.principal.site_id, name=payload.name, inn=payload.inn, contact=payload.contact, note=payload.note),
        )
        db.commit()
        return dict(id=str(sid), name=payload.name, inn=payload.inn, contact=payload.contact, note=payload.note)

    @app.post(PREFIX + "/items", status_code=201)
    def create_annual_item(payload: AnnualItemCreate, request: Request, v=Depends(views)):
        _require_procurement_role(v, request)
        db = v.session
        ensure_tables(db)
        site_id = v.principal.site_id
        needed_by = payload.needed_by or date(payload.plan_year, payload.needed_month, 1)
        order_by = needed_by - timedelta(days=payload.lead_time_days)
        eq_name = payload.equipment_name
        if payload.equipment_id and not eq_name:
            eq_name = db.scalar(
                text("SELECT name FROM equipment WHERE site_id=:site AND equipment_id=:eq"),
                dict(site=site_id, eq=payload.equipment_id),
            )
        item_id = uuid4()
        db.execute(
            text("""INSERT INTO annual_procurement_items(
                    item_id, site_id, plan_year, source_kind, title, equipment_id, equipment_name,
                    needed_month, needed_by, lead_time_days, order_by, quantity, unit, unit_price,
                    supplier_id, status, related_work_code, note, created_by
                ) VALUES (
                    :id, :site, :year, :source, :title, :eq_id, :eq_name,
                    :month, :needed_by, :lead, :order_by, :qty, :unit, :price,
                    :sup_id, 'planned', :work_code, :note, :actor
                )"""),
            dict(
                id=item_id,
                site=site_id,
                year=payload.plan_year,
                source=payload.source_kind,
                title=payload.title,
                eq_id=payload.equipment_id,
                eq_name=eq_name,
                month=payload.needed_month,
                needed_by=needed_by,
                lead=payload.lead_time_days,
                order_by=order_by,
                qty=payload.quantity,
                unit=payload.unit,
                price=payload.unit_price,
                sup_id=payload.supplier_id,
                work_code=payload.related_work_code,
                note=payload.note,
                actor=v.principal.user_id,
            ),
        )
        db.commit()
        row = db.execute(text("SELECT * FROM annual_procurement_items WHERE item_id=:id"), dict(id=item_id)).mappings().one()
        sup_rows = db.execute(text("SELECT supplier_id, name FROM procurement_suppliers WHERE site_id=:site"), dict(site=site_id)).mappings().all()
        return _serialize_item(dict(row), {str(r["supplier_id"]): dict(id=str(r["supplier_id"]), name=r["name"]) for r in sup_rows})

    @app.post(PREFIX + "/items/{item_id}/order")
    def place_annual_order(item_id: UUID, payload: PlaceOrderBody, request: Request, v=Depends(views)):
        _require_procurement_role(v, request)
        db = v.session
        ensure_tables(db)
        site_id = v.principal.site_id
        row = db.execute(
            text("SELECT * FROM annual_procurement_items WHERE site_id=:site AND item_id=:id FOR UPDATE"),
            dict(site=site_id, id=item_id),
        ).mappings().first()
        if not row:
            raise HTTPException(404, "Позиция закупки не найдена.")
        qty = payload.ordered_qty if payload.ordered_qty is not None else Decimal(str(row["quantity"]))
        price = payload.unit_price if payload.unit_price is not None else Decimal(str(row["unit_price"]))
        amount = (qty * price).quantize(Decimal("0.01"))
        sup_id = payload.supplier_id if payload.supplier_id is not None else row["supplier_id"]
        next_status = "received" if Decimal(str(row["received_qty"])) >= Decimal(str(row["quantity"])) else ("partially_received" if Decimal(str(row["received_qty"])) > 0 else "ordered")
        db.execute(
            text("""UPDATE annual_procurement_items
                SET supplier_id=:sup, unit_price=:price, ordered_qty=:oqty, ordered_amount=:oamt,
                    ordered_at=:now, status=:st, note=COALESCE(:note, note), updated_at=:now
                WHERE site_id=:site AND item_id=:id"""),
            dict(sup=sup_id, price=price, oqty=qty, oamt=amount, now=datetime.now(timezone.utc),
                 st=next_status, note=payload.note, site=site_id, id=item_id),
        )
        db.commit()
        updated = db.execute(text("SELECT * FROM annual_procurement_items WHERE item_id=:id"), dict(id=item_id)).mappings().one()
        sup_rows = db.execute(text("SELECT supplier_id, name FROM procurement_suppliers WHERE site_id=:site"), dict(site=site_id)).mappings().all()
        return _serialize_item(dict(updated), {str(r["supplier_id"]): dict(id=str(r["supplier_id"]), name=r["name"]) for r in sup_rows})

    @app.post(PREFIX + "/items/{item_id}/receive")
    def receive_annual_order(item_id: UUID, payload: ReceiveBody, request: Request, v=Depends(views)):
        _require_procurement_role(v, request)
        db = v.session
        ensure_tables(db)
        site_id = v.principal.site_id
        row = db.execute(
            text("SELECT * FROM annual_procurement_items WHERE site_id=:site AND item_id=:id FOR UPDATE"),
            dict(site=site_id, id=item_id),
        ).mappings().first()
        if not row:
            raise HTTPException(404, "Позиция закупки не найдена.")
        total_qty = Decimal(str(row["quantity"]))
        new_received = min(total_qty, Decimal(str(row["received_qty"])) + payload.received_qty)
        next_status = "received" if new_received >= total_qty else "partially_received"
        db.execute(
            text("""UPDATE annual_procurement_items
                SET received_qty=:rqty, received_at=:now, status=:st,
                    note=COALESCE(:note, note), updated_at=:now
                WHERE site_id=:site AND item_id=:id"""),
            dict(rqty=new_received, now=datetime.now(timezone.utc), st=next_status,
                 note=payload.note, site=site_id, id=item_id),
        )
        db.commit()
        updated = db.execute(text("SELECT * FROM annual_procurement_items WHERE item_id=:id"), dict(id=item_id)).mappings().one()
        sup_rows = db.execute(text("SELECT supplier_id, name FROM procurement_suppliers WHERE site_id=:site"), dict(site=site_id)).mappings().all()
        return _serialize_item(dict(updated), {str(r["supplier_id"]): dict(id=str(r["supplier_id"]), name=r["name"]) for r in sup_rows})
