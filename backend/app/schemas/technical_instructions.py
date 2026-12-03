from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class InstructionData(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    request_id: UUID
    operation_ids: list[UUID] = Field(min_length=1, max_length=50)
    document_type: Literal["procedure", "manual", "regulation", "passport", "other"]
    title: str | None = Field(default=None, min_length=1, max_length=240)
    description: str = Field(default="", max_length=2_000)
    equipment_id: UUID | None = None
    model: str | None = Field(default=None, max_length=240)
    manufacturer: str | None = Field(default=None, max_length=240)
    edition_label: str | None = Field(default=None, max_length=120)
    effective_from: date | None = None
    source_ref: str | None = Field(default=None, max_length=2_000)

    @field_validator("operation_ids")
    @classmethod
    def distinct_operations(cls, values):
        if len(set(values)) != len(values):
            raise ValueError("Операции не должны повторяться.")
        return sorted(values)


class InstructionCreate(InstructionData):
    title: str = Field(min_length=1, max_length=240)
    content: str = Field(min_length=1, max_length=100_000)


class InstructionRevision(InstructionData):
    title: str = Field(min_length=1, max_length=240)
    content: str | None = Field(default=None, min_length=1, max_length=100_000)
    expected_revision: int = Field(ge=1)


class InstructionUpload(InstructionData):
    document_id: UUID | None = None
    expected_revision: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def require_revision_for_replacement(self):
        if (self.document_id is None) != (self.expected_revision is None):
            raise ValueError("Для замены документа укажите его идентификатор и текущую редакцию.")
        return self


class InstructionApproval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=1)


class InstructionGenerate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: UUID
    equipment_id: UUID
    request_id: UUID
    expected_model: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class InstructionSummary(BaseModel):
    document_id: UUID
    revision: int
    title: str
    description: str
    document_type: Literal["procedure", "manual", "regulation", "passport", "other"]
    operation_ids: list[UUID]
    equipment_id: UUID | None
    model: str | None
    manufacturer: str | None
    edition_label: str | None
    effective_from: date | None
    source_ref: str | None
    status: Literal["draft", "approved", "archived"]
    extraction_error: str | None
    original_name: str | None
    original_sha256: str | None
    created_by: UUID
    created_at: datetime
    approved_at: datetime | None


class InstructionTextPart(BaseModel):
    text: str
    section: str | None
    page: int | None


class InstructionDetails(InstructionSummary):
    parts: list[InstructionTextPart]
    warnings: list[str]


class InstructionPage(BaseModel):
    items: list[InstructionSummary]
    has_more: bool
