"""Equipment registry input: resource values always carry explicit units and source."""
from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from pydantic import AwareDatetime, Field, field_validator, model_validator
from app.schemas.management import Input, NamedReference, Revision

SystemGroup = Literal['electricity', 'water', 'air']
UsageUnit = Literal['hour', 'cycle', 'km']


class CalendarResourcePolicy(Input):
    format_version: int = Field(strict=True, ge=1, le=1)
    unit: Literal['month', 'year']
    count: int = Field(strict=True, gt=0)
    anchor_on: date | None
    month_end_rule: Literal['clip', 'same_day']


class SystemCreate(NamedReference):
    system_group: SystemGroup | None = None


class SystemEdit(Revision):
    system_group: SystemGroup | None


class SiteSelection(Input):
    site_id: UUID


class BuildingCreate(Input):
    name: str = Field(min_length=1, max_length=256)
    address: str | None = Field(default=None, max_length=1000)
    timezone: str = Field(min_length=1, max_length=128)

    @field_validator('timezone')
    @classmethod
    def known_timezone(cls, value):
        try: ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError): raise ValueError('Неизвестный часовой пояс') from None
        return value


class ComponentDefinition(Input):
    position_code: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=256)
    part_number: str | None = Field(default=None, max_length=128)
    serial_number: str | None = Field(default=None, max_length=128)
    installed_on: date
    usage_unit: UsageUnit = 'hour'
    initial_usage: Decimal = Field(ge=0, max_digits=15, decimal_places=3)
    resource_limit: Decimal | None = Field(default=None, gt=0, max_digits=15, decimal_places=3)
    resource_basis: str | None = Field(default=None, max_length=2000)
    calendar_resource: CalendarResourcePolicy | None = Field(default=None, exclude=True)

    @model_validator(mode='after')
    def resource_source(self):
        if self.resource_limit is not None and not self.resource_basis:
            raise ValueError('Для ресурса детали укажите источник норматива')
        if self.calendar_resource is not None and (self.resource_limit is not None or not self.resource_basis):
            raise ValueError('Календарный ресурс требует источник и исключает численный лимит наработки')
        return self


class ComponentCreate(ComponentDefinition):
    idempotency_key: UUID | None = Field(default=None, exclude=True)

    @model_validator(mode='after')
    def calendar_install_key(self):
        if 'calendar_resource' in self.model_fields_set and self.idempotency_key is None:
            raise ValueError('Для установки с явной календарной политикой нужен ключ повтора')
        return self


class ComponentReplacement(Revision):
    removed_on: date
    reason: str = Field(min_length=1, max_length=2000)
    replacement: ComponentDefinition | None = None
    work_order_id: UUID | None = None
    work_report_id: UUID | None = None
    idempotency_key: UUID | None = Field(default=None, exclude=True)

    @model_validator(mode='after')
    def calendar_replacement_key(self):
        if self.replacement is not None and 'calendar_resource' in self.replacement.model_fields_set and self.idempotency_key is None:
            raise ValueError('Для замены с явной календарной политикой нужен внешний ключ повтора')
        return self


class ComponentMetadata(Revision):
    name: str = Field(min_length=1, max_length=256)
    part_number: str | None = Field(default=None, max_length=128)
    serial_number: str | None = Field(default=None, max_length=128)
    resource_limit: Decimal | None = Field(default=None, gt=0, max_digits=15, decimal_places=3)
    resource_basis: str | None = Field(default=None, max_length=2000)
    # Legacy XLSX consumers dump this model into ORM attributes. Handle these
    # command-only fields explicitly without silently clearing their policy.
    calendar_resource: CalendarResourcePolicy | None = Field(default=None, exclude=True)
    idempotency_key: UUID | None = Field(default=None, exclude=True)

    @model_validator(mode='after')
    def resource_source(self):
        if self.resource_limit is not None and not self.resource_basis:
            raise ValueError('Для ресурса детали укажите источник норматива')
        if 'calendar_resource' in self.model_fields_set:
            if self.idempotency_key is None:
                raise ValueError('Для изменения календарного ресурса нужен ключ повтора')
            if self.calendar_resource is not None and (self.resource_limit is not None or not self.resource_basis):
                raise ValueError('Календарный ресурс требует источник и исключает численный лимит наработки')
        return self


class UsageReading(Revision):
    measured_at: AwareDatetime
    usage_value: Decimal = Field(ge=0, max_digits=15, decimal_places=3)
    note: str = Field(min_length=1, max_length=2000)


REGISTRY_INPUTS = (SystemCreate, SystemEdit, SiteSelection, BuildingCreate, ComponentCreate, ComponentMetadata, ComponentReplacement, UsageReading)
