import pytest

from app.document_analysis.periodicity import (
    contiguous_window,
    expected_month_range,
    parse_periodicity,
)


@pytest.mark.parametrize("raw,unit,count", [
    ("1/сутки", "day", 1),
    ("2/сутки", "day", 2),
    ("1/день", "day", 1),
    ("ежедневно", "day", 1),
    ("дважды в день", "day", 2),
    ("2 раза в сутки", "day", 2),
    ("1/нед", "week", 1),
    ("2/нед", "week", 2),
    ("1/мес", "month", 1),
    ("1/квар", "quarter", 1),
    ("1/ квартал", "quarter", 1),
    ("1 / в квартал", "quarter", 1),
    ("2/год", "year", 2),
    ("1/год", "year", 1),
    ("5/год", "year", 5),
    ("2/ год", "year", 2),
])
def test_fixed_periodicity_variants(raw, unit, count):
    parsed = parse_periodicity(raw)
    assert parsed["basis"] == "fixed"
    assert parsed["unit"] == unit
    assert parsed["count"] == count
    assert parsed["raw"] == raw
    assert parsed["certainty"] == "explicit"


def test_event_included_and_interval_keep_uncertainty():
    event = parse_periodicity("по необходимости")
    assert event["basis"] == "event" and event["count"] is None
    included = parse_periodicity("в составе ТО2, ТО3")
    assert included["basis"] == "included"
    assert "ТО2" in included["note"] and "ТО3" in included["note"]
    interval = parse_periodicity("1/4года")
    assert interval["basis"] == "interval" and interval["every"] == 4
    assert interval["certainty"] == "ambiguous"
    multi_year = parse_periodicity("1/5 лет")
    assert multi_year["basis"] == "interval" and multi_year["every"] == 5


def test_unknown_is_not_converted_to_daily_or_monthly():
    parsed = parse_periodicity("иногда")
    assert parsed["basis"] == "unknown"
    assert parsed["count"] is None and parsed["unit"] is None


def test_contiguous_window_and_expected_ranges_do_not_use_fixed_days():
    monthly = parse_periodicity("1/мес")
    assert contiguous_window(monthly) is True
    assert expected_month_range(monthly, 31) == (1, 1)
    assert expected_month_range(parse_periodicity("1/квар"), 31) is None
    daily = parse_periodicity("1/сутки")
    assert expected_month_range(daily, 28) == (28, 28)
    weekly = parse_periodicity("2/нед")
    assert expected_month_range(weekly, 31) == (8, 10)
    # A monthly schedule is not converted into 30 days.
    assert parse_periodicity("1/мес")["unit"] == "month"
