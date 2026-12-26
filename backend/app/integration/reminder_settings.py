"""Versioned explicit reminder settings. No implicit choice of sheet or recipient."""
import hashlib
import json
from datetime import date
from uuid import UUID

from fastapi import Depends, HTTPException, Response
from fastapi.encoders import jsonable_encoder
from sqlalchemy import text

from app.db.session import service_transaction
from app.schemas.reminders import ProcurementReminderCommand, ComponentReminderCommand
from .management import PREFIX, _audit, _edit, _guard
from .registry import catalog_lock, component, visible_equipment
from .component_resource_policy import calendar_resource_estimate
from .procurement_estimate import purchase_on
from app.schemas.registry import CalendarResourcePolicy

PROC=PREFIX+'/procurement/reminder-settings'
COMP=PREFIX+'/registry/components/{component_id}/reminder-settings'
TABLES={'procurement':'procurement_reminder_settings','component':'component_reminder_settings'}


def _setting(session,site,kind,target,lock=''):
    clause=' AND component_id=:target' if kind=='component' else ''
    return session.execute(text(f'SELECT * FROM {TABLES[kind]} WHERE site_id=:site{clause}'+lock),
        dict(site=site,target=target)).mappings().first()


def component_estimate(part,lead,day,*,as_of=None):
    if part['removed_on'] is not None:
        return dict(target_on=None,reminder_on=None,reason='removed')
    if not part['calendar_resource']:
        return dict(target_on=None,reminder_on=None,reason='calendar_policy_missing')
    estimate=calendar_resource_estimate(CalendarResourcePolicy.model_validate(part['calendar_resource']),as_of=as_of or date.today())
    due=estimate['due_on']
    reminder=purchase_on(due,lead,day)
    return dict(target_on=due,reminder_on=reminder,reason=estimate['reason'] if due is None else
        'reminder_date_unknown' if reminder is None else None)


def _recipients(v):
    return [dict(row) for row in v.session.execute(text("""SELECT u.user_id,u.full_name
        FROM site_memberships m JOIN users u USING(user_id)
        WHERE m.site_id=:site AND m.is_active AND u.is_active AND m.role='chief_engineer'
        ORDER BY u.full_name,u.user_id"""),dict(site=v.principal.site_id)).mappings()]


def _sheet_context(v,sheet_id):
    if sheet_id is None:return None
    row=v.session.execute(text("""SELECT s.sheet_id,s.draft_id,s.plan_revision,p.title
        FROM procurement_sheets s JOIN planning_draft_versions p
          ON p.site_id=s.site_id AND p.draft_id=s.draft_id AND p.revision=s.plan_revision
        WHERE s.site_id=:site AND s.sheet_id=:sheet"""),dict(site=v.principal.site_id,sheet=sheet_id)).mappings().first()
    if not row:raise HTTPException(404,'Ведомость не найдена в текущем объекте')
    return dict(row)


def _response(v,kind,target,row):
    common=dict(enabled=False,revision=0,recipient_user_id=None,updated_by=None,updated_at=None)
    if kind=='procurement':
        settings=dict(row) if row else dict(site_id=v.principal.site_id,sheet_id=None,**common)
        return jsonable_encoder(dict(settings=settings,context=_sheet_context(v,settings['sheet_id']),recipients=_recipients(v)))
    part=component(v,target)
    settings=dict(row) if row else dict(site_id=v.principal.site_id,component_id=target,lead_time_months=None,
        reminder_day=None,reminder_month_end_rule=None,**common)
    from app.schemas.procurement import PurchaseDay
    day=PurchaseDay(day=settings['reminder_day'],month_end_rule=settings.pop('reminder_month_end_rule')) if settings['reminder_day'] is not None else None
    settings.pop('reminder_month_end_rule',None)
    settings['reminder_day']=day.model_dump() if day else None
    estimate=component_estimate(dict(removed_on=part.removed_on,calendar_resource=part.calendar_resource),settings['lead_time_months'],day)
    asset=visible_equipment(v,part.equipment_id)
    return jsonable_encoder(dict(settings=settings,estimate=estimate,recipients=_recipients(v),context=dict(
        component_id=target,equipment_id=part.equipment_id,name=part.name,asset_code=asset.asset_code,component_revision=part.revision)))


