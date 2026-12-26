"""Independent arithmetic for the explicit synthetic DEMO-05 shift budget."""
from datetime import datetime
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest

from app.assignment.schemas import Booking, TimeInterval
from app.scheduling.shift_budget import measure_shift_budget


def interval(start, end):
    return TimeInterval(start_at=datetime.fromisoformat(start), end_at=datetime.fromisoformat(end))

def booking(number, start, end, **values):
    return Booking(task_id=UUID(int=number), start_at=datetime.fromisoformat(start),
                   end_at=datetime.fromisoformat(end), **values)


SHIFT = interval("2027-01-05T08:00:00+00:00", "2027-01-06T08:00:00+00:00")


def measure(placements=(), bookings=(), shift=SHIFT, **values):
    policy = dict(accounted_minutes=1320, planned_minutes=880, booking_charge_rule="all_known_intervals")
    return measure_shift_budget(shift, bookings, placements, **(policy | values))


@pytest.mark.parametrize("end,load,remaining,excess", [
    ("22:00:00", 50400, 2400, 0),
    ("23:00:00", 54000, 0, 1200),
    ("22:39:00", 52740, 60, 0),
    ("22:40:00", 52800, 0, 0),
    ("22:41:00", 52860, 0, 60),
])
def test_exact_840_900_and_879_880_881_minute_boundaries(end, load, remaining, excess):
    result = measure([interval("2027-01-05T08:00:00+00:00", f"2027-01-05T{end}+00:00")])
    assert result.presence_seconds == 86400
    assert result.accounted_seconds == 79200
    assert result.planned_seconds == 52800
    assert result.reserve_seconds == 26400
    assert result.existing_seconds == 0
    assert result.candidate_seconds == load
    assert result.remaining_seconds == remaining
    assert result.excess_seconds == excess


def test_existing_intervals_form_a_union_even_when_they_no_longer_block_time():
    bookings = [
        booking(1, "2027-01-05T08:00:00Z", "2027-01-05T10:00:00Z"),
        booking(2, "2027-01-05T09:00:00Z", "2027-01-05T11:00:00Z", blocks_time=False),
        booking(3, "2027-01-05T08:00:00Z", "2027-01-05T10:00:00Z"),
    ]
    result = measure([interval("2027-01-05T11:00:00Z", "2027-01-05T22:00:00Z")], bookings)
    assert result.existing_seconds == 10800
    assert result.candidate_seconds == 39600
    assert result.remaining_seconds == 2400
    assert result.excess_seconds == 0


def test_a_month_boundary_does_not_discard_the_previous_part_of_the_shift():
    shift = interval("2027-01-31T08:00:00Z", "2027-02-01T08:00:00Z")
    existing = booking(1, "2027-01-31T08:00:00Z", "2027-01-31T16:00:00Z")
    result = measure([interval("2027-02-01T00:00:00Z", "2027-02-01T07:00:00Z")], [existing], shift)
    assert result.existing_seconds == 28800
    assert result.candidate_seconds == 25200
    assert result.excess_seconds == 1200


def test_half_open_intersections_do_not_charge_touching_bookings():
    bookings = [
        booking(1, "2027-01-05T07:00:00Z", "2027-01-05T08:00:00Z"),
        booking(2, "2027-01-06T08:00:00Z", "2027-01-06T09:00:00Z"),
        booking(3, "2027-01-05T07:00:00Z", "2027-01-05T09:00:00Z"),
    ]
    result = measure(bookings=bookings)
    assert result.existing_seconds == 3600
    assert result.remaining_seconds == 49200


@pytest.mark.parametrize("start,end,presence", [
    ("2027-03-27T08:00:00", "2027-03-28T08:00:00", 82800),
    ("2027-10-30T08:00:00", "2027-10-31T08:00:00", 90000),
])
def test_dst_changes_presence_not_the_explicit_budget(start, end, presence):
    tz = ZoneInfo("Europe/Berlin")
    shift = TimeInterval(start_at=datetime.fromisoformat(start).replace(tzinfo=tz),
                         end_at=datetime.fromisoformat(end).replace(tzinfo=tz))
    result = measure(shift=shift)
    assert result.presence_seconds == presence
    assert result.accounted_seconds == 79200
    assert result.planned_seconds == 52800
    assert result.reserve_seconds == 26400


