"""Annual procurement equipment list contracts (issue #9)."""
from decimal import Decimal
from uuid import UUID

from pydantic import Field

from app.schemas.management import Input, Revision

MAX_QUANTITY = Decimal("1000000000")


class ProcurementItemCreate(Input):
    equipment_id: UUID | None = None
    name: str = Field(min_length=1, max_length=256)
    quantity: Decimal = Field(gt=0, le=MAX_QUANTITY, max_digits=18, decimal_places=3)
    unit: str = Field(min_length=1, max_length=64)
    note: str | None = Field(default=None, max_length=2000)
    idempotency_key: UUID


class ProcurementItemEdit(Revision):
    equipment_id: UUID | None = None
    name: str = Field(min_length=1, max_length=256)
    quantity: Decimal = Field(gt=0, le=MAX_QUANTITY, max_digits=18, decimal_places=3)
    unit: str = Field(min_length=1, max_length=64)
    note: str | None = Field(default=None, max_length=2000)
