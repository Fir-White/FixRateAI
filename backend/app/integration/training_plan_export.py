"""Workbook export for versioned training/service plans."""
from io import BytesIO

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

from app.scheduling.training_plan import per_worker_loads, worker_slots

from .training_plan_days import DAY_SHEET_TITLE, build_day_rows

_RU_MONTHS = {
    1: "Январь", 2: "Февраль", 3: "Март", 4: "Апрель", 5: "Май", 6: "Июнь",
    7: "Июль", 8: "Август", 9: "Сентябрь", 10: "Октябрь", 11: "Ноябрь", 12: "Декабрь",
}


def _schedule_sheet(source, plan, revision, labels):
    state_ru = {"draft": "Черновик", "approved": "Согласован", "released": "Выпущен"}.get(plan["state"], plan["state"])
    rows = [["График ТО", source["month"], "Версия", f"v{revision}", state_ru],
            ["Смена", "Сотрудник", "Начало", "Окончание", "Вид", "Работа", "Проход", "Минуты Excel",
             "Занято, мин", "Строка", "Точки", "Окно", "Закреплено", "Наряд ТО"]]
    for job in plan["jobs"]:
        rows.append([job["day"], labels.get(job["worker"], f"Сотрудник {job['worker']}"),
                     job["start"], job["end"], job["kind"], job["title"], job["period"],
                     job["minutes"], job["duration"], job["row"], ", ".join(map(str, job.get("points") or [])),
                     "–".join(map(str, job["window"])), "да" if job["locked"] else "нет", job.get("order") or ""])
    return rows


def _loads_sheet(source, plan, labels, slots):
    worker_loads = plan.get("worker_loads") or per_worker_loads(source, plan["jobs"])
    cap = max(1, int(source["capacity"] or 1))
    return [["Дата начала", "Сотрудник", "Занято, ч", "Занято, мин", "Фонд ТО, мин", "Загрузка, %", "Резерв, мин"]] + [
        [d["date"], labels.get(slot, f"Сотрудник {slot}"),
         round((row[index] if index < len(row) else 0) / 60, 2),
         row[index] if index < len(row) else 0,
         source["capacity"],
         round(((row[index] if index < len(row) else 0) / cap) * 100, 1),
         source["reserve"]]
        for d, row in zip(source["days"], worker_loads)
        for index, slot in enumerate(slots)
    ]


def _info_sheet(source):
    return [["SHA-256", source["sha256"]], ["Версия XLSX", source.get("book_version", 1)],
            ["Источник", "Анализ остановлен / отозван" if source.get("stopped") else "Заменён, только просмотр" if source.get("replaced") else "Исходная версия"],
            ["Лист", source["source"]], ["Часовой пояс", source.get("timezone", "UTC")],
            ["Сценарное допущение", "День 08–20, ночь 20–08. Физические окна требуют подтверждения."],
            *[[note] for note in source.get("review") or []], ["Строка", "Не включено", "Причина"],
            *[[t["row"], t["title"], t["reason"]] for t in source.get("excluded") or []]]


def _calendar_sheet(source, plan):
    days_count = len(source.get("days") or []) or 31
    try:
        month_num = int(str(source.get("month") or "2027-01").split("-")[1])
    except (IndexError, ValueError):
        month_num = 1
    month_label = _RU_MONTHS.get(month_num, "Январь")
    jobs_by_row: dict[int, list[dict]] = {}
    for j in plan.get("jobs") or []:
        jobs_by_row.setdefault(int(j["row"]), []).append(j)
    for d_idx, day_obj in enumerate(source.get("days") or [], 1):
        for j in day_obj.get("jobs") or []:
            if int(j["row"]) not in jobs_by_row:
                jobs_by_row.setdefault(int(j["row"]), []).append(dict(j, day=d_idx))

    cal_rows: list[list] = [
        [source.get("system") or "График ТО"],
        [None, None, None, None, None, month_label],
        ["№", "Наименование операции", "Вид ТО", "Периодичность", "Время на опер. Ч", *range(1, days_count + 1)],
    ]
    for idx, task in enumerate(source.get("tasks") or [], 1):
        hours = round(float(task["minutes"]) / 60.0, 4) if task.get("minutes") is not None else None
        day_cells: list = [None] * days_count
        row_jobs = jobs_by_row.get(int(task["row"]), [])
        if row_jobs:
            for rj in row_jobs:
                win = rj.get("window") or [rj.get("day", 1), rj.get("day", 1)]
                left = max(1, int(win[0]))
                right = min(days_count, int(win[1]))
                mark_val = "день\nночь" if rj.get("period") in ("день", "ночь") else (task.get("kind") or "ТО1")
                for d_pos in range(left, right + 1):
                    day_cells[d_pos - 1] = mark_val
        cal_rows.append([str(idx), task.get("title") or "", task.get("kind") or "",
                         task.get("frequency") or "", hours, *day_cells])
    return cal_rows


