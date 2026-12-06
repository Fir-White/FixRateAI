from datetime import datetime
from typing import Literal
from uuid import UUID

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator


WorkbookType = Literal["other", "registry", "maintenance_schedule", "parts"]


class WorkbookVersion(BaseModel):
    book_id: UUID
    filename: str
    version: int
    sha256: str
    size_bytes: int
    created_by: UUID
    created_at: datetime
    document_type: WorkbookType


class WorkbookPage(BaseModel):
    items: list[WorkbookVersion]
    total: int


class WorkbookTypeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_type: WorkbookType
    expected_type: WorkbookType


ColumnName = Annotated[str, Field(pattern=r"^[A-Z]{1,3}$")]
CellValue = Annotated[str, Field(max_length=32767)]


class WorkbookRowEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    row: int = Field(ge=1, le=1048576)
    registry_revision: str | None = Field(default=None, max_length=80)
    values: dict[ColumnName, CellValue] = Field(min_length=1, max_length=256)


class WorkbookCellsSave(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sheet: str = Field(min_length=1, max_length=255)
    request_id: UUID
    new_sheet: bool = False
    rename_sheet: str | None = Field(default=None, min_length=1, max_length=31)
    delete_sheet: bool = False
    edits: list[WorkbookRowEdit] = Field(default_factory=list, max_length=100)
    added: list[dict[ColumnName, CellValue]] = Field(default_factory=list, max_length=100)
    removed: dict[int, str | None] = Field(default_factory=dict, max_length=100)
    reason: str | None = Field(default=None, min_length=1, max_length=2000)

    @model_validator(mode="after")
    def bounded_changes(self):
        if self.rename_sheet is not None or self.delete_sheet:
            if (self.rename_sheet is not None and self.delete_sheet) or self.new_sheet or self.edits or self.added or self.removed:
                raise ValueError("Структуру книги меняют отдельно от других правок.")
            return self
        if len({item.row for item in self.edits}) != len(self.edits):
            raise ValueError("Повтор строки в правках.")
        cells = [value for change in (*[item.values for item in self.edits], *self.added) for value in change.values()]
        if (not cells and not self.new_sheet and not self.removed) or len(cells) > 1000 or sum(map(len, cells)) > 250000:
            raise ValueError("За одно сохранение можно изменить до 1000 ячеек.")
        if any(not values or not any(value.strip() for value in values.values()) for values in self.added):
            raise ValueError("Заполните новые строки или уберите их.")
        if any(not 1 <= row <= 1048576 or (token is not None and len(token) > 80) for row, token in self.removed.items()):
            raise ValueError("Недопустимая строка или ревизия для удаления.")
        if set(self.removed) & {item.row for item in self.edits}:
            raise ValueError("Строку нельзя одновременно изменить и удалить.")
        if self.removed and not (self.reason or "").strip():
            raise ValueError("Укажите причину удаления.")
        return self


class WorkbookCellsResult(BaseModel):
    workbook: WorkbookVersion
    registry_saved: int
    last_row: int


class EditorInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(ge=1, le=2_147_483_647)


class EditorCommit(EditorInput):
    session_id: UUID
    snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    idempotency_key: UUID


class EditorSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID


class EditorStatus(BaseModel):
    session_id: UUID
    base_version: int
    state: Literal["editing", "pending", "ready", "unchanged", "failed", "saved"]
    snapshot_request_id: UUID | None
    snapshot_sha256: str | None
    expires_at: datetime


class EditorSession(EditorStatus):
    api_url: str
    document_config: dict
    detached_connections: bool
