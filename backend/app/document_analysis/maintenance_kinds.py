"""Maintenance-kind normalization and explicit pilot clarification for ТОР/ТОр."""
from __future__ import annotations

import re

_HOMOGLYPHS = str.maketrans({"Т": "T", "О": "O", "т": "T", "о": "O", "р": "P", "Р": "P"})
TOR_OPTIONS = (
    "Плановое ТО1",
    "Плановое ТО2",
    "Плановое ТО3",
    "Оставить как ТОР (ремонт, вне графика ТО)",
)


def normalize_maintenance_kind(value: str) -> str:
    if not value:
        return ""
    return re.sub(r"[\s\-]+", "", value.strip()).translate(_HOMOGLYPHS).upper()


def is_tor_kind(value: str) -> bool:
    if not value:
        return False
    return normalize_maintenance_kind(value) in ("TOP", "TOR")


def _tor_label(raw_kinds) -> str:
    labels = sorted({str(kind).strip() for kind in raw_kinds if kind and str(kind).strip()})
    return " / ".join(f"«{label}»" for label in labels) or "«ТОР»"


def tor_clarification(raw_kinds, rows, sheet: str) -> dict:
    unique_rows = sorted({int(row) for row in rows})
    label = _tor_label(raw_kinds)
    return {
        "id": f"issue:maintenance_kind:TOR:{sheet}",
        "kind": "maintenance_kind",
        "sheet": sheet,
        "title": f"Уточните вид ТО для кода {label}",
        "input": "choice",
        "detail": (
            f"{label} — ремонтные работы. На пилоте их можно учесть как плановое ТО1, ТО2 или ТО3. "
            "Система не выбирает вид ТО автоматически и не включает строки в план: укажите, "
            "к какому ТО относить эти строки, или оставьте их вне графика как ремонт. "
            "Ранний вывод в ремонт и изменение очерёдности "
            f"работ вне объёма пилота. Затронуто записей: {len(unique_rows)}."
        ),
        "affected_rows": unique_rows,
        "options": list(TOR_OPTIONS),
        "status": "open",
        "blocking": True,
    }


def tor_review_note(raw_kinds, rows) -> str:
    unique_rows = sorted({int(row) for row in rows})
    label = _tor_label(raw_kinds)
    return (
        f"Строки {', '.join(map(str, unique_rows))}: код {label} — ремонтные работы; до выбора "
        "вид ТО не назначается и строки не включаются в план. Выберите ТО1/ТО2/ТО3 или оставьте "
        "вне графика как ремонт. Ранний вывод в ремонт и изменение очерёдности работ вне объёма пилота."
    )
