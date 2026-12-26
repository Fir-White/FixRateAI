"""Independent RED cases raised by the shift-mode reviewer."""
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from app.assignment.schemas import Availability, Booking
from app.schemas.draft_plans import AllowedInterval, DraftPolicy, WorkSegment
from app.schemas.draft_resources import ActualShiftFact
from app.scheduling.optimization import calculate
from tests.backend.test_shift_budget_planning import case, payload, report_case, POLICY, BUDGET, START


@pytest.mark.parametrize("tight_availability", [False, True])
def test_whole_second_shift_load_is_not_rounded_twice_at_midnight(tight_availability):
    root, segment, person, _ = case()
    settings = DraftPolicy.model_validate(dict(POLICY, shift_budget=BUDGET | dict(accounted_minutes=1, planned_minutes=1)))
    root = root.model_copy(update=dict(total_person_hours=Decimal(".001"), minimum_duration_minutes=None))
    segment = segment.model_copy(update=dict(
        person_hours=Decimal(".001"), start_at=datetime.fromisoformat("2027-01-31T23:59:58.5Z"),
        end_at=datetime.fromisoformat("2027-02-01T00:00:02.5Z"), locked=False))
    person.bookings = [Booking(task_id=uuid4(), start_at=START, end_at=START + timedelta(seconds=56), blocks_time=False)]
    if tight_availability:
        person.availability = [Availability(start_at=segment.start_at, end_at=segment.end_at, status="available")]
    report = report_case(root, segment, [person], settings)
    assert report.status == "valid"
    assert report.shift_budget_summary.available_budget_seconds == 4
    assert report.shift_budget_summary.assigned_seconds == 4
    result = calculate(payload(root, segment, [person], settings))["result"]
    assert result["baseline"]["coverage_status"] == "FEASIBLE"
    assert result["optimized"]["metrics"]["covered_occurrences"] == 1
    assert result["optimized"]["coverage_status"] == "FEASIBLE"
    assert result["model_complete"] is False
    assert result["optimized"]["optimality_proven"] is False


def test_shift_mode_cannot_replace_required_two_person_crew_with_one():
    root, segment, person, settings = case(180)
    root = root.model_copy(update=dict(crew_size=2, total_person_hours=Decimal(6)))
    segment = segment.model_copy(update=dict(person_hours=Decimal(6)))
    report = report_case(root, segment, [person], settings)
    assert report.status == "invalid" and "CREW_SIZE" in report.issue_counts
    outcome = calculate(payload(root, segment, [person], settings))["result"]
    for variant in (outcome["baseline"], outcome["optimized"]):
        assert variant["metrics"]["covered_occurrences"] == 0
        assert variant["coverage_status"] != "FEASIBLE"


@pytest.mark.parametrize("gap", [False, True])
def test_frozen_shift_boundary_load_accepts_adjacency_but_not_a_free_gap(gap):
    boundary = datetime.fromisoformat("2027-02-01T08:00:00Z")
    root, segment, person, settings = case(540, boundary - timedelta(hours=4))
    root = root.model_copy(update=dict(allowed_intervals=[
        AllowedInterval(start_at=START, end_at=boundary + timedelta(days=1, hours=1))]))
    segment = segment.model_copy(update=dict(locked=True))
    person.availability = [Availability(start_at=START, end_at=boundary + timedelta(days=1, hours=1), status="available")]
    person.actual_shifts.append(ActualShiftFact(
        start_at=boundary + timedelta(hours=int(gap)), end_at=boundary + timedelta(days=1, hours=int(gap)),
        source_rule_ids=[uuid4()], complete=True))
    report = report_case(root, segment, [person], settings)
    assert report.status == ("invalid" if gap else "valid")
    assert ("CANDIDATE_OUTSIDE_SHIFTS" in report.issue_counts) is gap
    outcome = calculate(payload(root, segment, [person], settings))["result"]
    if gap:
        assert outcome["baseline"]["coverage_status"] != "FEASIBLE"
        assert outcome["optimized"] is None or outcome["optimized"]["coverage_status"] != "FEASIBLE"
    else:
        assert outcome["baseline"]["coverage_status"] == "FEASIBLE"
        assert outcome["optimized"]["coverage_status"] == "FEASIBLE"


def test_partial_frozen_group_without_choices_charges_once_and_leaves_room_for_another_job():
    root, frozen, person, _ = case(60)
    settings = DraftPolicy.model_validate(dict(POLICY, shift_budget=BUDGET | dict(accounted_minutes=90, planned_minutes=90)))
    continuous = root.model_copy(update=dict(
        interpretation="CONTINUOUS_WORK", total_person_hours=Decimal(2), splittable=True,
        min_segment_minutes=15, minimum_duration_minutes=None))
    frozen = frozen.model_copy(update=dict(locked=True))
    pending = WorkSegment(segment_id=uuid4(), occurrence_id=root.occurrence_id, equipment_ids=root.equipment_ids,
                          person_hours="1", depends_on_segment_ids=[frozen.segment_id])
    other = root.model_copy(update=dict(
        occurrence_id=uuid4(), source_row=9, total_person_hours=Decimal(".5"),
        minimum_duration_minutes=30, equipment_ids=[uuid4()]))
    other_segment = WorkSegment(segment_id=uuid4(), occurrence_id=other.occurrence_id,
                                equipment_ids=other.equipment_ids, person_hours=".5")
    data = payload(continuous, frozen, [person], settings)
    data["source_snapshot"]["input"]["row_numbers"] = [8, 9]
    data["occurrences"] = [continuous.model_dump(mode="json"), other.model_dump(mode="json")]
    data["segments"] = [item.model_dump(mode="json") for item in (frozen, pending, other_segment)]
    outcome = calculate(data)
    for kind in ("baseline", "optimized"):
        variant = outcome["result"][kind]
        assert variant is not None
        assert variant["metrics"]["covered_occurrences"] == 1
        assert variant["validation"]["shift_budget_summary"]["assigned_seconds"] == "5400"
        assert variant["validation"]["shift_budget_summary"]["remaining_budget_seconds"] == "0"
        segments = {item["segment_id"]: item for item in outcome[kind + "_segments"]}
        assert segments[str(frozen.segment_id)] == frozen.model_dump(mode="json")
        assert segments[str(pending.segment_id)]["start_at"] is None
        assert segments[str(other_segment.segment_id)]["start_at"] is not None
