"""Read-only staffing adequacy check for a source calendar."""
from __future__ import annotations

from decimal import Decimal
from math import ceil
from uuid import UUID

from fastapi import Depends, HTTPException, Query, Response
from sqlalchemy import text

from app.integration.workbooks import require_editor


def _ceil_decimal(value: Decimal) -> int:
    return int(value.to_integral_value(rounding="ROUND_CEILING"))


def _scenario(days: list[dict], capacity: int, workers: int) -> dict:
    daily_capacity = capacity * workers
    loads = [Decimal(str(day.get("minutes") or 0)) for day in days]
    peak = max(loads, default=Decimal(0))
    overloaded = [day for day, load in zip(days, loads) if load > daily_capacity]
    deficit_by_day = [max(Decimal(0), load - daily_capacity) for load in loads]
    total_deficit = sum(deficit_by_day, Decimal(0))
    known_total = sum(loads, Decimal(0))
    max_crew = max((int(day.get("required_crew") or 1) for day in days), default=1)
    peak_workers = max(max_crew, _ceil_decimal(peak / Decimal(capacity))) if capacity else None
    return dict(
        workers=workers,
        capacity_per_shift=capacity,
        capacity_per_day=daily_capacity,
        days=len(days),
        known_required_minutes=float(known_total),
        available_minutes=capacity * max(len(days), 1) * workers,
        peak_day_minutes=float(peak),
        peak_day_date=max(days, key=lambda day: Decimal(str(day.get("minutes") or 0)))["date"] if days else None,
        peak_percent=round(float(peak * 100 / Decimal(daily_capacity)), 1) if daily_capacity else None,
        overloaded_days=len(overloaded),
        overloaded_dates=[day["date"] for day in overloaded[:31]],
        deficit_minutes=float(total_deficit),
        deficit_hours=round(float(total_deficit / Decimal(60)), 2),
        crew_deficit=max(0, max_crew - workers),
        sufficient_known=bool(total_deficit == 0 and workers >= max_crew),
        required_workers_lower_bound=peak_workers,
        max_crew_required=max_crew,
    )


def register_staffing_routes(app, views, base, load_plan):
    @app.get(base + "/{analysis_id}/staffing")
    def staffing_preview(analysis_id: UUID, response: Response,
                         workers: int | None = Query(None, ge=1, le=100),
                         capacity_minutes: int | None = Query(None, ge=1, le=1440),
                         v=Depends(views)):
        require_editor(v)
        plan = load_plan(analysis_id, response, v)["calendar"]
        if not plan:
            raise HTTPException(404, "Документ не найден.")
        days = plan.get("days") or []
        if not days or not plan.get("month"):
            raise HTTPException(409, "В документе нет дневного календаря для проверки численности.")
        from .training_dispatch import roster
        active_members = int(v.session.scalar(text("""
            SELECT count(*) FROM site_memberships
            WHERE site_id=:site AND is_active AND role IN ('executor','technician')
        """), dict(site=v.principal.site_id)) or 0)
        roster_count = len(roster(v))
        available_workers = roster_count or active_members
        if workers is None:
            workers = max(1, available_workers or int(plan.get("worker_count") or 1))
        capacity = int(capacity_minutes if capacity_minutes is not None else plan.get("capacity") or 0)
        reserve = int(plan.get("reserve") or 0)
        if capacity <= 0:
            raise HTTPException(422, "Не задан фонд смены для расчёта нагрузки.")
        if capacity_minutes is not None and capacity + reserve > 1440:
            raise HTTPException(422, "Фонд ТО вместе с резервом превышает длительность смены.")
        tasks = {int(task["row"]): task for task in plan.get("tasks") or []
                 if task.get("row") is not None}
        labor_days = []
        for day in days:
            labor = Decimal(0)
            crews = []
            for job in day.get("jobs") or []:
                task = tasks.get(int(job.get("row", 0)), {})
                try:
                    crew = max(1, int(task.get("crew") or 1))
                except (TypeError, ValueError):
                    crew = 1
                labor_minutes = None
                if task.get("labor_minutes") is not None:
                    try:
                        candidate = Decimal(str(task["labor_minutes"]))
                        labor_minutes = candidate if candidate > 0 else None
                    except Exception:
                        labor_minutes = None
                elapsed = Decimal(str(job.get("minutes") or 0))
                labor += labor_minutes if labor_minutes is not None else elapsed * crew
                crews.append(crew)
            labor_days.append(dict(date=day.get("date"), minutes=labor,
                                   required_crew=max(crews, default=1)))
        current_sheet = plan.get("source")
        excluded = plan.get("excluded") or []

        def on_current_sheet(op):
            return (op.get("sheet") or current_sheet) == current_sheet

        unknown = [op for op in excluded
                   if on_current_sheet(op) and op.get("minutes") is None
                   and (op.get("marks") or op.get("windows"))]
        blocked = [op for op in excluded
                   if on_current_sheet(op) and op.get("minutes") is not None
                   and (op.get("marks") or op.get("windows"))]
        unknown_without_calendar = [
            op for op in excluded
            if on_current_sheet(op) and op.get("minutes") is None
            and not (op.get("marks") or op.get("windows"))
        ]

        def row_projection(op):
            return dict(row=op.get("row"), title=op.get("title"), kind=op.get("kind"),
                        frequency=op.get("frequency"), reason=op.get("reason"),
                        minutes=op.get("minutes"))

        scenarios = [_scenario(labor_days, capacity, count)
                     for count in sorted({max(1, workers - 1), workers, workers + 1, workers + 2})]
        current = next(scenario for scenario in scenarios if scenario["workers"] == workers)
        if blocked:
            current["sufficient_known"] = False
        peak_workers = current["required_workers_lower_bound"]
        note_parts = []
        if unknown:
            note_parts.append(
                f"Известная часть: {current['known_required_minutes']:g} чел.-мин. "
                f"Ещё {len(unknown)} операций нормируются по длительности; "
                "итоговая потребность может быть выше."
            )
        if blocked:
            note_parts.append(
                f"Ещё {len(blocked)} строк с известной нормой не включены в календарь из-за замечаний; "
                "они не учтены в известной нагрузке."
            )
        response.headers["Cache-Control"] = "private, no-store"
        return dict(
            month=plan.get("month"),
            source=plan.get("source"),
            capacity=capacity,
            reserve=reserve,
            workers=workers,
            available_workers=available_workers,
            roster_count=roster_count,
            known_minutes=current["known_required_minutes"],
            known_hours=round(current["known_required_minutes"] / 60, 2),
            unknown_operations=len(unknown),
            blocked_operations=len(blocked),
            unknown_without_calendar=len(unknown_without_calendar),
            unknown_rows=[row_projection(op) for op in unknown[:200]],
            blocked_rows=[row_projection(op) for op in blocked[:200]],
            unknown_note=" ".join(note_parts),
            current=current,
            scenarios=scenarios,
            lower_bound_note=(
                f"Нижняя оценка по пику: не менее {peak_workers} чел. одновременно. "
                "Она не доказывает достаточность численности при окнах, компетенциях и неизвестных нормативах."
                if peak_workers else None
            ),
        )
