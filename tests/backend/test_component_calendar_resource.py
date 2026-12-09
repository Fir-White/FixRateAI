"""Independent calendar/resource literals; no PostgreSQL or inferred usage pace."""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.integration.component_resource_policy import calendar_resource_estimate
from app.integration.registry import _normative_replacement
from app.schemas.registry import CalendarResourcePolicy


def policy(**changes):
    return CalendarResourcePolicy.model_validate(dict(format_version=1, unit="month", count=6,
        anchor_on="2026-01-15", month_end_rule="clip") | changes)


AS_OF = date(2026, 1, 1)


@pytest.mark.parametrize("anchor,count,unit,rule,expected", [
    ("2026-01-15", 6, "month", "clip", "2026-07-15"),
    ("2026-01-15", 1, "year", "clip", "2027-01-15"),
    ("2026-01-31", 1, "month", "clip", "2026-02-28"),
    ("2028-01-31", 1, "month", "clip", "2028-02-29"),
    ("2028-02-29", 1, "year", "clip", "2029-02-28"),
    ("2026-12-15", 2, "month", "same_day", "2027-02-15"),
    ("2028-02-29", 4, "year", "same_day", "2032-02-29"),
    ("2027-01-31", 2, "month", "clip", "2027-03-31"),
])
def test_explicit_calendar_policy(anchor, count, unit, rule, expected):
    result = calendar_resource_estimate(policy(anchor_on=anchor, count=count, unit=unit, month_end_rule=rule), as_of=AS_OF)
    assert result == dict(status="estimated", due_on=date.fromisoformat(expected), method="calendar_lifecycle",
        reason=None, as_of=AS_OF, remaining_days=(date.fromisoformat(expected)-AS_OF).days)


@pytest.mark.parametrize("changes,reason", [
    (dict(anchor_on=None), "calendar_anchor_missing"),
    (dict(anchor_on="2026-01-31", count=1, month_end_rule="same_day"), "calendar_day_missing"),
    (dict(anchor_on="2026-11-30", count=3, month_end_rule="same_day"), "calendar_day_missing"),
    (dict(anchor_on="9999-12-15", count=1), "date_out_of_range"),
])
def test_no_fabricated_date(changes, reason):
    assert calendar_resource_estimate(policy(**changes), as_of=AS_OF) == dict(
        status="unknown", due_on=None, method=None, reason=reason, as_of=AS_OF, remaining_days=None)


def test_removed_part_has_no_new_calendar_forecast():
    assert calendar_resource_estimate(policy(), as_of=AS_OF, removed_on=date(2026, 2, 1)) == dict(
        status="removed", due_on=None, method=None, reason=None, as_of=AS_OF, remaining_days=None)


@pytest.mark.parametrize("changes", [
    dict(count=0), dict(count=-1), dict(count=True), dict(count=1.5), dict(count="6"),
    dict(unit="hour"), dict(month_end_rule="guess"), dict(format_version=2), dict(format_version=True),
])
def test_calendar_inputs_are_explicit_and_typed(changes):
    with pytest.raises(ValidationError):
        policy(**changes)


@pytest.mark.parametrize("field", ["anchor_on", "month_end_rule", "unit", "count"])
def test_missing_policy_fields_do_not_get_hidden_defaults(field):
    data=policy().model_dump(mode="json")
    del data[field]
    with pytest.raises(ValidationError):
        CalendarResourcePolicy.model_validate(data)


@pytest.mark.parametrize("as_of,remaining,status", [
    (date(2028, 2, 28), 1, "estimated"), (date(2028, 2, 29), 0, "exhausted"),
    (date(2028, 3, 1), 0, "exhausted"),
])
def test_calendar_exhaustion_preserves_known_due_date(as_of, remaining, status):
    result=calendar_resource_estimate(policy(anchor_on="2027-08-31"), as_of=as_of)
    assert result == dict(status=status, due_on=date(2028, 2, 29), method="calendar_lifecycle",
        reason=None, as_of=as_of, remaining_days=remaining)


def test_numeric_2160_minus_1600_keeps_560_without_inventing_a_date():
    limit, observed = Decimal("2160"), Decimal("1600")
    remaining=limit-observed
    assert remaining == Decimal("560")
    result=_normative_replacement(SimpleNamespace(removed_on=None, resource_basis="TEST ONLY measured units"),
        [], remaining, "Asia/Yekaterinburg")
    assert result == dict(status="unknown", due_on=None, method=None, reason="insufficient_readings")
