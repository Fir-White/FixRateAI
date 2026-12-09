"""Shared draft adapter; geometry and grants still belong to the validator."""
from collections import defaultdict
from decimal import Decimal

from app.assignment.schemas import TimeInterval
from app.scheduling.shift_ledger import build_shift_ledger, evaluate_shift_ledger


SHIFT_INCOMPLETE = {
    'SHIFT_FACTS_MISSING', 'SHIFT_DATA_INCOMPLETE', 'SHIFT_PARTIAL', 'SHIFT_SOURCE_MISSING',
    'SHIFT_AMBIGUOUS', 'BOOKING_DATA_INCOMPLETE', 'INVALID_SHIFT_FUND', 'CANDIDATE_COVERAGE_UNKNOWN',
}


def draft_shift_ledger(workers, policy, site_id):
    if site_id is None:
        raise ValueError('Shift budget validation requires explicit site scope')
    config = policy.shift_budget
    return build_shift_ledger(
        [w for w in workers if w.site_id == site_id and w.active and w.membership_active and w.can_execute],
        site_id=site_id, accounted_minutes=config.accounted_minutes, planned_minutes=config.planned_minutes,
        booking_charge_rule=config.booking_charge_rule)


def segment_placements(segments):
    placements = defaultdict(list)
    for segment in segments:
        if segment.start_at is not None:
            span = TimeInterval(start_at=segment.start_at, end_at=segment.end_at)
            for identity in segment.worker_ids:
                placements[identity].append(span)
    return dict(placements)


def shift_budget_summary(base, evaluated, policy):
    config = policy.shift_budget
    unknown = {d.worker_id for d in base.diagnostics if d.code in SHIFT_INCOMPLETE}
    known = policy.capacity_confirmed and not evaluated.needs_input and not any(
        d.code in {'CANDIDATE_OUTSIDE_SHIFTS', 'WORKER_NOT_FOUND'} for d in evaluated.diagnostics)
    def total(entries, field):
        return sum((getattr(entry.measurement, field) for entry in entries), Decimal(0)) if known else None
    return dict(
        capacity_confirmed=policy.capacity_confirmed, accounted_minutes_per_shift=config.accounted_minutes,
        planned_minutes_per_shift=config.planned_minutes,
        reserve_minutes_per_shift=config.accounted_minutes-config.planned_minutes,
        shift_count=len(base.entries), unknown_workers=len(unknown),
        available_budget_seconds=total(base.entries, 'remaining_seconds'),
        assigned_seconds=total(evaluated.entries, 'candidate_seconds'),
        remaining_budget_seconds=total(evaluated.entries, 'remaining_seconds'),
        excess_seconds=total(evaluated.entries, 'excess_seconds'))
