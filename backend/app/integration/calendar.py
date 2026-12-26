"""Read-only PostgreSQL boundary for the ALG02 calendar preview."""
from calendar import monthrange
from datetime import date, datetime, timezone
import json

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import and_, or_, select, text
from sqlalchemy.orm import joinedload

from app.scheduling import CalendarGenerationRequest, generate_month
from .photo_evidence import photo_policy_field


def configured_pattern(rule):
    """Expose stored policies; missing fields retain the legacy calendar semantics."""
    parameters=rule.schedule_parameters
    if parameters.get('calendar_pattern') is not None:
        return parameters['calendar_pattern']
    anchor=parameters.get('anchor_date') or rule.active_from.isoformat()
    if rule.period_unit=='quarter' and rule.occurrences_per_period==1:
        return dict(frequency='quarter',anchor_date=anchor,interval=rule.period_count,
            period_edge=parameters.get('period_edge','end'))
    if rule.period_unit=='year' and not parameters.get('explicit_dates'):
        return dict(frequency='yearly_count',anchor_date=f'{rule.active_from.year}-01-01',
            interval=rule.period_count,count_per_year=rule.occurrences_per_period)
    if rule.period_unit in ('day','month') and rule.occurrences_per_period==1 and parameters.get('anchor_date') and parameters.get('basis') in ('fixed_calendar','after_accepted_completion'):
        return dict(frequency=rule.period_unit,anchor_date=anchor,interval=rule.period_count)
    return None


def _json_value(value):
    return value.isoformat() if isinstance(value, (date, datetime)) else str(value)


def checklist_for_rule(v,operation_id,parameters):
    checks={}
    for check in v.rows('checklist_templates',operation_template_id=operation_id):
        if parameters.get('checklist_ids') is not None and str(check.checklist_template_id) not in parameters['checklist_ids']:
            continue
        prior=checks.get(check.item_code)
        if prior is None or check.template_version>prior.template_version:
            checks[check.item_code]=check
    return sorted(checks.values(),key=lambda c:(c.position,c.item_code))


def _execution_slots(rule):
    """Only explicit versioned policy can opt into multiple obligations."""
    parameters = rule.schedule_parameters
    has_policy = "executions_per_day" in parameters
    if not has_policy and rule.period_unit == "day" and rule.occurrences_per_period > 1:
        return None, "EXECUTION_SLOTS_UNCONFIRMED"
    value = parameters.get("executions_per_day", 1)
    if (type(value) is not int or not 1 <= value <= 64
            or has_policy and (rule.period_unit != "day" or rule.occurrences_per_period != value)):
        return None, "INVALID_EXECUTION_SLOTS"
    return value, None


def legacy_slot_issue(rule):
    slots, code = _execution_slots(rule)
    return code or ("MULTISLOT_RELEASE_UNSUPPORTED" if slots > 1 else None)


_BLOCKED_SLOT_CODES = frozenset({"EXECUTION_SLOTS_UNCONFIRMED", "INVALID_EXECUTION_SLOTS", "MULTISLOT_RELEASE_UNSUPPORTED"})


def refuse_legacy_slots(code):
    if code in _BLOCKED_SLOT_CODES:
        raise HTTPException(409, f"{code}: Сверьте обязательства в нормативной потребности; прежний расчёт их не выпускает.")


