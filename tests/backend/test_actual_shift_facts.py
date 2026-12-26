"""Actual shift identity is not reconstructed from merged availability."""
from copy import deepcopy
from datetime import date, datetime, time
from uuid import UUID
import json

import pytest
from pydantic import ValidationError

from app.assignment.schemas import Worker
from app.schemas.draft_resources import DraftWorker
from app.scheduling.shifts import collect_actual_shifts

SITE = UUID(int=20)
PERSON = UUID(int=10)


def instant(value):
    return datetime.fromisoformat(value)


def rule(number=1, **changes):
    return dict(
        shift_rule_id=UUID(int=number), site_id=SITE, user_id=PERSON,
        is_active=True, valid_from=date(2027, 1, 1),
        valid_until=None, calendar_pattern=dict(frequency="dates", anchor_date="2027-01-01", dates=["2027-01-31"]),
        starts_local=time(8), ends_local=time(8), status="available",
    ) | changes


def collect(rules, **kwargs):
    return collect_actual_shifts(
        rules, instant("2027-02-01T00:00:00Z"), instant("2027-02-02T00:00:00Z"), "UTC",
        site_id=SITE, worker_id=PERSON, **kwargs)


def test_previous_month_shift_keeps_full_interval_and_source_identity():
    facts, complete = collect([rule()])
    assert complete is True
    assert len(facts) == 1
    assert facts[0].start_at == instant("2027-01-31T08:00:00Z")
    assert facts[0].end_at == instant("2027-02-01T08:00:00Z")
    assert facts[0].source_rule_ids == [UUID(int=1)]
    assert facts[0].complete is True


def test_identical_physical_shifts_deduplicate_without_losing_rule_provenance():
    facts, complete = collect([rule(2), rule(1), rule(2)])
    assert complete is True
    assert len(facts) == 1
    assert facts[0].source_rule_ids == [UUID(int=1), UUID(int=2)]


def test_nonidentical_overlapping_shifts_remain_ambiguous_not_two_budgets():
    facts, complete = collect([rule(1), rule(2, starts_local=time(10))])
    assert len(facts) == 2
    assert complete is False
    assert all(fact.complete is False for fact in facts)


def test_nested_overlaps_mark_every_participant_not_only_adjacent_pairs():
    sources = [rule(1, starts_local=time(8), ends_local=time(20)),
               rule(2, starts_local=time(9), ends_local=time(10)),
               rule(3, starts_local=time(11), ends_local=time(12))]
    facts, complete = collect_actual_shifts(
        sources, instant("2027-01-31T08:00:00Z"), instant("2027-01-31T21:00:00Z"), "UTC",
        site_id=SITE, worker_id=PERSON)
    assert complete is False
    assert len(facts) == 3
    assert [fact.complete for fact in facts] == [False, False, False]
    assert [fact.source_rule_ids for fact in facts] == [[UUID(int=1)], [UUID(int=2)], [UUID(int=3)]]


def test_positive_timezone_horizon_uses_local_date_not_utc_date():
    facts, complete = collect_actual_shifts(
        [rule(starts_local=time(0), ends_local=time(2))],
        instant("2027-01-30T20:00:00Z"), instant("2027-01-30T22:00:00Z"), "Asia/Yekaterinburg",
        site_id=SITE, worker_id=PERSON)
    assert complete is True
    assert len(facts) == 1
    assert facts[0].start_at == instant("2027-01-30T19:00:00Z")
    assert facts[0].end_at == instant("2027-01-30T21:00:00Z")


@pytest.mark.parametrize("day,start,end,seconds", [
    ("2027-03-27", "2027-03-27T07:00:00Z", "2027-03-28T06:00:00Z", 82800),
    ("2027-10-30", "2027-10-30T06:00:00Z", "2027-10-31T07:00:00Z", 90000),
])
def test_full_shifts_across_dst_keep_actual_elapsed_seconds(day, start, end, seconds):
    facts, complete = collect_actual_shifts(
        [rule(calendar_pattern=dict(frequency="dates", anchor_date="2027-01-01", dates=[day]))],
        instant(start), instant(end), "Europe/Berlin", site_id=SITE, worker_id=PERSON)
    assert complete is True and len(facts) == 1
    assert facts[0].start_at == instant(start) and facts[0].end_at == instant(end)
    assert (facts[0].end_at - facts[0].start_at).total_seconds() == seconds


def test_touching_shifts_are_distinct_and_not_merged_into_48_hours():
    facts, complete = collect([rule(calendar_pattern=dict(
        frequency="dates", anchor_date="2027-01-01", dates=["2027-01-31", "2027-02-01"]))])
    assert complete is True
    assert len(facts) == 2
    assert facts[0].end_at == facts[1].start_at
    assert [int((fact.end_at - fact.start_at).total_seconds()) for fact in facts] == [86400, 86400]


