"""Site-scoped, read-only adapter for normative workload and free resources."""
from calendar import monthrange
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
import json
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import or_, select, text

from app.integration.assignment import workers_for_period
from app.integration.calendar import _json_value, preview_calendar
from app.schemas.planning import WorkloadRequest
from app.scheduling.workload import calculate_workload


def _order_demand(order, booked):
    unit = order.operation_snapshot.get('norm_unit')
    crew_size = order.required_people_snapshot
    hours = (order.norm_hours_snapshot * (crew_size if unit == 'elapsed_hour' else 1)
             if unit in ('person_hour', 'elapsed_hour') and order.norm_hours_snapshot is not None else None)
    assigned = []
    if order.status in ('completed', 'in_review'):
        state = 'reported'
    elif order.status in ('assigned', 'in_progress', 'rework'):
        if len({item.user_id for item in booked}) == crew_size and all(item.start_at and item.end_at for item in booked):
            state, assigned = 'assigned', [item.user_id for item in booked]
        else:
            state = 'incomplete'
    else:
        state = 'incomplete' if booked else 'unassigned'
    return dict(person_hours=hours, crew_size=crew_size, state=state, assigned_worker_ids=assigned)


def workload_preview(v, year, month, capacity):
    now = datetime.now(timezone.utc)
    site = v.one('sites', site_id=v.principal.site_id)
    tz = ZoneInfo(site.timezone)
    first = date(year, month, 1)
    last = date(year, month, monthrange(year, month)[1])
    source = preview_calendar(v, year, month, as_of=now)
    # A weekend transfer can carry an obligation from the previous source month.
    previous = first - timedelta(days=1)
    sources = [source]
    if previous.year >= 2000:
        sources.append(preview_calendar(v, previous.year, previous.month, as_of=now))
    # Bound schedule/history reads by the occurrences and period actually inspected.
    occurrence_ids = [UUID(item['id']) for preview in sources for item in preview['items']]
    bindings = sorted({UUID(item['bindingId']) for preview in sources for item in preview['items']})
    key_dates = [date.fromisoformat(item.get('sourceDate', item['mandatoryDueDate']))
                 for preview in sources for item in preview['items']]
    Entry = v.models['schedule_entries']
    scope = [
        (Entry.planned_date >= first) & (Entry.planned_date <= last),
    ]
    if occurrence_ids:
        scope.append(Entry.source_occurrence_id.in_(occurrence_ids))
    if bindings and key_dates:
        scope.append((Entry.binding_id.in_(bindings)) & (Entry.execution_slot == 1)
                     & (Entry.regulatory_deadline_on >= min(key_dates)) & (Entry.regulatory_deadline_on <= max(key_dates)))
        scope.append((Entry.binding_id.in_(bindings)) & (Entry.execution_slot == 1)
                     & (Entry.source_date >= min(key_dates)) & (Entry.source_date <= max(key_dates)))
    saved_entries = list(v.session.scalars(select(Entry).where(
        Entry.site_id == v.principal.site_id, Entry.status == 'planned', or_(*scope))).all())
    entries = {row.source_occurrence_id: row for row in saved_entries if row.source_occurrence_id}
    legacy_entries = defaultdict(list)
    for entry in saved_entries:
        # A generated regulation occurrence refers to the original slot only.
        # Additional workbook executions are counted from their persisted orders below.
        if entry.binding_id and entry.execution_slot == 1:
            legacy_entries[(str(entry.binding_id), str(entry.source_date or entry.regulatory_deadline_on))].append(entry)
    Order = v.models['work_orders']
    entry_ids = {entry.schedule_entry_id for entry in saved_entries}
    orders = {row.schedule_entry_id: row for row in v.session.scalars(select(Order).where(
        Order.site_id == v.principal.site_id, Order.status != 'cancelled',
        Order.schedule_entry_id.in_(entry_ids))).all()} if entry_ids else {}
    assignments = {}
    order_ids = {row.work_order_id for row in orders.values()}
    if order_ids:
        Assignment = v.models['work_assignments']
        for row in v.session.scalars(select(Assignment).where(
                Assignment.site_id == v.principal.site_id, Assignment.work_order_id.in_(order_ids),
                Assignment.status.not_in(('cancelled', 'declined', 'finished')))).all():
            assignments.setdefault(row.work_order_id, []).append(row)
    demands, used_entries, ambiguous = {}, set(), False
    for preview in sources:
        for row in preview['items']:
            identity = UUID(row['id'])
            entry = entries.get(identity)
            candidates = legacy_entries[(row['bindingId'], row.get('sourceDate', row['mandatoryDueDate']))]
            if entry is None and len(candidates) == 1:
                entry = candidates[0]
            elif entry is None and len(candidates) > 1:
                ambiguous = True
            day = entry.planned_date if entry else date.fromisoformat(row['occurrenceDate'])
            if not first <= day <= last:
                continue
            order = orders.get(entry.schedule_entry_id) if entry else None
            facts = dict(person_hours=row['requiredPersonHours'], crew_size=row['crewSize'],
                         state='unassigned', assigned_worker_ids=[])
            if order:
                # Existing jobs keep their frozen norms, not a replacement rule's values.
                facts = _order_demand(order, assignments.get(order.work_order_id, []))
                used_entries.add(entry.schedule_entry_id)
            demands[identity] = dict(occurrence_id=identity, date=day,
                equipment_name=row['equipmentName'], operation_title=row['operationTitle'],
                data_origin=row['dataOrigin'], **facts)
    workbook_entries = {entry.schedule_entry_id: entry for entry in saved_entries
                        if first <= entry.planned_date <= last and entry.schedule_entry_id not in used_entries
                         and (entry.rule_snapshot.get('workbook_schedule') or
                              (entry.rule_snapshot.get('occurrence') or {}).get('execution_slot') is not None)
                         and entry.schedule_entry_id in orders}
    if workbook_entries:
        equipment_names = dict(v.session.execute(text("""
            SELECT s.schedule_entry_id,e.name FROM schedule_entries s
            JOIN rule_equipment b USING(site_id,binding_id) JOIN equipment e USING(site_id,equipment_id)
            WHERE s.site_id=:site AND s.schedule_entry_id=ANY(:entries)
            """), dict(site=site.site_id, entries=list(workbook_entries))).all())
        for identity, entry in workbook_entries.items():
            order = orders[identity]
            snapshot = order.operation_snapshot
            demands[identity] = dict(occurrence_id=identity, date=entry.planned_date,
                equipment_name=equipment_names.get(identity, 'Не указано'), operation_title=snapshot['title'],
                data_origin=snapshot['data_origin'], **_order_demand(order, assignments.get(order.work_order_id, [])))
    workers = workers_for_period(v, site.site_id, datetime.combine(first, time.min, tz),
                                 datetime.combine(last, time.max, tz), now)
    payload = dict(site_id=site.site_id, timezone=site.timezone,
        year=year, month=month, as_of=now, capacity_hours_per_24h=capacity,
        demands=list(demands.values()), workers=workers,
        source_incomplete=ambiguous or any(d['status'] in ('needs_input', 'manual_review')
                              for preview in sources for d in preview['diagnostics']))
    try:
        request = WorkloadRequest.model_validate_json(json.dumps(payload, default=_json_value))
    except ValidationError:
        raise HTTPException(422, 'INVALID_PLANNING_INPUT: проверьте нормы, интервалы и сведения о сотрудниках') from None
    return calculate_workload(request)