def guard_legacy_month_slots(v, year, month):
    """Recheck the active set without running or projecting the monthly generator."""
    first, last = date(year, month, 1), date(year, month, monthrange(year, month)[1])
    b, r, d, e, o = (v.models[name] for name in (
        'rule_equipment', 'maintenance_rules', 'regulation_editions', 'equipment', 'operation_templates'))
    q = (select(r).join(b, and_(b.site_id==r.site_id, b.maintenance_rule_id==r.maintenance_rule_id))
         .join(d, and_(d.site_id==r.site_id, d.regulation_edition_id==r.regulation_edition_id))
         .join(e, and_(e.site_id==b.site_id, e.equipment_id==b.equipment_id))
         .join(o, and_(o.site_id==r.site_id, o.operation_template_id==r.operation_template_id))
         .where(r.site_id==v.principal.site_id, o.is_active, e.status!='retired',
                r.publication_status=='published', d.is_approved,
                r.schedule_parameters['catalog_publication_id'].astext.is_(None),
                or_(r.schedule_parameters.has_key('executions_per_day'), and_(r.period_unit=='day', r.occurrences_per_period>1)),
                b.valid_from<=last, r.active_from<=last, d.effective_from<=last))
    for column in (b.valid_to, r.active_until, d.effective_to):
        q=q.where(or_(column.is_(None), column>=first))
    for rule in v.session.scalars(q.execution_options(populate_existing=True)).unique():
        refuse_legacy_slots(legacy_slot_issue(rule))


def _accepted_history_by_equipment(v, equipment_ids):
    if not equipment_ids:
        return {}
    rows = v.session.execute(text("""
        SELECT l.equipment_id, o.completed_at, o.operation_snapshot,
               r.operation_template_id AS past_operation_template_id, r.data_origin AS past_rule_origin,
               a.acceptance_review_id, a.decision_context, a.reviewed_at
        FROM work_order_equipment l
        JOIN work_orders o ON o.site_id=l.site_id AND o.work_order_id=l.work_order_id
        JOIN acceptance_reviews a ON a.site_id=o.site_id AND a.work_order_id=o.work_order_id
        JOIN maintenance_rules r ON r.site_id=o.site_id AND r.maintenance_rule_id=o.maintenance_rule_id
        WHERE l.site_id=:site AND l.equipment_id=ANY(CAST(:ids AS uuid[]))
          AND o.completed_at IS NOT NULL AND o.maintenance_rule_id IS NOT NULL
          AND a.decision='accepted'
    """), dict(site=v.principal.site_id, ids=list(equipment_ids))).mappings().all()
    history = {}
    for row in rows:
        context = row["decision_context"] or {}
        event = dict(
            service_event_id=row["acceptance_review_id"],
            performed_at=datetime.fromisoformat(context["performed_at"]) if context.get("performed_at") else row["completed_at"],
            accepted_at=row["reviewed_at"], runtime_hours=None, observed_need_date=None,
        )
        snapshot = row["operation_snapshot"] or {}
        history.setdefault(row["equipment_id"], []).append(dict(
            event=event, operation_template_id=row["past_operation_template_id"],
            origin=snapshot.get("data_origin") or row["past_rule_origin"],
        ))
    return history


