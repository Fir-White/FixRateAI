"""Independent literal oracles for a private ledger, not full feasibility."""
from copy import deepcopy
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import UUID

import pytest

from app.assignment.schemas import Booking, TimeInterval, Worker
from app.schemas.draft_resources import ActualShiftFact, DraftWorker
from app.scheduling.shift_ledger import build_shift_ledger, evaluate_shift_ledger

SITE, PERSON, OTHER = UUID(int=1), UUID(int=2), UUID(int=3)
START = datetime.fromisoformat("2027-01-31T08:00:00Z")
END = datetime.fromisoformat("2027-02-01T08:00:00Z")


def interval(start=START, end=END):
    return TimeInterval(start_at=start, end_at=end)


def fact(start=START, end=END, source=10, complete=True):
    return ActualShiftFact(start_at=start, end_at=end, source_rule_ids=[UUID(int=source)], complete=complete)


def worker(person=PERSON, **changes):
    return DraftWorker(
        worker_id=person, site_id=SITE, name="TEST ONLY ledger worker", active=True,
        membership_active=True, can_execute=True, actual_shifts=[fact()], actual_shift_data_complete=True,
    ).model_copy(update=changes, deep=True)


def build(people=None, **changes):
    options = dict(site_id=SITE, accounted_minutes=1320, planned_minutes=880,
                   booking_charge_rule="all_known_intervals") | changes
    return build_shift_ledger([worker()] if people is None else people, **options)


def codes(value):
    return {diagnostic.code for diagnostic in value.diagnostics}


@pytest.mark.parametrize("minutes,candidate,remaining,excess", [
    (840, 50400, 2400, 0), (900, 54000, 0, 1200),
    (879, 52740, 60, 0), (880, 52800, 0, 0), (881, 52860, 0, 60),
])
def test_exact_budget_literals_and_base_capacity_do_not_change(minutes, candidate, remaining, excess):
    ledger = build()
    assert len(ledger.entries) == 1 and ledger.entries[0].capacity_seconds == 52800
    base = ledger.entries[0].measurement
    assert (base.presence_seconds, base.accounted_seconds, base.planned_seconds, base.reserve_seconds) == (
        86400, 79200, 52800, 26400)
    result = evaluate_shift_ledger(ledger, {PERSON: [interval(end=START + timedelta(minutes=minutes))]})
    measurement = result.entries[0].measurement
    assert (measurement.candidate_seconds, measurement.remaining_seconds, measurement.excess_seconds) == (
        candidate, remaining, excess)
    assert result.entries[0].candidate_seconds_exact == candidate
    assert result.entries[0].candidate_seconds_cp == candidate
    assert result.has_conflicts is bool(excess)
    assert result.needs_input is False
    assert ledger.entries[0].capacity_seconds == 52800 and base.candidate_seconds == 0


def test_previous_month_completed_booking_consumes_labor_without_blocking_time():
    booking = Booking(task_id=UUID(int=20), start_at=START, end_at=START + timedelta(minutes=30), blocks_time=False)
    ledger = build([worker(bookings=[booking])])
    result = evaluate_shift_ledger(ledger, {PERSON: [
        interval(datetime.fromisoformat("2027-02-01T00:00:00Z"), datetime.fromisoformat("2027-02-01T07:00:00Z"))]})
    assert ledger.entries[0].capacity_seconds == 51000
    measure = result.entries[0].measurement
    assert (measure.existing_seconds, measure.candidate_seconds, measure.remaining_seconds) == (1800, 25200, 25800)


def test_bookings_union_but_identical_new_candidates_are_charged_twice():
    bookings = [Booking(task_id=UUID(int=i), start_at=START + timedelta(hours=i),
                        end_at=START + timedelta(hours=i + 2), blocks_time=True) for i in (0, 1)]
    ledger = build([worker(bookings=bookings)])
    result = evaluate_shift_ledger(ledger, {PERSON: [interval(end=START + timedelta(hours=1))] * 2})
    assert result.entries[0].measurement.existing_seconds == 10800
    assert result.entries[0].candidate_seconds_exact == 7200


