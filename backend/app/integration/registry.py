"""Site-scoped registry, installed parts and append-only usage readings."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction
import hashlib
import json
from math import ceil
from pathlib import Path
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo
from fastapi import Depends, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse
from fastapi.encoders import jsonable_encoder
from pydantic import ValidationError
from sqlalchemy import null, text
from sqlalchemy.orm import joinedload
from app.db.session import service_transaction
from app.default_systems import ensure_site_systems
from app.files import MAX_BYTES, validate_upload
from app.schemas.registry import BuildingCreate, ComponentCreate, ComponentMetadata, ComponentReplacement, SiteSelection, SystemEdit, UsageReading
from app.security.sessions import COOKIE, Principal, SQL_ROLES, create_session, digest, role_is_enabled
from app.storage import safe_storage_path
from .assignments import _lock
from .management import (
    PREFIX, _audit, _edit, _equipment, _guard, _revision, _schedule_imported_at,
    equipment_response, schedule_import_dates, service_configurations,
)
from .component_resource_policy import calendar_resource_estimate
from app.schemas.registry import CalendarResourcePolicy


def lock_registry_catalog(session, site_id):
    session.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:key,0))'),dict(key=f'catalog:{site_id}'))


def catalog_lock(v):
    lock_registry_catalog(v.session, v.principal.site_id)


def visible_equipment(v, identity, lock=False):
    if v.principal.role == 'executor' and identity not in v.visible_equipment_ids():
        raise HTTPException(404, 'Оборудование не найдено')
    return _equipment(v, identity, lock)


def component(v, identity, lock=False):
    rows = _lock(v, 'equipment_components', component_id=identity) if lock else v.rows('equipment_components', component_id=identity)
    if not rows: raise HTTPException(404, 'Деталь не найдена')
    visible_equipment(v, rows[0].equipment_id)
    return rows[0]


def _normative_replacement(row, readings, remaining, site_timezone):
    result = dict(status='unknown', due_on=None, method=None, reason=None)
    if row.removed_on:
        return result | dict(status='removed')
    if remaining is None or not (row.resource_basis or '').strip():
        return result | dict(reason='resource_limit_missing')
    if remaining == 0:
        return result | dict(status='exhausted')
    if len(readings) < 2:
        return result | dict(reason='insufficient_readings')
    latest, previous = readings[:2]
    measured_at = latest.measured_at.astimezone(timezone.utc)
    elapsed = measured_at - previous.measured_at.astimezone(timezone.utc)
    growth = latest.usage_value - previous.usage_value
    if growth <= 0 or elapsed <= timedelta(0):
        return result | dict(reason='non_positive_usage_rate')
    elapsed_us = elapsed // timedelta(microseconds=1)
    projected_us = ceil(elapsed_us * Fraction(remaining) / Fraction(growth))
    try:
        due_on = (measured_at + timedelta(microseconds=projected_us)).astimezone(ZoneInfo(site_timezone)).date()
    except OverflowError:
        return result | dict(reason='date_out_of_range')
    return result | dict(status='estimated', due_on=due_on, method='measured_usage_rate')


def component_response(v, row):
    readings = sorted(v.rows('component_usage_readings', component_id=row.component_id), key=lambda r: r.measured_at, reverse=True)
    latest = readings[0] if readings else None
    value = latest.usage_value if latest else row.initial_usage
    remaining = None if row.resource_limit is None else max(Decimal(0), row.resource_limit - value)
    result = {key: getattr(row, key) for key in ('component_id', 'equipment_id', 'position_code', 'name', 'part_number', 'serial_number',
        'installed_on', 'removed_on', 'removal_reason', 'usage_unit', 'resource_basis', 'revision',
        'replaced_by_component_id', 'replacement_source_component_id',
        'replacement_work_order_id', 'replacement_work_report_id', 'replacement_reason')}
    result.update(initial_usage=f'{row.initial_usage:.3f}', resource_limit=f'{row.resource_limit:.3f}' if row.resource_limit is not None else None,
        current_usage=f'{value:.3f}', remaining_usage=f'{remaining:.3f}' if remaining is not None else None,
        resource_state='removed' if row.removed_on else 'unknown' if remaining is None else 'exhausted' if remaining == 0 else 'available',
        normative_replacement=_normative_replacement(row, readings, remaining, v.principal.timezone),
        measured_at=latest.measured_at if latest else None,
        readings=[dict(reading_id=r.reading_id, measured_at=r.measured_at, usage_value=str(r.usage_value), note=r.note,
            recorded_at=r.recorded_at, recorded_by=r.recorded_by,
            photo_url=f'{PREFIX}/registry/readings/{r.reading_id}/photo' if r.photo_key else None) for r in readings])
    result['calendar_resource'] = getattr(row, 'calendar_resource', None)
    if result['calendar_resource'] is not None:
        estimate = calendar_resource_estimate(CalendarResourcePolicy.model_validate(result['calendar_resource']),
            as_of=datetime.now(ZoneInfo(v.principal.timezone)).date(), removed_on=row.removed_on)
        result['normative_replacement'] = estimate
        result['resource_state'] = {'estimated':'available'}.get(estimate['status'], estimate['status'])
    return result


def _resource_snapshot(row):
    return dict(revision=row.revision, resource_limit=f'{row.resource_limit:.3f}' if row.resource_limit is not None else None,
        resource_basis=row.resource_basis, calendar_resource=getattr(row, 'calendar_resource', None))


def _definition_snapshot(data):
    result=data.model_dump(mode='json')
    if 'calendar_resource' in data.model_fields_set:
        result['calendar_resource']=data.calendar_resource.model_dump(mode='json') if data.calendar_resource else None
    return result


def lifecycle_snapshot(command):
    result=_definition_snapshot(command) if isinstance(command,ComponentCreate) else command.model_dump(mode='json')
    if isinstance(command,ComponentReplacement) and command.replacement is not None:
        result['replacement']=_definition_snapshot(command.replacement)
    if command.idempotency_key is not None:result['idempotency_key']=str(command.idempotency_key)
    return result


def _lifecycle_replay(v,operation,target,command):
    if command.idempotency_key is None:return None,None
    sha=hashlib.sha256(json.dumps(dict(operation=operation,target=str(target),command=lifecycle_snapshot(command)),
        sort_keys=True,separators=(',',':')).encode()).hexdigest()
    column='equipment_id' if operation=='install' else 'old_component_id'
    receipt=v.session.execute(text(f"""SELECT request_sha256,response_snapshot FROM component_lifecycle_commands
        WHERE site_id=:site AND actor_user_id=:actor AND operation=:operation AND {column}=:target AND idempotency_key=:key"""),
        dict(site=v.principal.site_id,actor=v.principal.user_id,operation=operation,target=target,key=command.idempotency_key)).mappings().first()
    if receipt:
        if receipt['request_sha256']!=sha:raise HTTPException(409,'Ключ повтора использован для другой установки или замены')
        return receipt['response_snapshot'],sha
    return None,sha


def _lifecycle_receipt(v,operation,target,command,sha,response):
    if command.idempotency_key is None:return
    v.session.execute(text("""INSERT INTO component_lifecycle_commands
        (site_id,actor_user_id,operation,equipment_id,old_component_id,idempotency_key,request_sha256,response_snapshot,response_status)
        VALUES (:site,:actor,:operation,:equipment,:component,:key,:sha,CAST(:snapshot AS jsonb),:status)"""),
        dict(site=v.principal.site_id,actor=v.principal.user_id,operation=operation,
            equipment=target if operation=='install' else None,component=target if operation=='replace' else None,
            key=command.idempotency_key,sha=sha,snapshot=json.dumps(jsonable_encoder(response)),status=201 if operation=='install' else 200))


def add_component(v, equipment_id, data):
    equipment = visible_equipment(v, equipment_id, True)
    if equipment.status == 'retired': raise HTTPException(409, 'Нельзя установить деталь на списанное оборудование')
    if data.installed_on > datetime.now(ZoneInfo(v.principal.timezone)).date(): raise HTTPException(422, 'Дата установки не может быть в будущем')
    if equipment.commissioned_on and data.installed_on < equipment.commissioned_on:
        raise HTTPException(422, 'Дата установки раньше ввода оборудования')
    if any(r.position_code == data.position_code and r.removed_on is None for r in v.rows('equipment_components', equipment_id=equipment_id)):
        raise HTTPException(409, 'На этой позиции уже установлена деталь; используйте замену')
    values=data.model_dump()
    if data.calendar_resource is not None:values['calendar_resource']=data.calendar_resource.model_dump(mode='json')
    row = v.repo.add('equipment_components', site_id=v.principal.site_id, equipment_id=equipment_id,
        created_by=v.principal.user_id, **values)
    _audit(v, 'equipment_components', row.component_id, 'install', _definition_snapshot(data))
    return row



def replace_component(v, component_id, command):
    """Apply a replacement under the caller's site transaction and catalog lock."""
    part = component(v, component_id)
    visible_equipment(v, part.equipment_id, True)
    part = component(v, component_id, True)
    _revision(part, command.expected_revision)
    if (command.work_order_id is None) != (command.work_report_id is None):
        raise HTTPException(422, 'Связка замены требует наряд и конкретную попытку')
    if command.work_order_id is not None:
        work_order = v.task(command.work_order_id, lock=True)
        work_report = v.one(
            'work_reports',
            work_order_id=command.work_order_id,
            work_report_id=command.work_report_id,
        )
        if not any(link.equipment_id == part.equipment_id for link in v.rows(
            'work_order_equipment', work_order_id=command.work_order_id
        )):
            raise HTTPException(422, 'Замена не относится к оборудованию наряда')
        if work_report.status not in ('submitted', 'reviewed'):
            raise HTTPException(409, 'Замена привязывается к отправленной или принятой попытке')
    readings = v.rows('component_usage_readings', component_id=component_id)
    last_date = max([part.installed_on] + [r.measured_at.astimezone(ZoneInfo(v.principal.timezone)).date() for r in readings])
    if part.removed_on: raise HTTPException(409, 'Деталь уже снята')
    if not last_date <= command.removed_on <= datetime.now(ZoneInfo(v.principal.timezone)).date():
        raise HTTPException(422, 'Дата снятия раньше установки/последнего показания или в будущем')
    if command.replacement and (command.replacement.installed_on != command.removed_on or command.replacement.position_code != part.position_code):
        raise HTTPException(422, 'Новая деталь должна занимать ту же позицию с даты замены')
    part.removed_on, part.removal_reason = command.removed_on, command.reason
    part.revision += 1
    v.session.flush()
    new = add_component(v, part.equipment_id, command.replacement) if command.replacement else None
    if new is not None:
        new.replacement_source_component_id = part.component_id
        if command.work_order_id is not None:
            new.replacement_work_order_id = command.work_order_id
            new.replacement_work_report_id = command.work_report_id
            new.replacement_reason = command.reason
        part.replaced_by_component_id = new.component_id
        if command.work_order_id is not None:
            part.replacement_work_order_id = command.work_order_id
            part.replacement_work_report_id = command.work_report_id
            part.replacement_reason = command.reason
    _audit(v, 'equipment_components', part.component_id, 'replace' if new else 'remove', lifecycle_snapshot(command))
    return dict(removed=component_response(v, part), installed=component_response(v, new) if new else None)