def _binding_payload(v, binding, rule, equipment, site, *, normative_slots=False, history_events=None):
    op, edition = rule.operation, rule.edition
    parameters = rule.schedule_parameters
    origin = rule.data_origin
    slots, slot_issue = _execution_slots(rule)
    if slot_issue:
        return None, slot_issue, "Подтвердите явную версионную кратность нормы: исходная частота её не определяет."
    if slots > 1 and not normative_slots:
        return None, "MULTISLOT_RELEASE_UNSUPPORTED", "Несколько выполнений доступны в нормативной потребности; прежний расчёт не выпускает такие работы."
    checks=checklist_for_rule(v,op.operation_template_id,parameters)
    if not checks:
        return None, "CHECKLIST_MISSING", "У операции не задан чек-лист. Завершите описание регламента."
    if any(check.input_kind not in ("checkbox", "number", "text") for check in checks):
        return None, "CHECKLIST_TYPE_UNSUPPORTED", "Тип пункта чек-листа требует согласования с контрактом операции."
    if equipment.properties.get("data_origin") != origin:
        return None, "DATA_ORIGIN_MISMATCH", "Происхождение оборудования и регламента различается. Проверьте привязку."

    pattern=configured_pattern(rule)
    if pattern is not None and parameters.get('calendar_basis',parameters.get('basis'))=='after_accepted_completion':
        recurrence=dict(kind='calendar_interval',interval=pattern['interval']*(12 if pattern['frequency']=='year' else 1),
            calendar_unit='day' if pattern['frequency']=='day' else 'month',anchor_date=pattern['anchor_date'],
            basis='after_accepted_completion',explicit_dates=[],yearly_count=None,
            weekend_policy=pattern.get('weekend_policy','none'))
    elif pattern is not None:
        recurrence = dict(kind="calendar_pattern", interval=None, calendar_unit=None, anchor_date=None,
                          basis=None, explicit_dates=[], yearly_count=None, pattern=pattern)
    elif rule.period_unit == "year" and rule.period_count == 1:
        recurrence = dict(kind="explicit_dates", interval=None, calendar_unit=None, anchor_date=None,
                          basis=None, explicit_dates=parameters.get("explicit_dates", []),
                          yearly_count=rule.occurrences_per_period)
    elif (rule.scheduling_mode == "fixed_interval" and (rule.occurrences_per_period == 1 or slots > 1)
           and rule.period_unit in ("day", "month", "quarter")):
        recurrence = dict(kind="calendar_interval", interval=rule.period_count * (3 if rule.period_unit == "quarter" else 1),
                          calendar_unit="day" if rule.period_unit == "day" else "month",
                          anchor_date=parameters.get("anchor_date"), basis=parameters.get("basis"),
                          explicit_dates=[], yearly_count=None)
    else:
        return None, "RULE_PARAMETERS_MISSING", "Частота не определяет точные даты. Уточните способ отсчёта и календарные параметры."
    if slots > 1:
        recurrence["executions_per_day"] = slots
    starts = [binding.valid_from, rule.active_from, edition.effective_from]
    ends = [day for day in (binding.valid_to, rule.active_until, edition.effective_to) if day is not None]
    history = []
    if history_events is None:
        for link in v.rows("work_order_equipment", equipment_id=equipment.equipment_id):
            order = v.one("work_orders", work_order_id=link.work_order_id)
            if not order.completed_at or not order.maintenance_rule_id:
                continue
            past_rule = v.one("maintenance_rules", maintenance_rule_id=order.maintenance_rule_id)
            past_origin = order.operation_snapshot.get("data_origin") or past_rule.data_origin
            if past_rule.operation_template_id != op.operation_template_id or past_origin != origin:
                continue
            for review in v.rows("acceptance_reviews", work_order_id=order.work_order_id):
                if review.decision == "accepted":
                    history.append(dict(service_event_id=review.acceptance_review_id, performed_at=datetime.fromisoformat(review.decision_context["performed_at"]) if review.decision_context.get("performed_at") else order.completed_at,
                                        accepted_at=review.reviewed_at, runtime_hours=None, observed_need_date=None))
    else:
        for item in history_events:
            if item["operation_template_id"] == op.operation_template_id and item["origin"] == origin:
                history.append(dict(item["event"]))
    typ = v.one("maintenance_types", maintenance_type_id=op.maintenance_type_id)
    metadata = parameters.get("operation_metadata", {})
    norm_unit = parameters.get("norm_unit", {"total_person_hours": "person_hour"}.get(rule.norm_hours_basis, "unconfirmed"))
    payload = dict(
        binding=dict(schema_version="maintenance-0.1", data_origin=origin, source_ref=rule.source_ref,
            binding_id=binding.binding_id, revision=binding.revision, equipment_id=equipment.equipment_id,
            operation_version_id=rule.maintenance_rule_id, rule_version_id=rule.maintenance_rule_id,
            regulation_version_id=edition.regulation_edition_id, effective_from=max(starts),
            effective_to=min(ends) if ends else None, baseline_runtime_hours=binding.baseline_runtime_hours),
        equipment=dict(schema_version="maintenance-0.1", data_origin=origin, equipment_id=equipment.equipment_id,
            site_id=site.site_id, equipment_type_id=equipment.equipment_type_id, inventory_code=equipment.asset_code,
            name=equipment.name, commissioned_on=equipment.commissioned_on,
            state={"under_repair": "out_of_service"}.get(equipment.status, equipment.status), revision=equipment.revision),
        operation=dict(schema_version="maintenance-0.1", data_origin=origin, operation_id=op.operation_template_id,
            operation_version_id=rule.maintenance_rule_id, version=rule.rule_version, code=metadata.get("code",op.code),
            title=metadata.get("title",op.title), maintenance_type=typ.name, instructions=metadata.get("instructions",op.description or op.title),
            crew_size=rule.required_people, raw_norm_value=rule.norm_hours, norm_unit=norm_unit,
            planning_duration_minutes=parameters.get("planning_duration_minutes"), duration_basis=parameters.get("duration_basis"),
            qualification_ids=sorted([row.skill_id for row in v.rows("rule_required_skills", maintenance_rule_id=rule.maintenance_rule_id)], key=lambda value:value.int),
            checklist=[dict(checklist_item_id=check.checklist_template_id, text=check.prompt,
                answer_kind={"checkbox": "boolean", "number": "number", "text": "text"}[check.input_kind],
                unit=check.unit_code, required=check.is_required,
                visual_verifiability=parameters.get('checklist_metadata',{}).get(str(check.checklist_template_id),{}).get('visual_verifiability','not_verifiable'),
                 photo_required=parameters.get('checklist_metadata',{}).get(str(check.checklist_template_id),{}).get('photo_required',False),
                 **photo_policy_field(parameters.get('checklist_metadata',{}).get(str(check.checklist_template_id),{})))
                for check in checks],
            status="approved", source_ref=rule.source_ref),
        rule=dict(schema_version="maintenance-0.1", data_origin=origin, rule_version_id=rule.maintenance_rule_id,
            regulation_version_id=edition.regulation_edition_id, source_text=rule.source_text,
            confirmed=True, runtime_interval_hours=None, allowed_lead_days=parameters.get("allowed_lead_days", 0),
            source_ref=rule.source_ref, **recurrence),
        accepted_events=sorted(history, key=lambda event:(event["performed_at"],event["accepted_at"],event["service_event_id"].int)), assumptions=parameters.get("assumptions", []),
    )
    return payload, None, None


