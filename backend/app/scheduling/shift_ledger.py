"""Private whole-shift labor ledger; not a physical feasibility validator.

All budget arithmetic belongs to measure_shift_budget. This layer preserves
identity, uncertainty and candidate coverage for its future shared consumers.
No public policy or existing calculator enables this module implicitly.
"""
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from typing import Literal
from uuid import UUID

from app.assignment.schemas import Booking, TimeInterval, Worker
from app.assignment.selection import _merge, _subtract
from app.scheduling.shift_budget import ShiftBudgetMeasurement, measure_shift_budget


@dataclass(frozen=True, order=True)
class ShiftKey:
    worker_id: UUID
    start_at: datetime
    end_at: datetime


@dataclass(frozen=True)
class LedgerDiagnostic:
    code: str
    worker_id: UUID
    start_at: datetime | None = None
    end_at: datetime | None = None


@dataclass(frozen=True)
class ShiftLedgerEntry:
    key: ShiftKey
    source_rule_ids: tuple[UUID, ...]
    measurement: ShiftBudgetMeasurement | None
    capacity_seconds: int | None
    _bookings: tuple[tuple[UUID, datetime, datetime, bool], ...] = field(repr=False)


@dataclass(frozen=True)
class EvaluatedShift:
    key: ShiftKey
    measurement: ShiftBudgetMeasurement | None
    candidate_seconds_exact: Decimal | None
    candidate_seconds_cp: int | None


@dataclass(frozen=True)
class ShiftLedger:
    entries: tuple[ShiftLedgerEntry, ...]
    diagnostics: tuple[LedgerDiagnostic, ...]
    worker_ids: tuple[UUID, ...]
    coverage_known_ids: tuple[UUID, ...]
    accounted_minutes: int
    planned_minutes: int
    booking_charge_rule: Literal["all_known_intervals"]
    needs_input: bool
    has_conflicts: bool
    cp_quantization_loss: bool


@dataclass(frozen=True)
class ShiftLedgerEvaluation:
    entries: tuple[EvaluatedShift, ...]
    diagnostics: tuple[LedgerDiagnostic, ...]
    needs_input: bool
    has_conflicts: bool
    cp_quantization_loss: bool


_CONFLICTS = {"SHIFT_BUDGET_EXCEEDED", "CANDIDATE_OUTSIDE_SHIFTS", "WORKER_NOT_FOUND", "WORKER_UNAVAILABLE"}


def _diagnostics(values):
    return tuple(sorted(set(values), key=lambda d: (
        d.code, str(d.worker_id), d.start_at.isoformat() if d.start_at else "",
        d.end_at.isoformat() if d.end_at else "")))


def _flags(diagnostics):
    codes = {item.code for item in diagnostics}
    return bool(codes - _CONFLICTS), bool(codes & _CONFLICTS)


def _measure(key, bookings, placements, accounted, planned, rule):
    return measure_shift_budget(
        TimeInterval(start_at=key.start_at, end_at=key.end_at),
        (Booking(task_id=identity, start_at=left, end_at=right, blocks_time=blocks)
         for identity, left, right, blocks in bookings),
        placements, accounted_minutes=accounted, planned_minutes=planned, booking_charge_rule=rule)


