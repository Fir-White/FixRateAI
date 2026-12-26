"""Shared inspection and atomic cancellation of unstarted training work orders."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Callable
from zoneinfo import ZoneInfo

from sqlalchemy import text

from .management import _audit

STATUS_LABELS_RU = {
    "draft": "черновик",
    "clarification": "уточнение",
    "assigned": "назначен",
    "in_progress": "в работе",
    "in_review": "на проверке",
    "rework": "на доработке",
    "completed": "выполнен",
    "cancelled": "отменён",
}


def classify_previous_order(row: dict[str, Any]) -> tuple[bool, str | None]:
    """Return (is_replaceable, blocking_reason) for a non-cancelled previous-version order."""
    status = row.get("status")
    if status != "assigned":
        label = STATUS_LABELS_RU.get(status or "", status or "неизвестный статус")
        return False, f"статус «{label}»"
    if row.get("started_at") is not None:
        return False, "работа уже начата"
    if row.get("completed_at") is not None:
        return False, "работа уже завершена"
    if row.get("has_reports"):
        return False, "есть отчёт исполнителя"
    if row.get("non_assigned_assignments"):
        return False, "есть активное или завершённое назначение"
    return True, None


def summarize_previous_orders(
    rows: list[dict[str, Any]],
    *,
    book_id: str | None = None,
    current_version: int | None = None,
) -> dict[str, Any]:
    """Build structured summary of active orders from earlier versions of the same book+sheet."""
    replaceable_ids = []
    blocking_orders = []
    latest_version = None
    latest_analysis_id = None

    for row in rows:
        ver = row.get("book_version")
        if ver is not None and (latest_version is None or ver > latest_version):
            latest_version = ver
            latest_analysis_id = str(row["source_analysis_id"]) if row.get("source_analysis_id") else None
        is_replaceable, reason = classify_previous_order(row)
        if is_replaceable:
            replaceable_ids.append(row["work_order_id"])
        else:
            blocking_orders.append(
                {
                    "code": row.get("order_code") or str(row["work_order_id"])[:8],
                    "status": row.get("status") or "unknown",
                    "reason": reason,
                }
            )

    return {
        "count": len(rows),
        "replaceable": len(replaceable_ids),
        "blocking": len(blocking_orders),
        "version": latest_version,
        "analysis_id": latest_analysis_id,
        "replaceable_ids": replaceable_ids,
        "blocking_orders": blocking_orders[:20],
        "book_id": book_id,
        "current_version": current_version,
    }


def public_previous_orders(summary: dict[str, Any]) -> dict[str, Any]:
    """Strip internal fields for GET /training-plan responses."""
    return {
        "count": summary["count"],
        "replaceable": summary["replaceable"],
        "blocking": summary["blocking"],
        "version": summary["version"],
        "analysis_id": summary["analysis_id"],
        "blocking_orders": summary["blocking_orders"],
    }


def inspect_previous_orders(
    session,
    site_id,
    analysis_id,
    sheet: str | None,
    *,
    lock: bool = False,
) -> dict[str, Any]:
    """Find non-cancelled orders from earlier versions of the same book_id + sheet.

    When lock=True, acquires FOR UPDATE OF o in deterministic work_order_id order.
    Caller must already hold catalog:{site} and roster(v, True) locks to keep lock order consistent.
    """
    run = session.execute(
        text(
            """SELECT book_id, version FROM workbook_analysis_runs
            WHERE site_id=:site AND analysis_id=:analysis"""
        ),
        {"site": site_id, "analysis": analysis_id},
    ).mappings().first()
    if not run or not sheet:
        return summarize_previous_orders([], book_id=str(run["book_id"]) if run else None, current_version=run["version"] if run else None)

    lock_clause = " FOR UPDATE OF o" if lock else ""
    rows = session.execute(
        text(
            f"""SELECT o.work_order_id, o.status, o.started_at, o.completed_at,
                o.operation_snapshot->>'code' AS order_code,
                o.operation_snapshot->>'title' AS title,
                r.version AS book_version,
                r.analysis_id AS source_analysis_id,
                EXISTS (
                    SELECT 1 FROM work_reports wr
                    WHERE wr.site_id=o.site_id AND wr.work_order_id=o.work_order_id
                ) AS has_reports,
                EXISTS (
                    SELECT 1 FROM work_assignments wa
                    WHERE wa.site_id=o.site_id AND wa.work_order_id=o.work_order_id
                      AND wa.status NOT IN ('assigned', 'cancelled')
                ) AS non_assigned_assignments
            FROM work_orders o
            JOIN workbook_analysis_runs r
              ON r.site_id=o.site_id
             AND r.analysis_id::text=o.operation_snapshot->>'analysis_id'
            WHERE o.site_id=:site
              AND r.book_id=:book_id
              AND r.version < :version
              AND o.status <> 'cancelled'
              AND o.operation_snapshot->>'sheet'=:sheet
            ORDER BY o.work_order_id{lock_clause}"""
        ),
        {
            "site": site_id,
            "book_id": run["book_id"],
            "version": run["version"],
            "sheet": sheet,
        },
    ).mappings().all()

    return summarize_previous_orders(
        [dict(r) for r in rows],
        book_id=str(run["book_id"]),
        current_version=run["version"],
    )


def cancel_unstarted_training_orders(
    v,
    order_ids: list[Any],
    *,
    audit_action: str,
    audit_payload_builder: Callable[[Any], dict[str, Any]],
) -> int:
    """Atomically cancel unstarted assigned orders + their active assignments with audit."""
    if not order_ids:
        return 0
    params = {"site": v.principal.site_id, "ids": list(order_ids)}
    v.session.execute(
        text(
            """UPDATE work_assignments SET status='cancelled', released_at=now()
            WHERE site_id=:site AND work_order_id=ANY(CAST(:ids AS uuid[]))
              AND status IN ('assigned','active')"""
        ),
        params,
    )
    v.session.execute(
        text(
            """UPDATE work_orders SET status='cancelled', revision=revision+1
            WHERE site_id=:site AND work_order_id=ANY(CAST(:ids AS uuid[]))
              AND status='assigned'"""
        ),
        params,
    )
    for wid in order_ids:
        _audit(v, "work_orders", wid, audit_action, audit_payload_builder(wid))
    return len(order_ids)


def format_blocking_orders_message(blocking_orders: list[dict[str, Any]], version: int | None) -> str:
    ver_label = f" (v{version})" if version else ""
    parts = [
        f"{item.get('code') or 'наряд'} ({item.get('reason') or item.get('status')})"
        for item in blocking_orders[:5]
    ]
    extra = f" и ещё {len(blocking_orders) - 5}" if len(blocking_orders) > 5 else ""
    details = ", ".join(parts) + extra
    return (
        f"Нельзя заменить наряды предыдущей версии книги{ver_label}: "
        f"часть работ уже начата или имеет отчёты ({details}). Старые наряды не отменены."
    )


def format_replace_confirmation_message(count: int, version: int | None) -> str:
    ver_label = f" (v{version})" if version else ""
    return (
        f"Найдены {count} нарядов предыдущей версии книги{ver_label}. "
        "При выдаче нового плана они будут отозваны и заменены. Подтвердите замену."
    )


def format_foreign_conflict_message(
    *,
    worker_name: str | None,
    start_at: datetime | None,
    end_at: datetime | None,
    same_site: bool,
    order_code: str | None,
    order_title: str | None,
    zone: ZoneInfo,
) -> str:
    who = f" {worker_name}" if worker_name else ""
    slot = ""
    if start_at and end_at:
        s_local = start_at.astimezone(zone)
        e_local = end_at.astimezone(zone)
        slot = f" ({s_local:%d.%m.%Y %H:%M}–{e_local:%H:%M})"
    order_info = ""
    if same_site:
        label = " — ".join(p for p in (order_code, order_title) if p)
        if label:
            order_info = f": {label}"
    return f"У исполнителя{who} уже есть назначение на это время{slot}{order_info}. Наряды не выданы."
