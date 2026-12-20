"""Normalise source periodicity without inventing calendar dates.

The resolver keeps the original spelling and the certainty of interpretation.
It never converts a monthly/quarterly frequency into a fixed number of days and
never turns event-driven or included work into an independent obligation.
"""
from __future__ import annotations

import re
from typing import Any

_NUMBER_WORDS = {
    "один": 1, "одна": 1, "одно": 1, "раз": 1, "раза": 1,
    "два": 2, "две": 2, "дважды": 2, "двух": 2,
    "три": 3, "трижды": 3, "трех": 3, "трёх": 3,
    "четыре": 4, "четырежды": 4, "четырех": 4, "четырёх": 4,
    "пять": 5, "пять раз": 5,
}
_UNIT_PATTERNS = [
    ("day", r"(?:день|дня|дней|сутки|суток|сут|дн)"),
    ("week", r"(?:неделя|недели|недель|нед)"),
    ("month", r"(?:месяц|месяца|месяцев|мес)"),
    ("quarter", r"(?:квартал|квартала|кварталов|кварт|квар|кв)"),
    ("year", r"(?:год|года|лет|годах)"),
]
_UNIT_RE = "|".join(f"(?P<{name}>{pattern})" for name, pattern in _UNIT_PATTERNS)


def _clean(raw: str | None) -> str:
    value = " ".join((raw or "").replace("ё", "е").replace("Ё", "Е").casefold().split())
    return value


def _count(token: str) -> int | None:
    token = token.strip()
    if token.isdigit():
        value = int(token)
        return value if value > 0 else None
    return _NUMBER_WORDS.get(token)


def _unit_of(value: str) -> str | None:
    for name, pattern in _UNIT_PATTERNS:
        if re.fullmatch(pattern, value):
            return name
    return None


def parse_periodicity(raw: str | None) -> dict[str, Any]:
    """Return a structured interpretation of a source frequency string."""
    original = (raw or "").strip()
    text = _clean(original).replace("в течении", "в течение")
    result: dict[str, Any] = dict(
        raw=original,
        normalized=text,
        basis="unknown",
        unit=None,
        count=None,
        every=None,
        certainty="unknown",
        note=None,
    )
    if not text:
        return result
    if text in {"по необходимости", "по мере необходимости", "при необходимости",
                "по факту", "по состоянию"} or text.startswith("по мере необход"):
        result.update(basis="event", certainty="explicit",
                      note="Выполнение при наступлении события/по необходимости.")
        return result
    if "в составе" in text or "входит в состав" in text:
        codes = re.findall(r"то\s*-?\s*\d+[а-яa-z*]*", original, re.IGNORECASE)
        result.update(basis="included", certainty="explicit",
                      note=("В составе " + ", ".join(c.strip() for c in codes)) if codes else "В составе другой операции.")
        return result
    # Multi-year intervals such as "1/4года" or "1/5 лет". Keep ambiguity:
    # the source may mean "once in N years" rather than a quarter.
    multi = re.fullmatch(r"(?:(\d+)\s*(?:/\s*|\s+раз\s+в\s+))(\d+)\s*(год|года|лет)", text)
    if multi and int(multi.group(1)) == 1:
        years = int(multi.group(2))
        if years > 1:
            result.update(basis="interval", unit="year", every=years, count=1,
                          certainty="ambiguous",
                          note=f"Возможен интервал: один раз в {years} г.")
            return result
    # "1/4года" matches multi above only with a space? Add explicit form.
    compact = text.replace(" ", "")
    multi_compact = re.fullmatch(r"1/(\d+)(?:год|года|лет)", compact)
    if multi_compact:
        years = int(multi_compact.group(1))
        result.update(basis="interval", unit="year", every=years, count=1,
                      certainty="ambiguous",
                      note=f"Возможен интервал: один раз в {years} г.")
        return result
    # Standard N/unit form, allowing spaces around the slash.
    m = re.fullmatch(rf"(\d+)\s*/\s*(?:в\s+)?({_UNIT_RE})", text)
    if not m:
        # "N раз в unit" / "N раз unit"
        m = re.fullmatch(rf"(\d+)\s*(?:раз[а]?\s*)?(?:в\s+)?({_UNIT_RE})", text)
    if m:
        count = int(m.group(1))
        unit_token = next(v for k, v in m.groupdict().items() if k in {"day", "week", "month", "quarter", "year"} and v)
        unit = _unit_of(unit_token)
        if count > 0 and unit:
            result.update(basis="fixed", unit=unit, count=count, certainty="explicit")
            return result
    # Adverbs and word-based forms.
    if re.fullmatch(r"ежедневно|каждый день|каждые сутки|в день|в сутки", text):
        result.update(basis="fixed", unit="day", count=1, certainty="explicit")
        return result
    if re.fullmatch(r"еженедельно|каждую неделю|в неделю", text):
        result.update(basis="fixed", unit="week", count=1, certainty="explicit")
        return result
    if re.fullmatch(r"ежемесячно|каждый месяц|в месяц", text):
        result.update(basis="fixed", unit="month", count=1, certainty="explicit")
        return result
    if re.fullmatch(r"ежеквартально|каждый квартал|в квартал", text):
        result.update(basis="fixed", unit="quarter", count=1, certainty="explicit")
        return result
    if re.fullmatch(r"ежегодно|каждый год|в год", text):
        result.update(basis="fixed", unit="year", count=1, certainty="explicit")
        return result
    word = re.fullmatch(rf"([а-я]+)\s*(?:раз[а]?\s*)?(?:в\s+)?({_UNIT_RE})", text)
    if word:
        count = _count(word.group(1))
        unit = _unit_of(word.group(2))
        if count and unit:
            result.update(basis="fixed", unit=unit, count=count, certainty="explicit")
            return result
    result.update(certainty="unknown", note="Периодичность не распознана; исходное значение сохранено.")
    return result


def is_daily(info: dict[str, Any]) -> bool:
    return info.get("basis") == "fixed" and info.get("unit") == "day"


def contiguous_window(info: dict[str, Any]) -> bool:
    """A contiguous band of identical marks is a window for non-daily periods."""
    if info.get("basis") != "fixed":
        return False
    if not info.get("count"):
        return False
    return info.get("unit") in {"week", "month", "quarter", "year"}


def expected_month_range(info: dict[str, Any], days_in_month: int) -> tuple[int, int] | None:
    """Expected number of executions in a month for informational comparison only."""
    if info.get("basis") != "fixed" or not info.get("count"):
        return None
    count = int(info["count"])
    unit = info.get("unit")
    if unit == "day":
        return count * days_in_month, count * days_in_month
    if unit == "week":
        low = count * max(1, days_in_month // 7)
        high = count * ((days_in_month + 6) // 7)
        return low, high
    if unit == "month":
        return count, count
    return None
