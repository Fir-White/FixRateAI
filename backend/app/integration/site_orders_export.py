"""Consolidated Excel export of all active site work orders across schedules (#55)."""
from __future__ import annotations

from datetime import datetime
from io import BytesIO
from typing import Any
from zoneinfo import ZoneInfo

import openpyxl
from fastapi import Depends, HTTPException, Query, Response
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from sqlalchemy import text

from .training_order_replacement import STATUS_LABELS_RU

ALLOWED_EXPORT_ROLES = {"chief_engineer", "engineer", "director", "dispatcher"}

ALL_ORDERS_SHEET = "Все наряды"
SUMMARY_SHEET = "Сводка"
UNPLACED_SHEET = "Неразмещено"

ALL_ORDERS_HEADERS = [
    "Номер наряда",
    "Статус",
    "Дата",
    "Смена",
    "Начало",
    "Окончание",
    "Исполнитель",
    "Система",
    "Оборудование",
    "Работа",
    "Минуты",
    "Нормо-часы",
    "Источник (файл / график)",
    "Лист",
    "Строка Excel",
    "Версия книги",
]

UNPLACED_HEADERS = [
    "Файл / график",
    "Лист",
    "Месяц",
    "Строка Excel",
    "Работа",
    "Вид ТО",
    "Минуты",
    "Код причины",
    "Причина",
]


def safe_excel_cell(value: Any) -> Any:
    """Protect against Excel formula injection (=, +, -, @, tab, CR)."""
    if value is None or value == "":
        return None
    if isinstance(value, str):
        if value and value[0] in ("=", "+", "-", "@", "\t", "\r"):
            return "'" + value
        return value
    return value


def _shift_label(local_dt: datetime | None) -> str:
    if local_dt is None:
        return ""
    return "День (08–20)" if 8 <= local_dt.hour < 20 else "Ночь (20–08)"