def test_subsecond_intervals_are_not_rounded_to_free_time():
    existing = booking(1, "2027-01-05T08:00:00Z", "2027-01-05T08:00:00.500000Z")
    placement = interval("2027-01-05T08:00:00.500000Z", "2027-01-05T08:00:01Z")
    result = measure([placement], [existing])
    assert result.existing_seconds == Decimal("0.5")
    assert result.candidate_seconds == Decimal("0.5")
    assert result.remaining_seconds == 52799


def test_new_placements_are_not_unioned_to_hide_an_overlap():
    placement = interval("2027-01-05T08:00:00Z", "2027-01-05T09:00:00Z")
    result = measure([placement, placement])
    assert result.candidate_seconds == 7200
    assert result.remaining_seconds == 45600


def test_candidates_are_clipped_at_both_shift_edges_and_outside_candidates_are_free():
    placements = [
        interval("2027-01-05T07:00:00Z", "2027-01-05T09:00:00Z"),
        interval("2027-01-06T07:00:00Z", "2027-01-06T09:00:00Z"),
        interval("2027-01-06T09:00:00Z", "2027-01-06T10:00:00Z"),
    ]
    result = measure(placements)
    assert result.candidate_seconds == 7200
    assert result.remaining_seconds == 45600
    assert result.excess_seconds == 0


def test_one_microsecond_over_budget_is_not_lost():
    result = measure([interval("2027-01-05T08:00:00Z", "2027-01-05T08:01:00.000001Z")],
                     accounted_minutes=1, planned_minutes=1)
    assert result.candidate_seconds == Decimal("60.000001")
    assert result.remaining_seconds == 0
    assert result.excess_seconds == Decimal("0.000001")


def test_candidate_overlapping_a_booking_is_charged_separately():
    existing = booking(1, "2027-01-05T08:00:00Z", "2027-01-05T09:00:00Z")
    result = measure([interval("2027-01-05T08:00:00Z", "2027-01-05T09:00:00Z")], [existing])
    assert result.existing_seconds == 3600
    assert result.candidate_seconds == 3600
    assert result.remaining_seconds == 45600


def test_booking_charge_rule_has_no_implicit_default():
    with pytest.raises(TypeError, match="booking_charge_rule"):
        measure_shift_budget(SHIFT, [], [], accounted_minutes=1320, planned_minutes=880)


@pytest.mark.parametrize("policy", [
    dict(accounted_minutes=True),
    dict(planned_minutes=880.0),
    dict(accounted_minutes=0),
    dict(planned_minutes=-1),
    dict(planned_minutes=1321),
    dict(accounted_minutes=1441),
    dict(booking_charge_rule="blocks_only"),
])
def test_invalid_or_implicit_budget_rules_are_rejected(policy):
    with pytest.raises(ValueError):
        measure(**policy)


def test_measurement_does_not_mutate_sources_or_their_order():
    placements = [interval("2027-01-05T10:00:00Z", "2027-01-05T11:00:00Z"),
                  interval("2027-01-05T08:00:00Z", "2027-01-05T09:00:00Z")]
    bookings = [booking(1, "2027-01-05T14:00:00Z", "2027-01-05T15:00:00Z"),
                booking(2, "2027-01-05T12:00:00Z", "2027-01-05T13:00:00Z", blocks_time=False)]
    before = [p.model_dump(mode="json") for p in placements]
    before_bookings = [b.model_dump(mode="json") for b in bookings]
    first = measure(placements, bookings)
    assert measure(placements, bookings) == first
    assert [p.model_dump(mode="json") for p in placements] == before
    assert [b.model_dump(mode="json") for b in bookings] == before_bookings