def _unplaced_sheet(source, plan):
    unplaced = plan.get("unplaced") or []
    if not unplaced:
        return None
    return [["Строка", "Работа", "Вид", "Минуты", "Код причины", "Причина"],
            *[[item.get("row"), item.get("title"), item.get("kind"), item.get("minutes"),
               item.get("reason_code"), item.get("reason")] for item in unplaced]]


def _orders_sheet(source, plan, labels):
    if plan["state"] != "released":
        return None
    tasks = {t["row"]: t for t in source["tasks"]}
    orders = [["Наряд ТО", "Сотрудник", "Начало", "Окончание", "Задание", "Точки и проверки", "Статус"]]
    for job in plan["jobs"]:
        task = tasks.get(job["row"])
        if task:
            parts = task.get("parts") or []
            detail = "\n".join(f"{p['row']}. {p['title']}" for p in parts
                               if not job.get("points") or p["row"] in job["points"])
        else:
            detail = job.get("title") or ""
            if job.get("points"):
                detail += "\nТочки: " + ", ".join(map(str, job["points"]))
        orders.append([job["order"], labels.get(job["worker"], f"Сотрудник {job['worker']}"), job["start"], job["end"],
                       job["title"], detail,
                       "Выдан исполнителю" if plan["action"] == "assign" else "Сформирован · без отправки исполнителю"])
    return orders


def _write_workbook(sheets):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    hdr_fill = PatternFill("solid", fgColor="113834")
    hdr_font = Font(bold=True, color="EAF3F2", size=10)
    title_font = Font(bold=True, color="0F292E", size=12)
    thin = Side(style="thin", color="D0DCE0")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    for sheet_title, sheet_rows in sheets.items():
        ws = wb.create_sheet(title=sheet_title)
        for row_vals in sheet_rows:
            ws.append([None if v == "" else v for v in row_vals])
        hdr_row = 3 if sheet_title == "Календарь ТО" else (2 if sheet_title == "График" else 1)
        if sheet_title in ("График", "Календарь ТО") and ws.max_row >= 1:
            for cell in ws[1]:
                cell.font = title_font
        if ws.max_row >= hdr_row:
            for cell in ws[hdr_row]:
                cell.fill = hdr_fill
                cell.font = hdr_font
                cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            ws.freeze_panes = f"A{hdr_row + 1}"
        if sheet_title == DAY_SHEET_TITLE:
            ws.auto_filter.ref = ws.dimensions
            ws.page_setup.orientation = "landscape"
            ws.page_setup.paperSize = ws.PAPERSIZE_A4
            ws.sheet_properties.pageSetUpPr.fitToPage = True
            ws.page_setup.fitToWidth = 1
            ws.page_setup.fitToHeight = 0
            ws.print_title_rows = "1:1"
            ws.sheet_view.showGridLines = False
        for r_idx in range(hdr_row + 1, ws.max_row + 1):
            for cell in ws[r_idx]:
                cell.border = border
                cell.alignment = Alignment(vertical="top", wrap_text=True)
        for col in ws.columns:
            col_letter = openpyxl.utils.get_column_letter(col[0].column)
            max_len = max((len(str(c.value or "").split("\n")[0]) for c in col[:200]), default=8)
            ws.column_dimensions[col_letter].width = max(
                6 if sheet_title == "Календарь ТО" and col[0].column > 5 else 10,
                min(48, max_len + 4),
            )
    wb.active = wb.sheetnames.index(DAY_SHEET_TITLE)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build_export_workbook(source: dict, plan: dict, revision: int) -> bytes:
    """Build export.xlsx with printable day-by-day sheet and round-trip calendar."""
    slots = worker_slots(source)
    labels = {item["slot"]: item["name"] for item in source.get("workers") or []}
    sheets = {
        DAY_SHEET_TITLE: build_day_rows(source, plan),
        "Календарь ТО": _calendar_sheet(source, plan),
        "График": _schedule_sheet(source, plan, revision, labels),
        "Смены": _loads_sheet(source, plan, labels, slots),
        "Основание": _info_sheet(source),
    }
    unplaced = _unplaced_sheet(source, plan)
    if unplaced is not None:
        sheets["Неразмещено"] = unplaced
    orders = _orders_sheet(source, plan, labels)
    if orders is not None:
        sheets["Наряды ТО"] = orders
    return _write_workbook(sheets)