def test_exact_duplicate_shift_facts_receive_one_budget_with_all_provenance():
    ledger = build([worker(actual_shifts=[fact(source=12), fact(source=10), fact(source=12)])])
    assert len(ledger.entries) == 1
    assert ledger.entries[0].source_rule_ids == (UUID(int=10), UUID(int=12))
    assert ledger.entries[0].capacity_seconds == 52800


@pytest.mark.parametrize("changes,expected", [
    (dict(actual_shift_data_complete=False), "SHIFT_DATA_INCOMPLETE"),
    (dict(actual_shifts=[fact(complete=False)]), "SHIFT_PARTIAL"),
    (dict(actual_shifts=[fact(), fact(start=START + timedelta(hours=1))]), "SHIFT_AMBIGUOUS"),
    (dict(actual_shifts=[fact().model_copy(update={"source_rule_ids": []})]), "SHIFT_SOURCE_MISSING"),
    (dict(booking_data_complete=False), "BOOKING_DATA_INCOMPLETE"),
    (dict(workload_data_complete=False), "BOOKING_DATA_INCOMPLETE"),
])
def test_untrusted_metadata_never_grants_a_spendable_fund(changes, expected):
    ledger = build([worker(**changes), worker(OTHER)])
    assert expected in codes(ledger) and ledger.needs_input is True
    assert all(entry.capacity_seconds is None for entry in ledger.entries if entry.key.worker_id == PERSON)
    assert next(entry for entry in ledger.entries if entry.key.worker_id == OTHER).capacity_seconds == 52800


def test_legacy_missing_is_unknown_but_explicit_zero_has_no_shift_coverage():
    legacy = Worker(worker_id=PERSON, site_id=SITE, name="TEST ONLY legacy",
                    active=True, membership_active=True, can_execute=True)
    missing = build([legacy])
    assert "SHIFT_FACTS_MISSING" in codes(missing) and missing.needs_input is True
    unknown = evaluate_shift_ledger(missing, {PERSON: [interval(end=START + timedelta(hours=1))]})
    assert "CANDIDATE_COVERAGE_UNKNOWN" in codes(unknown)
    assert "CANDIDATE_OUTSIDE_SHIFTS" not in codes(unknown)
    zero = build([worker(actual_shifts=[], actual_shift_data_complete=True)])
    assert zero.entries == () and zero.needs_input is False
    uncovered = evaluate_shift_ledger(zero, {PERSON: [interval(end=START + timedelta(hours=1))]})
    assert uncovered.has_conflicts is True and uncovered.needs_input is False
    assert "CANDIDATE_OUTSIDE_SHIFTS" in codes(uncovered)


@pytest.mark.parametrize("gap", [0, 1])
def test_boundary_crossing_charges_both_shifts_and_reports_only_uncovered_gap(gap):
    second = fact(start=END + timedelta(hours=gap), end=END + timedelta(days=1, hours=gap), source=11)
    ledger = build([worker(actual_shifts=[fact(), second])])
    result = evaluate_shift_ledger(ledger, {PERSON: [
        interval(END - timedelta(hours=4), END + timedelta(hours=4 + gap))]})
    assert [entry.candidate_seconds_exact for entry in result.entries] == [14400, 14400]
    outside = [item for item in result.diagnostics if item.code == "CANDIDATE_OUTSIDE_SHIFTS"]
    assert len(outside) == gap
    if gap:
        assert outside[0].start_at == END and outside[0].end_at == END + timedelta(hours=1)
    assert result.has_conflicts is bool(gap)


def test_each_real_crew_member_is_charged_once_and_missing_worker_is_not_invented():
    span = interval(end=START + timedelta(hours=1))
    result = evaluate_shift_ledger(build([worker(), worker(OTHER)]), {PERSON: [span], OTHER: [span]})
    assert [entry.candidate_seconds_exact for entry in result.entries] == [3600, 3600]
    missing = evaluate_shift_ledger(build(), {PERSON: [span], OTHER: [span]})
    assert "WORKER_NOT_FOUND" in codes(missing)
    assert len(missing.entries) == 1 and missing.entries[0].candidate_seconds_exact == 3600


