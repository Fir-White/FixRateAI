"""Optional private shift provenance without changing legacy worker snapshots."""
from uuid import UUID
import json

from pydantic import Field, model_validator

from app.assignment.schemas import TimeInterval, Worker


class ActualShiftFact(TimeInterval):
    source_rule_ids: list[UUID] = Field(min_length=1, max_length=100000)
    complete: bool

    @model_validator(mode="after")
    def canonical_sources(self):
        if len(set(self.source_rule_ids)) != len(self.source_rule_ids):
            raise ValueError("Shift source rules must be distinct")
        self.source_rule_ids = sorted(self.source_rule_ids, key=str)
        return self


class DraftWorker(Worker):
    actual_shifts: list[ActualShiftFact] | None = Field(
        default=None, max_length=100000, exclude_if=lambda value: value is None)
    actual_shift_data_complete: bool | None = Field(
        default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def coherent_shift_data(self):
        if (self.actual_shifts is None) != (self.actual_shift_data_complete is None):
            raise ValueError("Actual shift facts and completeness must be supplied together")
        if self.actual_shift_data_complete and any(not fact.complete for fact in self.actual_shifts):
            raise ValueError("Incomplete shift facts cannot prove a complete shift snapshot")
        return self


def parse_draft_workers(values, *, capture_actual_shifts):
    worker_type=DraftWorker if capture_actual_shifts else Worker
    return [worker_type.model_validate_json(json.dumps(value)) for value in values]