def build_shift_ledger(
    workers: Iterable[Worker], *, site_id: UUID, accounted_minutes: int,
    planned_minutes: int, booking_charge_rule: Literal["all_known_intervals"],
) -> ShiftLedger:
    # Validate configuration even when there is no shift to measure. No implicit
    # production defaults and no proportionally reduced fund for short shifts.
    if type(accounted_minutes) is not int or type(planned_minutes) is not int:
        raise ValueError("Shift budget minutes must be explicit integers")
    if not 0 < planned_minutes <= accounted_minutes:
        raise ValueError("Planned minutes must be positive and not exceed accounted minutes")
    if booking_charge_rule != "all_known_intervals":
        raise ValueError("Choose an explicit supported booking charge rule")
    people = list(workers)
    if len({person.worker_id for person in people}) != len(people):
        raise ValueError("Worker identities must be distinct")
    diagnostics, entries, coverage_known = [], [], []
    quantization = False
    for person in sorted(people, key=lambda value: str(value.worker_id)):
        identity = person.worker_id
        problems = []
        allowed = person.site_id == site_id and person.active and person.membership_active and person.can_execute
        if not allowed:
            problems.append("WORKER_UNAVAILABLE")
        facts = getattr(person, "actual_shifts", None)
        complete = getattr(person, "actual_shift_data_complete", None)
        if facts is None or complete is None:
            problems.append("SHIFT_FACTS_MISSING")
        elif complete is not True:
            problems.append("SHIFT_DATA_INCOMPLETE")
        spans = {}
        for fact in facts or ():
            key = ShiftKey(identity, fact.start_at.astimezone(timezone.utc), fact.end_at.astimezone(timezone.utc))
            if fact.complete is not True:
                problems.append("SHIFT_PARTIAL")
            if not fact.source_rule_ids:
                problems.append("SHIFT_SOURCE_MISSING")
            spans.setdefault(key, set()).update(fact.source_rule_ids)
        furthest = None
        for key in sorted(spans):
            if furthest is not None and key.start_at < furthest:
                problems.append("SHIFT_AMBIGUOUS")
            furthest = max(furthest, key.end_at) if furthest else key.end_at
        if not problems:
            coverage_known.append(identity)
        if not person.booking_data_complete or not person.workload_data_complete:
            problems.append("BOOKING_DATA_INCOMPLETE")
        diagnostics.extend(LedgerDiagnostic(code, identity) for code in set(problems))
        bookings = tuple(sorted((
            (b.task_id, b.start_at.astimezone(timezone.utc), b.end_at.astimezone(timezone.utc), b.blocks_time)
            for b in person.bookings), key=lambda b: (str(b[0]), b[1], b[2], b[3])))
        for key, sources in sorted(spans.items()):
            measurement = None
            if not problems:
                try:
                    measurement = _measure(key, bookings, (), accounted_minutes, planned_minutes, booking_charge_rule)
                except ValueError:
                    diagnostics.append(LedgerDiagnostic("INVALID_SHIFT_FUND", identity, key.start_at, key.end_at))
            capacity = None if measurement is None else int(measurement.remaining_seconds.to_integral_value(rounding=ROUND_FLOOR))
            if measurement is not None:
                quantization |= measurement.remaining_seconds != capacity
                if measurement.excess_seconds:
                    diagnostics.append(LedgerDiagnostic("SHIFT_BUDGET_EXCEEDED", identity, key.start_at, key.end_at))
            entries.append(ShiftLedgerEntry(key, tuple(sorted(sources, key=str)), measurement, capacity, bookings))
    final = _diagnostics(diagnostics)
    needs_input, has_conflicts = _flags(final)
    return ShiftLedger(
        tuple(entries), final, tuple(sorted((p.worker_id for p in people), key=str)), tuple(coverage_known),
        accounted_minutes, planned_minutes, booking_charge_rule, needs_input, has_conflicts, quantization)


def evaluate_shift_ledger(
    ledger: ShiftLedger, placements: Mapping[UUID, Sequence[TimeInterval]],
) -> ShiftLedgerEvaluation:
    diagnostics = list(ledger.diagnostics)
    entries = []
    quantization = ledger.cp_quantization_loss
    for entry in ledger.entries:
        measurement = None
        if entry.measurement is not None:
            measurement = _measure(
                entry.key, entry._bookings, placements.get(entry.key.worker_id, ()),
                ledger.accounted_minutes, ledger.planned_minutes, ledger.booking_charge_rule)
        exact = None if measurement is None else measurement.candidate_seconds
        rounded = None if exact is None else int(exact.to_integral_value(rounding=ROUND_CEILING))
        if exact is not None:
            quantization |= exact != rounded
            if measurement.excess_seconds:
                diagnostics.append(LedgerDiagnostic(
                    "SHIFT_BUDGET_EXCEEDED", entry.key.worker_id, entry.key.start_at, entry.key.end_at))
        entries.append(EvaluatedShift(entry.key, measurement, exact, rounded))
    workers, known = set(ledger.worker_ids), set(ledger.coverage_known_ids)
    coverage = {}
    for entry in ledger.entries:
        coverage.setdefault(entry.key.worker_id, []).append((entry.key.start_at, entry.key.end_at))
    for identity, intervals in placements.items():
        if not intervals:
            continue
        if identity not in workers:
            diagnostics.append(LedgerDiagnostic("WORKER_NOT_FOUND", identity))
            continue
        if identity not in known:
            diagnostics.append(LedgerDiagnostic("CANDIDATE_COVERAGE_UNKNOWN", identity))
            continue
        shifts = _merge(coverage.get(identity, ()))
        for value in intervals:
            for left, right in _subtract(
                [(value.start_at.astimezone(timezone.utc), value.end_at.astimezone(timezone.utc))], shifts):
                diagnostics.append(LedgerDiagnostic("CANDIDATE_OUTSIDE_SHIFTS", identity, left, right))
    final = _diagnostics(diagnostics)
    needs_input, has_conflicts = _flags(final)
    return ShiftLedgerEvaluation(tuple(entries), final, needs_input, has_conflicts, quantization)