def test_invalid_physical_fund_is_unknown_not_prorated():
    ledger = build([worker(actual_shifts=[fact(end=START + timedelta(hours=8))])])
    assert ledger.needs_input is True and "INVALID_SHIFT_FUND" in codes(ledger)
    assert ledger.entries[0].capacity_seconds is None and ledger.entries[0].measurement is None


def test_existing_overload_is_known_zero_and_a_budget_conflict():
    booking = Booking(task_id=UUID(int=20), start_at=START, end_at=START + timedelta(hours=15), blocks_time=False)
    ledger = build([worker(bookings=[booking])])
    assert ledger.entries[0].capacity_seconds == 0
    assert ledger.entries[0].measurement.excess_seconds == 1200
    assert ledger.has_conflicts is True and ledger.needs_input is False


def test_fractional_cp_capacity_floors_and_candidate_sum_ceils_without_claiming_exact_conflict():
    end = START + timedelta(minutes=1)
    booking = Booking(task_id=UUID(int=20), start_at=START,
                      end_at=START + timedelta(microseconds=250000), blocks_time=False)
    ledger = build([worker(actual_shifts=[fact(end=end)], bookings=[booking])],
                   accounted_minutes=1, planned_minutes=1)
    result = evaluate_shift_ledger(ledger, {PERSON: [
        interval(START + timedelta(microseconds=250000), START + timedelta(seconds=30)),
        interval(START + timedelta(seconds=30), START + timedelta(seconds=59, microseconds=750000))]})
    assert ledger.entries[0].measurement.remaining_seconds == Decimal("59.75")
    assert ledger.entries[0].capacity_seconds == 59
    assert result.entries[0].candidate_seconds_exact == Decimal("59.5")
    assert result.entries[0].candidate_seconds_cp == 60
    assert result.entries[0].measurement.remaining_seconds == Decimal("0.25")
    assert result.has_conflicts is False and result.cp_quantization_loss is True


@pytest.mark.parametrize("changes", [
    dict(active=False), dict(membership_active=False), dict(can_execute=False), dict(site_id=UUID(int=99)),
])
def test_disallowed_worker_has_no_spendable_budget(changes):
    ledger = build([worker(**changes)])
    assert "WORKER_UNAVAILABLE" in codes(ledger)
    assert all(entry.capacity_seconds is None for entry in ledger.entries)


def test_unknown_physical_availability_does_not_change_exact_labor_accounting():
    ledger = build([worker(availability_data_complete=False)])
    assert ledger.entries[0].capacity_seconds == 52800 and ledger.needs_input is False


@pytest.mark.parametrize("changes", [
    dict(accounted_minutes=True), dict(planned_minutes=Decimal(880)), dict(planned_minutes=1400),
    dict(planned_minutes=0), dict(booking_charge_rule="guess"),
])
def test_bad_explicit_configuration_is_rejected_even_without_workers(changes):
    with pytest.raises(ValueError):
        build([], **changes)


def test_duplicate_worker_ids_rejected_instead_of_silently_overwriting():
    with pytest.raises(ValueError):
        build([worker(), worker()])


def test_snapshot_is_independent_of_source_mutation_order_and_repeated_evaluation():
    original = worker()
    before = deepcopy(original)
    ledger = build([original])
    assert original == before
    original.actual_shifts.clear()
    original.bookings.append(Booking(task_id=UUID(int=20), start_at=START, end_at=END, blocks_time=False))
    span = interval(end=START + timedelta(hours=1))
    first = evaluate_shift_ledger(ledger, {PERSON: [span]})
    second = evaluate_shift_ledger(ledger, {PERSON: [span]})
    assert first == second and first.entries[0].measurement.remaining_seconds == 49200
    assert build([worker(), worker(OTHER)]) == build([worker(OTHER), worker()])
