"""Flat day-by-day export of a training/service plan for print and external import."""

DAY_SHEET_TITLE = "По дням"
DAY_HEADERS = [
    "Дата", "Смена", "Сотрудник", "Начало", "Окончание", "Вид ТО", "Работа",
    "Оборудование / раздел", "Точки", "Окно, дни", "Минуты по Excel", "Длительность, мин",
    "Строка Excel", "Наряд ТО", "Статус",
]


def _int(value):
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _number(value):
    if value is None or value == "":
        return ""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return value
    return int(number) if number.is_integer() else number


def _time(value):
    text = str(value or "").strip()
    if "T" in text:
        text = text.split("T", 1)[1]
    elif " " in text:
        text = text.rsplit(" ", 1)[-1]
    return text[:5]


def _date_only(value):
    text = str(value or "").strip()
    if "T" in text:
        text = text.split("T", 1)[0]
    elif " " in text:
        text = text.split(" ", 1)[0]
    return text[:10]


def _window(value):
    if not value:
        return ""
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        return f"{value[0]}-{value[-1]}"
    return str(value)


def _status(plan):
    if plan.get("action") == "assign":
        return "Выдан исполнителю"
    state = str(plan.get("state") or "")
    return {"draft": "Черновик", "approved": "Согласован", "released": "Сформирован"}.get(state, state)


def build_day_rows(source: dict, plan: dict) -> list[list]:
    """Return a flat, sorted table with one row per placed work/pass."""
    tasks = {}
    for task in source.get("tasks") or []:
        row = _int(task.get("row"))
        if row is not None:
            tasks[row] = task
    labels = {}
    for worker in source.get("workers") or []:
        slot = _int(worker.get("slot"))
        if slot is not None:
            labels[slot] = str(worker.get("name") or "")
    dates = [str(day.get("date") or "") for day in source.get("days") or []]
    status = _status(plan)
    ordered = []
    for job in plan.get("jobs") or []:
        day = _int(job.get("day")) or 0
        row = _int(job.get("row"))
        slot = _int(job.get("worker"))
        task = tasks.get(row, {}) if row is not None else {}
        date = dates[day - 1] if 1 <= day <= len(dates) and dates[day - 1] else _date_only(job.get("start"))
        points = job.get("points") or []
        line = [
            date,
            day,
            labels.get(slot) or f"Сотрудник {slot if slot is not None else 1}",
            _time(job.get("start")),
            _time(job.get("end")),
            str(job.get("kind") or task.get("kind") or ""),
            str(job.get("title") or task.get("title") or ""),
            str(task.get("section") or ""),
            ", ".join(map(str, points)),
            _window(job.get("window")),
            _number(job.get("minutes") if job.get("minutes") is not None else task.get("minutes")),
            _number(job.get("duration")),
            row if row is not None else "",
            str(job.get("order") or ""),
            status,
        ]
        ordered.append(((date, _time(job.get("start")), slot or 0, row or 0,
                         str(job.get("period") or ""), tuple(points)), line))
    ordered.sort(key=lambda item: item[0])
    return [DAY_HEADERS] + [line for _, line in ordered]