def registry_payload(v):
    _guard(v, 'director', 'admin', 'chief_engineer', 'engineer', 'dispatcher')
    binding, rule = v.models['rule_equipment'], v.models['maintenance_rules']
    v.prefetch('rule_equipment', 'equipment_id', options=(joinedload(binding.rule).joinedload(rule.operation),))
    v.prefetch('maintenance_types', 'maintenance_type_id')
    v.prefetch('rule_required_skills', 'maintenance_rule_id')
    v.prefetch('checklist_templates', 'operation_template_id')
    v.prefetch('component_usage_readings', 'component_id')
    v.prefetch('equipment', 'equipment_id')
    equipment = sorted(v.rows('equipment'), key=lambda r: (r.asset_code, str(r.equipment_id)))
    v.prefetch('equipment_components', 'equipment_id')
    import_dates = schedule_import_dates(v, equipment)
    return dict(site_id=v.principal.site_id, site_name=v.principal.site_name, timezone=v.principal.timezone,
        systems=[dict(id=r.system_id, code=r.code, name=r.name, system_group=r.system_group, revision=r.revision, is_active=r.is_active)
            for r in sorted(v.rows('engineering_systems'), key=lambda r: (r.name, str(r.system_id)))],
        items=[dict(**equipment_response(row, imported_at=_schedule_imported_at(row, import_dates)),
            services=service_configurations(v, row.equipment_id),
            components=[component_response(v, part) for part in v.rows('equipment_components', equipment_id=row.equipment_id)]) for row in equipment])