def build_all_orders_workbook(
    *,
    site_name: str,
    period_label: str,
    timezone_name: str,
    order_rows: list[dict[str, Any]],
    unplaced_rows: list[dict[str, Any]],
) -> bytes:
    """Build consolidated multi-schedule .xlsx with formula-injection protection."""
    zone = ZoneInfo(timezone_name or "UTC")
    wb = openpyxl.Workbook()
    wb.remove(wb.active)

    hdr_fill = PatternFill("solid", fgColor="113834")
    hdr_font = Font(bold=True, color="EAF3F2", size=10)
    thin = Side(style="thin", color="D0DCE0")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    total_minutes = 0
    order_table: list[list[Any]] = [ALL_ORDERS_HEADERS]
    for row in order_rows:
        snap = row.get("operation_snapshot") or {}
        start_at = row.get("start_at") or row.get("planned_start_at")
        end_at = row.get("end_at") or row.get("planned_end_at")
        start_local = start_at.astimezone(zone) if isinstance(start_at, datetime) else None
        end_local = end_at.astimezone(zone) if isinstance(end_at, datetime) else None
        date_str = start_local.strftime("%Y-%m-%d") if start_local else str(snap.get("worksheet_due_date") or "")
        start_str = start_local.strftime("%H:%M") if start_local else ""
        end_str = end_local.strftime("%H:%M") if end_local else ""

        norm_hours = float(row["norm_hours_snapshot"]) if row.get("norm_hours_snapshot") is not None else 0.0
        mins = snap.get("planning_duration_minutes") or snap.get("minutes")
        if mins is None:
            mins = round(norm_hours * 60)
        mins_num = int(round(float(mins)))
        total_minutes += mins_num

        code = snap.get("code") or str(row.get("work_order_id") or "")[:8]
        status_ru = STATUS_LABELS_RU.get(row.get("status") or "", row.get("status") or "")
        equipment = row.get("equipment_names") or snap.get("service_target") or ""
        source_file = row.get("source_filename") or ("Ручной наряд" if row.get("origin") == "manual" else "Регламент")
        sheet_name = snap.get("sheet") or ""
        excel_row = snap.get("row")
        book_ver = row.get("source_version") or snap.get("book_version")

        order_table.append(
            [
                code,
                status_ru,
                date_str,
                _shift_label(start_local),
                start_str,
                end_str,
                row.get("worker_name") or "Не назначен",
                row.get("system_name") or "",
                equipment,
                snap.get("title") or "",
                mins_num,
                round(norm_hours, 2),
                source_file,
                sheet_name,
                excel_row if excel_row is not None else "",
                f"v{book_ver}" if book_ver else "",
            ]
        )

    summary_table = [
        ["Параметр", "Значение"],
        ["Объект", site_name],
        ["Период выгрузки", period_label],
        ["Часовой пояс", timezone_name],
        ["Сформировано", datetime.now(zone).strftime("%Y-%m-%d %H:%M")],
        ["Всего актуальных нарядов", len(order_rows)],
        ["Суммарная трудоёмкость, мин", total_minutes],
        ["Суммарная трудоёмкость, ч", round(total_minutes / 60.0, 2)],
        ["Неразмещённых работ в активных планах", len(unplaced_rows)],
    ]

    sheets: dict[str, list[list[Any]]] = {
        ALL_ORDERS_SHEET: order_table,
        SUMMARY_SHEET: summary_table,
    }
    if unplaced_rows:
        unplaced_table: list[list[Any]] = [UNPLACED_HEADERS]
        for item in unplaced_rows:
            unplaced_table.append(
                [
                    item.get("filename") or "",
                    item.get("sheet") or "",
                    item.get("month") or "",
                    item.get("row") if item.get("row") is not None else "",
                    item.get("title") or "",
                    item.get("kind") or "",
                    item.get("minutes") if item.get("minutes") is not None else "",
                    item.get("reason_code") or "",
                    item.get("reason") or "",
                ]
            )
        sheets[UNPLACED_SHEET] = unplaced_table

    for title, rows in sheets.items():
        ws = wb.create_sheet(title=title)
        for r in rows:
            ws.append([safe_excel_cell(val) for val in r])
        if ws.max_row >= 1:
            for cell in ws[1]:
                cell.fill = hdr_fill
                cell.font = hdr_font
                cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            ws.freeze_panes = "A2"
        if title == ALL_ORDERS_SHEET:
            ws.auto_filter.ref = ws.dimensions
            ws.page_setup.orientation = "landscape"
            ws.page_setup.paperSize = ws.PAPERSIZE_A4
            ws.sheet_properties.pageSetUpPr.fitToPage = True
            ws.page_setup.fitToWidth = 1
            ws.page_setup.fitToHeight = 0
            ws.print_title_rows = "1:1"
        for r_idx in range(2, ws.max_row + 1):
            for cell in ws[r_idx]:
                cell.border = border
                cell.alignment = Alignment(vertical="top", wrap_text=True)
        for col in ws.columns:
            col_letter = openpyxl.utils.get_column_letter(col[0].column)
            max_len = max((len(str(c.value or "").split("\n")[0]) for c in col[:250]), default=10)
            ws.column_dimensions[col_letter].width = max(10, min(46, max_len + 4))

    wb.active = wb.sheetnames.index(ALL_ORDERS_SHEET)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def register_site_orders_export(app, views):
    @app.get("/api/v1/maintenance/work-orders/export-all.xlsx")
    def export_all_site_orders(
        month: str | None = Query(None, pattern=r"^\d{4}-\d{2}$"),
        v=Depends(views),  # noqa: B008
    ):
        if v.principal.role not in ALLOWED_EXPORT_ROLES:
            raise HTTPException(403, "Недостаточно прав для сводной выгрузки нарядов.")

        site_id = v.principal.site_id
        site_row = v.session.execute(
            text("SELECT name, timezone FROM sites WHERE site_id=:site AND is_active"),
            {"site": site_id},
        ).mappings().first()
        if not site_row:
            raise HTTPException(404, "Объект не найден.")

        tz_name = site_row["timezone"] or "UTC"
        month_filter_sql = ""
        params: dict[str, Any] = {"site": site_id, "tz": tz_name}
        if month:
            month_filter_sql = """
              AND (
                to_char(COALESCE(wa.start_at, o.planned_start_at) AT TIME ZONE :tz, 'YYYY-MM') = :month
                OR o.operation_snapshot->>'month' = :month
                OR LEFT(COALESCE(o.operation_snapshot->>'worksheet_due_date', ''), 7) = :month
              )"""
            params["month"] = month

        order_rows = v.session.execute(
            text(
                f"""SELECT o.work_order_id, o.origin, o.status, o.planned_start_at, o.planned_end_at,
                    o.norm_hours_snapshot, o.operation_snapshot,
                    wa.start_at, wa.end_at,
                    u.full_name AS worker_name,
                    s.name AS system_name,
                    b.filename AS source_filename,
                    r.version AS source_version,
                    (
                        SELECT string_agg(COALESCE(e.name, woe.asset_snapshot->>'name'), ', ' ORDER BY e.name)
                        FROM work_order_equipment woe
                        LEFT JOIN equipment e ON e.site_id=woe.site_id AND e.equipment_id=woe.equipment_id
                        WHERE woe.site_id=o.site_id AND woe.work_order_id=o.work_order_id
                    ) AS equipment_names
                FROM work_orders o
                LEFT JOIN engineering_systems s ON s.site_id=o.site_id AND s.system_id=o.system_id
                LEFT JOIN work_assignments wa
                  ON wa.site_id=o.site_id AND wa.work_order_id=o.work_order_id AND wa.status IN ('assigned', 'active', 'finished')
                LEFT JOIN users u ON u.user_id=wa.user_id
                LEFT JOIN workbook_analysis_runs r
                  ON r.site_id=o.site_id AND r.analysis_id::text=o.operation_snapshot->>'analysis_id'
                LEFT JOIN source_workbooks b
                  ON b.site_id=r.site_id AND b.book_id=r.book_id
                WHERE o.site_id=:site
                  AND o.status <> 'cancelled'
                  {month_filter_sql}
                ORDER BY COALESCE(wa.start_at, o.planned_start_at) NULLS LAST, u.full_name NULLS LAST, o.work_order_id"""
            ),
            params,
        ).mappings().all()

        plan_month_sql = "AND tpv.snapshot->>'month' = :month" if month else ""
        plan_rows = v.session.execute(
            text(
                f"""SELECT DISTINCT ON (r.analysis_id)
                    b.filename,
                    tpv.snapshot
                FROM workbook_analysis_runs r
                JOIN source_workbooks b USING(site_id, book_id)
                JOIN training_plan_versions tpv ON tpv.site_id=r.site_id AND tpv.analysis_id=r.analysis_id
                WHERE r.site_id=:site
                  AND r.state NOT IN ('cancelled', 'failed')
                  AND NOT (r.manifest ? 'undone')
                  AND NOT EXISTS (
                      SELECT 1 FROM source_workbook_versions n
                      WHERE n.site_id=r.site_id AND n.book_id=r.book_id AND n.version > r.version
                        AND n.sha256 IS DISTINCT FROM r.source_sha256
                  )
                  {plan_month_sql}
                ORDER BY r.analysis_id, tpv.revision DESC"""
            ),
            params,
        ).mappings().all()

        unplaced_rows: list[dict[str, Any]] = []
        for prow in plan_rows:
            snap = prow["snapshot"] or {}
            for item in snap.get("unplaced") or []:
                unplaced_rows.append(
                    {
                        "filename": prow["filename"],
                        "sheet": item.get("sheet") or "",
                        "month": snap.get("month") or "",
                        "row": item.get("row"),
                        "title": item.get("title"),
                        "kind": item.get("kind"),
                        "minutes": item.get("minutes"),
                        "reason_code": item.get("reason_code"),
                        "reason": item.get("reason"),
                    }
                )

        period_label = month if month else "Все месяцы"
        raw_xlsx = build_all_orders_workbook(
            site_name=site_row["name"] or "Объект",
            period_label=period_label,
            timezone_name=tz_name,
            order_rows=[dict(r) for r in order_rows],
            unplaced_rows=unplaced_rows,
        )
        suffix = month if month else "all"
        return Response(
            raw_xlsx,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Cache-Control": "private, no-store",
                "Content-Disposition": f'attachment; filename="all-work-orders-{suffix}.xlsx"',
            },
        )
