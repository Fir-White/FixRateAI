"""Flat day-by-day export of a training/service plan for print and external import."""
from datetime import datetime, timedelta

DAY_SHEET_TITLE = "По дням"
DAY_HEADERS = [
    "Дата", "Смена", "Сотрудник", "Начало", "Окончание", "Вид ТО", "Работа",
    "Проход", "Оборудование / раздел", "Точки", "Окно, дни", "Минуты по Excel",
    "Строка Excel", "Закреплено", "Наряд ТО", "Статус",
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


def time_only(value):
    text = str(value or "").strip()
    if "T" in text:
        text = text.split("T", 1)[1]
    elif " " in text:
        text = text.rsplit(" ", 1)[-1]
    return text[:5]


def date_only(value):
    text = str(value or "").strip()
    if "T" in text:
        text = text.split("T", 1)[0]
    elif " " in text:
        text = text.split(" ", 1)[0]
    return text[:10]


def job_date(job, dates):
    day = _int(job.get("day")) or 0
    if 1 <= day <= len(dates) and dates[day - 1]:
        return dates[day - 1]
    return date_only(job.get("start"))


def _job_start_at(job, date):
    """Full start timestamp; a shift's night work after midnight stays after its morning."""
    text = str(job.get("start") or "").strip()
    if text:
        try:
            return datetime.fromisoformat(text).replace(tzinfo=None)
        except ValueError:
            pass
    if date:
        try:
            base = datetime.fromisoformat(date)
        except ValueError:
            base = None
        if base is not None:
            offset = _int(job.get("offset"))
            if offset is not None:
                return base + timedelta(minutes=offset)
            clock = time_only(text)
            if clock:
                try:
                    return datetime.fromisoformat(f"{date}T{clock}")
                except ValueError:
                    pass
    return datetime.max


def task_by_row(source):
    tasks = {}
    for task in source.get("tasks") or []:
        row = _int(task.get("row"))
        if row is not None:
            tasks[row] = task
    return tasks


def job_point_rows(job, task):
    if job.get("points"):
        return list(job["points"])
    return [p["row"] for p in (task.get("parts") or []) if p.get("row") is not None]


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
    """Return a flat, chronologically sorted table with one row per placed work/pass."""
    tasks = task_by_row(source)
    labels = {
        slot: str(worker.get("name") or "")
        for worker in source.get("workers") or []
        if (slot := _int(worker.get("slot"))) is not None
    }
    dates = [str(day.get("date") or "") for day in source.get("days") or []]
    status = _status(plan)
    ordered = []
    for job in plan.get("jobs") or []:
        day = _int(job.get("day")) or 0
        row = _int(job.get("row"))
        slot = _int(job.get("worker"))
        task = tasks.get(row, {}) if row is not None else {}
        date = job_date(job, dates)
        points = job_point_rows(job, task)
        period = str(job.get("period") or "")
        line = [
            date,
            day,
            labels.get(slot) or f"Сотрудник {slot if slot is not None else 1}",
            time_only(job.get("start")),
            time_only(job.get("end")),
            str(job.get("kind") or task.get("kind") or ""),
            str(job.get("title") or task.get("title") or ""),
            period,
            str(task.get("section") or ""),
            ", ".join(map(str, points)),
            _window(job.get("window")),
            _number(job.get("minutes") if job.get("minutes") is not None else task.get("minutes")),
            row if row is not None else "",
            "да" if job.get("locked") else "нет",
            str(job.get("order") or ""),
            status,
        ]
        ordered.append(((
            _job_start_at(job, date),
            slot or 0,
            row or 0,
            period,
            tuple(points),
            str(job.get("order") or ""),
        ), line))
    ordered.sort(key=lambda item: item[0])
    return [DAY_HEADERS] + [line for _, line in ordered]