def _save(v,kind,target,command):
    workers=(command.recipient_user_id,) if command.recipient_user_id else ()
    with _edit(v,workers=workers,roles=('chief_engineer',),exact_roles=True,permission='confirm_procurement'):
        catalog_lock(v)
        if kind=='component':component(v,target,True)
        else:_sheet_context(v,command.sheet_id)
        if command.recipient_user_id is not None and command.recipient_user_id not in {r['user_id'] for r in _recipients(v)}:
            raise HTTPException(422,'Получатель должен быть действующим ГИ этого объекта')
        row=_setting(v.session,v.principal.site_id,kind,target,' FOR UPDATE')
        sha=hashlib.sha256(json.dumps(command.model_dump(mode='json'),sort_keys=True,separators=(',',':')).encode()).hexdigest()
        args=dict(site=v.principal.site_id,actor=v.principal.user_id,kind=kind,target=target,key=command.idempotency_key)
        previous=v.session.execute(text("""SELECT request_sha256,response_snapshot FROM reminder_command_receipts
            WHERE site_id=:site AND actor_user_id=:actor AND setting_kind=:kind AND target_id=:target AND idempotency_key=:key"""),args).mappings().first()
        if previous:
            if previous['request_sha256']!=sha:raise HTTPException(409,'Ключ повтора использован для другой настройки')
            return previous['response_snapshot']
        current=row['revision'] if row else 0
        if command.expected_revision!=current:raise HTTPException(409,'REVISION_CONFLICT: настройка изменилась')
        params=args | dict(enabled=command.enabled,recipient=command.recipient_user_id,revision=current+1)
        if kind=='procurement':
            params['sheet']=command.sheet_id
            v.session.execute(text("""INSERT INTO procurement_reminder_settings(site_id,sheet_id,recipient_user_id,enabled,revision,updated_by)
                VALUES (:site,:sheet,:recipient,:enabled,:revision,:actor)
                ON CONFLICT(site_id) DO UPDATE SET sheet_id=EXCLUDED.sheet_id,recipient_user_id=EXCLUDED.recipient_user_id,
                enabled=EXCLUDED.enabled,revision=EXCLUDED.revision,updated_by=EXCLUDED.updated_by,updated_at=now()"""),params)
        else:
            params.update(lead=command.lead_time_months,day=command.reminder_day.day if command.reminder_day else None,
                edge=command.reminder_day.month_end_rule if command.reminder_day else None)
            v.session.execute(text("""INSERT INTO component_reminder_settings
                (site_id,component_id,recipient_user_id,enabled,revision,updated_by,lead_time_months,reminder_day,reminder_month_end_rule)
                VALUES (:site,:target,:recipient,:enabled,:revision,:actor,:lead,:day,:edge)
                ON CONFLICT(site_id,component_id) DO UPDATE SET recipient_user_id=EXCLUDED.recipient_user_id,
                enabled=EXCLUDED.enabled,revision=EXCLUDED.revision,updated_by=EXCLUDED.updated_by,updated_at=now(),
                lead_time_months=EXCLUDED.lead_time_months,reminder_day=EXCLUDED.reminder_day,reminder_month_end_rule=EXCLUDED.reminder_month_end_rule"""),params)
        result=_response(v,kind,target,_setting(v.session,v.principal.site_id,kind,target))
        _audit(v,TABLES[kind],target,'configure_reminder',dict(before=dict(row) if row else None,after=result))
        v.session.execute(text("""INSERT INTO reminder_command_receipts
            (site_id,actor_user_id,setting_kind,target_id,idempotency_key,request_sha256,response_snapshot)
            VALUES (:site,:actor,:kind,:target,:key,:sha,CAST(:snapshot AS jsonb))"""),
            args | dict(sha=sha,snapshot=json.dumps(result)))
        return result


def register_routes(app,views):
    @app.get(PROC)
    def read_procurement(response:Response,v=Depends(views)):
        _guard(v,'chief_engineer','director',permission='procurement_read',exact=True)
        response.headers['Cache-Control']='private, no-store'
        with service_transaction(v.session):
            return _response(v,'procurement',v.principal.site_id,_setting(v.session,v.principal.site_id,'procurement',v.principal.site_id))

    @app.put(PROC)
    def save_procurement(command:ProcurementReminderCommand,response:Response,v=Depends(views)):
        response.headers['Cache-Control']='private, no-store'
        return _save(v,'procurement',v.principal.site_id,command)

    @app.get(COMP)
    def read_component(component_id:UUID,response:Response,v=Depends(views)):
        _guard(v,'chief_engineer','director',permission='procurement_read',exact=True)
        response.headers['Cache-Control']='private, no-store'
        with service_transaction(v.session):
            component(v,component_id)
            return _response(v,'component',component_id,_setting(v.session,v.principal.site_id,'component',component_id))

    @app.put(COMP)
    def save_component(component_id:UUID,command:ComponentReminderCommand,response:Response,v=Depends(views)):
        response.headers['Cache-Control']='private, no-store'
        return _save(v,'component',component_id,command)
