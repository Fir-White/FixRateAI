"""Exact labor accounting for one caller-resolved full shift of one worker.

This measures a budget, not physical availability, shift identity or feasibility.
Callers must supply the whole shift and its bookings, including adjacent months.
No policy is enabled or inferred by this internal arithmetic helper.
"""
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Literal

from app.assignment.schemas import Booking, TimeInterval
from app.assignment.selection import _merge


@dataclass(frozen=True)
class ShiftBudgetMeasurement:
    presence_seconds: Decimal
    accounted_seconds: int
    planned_seconds: int
    reserve_seconds: int
    existing_seconds: Decimal
    candidate_seconds: Decimal
    remaining_seconds: Decimal
    excess_seconds: Decimal


def _seconds(left: datetime, right: datetime) -> Decimal:
    duration = right - left
    return Decimal(duration.days * 86400 + duration.seconds) + Decimal(duration.microseconds) / 1000000


def measure_shift_budget(
    shift: TimeInterval,
    bookings: Iterable[Booking],
    placements: Iterable[TimeInterval],
    *,
    accounted_minutes: int,
    planned_minutes: int,
    booking_charge_rule: Literal["all_known_intervals"],
) -> ShiftBudgetMeasurement:
    if type(accounted_minutes) is not int or type(planned_minutes) is not int:
        raise ValueError("Shift budget minutes must be explicit integers")
    if not 0 < planned_minutes <= accounted_minutes:
        raise ValueError("Planned minutes must be positive and not exceed accounted minutes")
    if booking_charge_rule != "all_known_intervals":
        raise ValueError("Choose an explicit supported booking charge rule")
    left = shift.start_at.astimezone(timezone.utc)
    right = shift.end_at.astimezone(timezone.utc)
    presence = _seconds(left, right)
    accounted = accounted_minutes * 60
    planned = planned_minutes * 60
    if accounted > presence:
        raise ValueError("Accounted budget exceeds the physical shift")

    def clipped(values):
        for value in values:
            start = max(left, value.start_at.astimezone(timezone.utc))
            end = min(right, value.end_at.astimezone(timezone.utc))
            if start < end:
                yield start, end

    # Finished intervals still consume labor under the explicitly selected rule;
    # blocks_time controls collisions elsewhere, not this budget measurement.
    existing = sum((_seconds(a, b) for a, b in _merge(clipped(bookings))), Decimal(0))
    candidates = sum((_seconds(a, b) for a, b in clipped(placements)), Decimal(0))
    balance = Decimal(planned) - existing - candidates
    return ShiftBudgetMeasurement(
        presence_seconds=presence,
        accounted_seconds=accounted,
        planned_seconds=planned,
        reserve_seconds=accounted - planned,
        existing_seconds=existing,
        candidate_seconds=candidates,
        remaining_seconds=max(Decimal(0), balance),
        excess_seconds=max(Decimal(0), -balance),
    )
