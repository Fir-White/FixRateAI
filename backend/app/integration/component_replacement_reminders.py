"""In-app reminders for the existing normative replacement estimate."""
import asyncio
import logging
from calendar import monthrange
from datetime import UTC, date, datetime
from itertools import groupby
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from app.security.sessions import role_is_enabled

from .registry import _normative_replacement, lock_registry_catalog

log = logging.getLogger(__name__)
NOTICE_PREFIX = "component-replacement-due:"
AUDIT_ACTION = "component_replacement_reminder_sent"
_PARTS = text("""
    SELECT c.component_id, c.name, c.resource_limit, c.resource_basis, c.removed_on,
           e.name AS equipment_name, e.asset_code, r.measured_at, r.usage_value
    FROM equipment_components c
    JOIN equipment e USING (site_id, equipment_id)
    JOIN LATERAL (
        SELECT measured_at, usage_value
        FROM component_usage_readings
        WHERE site_id=c.site_id AND component_id=c.component_id
        ORDER BY measured_at DESC LIMIT 2
    ) r ON true
    WHERE c.site_id=:site AND c.removed_on IS NULL AND c.resource_limit IS NOT NULL
          AND e.status<>'retired'
    ORDER BY c.component_id, r.measured_at DESC
    FOR SHARE OF e
""")


def _reminder_on(due_on: date) -> date:
    year, month = (due_on.year, due_on.month - 1) if due_on.month > 1 else (due_on.year - 1, 12)
    return date(year, month, min(due_on.day, monthrange(year, month)[1]))


def _send_for_site(session, models, site_id, now):
    params = {"site": site_id}
    # Match workforce edits: users → memberships → registry. Lock each table separately.
    users = session.scalars(text("""
        SELECT user_id FROM users WHERE is_active AND user_id IN (
            SELECT user_id FROM site_memberships WHERE site_id=:site AND role='chief_engineer' AND is_active
        ) ORDER BY user_id FOR SHARE
    """), params)
    eligible_ids = users.all()
    if not eligible_ids:
        return 0
    recipients = session.scalars(text("""
        SELECT user_id FROM site_memberships WHERE site_id=:site AND user_id=ANY(:users)
            AND role='chief_engineer' AND is_active ORDER BY user_id FOR SHARE
    """), params | {"users": eligible_ids}).all()
    if not recipients:
        return 0
    lock_registry_catalog(session, site_id)
    site_timezone = session.scalar(text("""
        SELECT timezone FROM sites WHERE site_id=:site AND is_active FOR SHARE
    """), params)
    if site_timezone is None:
        return 0
    today = now.astimezone(ZoneInfo(site_timezone)).date()
    delivered = set(session.execute(text("""
        SELECT entity_id, after_snapshot->>'recipient_user_id'
        FROM audit_events
        WHERE site_id=:site AND entity_type='equipment_components' AND action=:action
    """), params | {"action": AUDIT_ACTION}))
    parts = session.execute(_PARTS, params)
    pending, audit = [], {}
    for component_id, rows in groupby(parts, key=lambda row: row.component_id):
        readings = list(rows)
        part = readings[0]
        remaining = max(0, part.resource_limit - part.usage_value)
        due_on = _normative_replacement(part, readings, remaining, site_timezone)["due_on"]
        if due_on is None or due_on < today or _reminder_on(due_on) > today:
            continue
        event_key = f"{NOTICE_PREFIX}{component_id}"
        message = (f"Подготовьте замену: «{part.name}» — {part.equipment_name} ({part.asset_code}). "
                   f"Расчётная дата исчерпания ресурса: {due_on:%d.%m.%Y}.")
        for user_id in recipients:
            if (component_id, str(user_id)) in delivered:
                continue
            pending.append({"site_id": site_id, "user_id": user_id, "event_key": event_key, "message": message})
            audit[user_id, event_key] = {
                "site_id": site_id, "actor_type": "system", "entity_type": "equipment_components",
                "entity_id": component_id, "action": AUDIT_ACTION,
                "after_snapshot": {"recipient_user_id": str(user_id), "due_on": due_on.isoformat()},
            }

    notices = models["maintenance_notifications"].__table__
    audit_table = models["audit_events"].__table__
    count = 0
    for offset in range(0, len(pending), 500):
        inserted = session.execute(insert(notices).values(pending[offset:offset + 500])
            .on_conflict_do_nothing(index_elements=["site_id", "user_id", "event_key"])
            .returning(notices.c.user_id, notices.c.event_key)).all()
        if inserted:
            session.execute(audit_table.insert(), [audit[user_id, event_key] for user_id, event_key in inserted])
            count += len(inserted)
    return count


def send_component_replacement_reminders(app, *, now: datetime | None = None) -> int:
    if not role_is_enabled("chief_engineer"):
        return 0
    now = now or datetime.now(UTC)
    factory = app.state.factory
    with factory() as session:
        site_ids = session.scalars(text("SELECT site_id FROM sites WHERE is_active ORDER BY site_id")).all()
    count = 0
    for site_id in site_ids:
        with factory.begin() as session:
            count += _send_for_site(session, app.state.models, site_id, now)
    return count


async def run_component_replacement_reminders(app) -> None:
    while True:
        try:
            await asyncio.to_thread(send_component_replacement_reminders, app)
        except (SQLAlchemyError, ZoneInfoNotFoundError) as exc:
            log.error("component_replacement_reminders_failed type=%s", type(exc).__name__)
        try:
            from .configured_reminders import send_configured_reminders
            await asyncio.to_thread(send_configured_reminders, app)
        except (SQLAlchemyError, ZoneInfoNotFoundError) as exc:
            log.error("configured_reminders_failed type=%s", type(exc).__name__)
        await asyncio.sleep(30 * 60)
