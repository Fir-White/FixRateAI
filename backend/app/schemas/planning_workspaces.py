"""Preparation accepts unknown inputs without weakening approved-domain validation."""
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WorkspacePeriod(Model):
    kind: Literal["month", "year"]
    year: int = Field(strict=True, ge=2000, le=2200)
    month: int | None = Field(default=None, strict=True, ge=1, le=12)

    @model_validator(mode="after")
    def coherent(self):
        if (self.kind == "month") != (self.month is not None):
            raise ValueError("Для месяца нужны год и номер месяца; для года номер месяца не задаётся")
        return self


class WorkspaceSource(Model):
    source_kind: Literal["workbook"] = "workbook"
    book_id: UUID
    version: int = Field(strict=True, ge=1, le=2147483647)
    source_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    sheet: str | None = Field(default=None, min_length=1, max_length=255)
    rows: list[Annotated[int, Field(strict=True, ge=1, le=1048576)]] | None = Field(
        default=None, min_length=1, max_length=300)

    @model_validator(mode="after")
    def coherent(self):
        if self.rows is not None:
            if self.sheet is None:
                raise ValueError("Для выбранных строк нужен точный лист")
            if len(set(self.rows)) != len(self.rows):
                raise ValueError("Выбранные строки не должны повторяться")
            self.rows.sort()
        return self


class WorkspaceFields(Model):
    title: str = Field(default="Подготовка обслуживания", min_length=1, max_length=256)
    period: WorkspacePeriod | None = None
    system_ids: list[UUID] = Field(default_factory=list, max_length=100)
    source_refs: list[WorkspaceSource] = Field(default_factory=list, max_length=20)

    @field_validator("title")
    @classmethod
    def title_text(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("Укажите название подготовки")
        return value

    @model_validator(mode="after")
    def unique_refs(self):
        if len(set(self.system_ids)) != len(self.system_ids):
            raise ValueError("Инженерные системы не должны повторяться")
        keys = [(ref.book_id, ref.version, ref.sheet) for ref in self.source_refs]
        if len(set(keys)) != len(keys):
            raise ValueError("Источник и лист одной версии не должны повторяться")
        if sum(len(ref.rows or []) for ref in self.source_refs)>300:
            raise ValueError("Выберите не более 300 строк по всем источникам подготовки")
        return self


class WorkspaceCreate(WorkspaceFields):
    request_id: UUID
    expected_revision: int = Field(strict=True, ge=0, le=0)
    intent: Literal["calculate", "transfer"]


class WorkspaceUpdate(Model):
    request_id: UUID
    expected_revision: int = Field(strict=True, ge=1, le=2147483646)
    title: str | None = Field(default=None, min_length=1, max_length=256)
    period: WorkspacePeriod | None = None
    system_ids: list[UUID] | None = Field(default=None, max_length=100)
    source_refs: list[WorkspaceSource] | None = Field(default=None, max_length=20)

    @model_validator(mode="after")
    def coherent(self):
        for field in ("title", "system_ids", "source_refs"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} не может быть null")
        if self.title is not None:
            self.title = WorkspaceFields.title_text(self.title)
        if self.system_ids is not None and len(set(self.system_ids)) != len(self.system_ids):
            raise ValueError("Инженерные системы не должны повторяться")
        if self.source_refs is not None:
            keys = [(ref.book_id, ref.version, ref.sheet) for ref in self.source_refs]
            if len(set(keys)) != len(keys):
                raise ValueError("Источник и лист одной версии не должны повторяться")
            if sum(len(ref.rows or []) for ref in self.source_refs)>300:
                raise ValueError("Выберите не более 300 строк по всем источникам подготовки")
        return self


class WorkspaceCompositionRequest(Model):
    expected_revision: int = Field(strict=True,ge=1,le=2147483646)
    offset: int = Field(default=0,strict=True,ge=0,le=1000000)
    issue_offset: int = Field(default=0,strict=True,ge=0,le=1000000)
    expected_scope_sha256: str | None = Field(default=None,pattern=r"^[a-f0-9]{64}$")


class WorkspaceSelectPlan(Model):
    request_id: UUID
    expected_revision: int = Field(strict=True,ge=1,le=2147483646)
    draft_id: UUID
    plan_revision: int = Field(strict=True,ge=1,le=2147483647)
