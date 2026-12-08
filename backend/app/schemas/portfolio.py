"""General draft input preserves the existing reviewed requirements scope."""
from datetime import date
from typing import Literal
from uuid import UUID
from pydantic import Field,model_validator
from app.schemas.draft_plans import Model,DraftPolicy,GenerationPreview,SaveDraft
from app.schemas.maintenance import ExecutionSlot
from app.schemas.requirements import RequirementsRequest


class WorkbookEvidenceClaim(Model):
    book_id: UUID
    version: int = Field(strict=True,ge=1,le=2_147_483_647)
    source_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    sheet: str = Field(min_length=1,max_length=255)
    address: str = Field(pattern=r'^[A-Z]{1,3}[1-9][0-9]{0,6}$')
    link_revision: int = Field(strict=True,ge=1,le=2_147_483_647)
    requirement_id: UUID
    reason: str = Field(min_length=1,max_length=1000)


class WorkbookEvidenceFact(WorkbookEvidenceClaim):
    model_config = dict(str_strip_whitespace=False,extra='forbid')
    book_name: str
    anchor_address: str
    confirmed_by: UUID
    normative_title: str
    normative_source_date: date
    normative_due_date: date
    normative_execution_slot: ExecutionSlot | None = Field(default=None,exclude_if=lambda value:value is None)
    raw: str
    cell_type: str
    element: Literal['calendar_mark']
    observed_on: date | None
    period_address: str
    deadline_on: None
    placement: None


class WorkbookEvidencePage(Model):
    items: list[WorkbookEvidenceFact]


class PortfolioInput(Model):
    kind: Literal['portfolio'] = 'portfolio'
    requirements: RequirementsRequest
    policy: DraftPolicy
    workbook_evidence: list[WorkbookEvidenceClaim] = Field(default_factory=list,max_length=100,exclude_if=lambda value:not value)

    @property
    def starts_on(self):return self.requirements.starts_on
    @property
    def ends_on(self):return self.requirements.ends_on
    @property
    def import_id(self):return None
    @property
    def row_numbers(self):return self.requirements.catalog.row_numbers if self.requirements.catalog else []

    @model_validator(mode='after')
    def complete_scope(self):
        if (self.requirements.q or self.requirements.state!='all' or self.requirements.offset or self.requirements.issue_offset
                or self.requirements.source_month or self.requirements.expected_source_sha256):
            raise ValueError('В план сохраняется весь выбранный состав, а не страница или результат поиска')
        if self.policy.format_version!=2:raise ValueError('Для общего плана нужны параметры версии 2')
        if self.requirements.catalog and (self.policy.day_start_minute,self.policy.night_start_minute)!=(self.requirements.catalog.policy.day_start_minute,self.requirements.catalog.policy.night_start_minute):
            raise ValueError('Границы событий должны совпадать с проверенным источником')
        addresses={(item.book_id,item.version,item.sheet,item.address) for item in self.workbook_evidence}
        if len(addresses)!=len(self.workbook_evidence):
            raise ValueError('Подтвердите для каждой исходной отметки не более одного обязательства')
        if len({x[:2] for x in addresses})>12 or len({x[:3] for x in addresses})>24:
            raise ValueError('Сократите выбор до 12 версий книг и 24 листов')
        return self

class PortfolioPreview(GenerationPreview):
    excluded_occurrences: int
    requirements_sha256: str
    workbook_evidence: list[WorkbookEvidenceFact] = Field(default_factory=list,exclude_if=lambda value:not value)

class SavePortfolio(SaveDraft):
    input: PortfolioInput

PORTFOLIO_CONTRACTS=(PortfolioInput,PortfolioPreview,SavePortfolio)

def planning_input(value):
    from app.schemas.draft_plans import GenerationInput
    return PortfolioInput.model_validate(value) if value.get('kind')=='portfolio' else GenerationInput.model_validate(value)
