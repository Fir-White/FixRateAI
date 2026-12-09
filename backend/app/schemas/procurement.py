"""Manual confirmed demand for one immutable plan version; not a purchase order."""
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, model_validator
from .management import Input


class OccurrenceSource(Input):
    kind: Literal['occurrence']
    occurrence_id: UUID
    equipment_id: UUID


class ComponentSource(Input):
    kind: Literal['component']
    component_id: UUID
    occurrence_id: UUID | None = None


class PurchaseDay(Input):
    day: int = Field(strict=True, ge=1, le=31)
    month_end_rule: Literal['clip', 'same_day']


class ProcurementLineCommand(Input):
    expected_sheet_revision: int = Field(strict=True, ge=0)
    idempotency_key: UUID
    source: Annotated[OccurrenceSource | ComponentSource, Field(discriminator='kind')]
    item_code: str = Field(min_length=1, max_length=128)
    modification: str = Field(max_length=128)
    unit: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=256)
    quantity: Decimal = Field(gt=0, max_digits=15, decimal_places=3)
    quantity_basis: str = Field(min_length=1, max_length=2000)
    needed_on: date | None
    unit_price: Decimal | None = Field(ge=0, max_digits=15, decimal_places=2)
    price_basis: str | None = Field(max_length=2000)
    price_on: date | None
    # Technical bound for date arithmetic, not an agreed procurement norm.
    lead_time_months: int | None = Field(strict=True, ge=0, le=1200)
    purchase_day: PurchaseDay | None
    active: bool = Field(strict=True)

    @model_validator(mode='after')
    def explicit_price(self):
        if self.unit_price is not None:
            if not self.price_basis or self.price_on is None:
                raise ValueError('Для ручной цены нужны дата и основание')
        elif self.price_basis is not None or self.price_on is not None:
            raise ValueError('Неизвестная цена не имеет подтверждённых даты и основания')
        return self
