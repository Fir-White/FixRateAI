"""Unit & CP-SAT tests for Issue #55: multi-schedule occupancy, total load, and all-orders export."""
from datetime import datetime, timezone
from io import BytesIO
from zoneinfo import ZoneInfo

import openpyxl
import pytest
from fastapi import HTTPException

from app.integration.site_orders_export import (
    ALL_ORDERS_HEADERS,
    ALL_ORDERS_SHEET,
    SUMMARY_SHEET,
    UNPLACED_SHEET,
    build_all_orders_workbook,
    safe_excel_cell,
)
from app.integration.site_schedule_load import (
    attach_site_busy,
    build_site_total_load,
    merge_intervals,
    project_timestamp_to_shift_day,
)
from app.scheduling.training_plan import optimize, optimize_partial, validate


def _sample_calendar(days_count=2, workers=1, capacity=880, jobs_by_day=None):
    jobs_by_day = jobs_by_day or {}
    days = []
    tasks = []
    seen_rows = set()
    for d in range(1, days_count + 1):
        d_jobs = jobs_by_day.get(d, [])
        days.append({"day": d, "date": f"2027-07-{d:02d}", "jobs": d_jobs})
        for j in d_jobs:
            if j["row"] not in seen_rows:
                seen_rows.add(j["row"])
                tasks.append({"row": j["row"], "title": f"Работа {j['row']}", "kind": "ТО1"})
    return {
        "sha256": "b" * 64,
        "month": "2027-07",
        "timezone": "Europe/Moscow",
        "capacity": capacity,
        "reserve": 440,
        "workers": [{"slot": i, "name": f"Сотрудник {i}"} for i in range(1, workers + 1)],
        "days": days,
        "tasks": tasks,
        "excluded": [],
    }


def test_merge_intervals_and_timestamp_projection():
    assert merge_intervals([(0, 60), (30, 120), (200, 260), (260, 300)]) == [(0, 120), (200, 300)]
    zone = ZoneInfo("Europe/Moscow")
    day_start = datetime(2027, 7, 1, 8, 0, tzinfo=zone)
    s = datetime(2027, 7, 1, 9, 30, tzinfo=zone)
    e = datetime(2027, 7, 1, 11, 0, tzinfo=zone)
    assert project_timestamp_to_shift_day(s, e, day_start) == (90, 180)
    assert project_timestamp_to_shift_day(
        datetime(2027, 7, 2, 10, 0, tzinfo=zone),
        datetime(2027, 7, 2, 11, 0, tzinfo=zone),
        day_start,
    ) is None


def test_cpsat_avoids_busy_intervals_from_previous_schedule():
    cal = _sample_calendar(
        days_count=1,
        workers=1,
        capacity=880,
        jobs_by_day={
            1: [{"row": 4, "period": "день", "window": [1, 1], "minutes": 60}],
        },
    )
    occupancy = {
        "busy_by_day_worker": {(1, 1): [(0, 120)]},
        "busy_minutes_by_day_worker": {(1, 1): 120},
    }
    cal_with_busy = attach_site_busy(cal, occupancy)
    placed, loads = optimize(cal_with_busy)
    assert len(placed) == 1
    assert placed[0]["offset"] >= 120
    assert loads == [60]


def test_cpsat_partial_reports_conflict_with_existing_assignments_when_full():
    cal = _sample_calendar(
        days_count=1,
        workers=1,
        capacity=120,
        jobs_by_day={
            1: [
                {"row": 4, "period": "день", "window": [1, 1], "minutes": 60},
                {"row": 5, "period": "день", "window": [1, 1], "minutes": 60},
            ],
        },
    )
    # 90 min already occupied by another schedule -> only 30 min left, neither 60-min job fits.
    occupancy = {
        "busy_by_day_worker": {(1, 1): [(0, 90)]},
        "busy_minutes_by_day_worker": {(1, 1): 90},
    }
    cal_with_busy = attach_site_busy(cal, occupancy)
    placed, loads, unplaced = optimize_partial(cal_with_busy)
    assert placed == []
    assert loads == [0]
    assert len(unplaced) == 2
    assert all(u["reason_code"] == "conflict_with_existing_assignments" for u in unplaced)


def test_validate_rejects_overlap_with_other_schedule_busy_interval():
    cal = _sample_calendar(
        days_count=1,
        workers=1,
        capacity=880,
        jobs_by_day={1: [{"row": 4, "period": "день", "window": [1, 1], "minutes": 60}]},
    )
    cal_with_busy = attach_site_busy(
        cal,
        {"busy_by_day_worker": {(1, 1): [(60, 120)]}, "busy_minutes_by_day_worker": {(1, 1): 60}},
    )
    with pytest.raises(HTTPException) as exc:
        validate(
            cal_with_busy,
            [{"id": "a" * 20, "row": 4, "day": 1, "worker": 1, "offset": 90, "duration": 60, "period": "день", "window": [1, 1]}],
        )
    assert exc.value.status_code == 409
    assert "другого графика" in exc.value.detail