def register_routes(app, views, storage, runtime_settings):
    @app.get(PREFIX + '/registry')
    def registry(response: Response, v=Depends(views)):
        response.headers['Cache-Control'] = 'private, no-store'
        return registry_payload(v)

    @app.patch(PREFIX + '/registry/systems/{system_id}')
    def classify(system_id: UUID, command: SystemEdit, v=Depends(views)):
        with _edit(v, roles=('chief_engineer', 'admin'), exact_roles=True):
            catalog_lock(v)
            rows = _lock(v, 'engineering_systems', system_id=system_id)
            if not rows: raise HTTPException(404, 'Система не найдена')
            row = rows[0]
            _revision(row, command.expected_revision)
            row.system_group = command.system_group
            row.revision += 1
            _audit(v, 'engineering_systems', row.system_id, 'classify', command.model_dump(mode='json'))
            return dict(id=row.system_id, system_group=row.system_group, revision=row.revision)

    @app.get('/api/v1/auth/sites')
    def sites(response: Response, v=Depends(views)):
        response.headers['Cache-Control'] = 'private, no-store'
        rows = v.session.execute(text('''SELECT s.site_id,s.name,s.address,s.timezone,m.role FROM sites s
            JOIN site_memberships m USING(site_id) WHERE m.user_id=:user AND m.is_active AND s.is_active ORDER BY s.name,s.site_id'''),
            dict(user=v.principal.user_id)).mappings().all()
        return [dict(r, role=SQL_ROLES[r['role']]) for r in rows
                if r['role'] in SQL_ROLES and role_is_enabled(SQL_ROLES[r['role']])]

    @app.post('/api/v1/auth/site')
    def switch_site(command: SiteSelection, request: Request, response: Response, v=Depends(views)):
        with service_transaction(v.session):
            member = v.session.execute(text('''SELECT s.site_id,s.name,s.timezone,s.is_training,m.role,u.full_name,u.email FROM sites s
                JOIN site_memberships m USING(site_id) JOIN users u USING(user_id)
                WHERE m.user_id=:user AND s.site_id=:site AND m.is_active AND s.is_active AND u.is_active FOR SHARE OF s,m,u'''),
                dict(user=v.principal.user_id, site=command.site_id)).mappings().first()
            if not member or member['role'] not in SQL_ROLES or not role_is_enabled(SQL_ROLES[member['role']]):
                raise HTTPException(403, 'Нет доступа к зданию')
            token, csrf = create_session(v.session, v.principal.user_id, command.site_id)
            v.session.execute(text('DELETE FROM fixrate_sessions WHERE token_hash=:token'), dict(token=digest(request.cookies[COOKIE])))
            who = Principal(v.principal.user_id, command.site_id, SQL_ROLES[member['role']], member['full_name'], member['email'], member['name'], member['timezone'],member['is_training'])
        response.set_cookie(COOKIE, token, httponly=True, samesite='lax', max_age=28800, secure=runtime_settings.cookie_secure, path='/')
        response.set_cookie('fixrate_csrf', csrf, httponly=False, samesite='lax', max_age=28800, secure=runtime_settings.cookie_secure, path='/')
        return dict(profile=who.profile(), csrfToken=csrf)

    @app.post(PREFIX + '/registry/buildings', status_code=201)
    def create_building(command: BuildingCreate, v=Depends(views)):
        with _edit(v, roles=('chief_engineer', 'admin'), exact_roles=True):
            row = v.repo.add('sites', **command.model_dump())
            ensure_site_systems(v.session, row.site_id)
            v.repo.add('site_memberships', site_id=row.site_id, user_id=v.principal.user_id, role=v.principal.role)
            admins=[m.user_id for m in v.rows('site_memberships') if m.role=='admin' and m.is_active and m.user_id!=v.principal.user_id and v.one('users',user_id=m.user_id).is_active]
            for identity in admins:v.repo.add('site_memberships',site_id=row.site_id,user_id=identity,role='admin')
            _audit(v, 'sites', row.site_id, 'create', command.model_dump() | dict(administrator_ids=[str(identity) for identity in admins]))
            return dict(site_id=row.site_id, name=row.name, address=row.address, timezone=row.timezone, role=v.principal.role)

    @app.get(PREFIX + '/equipment/{equipment_id}/components')
    def components(equipment_id: UUID, v=Depends(views)):
        visible_equipment(v, equipment_id)
        return [component_response(v, row) for row in v.rows('equipment_components', equipment_id=equipment_id)]

    @app.post(PREFIX + '/equipment/{equipment_id}/components', status_code=201)
    def install(equipment_id: UUID, command: ComponentCreate, v=Depends(views)):
        with _edit(v, roles=('chief_engineer', 'admin'), exact_roles=True, permission='edit_equipment'):
            catalog_lock(v)
            visible_equipment(v,equipment_id,True)
            previous,sha=_lifecycle_replay(v,'install',equipment_id,command)
            if previous is not None:return previous
            result=component_response(v, add_component(v, equipment_id, command))
            _lifecycle_receipt(v,'install',equipment_id,command,sha,result)
            return result

    @app.patch(PREFIX + '/registry/components/{component_id}')
    def edit_component(component_id: UUID, command: ComponentMetadata, v=Depends(views)):
        with _edit(v, roles=('chief_engineer','admin'), exact_roles=True, permission='edit_equipment'):
            catalog_lock(v)
            part=component(v,component_id)
            visible_equipment(v,part.equipment_id,True)
            part=component(v,component_id,True)
            keyed = command.idempotency_key is not None
            changing_calendar = 'calendar_resource' in command.model_fields_set
            body = command.model_dump(mode='json')
            if changing_calendar:
                body['calendar_resource'] = command.calendar_resource.model_dump(mode='json') if command.calendar_resource else None
            if keyed:
                body['idempotency_key'] = str(command.idempotency_key)
                request_sha = hashlib.sha256(json.dumps(body,sort_keys=True,separators=(',',':')).encode()).hexdigest()
                receipt_args = dict(site=v.principal.site_id, actor=v.principal.user_id, component=component_id,
                    key=command.idempotency_key)
                receipt = v.session.execute(text("""SELECT request_sha256,response_snapshot FROM component_resource_commands
                    WHERE site_id=:site AND actor_user_id=:actor AND component_id=:component AND idempotency_key=:key"""),
                    receipt_args).mappings().first()
                if receipt:
                    if receipt['request_sha256'] != request_sha:
                        raise HTTPException(409,'Ключ повтора уже использован для другого изменения ресурса')
                    return receipt['response_snapshot']
            _revision(part,command.expected_revision)
            if part.removed_on:raise HTTPException(409,'Параметры снятой детали сохраняются в истории')
            calendar = body['calendar_resource'] if changing_calendar else getattr(part,'calendar_resource',None)
            if calendar is not None and (command.resource_limit is not None or not command.resource_basis):
                raise HTTPException(422,'Календарный ресурс требует источник и исключает численный лимит наработки')
            before = _resource_snapshot(part)
            for key,value in command.model_dump(exclude={'expected_revision'}).items():setattr(part,key,value)
            if changing_calendar:part.calendar_resource = calendar if calendar is not None else null()
            part.revision+=1
            if changing_calendar:v.session.flush()
            audit = body | dict(before_resource=before, after_resource=_resource_snapshot(part))
            _audit(v,'equipment_components',part.component_id,'update_resource',audit)
            response = component_response(v,part)
            if keyed:
                v.session.execute(text("""INSERT INTO component_resource_commands
                    (site_id,actor_user_id,component_id,idempotency_key,request_sha256,response_snapshot)
                    VALUES (:site,:actor,:component,:key,:sha,CAST(:response AS jsonb))"""),
                    receipt_args | dict(sha=request_sha, response=json.dumps(jsonable_encoder(response))))
            return response

    @app.post(PREFIX + '/registry/components/{component_id}/replace')
    def replace(component_id: UUID, command: ComponentReplacement, v=Depends(views)):
        with _edit(v, roles=('chief_engineer', 'admin'), exact_roles=True, permission='edit_equipment'):
            catalog_lock(v)
            part=component(v,component_id)
            visible_equipment(v,part.equipment_id,True)
            component(v,component_id,True)
            previous,sha=_lifecycle_replay(v,'replace',component_id,command)
            if previous is not None:return previous
            result=replace_component(v, component_id, command)
            _lifecycle_receipt(v,'replace',component_id,command,sha,result)
            return result

    @app.post(PREFIX + '/registry/components/{component_id}/readings', status_code=201)
    def record_reading(component_id: UUID, payload: str = Form(...), photo: UploadFile | None = File(default=None), v=Depends(views)):
        try: command = UsageReading.model_validate_json(payload)
        except ValidationError: raise HTTPException(422, 'Проверьте дату, ревизию, наработку и примечание') from None
        path = None
        try:
            with _edit(v, roles=('chief_engineer', 'admin', 'engineer', 'dispatcher', 'executor'), exact_roles=True):
                catalog_lock(v)
                part = component(v, component_id)
                visible_equipment(v, part.equipment_id, True)
                part = component(v, component_id, True)
                _revision(part, command.expected_revision)
                if part.removed_on: raise HTTPException(409, 'Нельзя добавить наработку снятой детали')
                readings = v.rows('component_usage_readings', component_id=component_id)
                latest = max(readings, key=lambda r: r.measured_at) if readings else None
                day = command.measured_at.astimezone(ZoneInfo(v.principal.timezone)).date()
                if command.measured_at > datetime.now(timezone.utc) or day < part.installed_on:
                    raise HTTPException(422, 'Показание должно быть между датой установки и текущим временем')
                if latest and command.measured_at <= latest.measured_at:
                    raise HTTPException(422, 'Новое показание должно быть позже предыдущего')
                if command.usage_value < (latest.usage_value if latest else part.initial_usage):
                    raise HTTPException(422, 'Наработка не может уменьшаться; замену детали оформляйте отдельно')
                identity = uuid4()
                values = dict(reading_id=identity, site_id=v.principal.site_id, component_id=component_id,
                    measured_at=command.measured_at, usage_value=command.usage_value, note=command.note, recorded_by=v.principal.user_id)
                if photo:
                    data = photo.file.read(MAX_BYTES + 1)
                    try: mime = validate_upload(data, photo.filename, photo.content_type)
                    except Exception: raise HTTPException(422, 'Недопустимое изображение') from None
                    key = f'{v.principal.site_id}/registry/{identity}'
                    path = safe_storage_path(Path(storage), key)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(data)
                    values.update(photo_key=key, photo_mime=mime, photo_sha256=hashlib.sha256(data).hexdigest())
                v.repo.add('component_usage_readings', **values)
                part.revision += 1
                _audit(v, 'component_usage_readings', identity, 'record', command.model_dump(mode='json'))
                result = component_response(v, part)
            return result
        except BaseException:
            if path: path.unlink(missing_ok=True)
            raise

    @app.get(PREFIX + '/registry/readings/{reading_id}/photo')
    def reading_photo(reading_id: UUID, v=Depends(views)):
        row = v.one('component_usage_readings', reading_id=reading_id)
        component(v, row.component_id)
        if not row.photo_key: raise HTTPException(404, 'Фотография не приложена')
        path = safe_storage_path(Path(storage), row.photo_key)
        if not path.is_file(): raise HTTPException(404, 'Фотография отсутствует в хранилище')
        return FileResponse(path, media_type=row.photo_mime, headers={'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'})
