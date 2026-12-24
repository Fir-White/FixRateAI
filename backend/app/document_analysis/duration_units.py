"""Confirmed duration unit and daily-pass rules for Excel maintenance schedules.

Customer confirmation (2026-12-23, issue #47):
- Numeric values like 60, 48, 30 in a "Нормо-часы" column are minutes, not hours.
- For 2/сутки rounds, the stated duration is per single pass, so daily load is
  two passes per marked day.
"""
from __future__ import annotations

import re
from decimal import Decimal

_MINUTES_HEADER_RE = re.compile(
    r"(?:^|[\s,(./-])(?:мин(?:ут(?:а|ы|у|ах|ам|ами)?|\.)?|min(?:ute[s]?)?\.?)(?:$|[\s,).])",
    re.IGNORECASE,
)
_MINUTES_IN_NORM_THRESHOLD = Decimal(24)


def is_minutes_header(label: str | None) -> bool:
    """Return True when a column header explicitly specifies minutes."""
    text = " ".join((label or "").replace("ё", "е").replace("Ё", "Е").casefold().split())
    if not text:
        return False
    return text.endswith("мин") or bool(_MINUTES_HEADER_RE.search(text))


def cell_to_minutes(
    raw_value: Decimal,
    *,
    in_minutes: bool,
    norm_hours_header: bool = False,
) -> tuple[Decimal, str]:
    """Convert a positive duration cell value to minutes and return (minutes, unit).

    In a "Нормо-часы" column, values >= 24 (e.g. 30, 48, 60) are minutes per the
    confirmed customer rule (2026-12-23), whereas smaller values (e.g. 0.5, 1)
    remain hours.
    """
    if in_minutes:
        return raw_value, "minutes"
    if norm_hours_header and raw_value >= _MINUTES_IN_NORM_THRESHOLD:
        return raw_value, "minutes"
    return raw_value * Decimal(60), "hours"


def minutes_to_hours_text(minutes: Decimal) -> str:
    """Format minutes as a compact hour label (for example 60 -> "1", 48 -> "0.8")."""
    hours = minutes / Decimal(60)
    if hours == hours.to_integral():
        return str(int(hours))
    return format(hours.normalize(), "f")


def daily_passes_for_mark(mark: str, periodicity: dict | None) -> list[str]:
    """Return per-pass period labels for a single marked day of a daily operation."""
    if mark in ("день ночь", "ночь", "день"):
        return mark.split()
    info = periodicity or {}
    if info.get("basis") == "fixed" and info.get("unit") == "day":
        count = int(info.get("count") or 1)
        if count == 2:
            return ["день", "ночь"]
        if count > 2:
            return [f"проход {idx}" for idx in range(1, count + 1)]
    return ["окно"]