def test_build_site_total_load_computes_server_percentages_and_overload():
    cal = _sample_calendar(days_count=2, workers=1, capacity=100)
    plan = {"jobs": [{"id": "x"}], "loads": [60, 40]}
    occupancy = {
        "active_schedule_count": 2,
        "show_total_row": True,
        "days": [
            {"date": "2027-07-01", "other_schedules_minutes": 20, "assigned_orders_minutes": 40, "draft_minutes": 15, "sources": []},
            {"date": "2027-07-02", "other_schedules_minutes": 0, "assigned_orders_minutes": 30, "draft_minutes": 10, "sources": []},
        ],
    }
    site_load = build_site_total_load(cal, plan, occupancy)
    assert site_load["show_total_row"] is True
    assert site_load["active_schedule_count"] == 2
    # Day 1: 60 + 20 + 40 = 120 / 100 = 120% (overloaded; draft 15 is NOT added to total)
    assert site_load["days"][0]["total_minutes"] == 120
    assert site_load["days"][0]["total_pct"] == 120
    assert site_load["days"][0]["overloaded"] is True
    assert site_load["days"][0]["draft_minutes"] == 15
    # Day 2: 40 + 0 + 30 = 70 / 100 = 70%
    assert site_load["days"][1]["total_minutes"] == 70
    assert site_load["days"][1]["total_pct"] == 70
    assert site_load["days"][1]["overloaded"] is False


def test_consolidated_all_orders_workbook_columns_unplaced_and_formula_safety():
    assert safe_excel_cell("=CMD|' /C calc'!A0") == "'=CMD|' /C calc'!A0"
    assert safe_excel_cell("+1+1") == "'+1+1"
    assert safe_excel_cell("-2+3") == "'-2+3"
    assert safe_excel_cell("@SUM(A1)") == "'@SUM(A1)"
    assert safe_excel_cell("Обычный текст") == "Обычный текст"

    raw = build_all_orders_workbook(
        site_name="Объект Тест",
        period_label="2027-07",
        timezone_name="Europe/Moscow",
        order_rows=[
            {
                "work_order_id": "11111111-1111-1111-1111-111111111111",
                "origin": "manual",
                "status": "assigned",
                "start_at": datetime(2027, 7, 1, 5, 0, tzinfo=timezone.utc),
                "end_at": datetime(2027, 7, 1, 6, 0, tzinfo=timezone.utc),
                "norm_hours_snapshot": 1.0,
                "worker_name": "Иванов И.И.",
                "system_name": "Электроснабжение",
                "equipment_names": "ГРЩ-1",
                "source_filename": "=evil_book.xlsx",
                "source_version": 2,
                "operation_snapshot": {
                    "code": "НР-2027-07-001",
                    "title": "Осмотр щита",
                    "sheet": "ГрафикТО",
                    "row": 4,
                    "planning_duration_minutes": 60,
                },
            }
        ],
        unplaced_rows=[
            {
                "filename": "second_book.xlsx",
                "sheet": "Лист1",
                "month": "2027-07",
                "row": 7,
                "title": "Чистка фильтра",
                "kind": "ТО2",
                "minutes": 90,
                "reason_code": "conflict_with_existing_assignments",
                "reason": "Исполнители заняты другим графиком",
            }
        ],
    )
    wb = openpyxl.load_workbook(BytesIO(raw))
    assert wb.sheetnames == [ALL_ORDERS_SHEET, SUMMARY_SHEET, UNPLACED_SHEET]
    assert wb.active.title == ALL_ORDERS_SHEET
    ws = wb[ALL_ORDERS_SHEET]
    assert [c.value for c in ws[1]] == ALL_ORDERS_HEADERS
    row2 = [c.value for c in ws[2]]
    assert row2[0] == "НР-2027-07-001"
    assert row2[2] == "2027-07-01"
    assert row2[4] == "08:00"
    assert row2[5] == "09:00"
    assert row2[12] == "'=evil_book.xlsx"
    assert row2[15] == "v2"
    summary_vals = {ws_s[0].value: ws_s[1].value for ws_s in wb[SUMMARY_SHEET].iter_rows(min_row=2)}
    assert summary_vals["Период выгрузки"] == "2027-07"
    assert summary_vals["Всего актуальных нарядов"] == 1
    assert wb[UNPLACED_SHEET].max_row == 2