def test_validity_clipping_does_not_prove_a_full_shift_budget():
    facts, complete = collect_actual_shifts(
        [rule(valid_until=date(2027, 1, 31))], instant("2027-01-31T12:00:00Z"),
        instant("2027-02-01T08:00:00Z"), "UTC", site_id=SITE, worker_id=PERSON)
    assert complete is False
    assert len(facts) == 1
    assert facts[0].end_at == instant("2027-02-01T00:00:00Z")
    assert facts[0].complete is False


def test_employment_clipping_is_unknown_budget_not_a_prorated_full_shift():
    facts, complete = collect_actual_shifts(
        [rule()], instant("2027-01-31T12:00:00Z"), instant("2027-02-01T08:00:00Z"), "UTC",
        site_id=SITE, worker_id=PERSON, employed_until=date(2027, 1, 31))
    assert complete is False
    assert len(facts) == 1
    assert facts[0].end_at == instant("2027-02-01T00:00:00Z")
    assert facts[0].complete is False


def test_missing_rules_are_unknown_but_explicit_empty_calendar_coverage_is_known():
    assert collect([]) == ([], False)
    facts, complete = collect([rule(calendar_pattern=dict(
        frequency="dates", anchor_date="2027-01-01", dates=["2027-01-15"]))])
    assert facts == []
    assert complete is True


@pytest.mark.parametrize("changes", [dict(is_active=False), dict(status="unavailable"), dict(shift_rule_id=None)])
def test_unavailable_inactive_or_unattributed_rules_do_not_create_shift_funds(changes):
    facts, complete = collect([rule(**changes)])
    assert facts == []
    assert complete is False


@pytest.mark.parametrize("changes", [dict(site_id=UUID(int=99)), dict(user_id=UUID(int=99))])
def test_foreign_rules_never_prove_a_shift_or_known_zero(changes):
    assert collect([rule(**changes)]) == ([], False)


def test_exact_horizon_edges_do_not_add_touching_shifts():
    facts, complete = collect_actual_shifts(
        [rule(calendar_pattern=dict(frequency="dates", anchor_date="2027-01-01",
                                    dates=["2027-01-30", "2027-01-31", "2027-02-01"]))],
        instant("2027-01-31T08:00:00Z"), instant("2027-02-01T08:00:00Z"), "UTC",
        site_id=SITE, worker_id=PERSON)
    assert complete is True
    assert len(facts) == 1
    assert facts[0].start_at == instant("2027-01-31T08:00:00Z")


def test_dst_gap_does_not_become_an_available_actual_shift():
    source = rule(starts_local=time(2, 30), ends_local=time(4), calendar_pattern=dict(
        frequency="dates", anchor_date="2027-01-01", dates=["2027-03-28"]))
    facts, complete = collect_actual_shifts(
        [source], instant("2027-03-28T00:00:00+01:00"), instant("2027-03-29T00:00:00+02:00"),
        "Europe/Berlin", site_id=SITE, worker_id=PERSON)
    assert facts == []
    assert complete is False


def test_shift_collection_is_deterministic_and_does_not_mutate_rules():
    rules = [rule(2), rule(1)]
    before = deepcopy(rules)
    assert collect(rules) == collect(list(reversed(rules)))
    assert rules == before


def worker_payload():
    return dict(worker_id=str(UUID(int=1)), site_id=str(UUID(int=2)), name="Test worker",
                active=True, membership_active=True, can_execute=True)


def test_absent_and_null_enrichment_preserve_exact_legacy_worker_json():
    payload = worker_payload()
    legacy = Worker.model_validate_json(json.dumps(payload)).model_dump_json()
    assert DraftWorker.model_validate_json(json.dumps(payload)).model_dump_json() == legacy
    explicit_null = payload | dict(actual_shifts=None, actual_shift_data_complete=None)
    assert DraftWorker.model_validate_json(json.dumps(explicit_null)).model_dump_json() == legacy


def test_explicit_known_zero_and_unknown_shift_data_remain_distinct():
    payload = worker_payload()
    known = DraftWorker.model_validate_json(json.dumps(payload | dict(actual_shifts=[], actual_shift_data_complete=True)))
    unknown = DraftWorker.model_validate_json(json.dumps(payload | dict(actual_shifts=[], actual_shift_data_complete=False)))
    assert known.model_dump(mode="json")["actual_shift_data_complete"] is True
    assert unknown.model_dump(mode="json")["actual_shift_data_complete"] is False
    with pytest.raises(ValidationError):
        DraftWorker.model_validate_json(json.dumps(payload | dict(actual_shift_data_complete=True)))