def preview_calendar(v, year, month, *, as_of=None, normative_slots=False):
    """Build inputs on the server; do not trust client-supplied rules or approvals."""
    now = as_of or datetime.now(timezone.utc)
    site = v.one("sites", site_id=v.principal.site_id)
    first, last = date(year, month, 1), date(year, month, monthrange(year, month)[1])
    items, diagnostics = [], []
    binding_model = v.models["rule_equipment"]
    rule_model = v.models["maintenance_rules"]
    v.prefetch("rule_equipment", "binding_id", options=(
        joinedload(binding_model.rule).joinedload(rule_model.operation),
        joinedload(binding_model.rule).joinedload(rule_model.edition),
        joinedload(binding_model.equipment),
    ))
    v.prefetch("maintenance_types", "maintenance_type_id")
    v.prefetch("rule_required_skills", "maintenance_rule_id")
    v.prefetch("checklist_templates", "operation_template_id")
    bindings = sorted(v.rows("rule_equipment"), key=lambda b: b.binding_id.int)
    history_by_equipment = _accepted_history_by_equipment(v, {b.equipment_id for b in bindings})
    for binding in bindings:
        rule, equipment = binding.rule, binding.equipment
        op = rule.operation
        if rule.schedule_parameters.get('catalog_publication_id'):
            # This finite approved source already owns exact occurrences. The
            # legacy recurrence generator must never issue them a second time.
            continue
        metadata=rule.schedule_parameters.get('operation_metadata',{})
        diagnostic = dict(bindingId=str(binding.binding_id), equipmentName=equipment.name,
            operationCode=metadata.get('code',op.code), operationTitle=metadata.get('title',op.title), dataOrigin=rule.data_origin,
            status="needs_input", code=None, explanation="", warnings=[], isAssumption=rule.data_origin == "synthetic_demo",
            occurrencesCount=0, totalPersonHours=None, totalPlanningPersonMinutes=None, nextDueDate=None)
        diagnostics.append(diagnostic)
        ends = [d for d in (binding.valid_to, rule.active_until, rule.edition.effective_to) if d is not None]
        starts = [binding.valid_from, rule.active_from, rule.edition.effective_from]
        if (equipment.status == "retired" or not op.is_active or rule.publication_status == "archived"
                or max(starts) > last or (ends and min(ends) < first)):
            diagnostic.update(status="skipped", code="OUTSIDE_ACTIVE_PERIOD", explanation="В выбранном месяце обслуживание по этой привязке не действует.")
            continue
        if rule.publication_status != "published" or not rule.edition.is_approved:
            diagnostic.update(code="RULE_UNCONFIRMED", explanation="Регламент или его редакция не утверждены. Подтвердите параметры и даты перед расчётом.")
            continue
        payload, code, explanation = _binding_payload(
            v, binding, rule, equipment, site, normative_slots=normative_slots,
            history_events=history_by_equipment.get(equipment.equipment_id, []))
        if payload is None:
            diagnostic.update(code=code, explanation=explanation)
            continue
        origin = rule.data_origin
        request = dict(schema_version="maintenance-0.1",
            site=dict(schema_version="maintenance-0.1", data_origin=origin, site_id=site.site_id,
                      name=site.name, address=site.address or "Адрес не указан", timezone=site.timezone),
            query=dict(site_id=site.site_id, year=year, month=month, include_cancelled=False),
            as_of=now, bindings=[payload])
        try:
            result = generate_month(CalendarGenerationRequest.model_validate_json(json.dumps(request, default=_json_value)))
        except ValidationError:
            diagnostic.update(code="INVALID_PERSISTED_INPUT", explanation="Параметры регламента неполные или противоречат контракту. Проверьте даты, способ отсчёта, длительность и годовой список.")
            continue
        generated = result.bindings[0]
        diagnostic.update(status=generated.status, code=generated.error_code, explanation=generated.explanation,
            warnings=generated.warnings, isAssumption=generated.is_assumption,
            occurrencesCount=len(generated.occurrences),
            totalPersonHours=str(generated.total_person_hours) if generated.total_person_hours is not None else None,
            totalPlanningPersonMinutes=generated.total_planning_person_minutes,
            nextDueDate=generated.next_due_date.isoformat() if generated.next_due_date else None)
        by_id={detail.occurrence.occurrence_id:detail for detail in generated.occurrences}
        for calendar_item in result.calendar.items:
            detail=by_id[calendar_item.occurrence_id]
            occurrence = detail.occurrence
            items.append(dict(id=str(calendar_item.occurrence_id), bindingId=str(binding.binding_id),sourceDate=(occurrence.source_date or occurrence.occurrence_date).isoformat(), occurrenceDate=calendar_item.occurrence_date.isoformat(),
                 **(dict(executionSlot=occurrence.execution_slot) if payload['rule'].get('executions_per_day') else {}),
                equipmentId=str(equipment.equipment_id), equipmentName=equipment.name, operationCode=metadata.get('code',op.code),
                operationTitle=metadata.get('title',op.title), maintenanceType=calendar_item.maintenance_type, status="draft",
                isOverdue=False, requiresInput=False, taskId=None,
                explanation=detail.explanation, earliestDate=occurrence.earliest_date.isoformat(),
                mandatoryDueDate=occurrence.mandatory_due_date.isoformat(), deadlinePassed=detail.deadline_passed,
                crewSize=calendar_item.crew_size, rawNormValue=str(calendar_item.raw_norm_value) if calendar_item.raw_norm_value is not None else None,
                normUnit=calendar_item.norm_unit, planningDurationMinutes=calendar_item.planning_duration_minutes,
                requiredPersonHours=str(detail.required_person_hours) if detail.required_person_hours is not None else None,
                dataOrigin=origin, isAssumption=detail.is_assumption))
    items.sort(key=lambda item: (item["occurrenceDate"], item["equipmentId"], item["operationCode"], item["id"]))
    from .planning import source_token
    return dict(year=year, month=month, timezone=site.timezone, calculatedAt=now.isoformat(), items=items, diagnostics=diagnostics,
                generationToken=source_token(v, year, month, now))
