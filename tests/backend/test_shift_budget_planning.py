"""Atomic shift-mode contract for manual validation, baseline and CP-SAT."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_FLOOR
import json
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.assignment.schemas import Availability, Booking
from app.schemas.draft_plans import AllowedInterval, DraftPolicy, GenerationInput, WorkSegment
from app.schemas.draft_resources import ActualShiftFact, DraftWorker
from app.scheduling.draft_validator import validate
from app.scheduling.optimization import calculate
from app.scheduling.plan_load import project
from tests.backend.test_draft_plans import pure_case

UTC = timezone.utc
START = datetime(2027, 1, 31, 8, tzinfo=UTC)
END = datetime(2027, 2, 1, 8, tzinfo=UTC)
BUDGET = dict(format_version=1, accounted_minutes=1320, planned_minutes=880,
              booking_charge_rule="all_known_intervals")
POLICY = dict(format_version=2, capacity_status="confirmed", capacity_confirmed=True,
              capacity_ref="TEST ONLY explicit shift fund", access_status="confirmed",
              access_mode="unrestricted", access_ref="TEST ONLY unrestricted access")


def policy():
    return DraftPolicy.model_validate(dict(POLICY, shift_budget=BUDGET))


def case(minutes=840, start=START):
    original, _, people, _ = pure_case()
    # A confirmed minimum duration specifies exact integer minutes independently
    # of the existing three-decimal norm DTO. Never round a norm upward to 14.667.
    hours = (Decimal(minutes) / 60).quantize(Decimal(".001"), rounding=ROUND_FLOOR)
    root = original.model_copy(update=dict(
        source_date=date(2027, 1, 31), source_slot="night", earliest_date=date(2027, 1, 31),
        latest_date=date(2027, 1, 31), interpretation="ALLOWED_WINDOW", crew_size=1,
        total_person_hours=hours, splittable=False, min_segment_minutes=None,
        minimum_duration_minutes=minutes, allowed_intervals=[AllowedInterval(start_at=START, end_at=END)]))
    # Re-validate interval models, unlike model_copy's intentionally unchecked updates.
    root = type(root).model_validate(root.model_dump())
    person = DraftWorker.model_validate(people[0].model_dump() | dict(
        availability=[Availability(start_at=START, end_at=END, status="available")],
        actual_shifts=[ActualShiftFact(start_at=START, end_at=END, source_rule_ids=[uuid4()], complete=True)],
        actual_shift_data_complete=True))
    segment = WorkSegment(segment_id=uuid4(), occurrence_id=root.occurrence_id, equipment_ids=root.equipment_ids,
                          person_hours=hours, start_at=start, end_at=start + timedelta(minutes=minutes),
                          worker_ids=[person.worker_id])
    return root, segment, person, policy()


def report_case(root, segment, people, settings):
    return validate([root], [segment], people, settings, date(2027, 1, 31), date(2027, 1, 31),
                    "UTC", datetime(2027, 1, 1, tzinfo=UTC), site_id=root.site_id)


def payload(root, segment, people, settings):
    request = GenerationInput(import_id=root.import_id, starts_on=date(2027, 1, 31), ends_on=date(2027, 1, 31),
                              row_numbers=[8], policy=settings)
    return dict(source_snapshot=dict(input=request.model_dump(mode="json"), source=dict(timezone="UTC")),
                occurrences=[root.model_dump(mode="json")], segments=[segment.model_dump(mode="json")],
                resources=dict(as_of="2027-01-01T00:00:00+00:00",
                               workers=[person.model_dump(mode="json") for person in people],
                               equipment_bookings={}, equipment_unknown=[]),
                options=dict(time_limit_seconds=3, replan_existing=True, grid_minutes=60))


def test_shift_policy_preserves_legacy_dumps_and_requires_explicit_exclusive_fund():
    for values in ({}, dict(POLICY, capacity_hours_per_24h="22")):
        legacy = DraftPolicy.model_validate(values)
        assert DraftPolicy.model_validate(values | dict(shift_budget=None)).model_dump_json() == legacy.model_dump_json()
    settings = policy()
    assert settings.model_dump(mode="json")["shift_budget"] == BUDGET
    for invalid in (
        dict(POLICY, shift_budget=BUDGET, capacity_hours_per_24h="22"),
        dict(shift_budget=BUDGET),
        dict(POLICY, shift_budget=BUDGET | dict(planned_minutes=1400)),
        dict(POLICY, shift_budget=BUDGET | dict(accounted_minutes=True)),
        dict(POLICY, shift_budget=BUDGET | dict(planned_minutes=880.0)),
        dict(POLICY, shift_budget={key: value for key, value in BUDGET.items() if key != "booking_charge_rule"}),
    ):
        with pytest.raises(ValidationError):
            DraftPolicy.model_validate(invalid)


@pytest.mark.parametrize("minutes,remaining,excess", [(840, 2400, 0), (900, 0, 1200), (879, 60, 0), (880, 0, 0), (881, 0, 60)])
def test_manual_baseline_cp_agree_on_exact_shift_fund(minutes, remaining, excess):
    root, segment, person, settings = case(minutes)
    report = report_case(root, segment, [person], settings)
    assert report.status == ("invalid" if excess else "valid")
    summary = report.shift_budget_summary
    assert summary.planned_minutes_per_shift == 880 and summary.reserve_minutes_per_shift == 440
    assert summary.available_budget_seconds == 52800
    assert summary.assigned_seconds == minutes * 60
    assert summary.remaining_budget_seconds == remaining and summary.excess_seconds == excess
    result = calculate(payload(root, segment, [person], settings))["result"]
    for name in ("baseline", "optimized"):
        variant = result[name]
        assert variant is not None
        assert variant["metrics"]["covered_occurrences"] == (0 if excess else 1)
        assert variant["coverage_status"] != "FEASIBLE" if excess else variant["coverage_status"] == "FEASIBLE"


def test_shift_fund_does_not_become_a_second_midnight_daily_budget():
    root, segment, person, settings = case(840, START + timedelta(hours=9))
    report = report_case(root, segment, [person], settings)
    assert report.status == "valid"
    assert report.shift_budget_summary.assigned_seconds == 50400
    assert all(day.available_person_hours is None and day.deficit_person_hours is None for day in report.days)
    result = project([root], [segment], [person], settings, report, date(2027, 1, 31), date(2027, 1, 31), "UTC")
    assert result["totals"]["available_person_hours"] is None
    assert result["shift_budget_summary"]["remaining_budget_seconds"] == "2400"
    calculated = calculate(payload(root, segment.model_copy(update={"locked": True}), [person], settings))["result"]
    assert calculated["optimized"]["coverage_status"] == "FEASIBLE"


def test_previous_month_completed_booking_is_charged_without_public_identifier_leak():
    root, segment, person, settings = case(420, datetime(2027, 2, 1, tzinfo=UTC))
    identity = uuid4()
    person.bookings = [Booking(task_id=identity, start_at=START, end_at=START + timedelta(minutes=30), blocks_time=False)]
    report = report_case(root, segment, [person], settings)
    assert report.status == "valid"
    assert report.shift_budget_summary.available_budget_seconds == 51000
    assert report.shift_budget_summary.assigned_seconds == 25200
    assert report.shift_budget_summary.remaining_budget_seconds == 25800
    assert str(identity) not in report.model_dump_json()


def test_missing_facts_are_incomplete_but_unused_inactive_worker_does_not_poison_valid_plan():
    root, segment, person, settings = case()
    missing = person.model_copy(update=dict(actual_shifts=None, actual_shift_data_complete=None))
    report = report_case(root, segment, [missing], settings)
    assert report.status == "incomplete" and report.shift_budget_summary.available_budget_seconds is None
    outcome = calculate(payload(root, segment, [missing], settings))["result"]
    assert outcome["completion_reason"] == "needs_input"
    inactive = person.model_copy(update=dict(worker_id=uuid4(), active=False))
    assert report_case(root, segment, [person, inactive], settings).status == "valid"


def test_fractional_integer_model_cannot_claim_exact_infeasibility():
    root, segment, person, settings = case(1)
    settings = DraftPolicy.model_validate(dict(POLICY, shift_budget=BUDGET | dict(accounted_minutes=1, planned_minutes=1)))
    root = root.model_copy(update=dict(total_person_hours=Decimal(".016"), minimum_duration_minutes=None))
    person.actual_shifts = [ActualShiftFact(
        start_at=START, end_at=START + timedelta(minutes=1), source_rule_ids=[uuid4()], complete=True)]
    person.bookings = [Booking(task_id=uuid4(), start_at=START,
                               end_at=START + timedelta(microseconds=250000), blocks_time=False)]
    segment = segment.model_copy(update=dict(
        person_hours=Decimal(".016"), start_at=START + timedelta(microseconds=250000),
        end_at=START + timedelta(seconds=59, microseconds=750000), locked=True))
    assert report_case(root, segment, [person], settings).status == "valid"
    result = calculate(payload(root, segment, [person], settings))["result"]
    assert result["model_complete"] is False
    assert result["optimized"] is None or (
        result["optimized"]["coverage_status"] != "INFEASIBLE" and result["optimized"]["optimality_proven"] is False)
