"""Confirmation rules and source coordinates for preparing work from XLSX marks."""

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


Column = Annotated[str, Field(pattern=r"^[A-Z]{1,3}$")]
Clock = Annotated[str, Field(pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")]
Code = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
MarkKind = Literal["regular", "day", "night", "combined", "unsupported"]
MarkOverride = Literal["regular", "day", "night", "skip"]
PreparationAxis = Literal["days", "months", "operations"]
PreparationSubject = Literal["schedule", "operations", "equipment", "parts"]
ManualField = Literal[
    "code", "kind", "frequency", "site", "system", "system_code", "equipment", "equipment_code", "equipment_group",
    "room", "duration", "norm", "norm_unit", "crew", "part", "part_quantity", "resource", "actual_runtime",
]
CandidateField = Literal[
    "operation", "code", "kind", "frequency", "site", "system", "system_code", "equipment", "equipment_code",
    "equipment_group", "group", "room", "duration", "norm", "norm_unit", "crew", "part", "part_quantity",
    "resource", "actual_runtime", "usage_unclassified", "plan_year", "plan_month", "period",
]


class PreparationManualMapping(BaseModel):
    model_config = ConfigDict(extra="forbid")

    header_row: int = Field(ge=1, le=1048576)
    title_column: Column
    first_data_row: int | None = Field(default=None, ge=1, le=1048576)
    last_data_row: int | None = Field(default=None, ge=1, le=1048576)
    axis: PreparationAxis
    calendar_start_column: Column | None = None
    calendar_end_column: Column | None = None
    period_row: int | None = Field(default=None, ge=1, le=1048576)
    period_start: int | None = Field(default=None, ge=1, le=31)
    month: int | None = Field(default=None, ge=1, le=12)
    columns: dict[ManualField, Column] = Field(default_factory=dict, max_length=18)

    @model_validator(mode="after")
    def validate_shape(self):
        if self.axis != "operations" and not (self.calendar_start_column and self.calendar_end_column):
            raise ValueError("Укажите начало и конец диапазона календарных колонок.")
        if self.axis == "operations" and (self.calendar_start_column or self.calendar_end_column or
                                          self.period_row or self.period_start):
            raise ValueError("Календарные колонки доступны для дневных или месячных графиков.")
        if self.month is not None and self.axis != "days":
            raise ValueError("Месяц блока можно указать только для дневного графика.")
        start = self.first_data_row or max(self.header_row, self.period_row or 0) + 1
        if start <= max(self.header_row, self.period_row or 0) or self.last_data_row and self.last_data_row < start:
            raise ValueError("Данные должны находиться после заголовка и строки периодов.")
        if len(set(self.columns.values())) != len(self.columns) or any(
            col == self.title_column and field not in ("equipment", "part") for field, col in self.columns.items()
        ):
            raise ValueError("Не назначайте одной колонке несколько разных полей.")
        return self


class PreparationBinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    row: int = Field(ge=1, le=1048576)
    asset_code: Code
    operation_code: Code
    planned_hours: Decimal | None = Field(default=None, gt=0, le=9999, decimal_places=2, allow_inf_nan=False)
    columns: list[Column] | None = Field(default=None, min_length=1, max_length=31)
    mark_overrides: dict[Column, MarkOverride] = Field(default_factory=dict, max_length=31)


class PreparationQuantityRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    header_row: int = Field(ge=1, le=1048576)
    scope: Literal["month", "year"]
    annual_column: Column | None = None
    weekdays: list[Annotated[int, Field(ge=1, le=7)]] = Field(default_factory=list, max_length=7)
    excluded_dates: list[date] = Field(default_factory=list, max_length=366)
    use_cached_formula: bool = False

    @model_validator(mode="after")
    def validate_period(self):
        if (self.scope == "year") != (self.annual_column is not None):
            raise ValueError("Для годового количества укажите отдельную колонку итога за год.")
        if len(set(self.weekdays)) != len(self.weekdays) or len(set(self.excluded_dates)) != len(self.excluded_dates):
            raise ValueError("Дни недели и исключённые даты не должны повторяться.")
        return self


class WorkbookPreparationOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sheet: str = Field(min_length=1, max_length=255)
    year: int | None = Field(default=None, ge=2000, le=2099)
    month: int | None = Field(default=None, ge=1, le=12)
    month_day: int | None = Field(default=None, ge=1, le=31)
    day_start: Clock | None = None
    night_start: Clock | None = None
    default_start: Clock | None = None
    regular_times: list[Clock] = Field(default_factory=list, max_length=12)
    day_times: list[Clock] = Field(default_factory=list, max_length=12)
    night_times: list[Clock] = Field(default_factory=list, max_length=12)
    night_after_midnight_times: list[Clock] = Field(default_factory=list, max_length=12)
    combined_shift: Literal["day", "night", "both"] | None = None
    quantity_rules: list[PreparationQuantityRule] = Field(default_factory=list, max_length=200)
    confirmed_marks: bool = False
    deadline_same_day: bool = False
    deadline_days: int | None = Field(default=None, ge=1, le=31)
    manual: PreparationManualMapping | None = None
    bindings: list[PreparationBinding] = Field(default_factory=list, max_length=1000)

    @model_validator(mode="after")
    def unique_source_coordinates(self):
        if len({binding.row for binding in self.bindings}) != len(self.bindings):
            raise ValueError("Строка исходника указана несколько раз.")
        if any(binding.columns and len(set(binding.columns)) != len(binding.columns) for binding in self.bindings):
            raise ValueError("Одна отметка указана несколько раз.")
        if self.deadline_same_day and self.deadline_days is not None:
            raise ValueError("Выберите один способ задания крайнего срока.")
        if any(len(set(items)) != len(items) for items in (
            self.regular_times, self.day_times, self.night_times, self.night_after_midnight_times,
        )):
            raise ValueError("Время выполнения внутри смены не должно повторяться.")
        if len({rule.header_row for rule in self.quantity_rules}) != len(self.quantity_rules):
            raise ValueError("Для каждого блока выберите только один источник количества.")
        if any(binding.columns is not None and set(binding.mark_overrides) - set(binding.columns)
               for binding in self.bindings):
            raise ValueError("Уточнять можно только выбранные календарные отметки.")
        return self


class PreparationCandidate(BaseModel):
    field: CandidateField
    value: str
    raw: str
    sheet: str
    row: int
    column: Column
    address: str
    range: str | None = None
    rule: str
    confirmation: Literal["unconfirmed"] = "unconfirmed"
    formula: bool = False
    formula_text: str | None = None
    raw_truncated: bool = False


class PreparationMark(BaseModel):
    column: Column
    period: int
    value: str
    kind: MarkKind
    cell_type: str | None = None
    sheet: str
    row: int
    address: str
    range: str | None = None
    raw: str
    rule: str
    confirmation: Literal["unconfirmed"] = "unconfirmed"
    formula: bool = False
    formula_text: str | None = None
    raw_truncated: bool = False


class PreparationRow(BaseModel):
    row: int
    column: Column
    offset: int
    code: str
    title: str
    group: str
    kind: str
    frequency: str
    source_hours: str
    marks: list[PreparationMark]
    candidates: list[PreparationCandidate] = Field(default_factory=list)


class PreparationSection(BaseModel):
    header_row: int
    title: str
    axis: PreparationAxis
    month: int | None
    year: int | None = None
    subject: PreparationSubject = "schedule"
    manual: bool = False
    candidates: list[PreparationCandidate] = Field(default_factory=list)
    rows: list[PreparationRow]


class PreparationSheet(BaseModel):
    name: str
    sections: list[PreparationSection]


class SourceRowLinkTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")

    binding_id: UUID
    binding_revision: int = Field(ge=1, le=2_147_483_647)
    equipment_id: UUID
    operation_template_id: UUID
    maintenance_rule_id: UUID
    regulation_edition_id: UUID


class SourceRowLink(BaseModel):
    model_config = ConfigDict(extra="forbid")

    row: int = Field(ge=2, le=1_048_576)
    header_row: int = Field(ge=1, le=1_048_575)
    address: str = Field(pattern=r"^[A-Z]{1,3}[1-9][0-9]{0,6}$")
    target: SourceRowLinkTarget
    supersedes_revision: int | None = Field(default=None, ge=1, le=2_147_483_647)


class SourceRowLinksPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0, le=2_147_483_646)
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    sheet: str = Field(min_length=1, max_length=255)
    checked_on: date
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
    manual: PreparationManualMapping | None = None
    rows: list[SourceRowLink] = Field(min_length=1, max_length=300)

    @model_validator(mode="after")
    def validate_rows(self):
        if len({item.row for item in self.rows}) != len(self.rows):
            raise ValueError("Выберите каждую исходную строку не более одного раза.")
        if any(item.header_row >= item.row for item in self.rows):
            raise ValueError("Исходная строка должна находиться после заголовка блока.")
        return self


class SourceRowLinksSave(SourceRowLinksPreview):
    request_id: UUID


class WorkbookNormReviewCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: UUID
    expected_revision: int = Field(ge=0, le=2_147_483_646)
    action: Literal["accept", "correct", "reject"]
    candidate_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    replacement_binding_id: UUID | None = None
    replacement_candidate_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]

    @model_validator(mode="after")
    def replacement(self):
        complete = self.replacement_binding_id is not None and self.replacement_candidate_id is not None
        if self.action == "correct" and not complete:
            raise ValueError("Для исправления выберите проверяемую редакцию и её кандидат.")
        if self.action != "correct" and (self.replacement_binding_id is not None or self.replacement_candidate_id is not None):
            raise ValueError("Альтернативное основание передаётся только для исправления.")
        return self
