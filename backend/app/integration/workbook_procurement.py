"""Read dated, explicitly priced procurement rows from a saved workbook."""

from collections import defaultdict
from datetime import date
from decimal import Decimal
import re

from .schedule_sources import hidden_row, location, normalized_columns, value


FIELDS = (
    {"позиция", "наименование", "наименование товара", "наименование детали", "комплектующие"},
    {"дата закупки", "плановая дата закупки", "дата поставки"},
    {"количество", "кол во"},
    {"единица", "ед изм", "единица измерения"},
    {"цена руб", "цена за единицу руб", "цена за единицу", "цена"},
)


def _columns(cells):
    labels = normalized_columns(cells)
    matches = [[col for col, label in labels.items() if label in field] for field in FIELDS]
    # The currency must be spelled out in the price heading or given as a ruble sign.
    if all(len(match) == 1 for match in matches):
        price = matches[-1][0]
        if "руб" in labels[price] or "₽" in value(cells, price):
            return tuple(match[0] for match in matches)
    return None


def _number(raw, minimum):
    normalized = re.sub(r"\s", "", raw).replace(",", ".")
    if re.fullmatch(r"\d{1,10}(?:\.\d{1,2})?", normalized):
        number = Decimal(normalized)
        if number >= minimum:
            return number
    return None


def inspect_procurement(sheets, manifest):
    issues = []
    months = defaultdict(lambda: [0, Decimal(0)])
    seen = set()
    for sheet in manifest:
        title = sheet["sheet"]
        if not sheet["included"] or sheet["purpose"] != "procurement_plan" or sheet["proposed"] == "maintenance_schedule":
            continue
        columns = None
        for index, (number, cells) in enumerate(sheets[title]):
            if hidden_row(cells):
                continue
            if header := _columns(cells):
                columns = header
                continue
            if not columns:
                continue
            name, day, quantity, unit, price = (value(cells, col) for col in columns)
            if not any((name, day, quantity, unit, price)):
                continue
            formula = next((col for col in columns if cells.get(col, {}).get("formula")), None)
            if formula:
                issues.append(location("Укажите подтверждённое значение для закупки.", title, number, formula, index))
                continue
            try:
                due = date.fromisoformat(day.split("T", 1)[0])
                if not 2000 <= due.year <= 2099:
                    raise ValueError()
            except ValueError:
                issues.append(location("Укажите дату закупки в формате ГГГГ-ММ-ДД.", title, number, columns[1], index))
                continue
            amount, cost = _number(quantity, Decimal("0.01")), _number(price, Decimal(0))
            missing = next((col for col, valid in zip(columns, (name, True, amount is not None, unit, cost is not None))
                            if not valid), None)
            if missing:
                issues.append(location("Проверьте наименование, единицу, положительное количество и цену в рублях.",
                                       title, number, missing, index))
                continue
            total = amount * cost
            if total != total.quantize(Decimal("0.01")):
                issues.append(location("Сумма позиции имеет доли копейки. Сверьте количество и цену.",
                                       title, number, columns[4], index))
                continue
            identity = (name.casefold(), due, amount, unit.casefold(), cost)
            if identity in seen:
                issues.append(location("Совпадает с другой позицией закупок. Сверьте обе строки.", title, number, columns[0], index))
                continue
            seen.add(identity)
            bucket = months[due.strftime("%Y-%m")]
            bucket[0] += 1
            bucket[1] += total.quantize(Decimal("0.01"))
        if columns is None:
            issues.append(location("Укажите столбцы «Наименование», «Дата закупки», «Количество», «Ед. изм.» и «Цена, ₽».", title))
    return [dict(month=month, items=count, rubles=str(total)) for month, (count, total) in sorted(months.items())], issues
