"""Opt-in reminder settings, without default recipient, day or lead time."""
from uuid import UUID

from pydantic import Field, model_validator
from .management import Input
from .procurement import PurchaseDay


class ReminderCommand(Input):
    expected_revision: int = Field(strict=True, ge=0)
    idempotency_key: UUID
    enabled: bool = Field(strict=True)
    recipient_user_id: UUID | None


class ProcurementReminderCommand(ReminderCommand):
    sheet_id: UUID | None

    @model_validator(mode='after')
    def explicit_selection(self):
        if self.enabled and (self.sheet_id is None or self.recipient_user_id is None):
            raise ValueError('Выберите ведомость точной версии и получателя')
        return self


class ComponentReminderCommand(ReminderCommand):
    lead_time_months: int | None = Field(strict=True, ge=0, le=1200)
    reminder_day: PurchaseDay | None

    @model_validator(mode='after')
    def explicit_calendar(self):
        if self.enabled and (self.recipient_user_id is None or self.lead_time_months is None or self.reminder_day is None):
            raise ValueError('Выберите получателя, опережение и правило дня месяца')
        return self
