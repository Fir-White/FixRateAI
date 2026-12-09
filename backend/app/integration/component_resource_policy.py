"""Explicit calendar life of an installed part, separate from metered usage."""
from calendar import monthrange
from datetime import date

from app.schemas.registry import CalendarResourcePolicy


def calendar_resource_estimate(policy: CalendarResourcePolicy, *, as_of: date, removed_on: date | None = None):
    result = dict(status="unknown", due_on=None, method=None, reason=None, as_of=as_of, remaining_days=None)
    if removed_on is not None:
        return result | dict(status="removed")
    anchor = policy.anchor_on
    if anchor is None:
        return result | dict(reason="calendar_anchor_missing")
    months = policy.count * (12 if policy.unit == "year" else 1)
    year, month_index = divmod(anchor.year * 12 + anchor.month - 1 + months, 12)
    if year > 9999:
        return result | dict(reason="date_out_of_range")
    last = monthrange(year, month_index + 1)[1]
    if anchor.day > last and policy.month_end_rule == "same_day":
        return result | dict(reason="calendar_day_missing")
    due = date(year, month_index + 1, min(anchor.day, last))
    return result | dict(status="exhausted" if as_of >= due else "estimated", due_on=due,
        method="calendar_lifecycle", remaining_days=max(0, (due-as_of).days))
