"""Site-wide occupancy and total shift load across active schedules and issued work orders."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text

from app.scheduling.training_plan import available_workers_for_day, worker_slots

from .training_dispatch import roster
from .training_order_replacement import inspect_previous_orders


def merge_intervals(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Merge overlapping or adjacent [start, end) minute intervals within [0, 1440]."""
    cleaned = sorted(
        (max(0, int(s)), min(1440, int(e)))
        for s, e in intervals
        if int(e) > int(s) and int(e) > 0 and int(s) < 1440
    )
    if not cleaned:
        return []
    merged = [cleaned[0]]
    for s, e in cleaned[1:]:
        prev_s, prev_e = merged[-1]
        if s <= prev_e:
            merged[-1] = (prev_s, max(prev_e, e))
        else:
            merged.append((s, e))
    return merged


def interval_minutes(intervals: list[tuple[int, int]]) -> int:
    return sum(e - s for s, e in merge_intervals(intervals))


def project_timestamp_to_shift_day(
    start_at: datetime | None,
    end_at: datetime | None,
    day_start: datetime,
) -> tuple[int, int] | None:
    """Project a UTC/aware timestamp interval onto a 24h shift starting at day_start (08:00 local)."""
    day_end = day_start + timedelta(hours=24)
    if start_at is None or end_at is None:
        return (0, 1440)
    if end_at <= day_start or start_at >= day_end:
        return None
    s_min = int(max(0.0, (start_at - day_start).total_seconds() // 60))
    e_min = int(min(1440.0, ((end_at - day_start).total_seconds() + 59) // 60))
    if e_min <= s_min:
        e_min = min(1440, s_min + 1)
    return (s_min, e_min)


def attach_site_busy(calendar: dict[str, Any], occupancy: dict[str, Any]) -> dict[str, Any]:
    """Return a shallow copy of calendar with per-day busy_intervals and busy_minutes attached."""
    busy_iv = occupancy.get("busy_by_day_worker") or {}
    busy_min = occupancy.get("busy_minutes_by_day_worker") or {}
    if not busy_iv and not busy_min:
        return calendar
    days = calendar.get("days") or []
    updated_days = []
    for idx, day_info in enumerate(days, 1):
        day_iv: dict[str, list[list[int]]] = {}
        day_min: dict[str, int] = {}
        for (d_num, slot), ivs in busy_iv.items():
            if d_num == idx and ivs:
                day_iv[str(slot)] = [[s, e] for s, e in ivs]
        for (d_num, slot), mins in busy_min.items():
            if d_num == idx and mins > 0:
                day_min[str(slot)] = int(mins)
        if day_iv or day_min:
            updated_days.append(dict(day_info, busy_intervals=day_iv, busy_minutes=day_min))
        else:
            updated_days.append(day_info)
    return dict(calendar, days=updated_days)


def build_site_total_load(
    calendar: dict[str, Any],
    plan: dict[str, Any] | None,
    occupancy: dict[str, Any],
) -> dict[str, Any]:
    """Compute server-side total load percentages across all active schedules and orders."""
    days = calendar.get("days") or []
    capacity_per_worker = max(1, int(calendar.get("capacity") or 880))
    plan_loads = list(plan.get("loads") or []) if plan and plan.get("jobs") else []
    occ_days = occupancy.get("days") or []
    result_days = []

    for idx, day_info in enumerate(days):
        day_num = idx + 1
        avail_count = len(available_workers_for_day(calendar, day_num))
        daily_cap = avail_count * capacity_per_worker
        if idx < len(plan_loads):
            cur_min = int(plan_loads[idx] or 0)
        else:
            cur_min = int(round(sum(float(j.get("minutes") or 0) for j in day_info.get("jobs") or [])))
        occ = occ_days[idx] if idx < len(occ_days) else {}
        other_min = int(occ.get("other_schedules_minutes") or 0)
        assigned_min = int(occ.get("assigned_orders_minutes") or 0)
        draft_min = int(occ.get("draft_minutes") or 0)
        total_min = cur_min + other_min + assigned_min
        total_pct = round((total_min * 100) / daily_cap) if daily_cap > 0 else (100 if total_min > 0 else 0)
        sources = list(occ.get("sources") or [])
        result_days.append(
            {
                "date": day_info.get("date"),
                "current_minutes": cur_min,
                "other_schedules_minutes": other_min,
                "assigned_orders_minutes": assigned_min,
                "draft_minutes": draft_min,
                "total_minutes": total_min,
                "capacity_minutes": daily_cap,
                "total_pct": total_pct,
                "overloaded": bool(daily_cap > 0 and total_min > daily_cap) or (daily_cap == 0 and total_min > 0),
                "sources": sources,
            }
        )

    return {
        "active_schedule_count": int(occupancy.get("active_schedule_count") or 1),
        "show_total_row": bool(occupancy.get("show_total_row")),
        "days": result_days,
    }


def collect_site_occupancy(v, analysis_id, calendar: dict[str, Any]) -> dict[str, Any]:
    """Collect active work_assignments and other active training plans for the site & month."""
    days = calendar.get("days") or []
    tz_name = calendar.get("timezone")
    if not days or not tz_name:
        return {"busy_by_day_worker": {}, "busy_minutes_by_day_worker": {}, "active_schedule_count": 1, "show_total_row": False, "days": []}

    site_id = v.principal.site_id
    zone = ZoneInfo(tz_name)
    shift_starts = [datetime.fromisoformat(d["date"] + "T08:00").replace(tzinfo=zone) for d in days]
    first_shift = shift_starts[0]
    last_shift_end = shift_starts[-1] + timedelta(hours=24)

    workers = roster(v)
    slot_by_user = {uid: slot for slot, uid in workers.items()}
    prev = inspect_previous_orders(v.session, site_id, analysis_id, calendar.get("source"), lock=False)
    replaceable_ids = set(prev.get("replaceable_ids") or [])
    current_book_id = prev.get("book_id")
    current_sheet = calendar.get("source")

    raw_busy: dict[tuple[int, int], list[tuple[int, int]]] = {}
    day_assigned = [0] * len(days)
    day_other = [0] * len(days)
    day_draft = [0] * len(days)
    day_sources: list[dict[tuple[str, str], int]] = [{} for _ in days]
    external_sources: set[str] = set()

    # 1. Active work_assignments + work_orders on this site (excluding current analysis & replaceable previous version).
    if slot_by_user:
        order_rows = v.session.execute(
            text(
                """SELECT wa.work_order_id, wa.user_id, wa.start_at, wa.end_at,
                    o.operation_snapshot->>'analysis_id' AS order_analysis_id,
                    o.operation_snapshot->>'sheet' AS order_sheet,
                    o.operation_snapshot->>'code' AS order_code,
                    o.operation_snapshot->>'title' AS order_title,
                    o.norm_hours_snapshot
                FROM work_assignments wa
                JOIN work_orders o ON o.site_id=wa.site_id AND o.work_order_id=wa.work_order_id
                WHERE wa.site_id=:site
                  AND wa.user_id=ANY(:uids)
                  AND wa.status IN ('assigned', 'active')
                  AND o.status <> 'cancelled'
                  AND (wa.start_at IS NULL OR wa.start_at < :end_at)
                  AND (wa.end_at IS NULL OR wa.end_at > :start_at)"""
            ),
            {"site": site_id, "uids": list(slot_by_user.keys()), "start_at": first_shift, "end_at": last_shift_end},
        ).mappings().all()

        analysis_str = str(analysis_id)
        for row in order_rows:
            if row["order_analysis_id"] == analysis_str:
                continue
            if row["work_order_id"] in replaceable_ids:
                continue
            slot = slot_by_user.get(row["user_id"])
            if slot is None:
                continue
            src_label = (
                f"Наряды: {row['order_sheet']}"
                if row.get("order_sheet")
                else f"Наряд {row.get('order_code') or 'ручной'}"
            )
            external_sources.add(row["order_analysis_id"] or f"order:{row['work_order_id']}")
            for idx, d_start in enumerate(shift_starts):
                iv = project_timestamp_to_shift_day(row["start_at"], row["end_at"], d_start)
                if iv is None:
                    continue
                mins = iv[1] - iv[0]
                if row["start_at"] is None or row["end_at"] is None:
                    mins = max(1, int(round(float(row["norm_hours_snapshot"] or 1) * 60)))
                raw_busy.setdefault((idx + 1, slot), []).append(iv)
                day_assigned[idx] += mins
                key = ("assigned", src_label)
                day_sources[idx][key] = day_sources[idx].get(key, 0) + mins

    # 2. Other active training_plan_versions for the same month (latest non-replaced, non-undone, non-assigned).
    plan_rows = v.session.execute(
        text(
            """SELECT DISTINCT ON (r.analysis_id)
                r.analysis_id, r.book_id, r.version,
                b.filename,
                tpv.snapshot
            FROM workbook_analysis_runs r
            JOIN source_workbooks b USING(site_id, book_id)
            JOIN training_plan_versions tpv ON tpv.site_id=r.site_id AND tpv.analysis_id=r.analysis_id
            WHERE r.site_id=:site
              AND r.analysis_id <> :analysis
              AND r.state NOT IN ('cancelled', 'failed')
              AND NOT (r.manifest ? 'undone')
              AND NOT EXISTS (
                  SELECT 1 FROM source_workbook_versions n
                  WHERE n.site_id=r.site_id AND n.book_id=r.book_id AND n.version > r.version
                    AND (n.sha256 IS DISTINCT FROM r.source_sha256)
              )
              AND tpv.snapshot->>'month' = :month
            ORDER BY r.analysis_id, tpv.revision DESC"""
        ),
        {"site": site_id, "analysis": analysis_id, "month": calendar.get("month")},
    ).mappings().all()

    default_slot = (worker_slots(calendar) or [1])[0]
    for prow in plan_rows:
        snap = prow["snapshot"] or {}
        if snap.get("action") == "assign":
            # Already counted via work_orders/work_assignments above.
            continue
        if current_book_id and str(prow["book_id"]) == str(current_book_id):
            continue
        jobs = snap.get("jobs") or []
        if not jobs:
            continue
        state = snap.get("state") or "draft"
        is_committed = state in ("approved", "released")
        label = f"{prow['filename']} (v{prow['version']}, {'план' if is_committed else 'черновик'})"
        external_sources.add(str(prow["analysis_id"]))
        for j in jobs:
            try:
                day_num = int(j.get("day") or 0)
                offset = int(j.get("offset") or 0)
                duration = int(j.get("duration") or 0)
                slot = int(j.get("worker") if j.get("worker") is not None else default_slot)
            except (TypeError, ValueError):
                continue
            if not (1 <= day_num <= len(days)) or duration <= 0:
                continue
            if is_committed:
                raw_busy.setdefault((day_num, slot), []).append((offset, offset + duration))
                day_other[day_num - 1] += duration
                key = ("planned", label)
            else:
                day_draft[day_num - 1] += duration
                key = ("draft", label)
            day_sources[day_num - 1][key] = day_sources[day_num - 1].get(key, 0) + duration

    busy_by_day_worker = {k: merge_intervals(v_list) for k, v_list in raw_busy.items()}
    busy_minutes_by_day_worker = {k: interval_minutes(v_list) for k, v_list in busy_by_day_worker.items()}

    occ_days = []
    for idx, day_info in enumerate(days):
        sources_list = [
            {"kind": kind, "label": lbl, "minutes": mins}
            for (kind, lbl), mins in sorted(day_sources[idx].items(), key=lambda item: (-item[1], item[0][1]))
        ]
        occ_days.append(
            {
                "date": day_info.get("date"),
                "other_schedules_minutes": day_other[idx],
                "assigned_orders_minutes": day_assigned[idx],
                "draft_minutes": day_draft[idx],
                "sources": sources_list,
            }
        )

    has_any_external_load = any(day_assigned[i] > 0 or day_other[i] > 0 or day_draft[i] > 0 for i in range(len(days)))
    active_count = 1 + len(external_sources)
    return {
        "busy_by_day_worker": busy_by_day_worker,
        "busy_minutes_by_day_worker": busy_minutes_by_day_worker,
        "active_schedule_count": active_count,
        "show_total_row": active_count > 1 or has_any_external_load,
        "days": occ_days,
    }
