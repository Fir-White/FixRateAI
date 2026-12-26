"""Authenticated catalog, equipment and staff administration on the shared schema.

Equipment CRUD and user/profile/role capabilities adapt new_backend c559d27.
The existing opaque session, site scope, CSRF and revision protocol remain shared.
"""
from collections import defaultdict
from contextlib import contextmanager, nullcontext
from calendar import monthrange
from datetime import date, datetime, time, timedelta, timezone
import json
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo
from pydantic import ValidationError

from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy import func, select, text, delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload

from app.db.session import service_transaction
from app.schemas.maintenance import CalendarPattern
from app.schemas.management import (ApplicationDecision,AvailabilityInput,CrewInput,CrewEdit,
    EmploymentEdit,EquipmentCreate,EquipmentEdit,NamedReference,QualificationInput,
    Registration,ServiceConfiguration,ShiftInput,ShiftEdit,SkillInput,Revision,PatternPreview,AccountEmailUpdate,AccountPasswordUpdate,
    StaffCreate,StaffAccountEdit,StaffPasswordReset)
from app.schemas.registry import SystemCreate
from app.security.sessions import (
    COOKIE, SITE_ACCESS_MANAGERS, SQL_ROLES, digest, has_role, hash_password, role_is_enabled, verify_password,
)
from app.scheduling.recurrence import pattern_description,occurrence_dates,occurrence_pairs
from app.scheduling.shifts import expand_shift,employment_availability
from app.security.permissions import permission_profile, permits
from .assignments import _lock
from .calendar import _json_value, configured_pattern, checklist_for_rule, legacy_slot_issue
from .photo_evidence import photo_policy_field

PREFIX='/api/v1/maintenance'
OPERATIONAL_EDIT_ROLES=('admin','dispatcher')


def _guard(v,*roles,permission=None,exact=False):
    if not has_role(v.principal.role,roles,permission=permission,exact=exact):
        raise HTTPException(403,'Действие недоступно для текущей роли')


@contextmanager
def _edit(v,workers=(),roles=OPERATIONAL_EDIT_ROLES,exact_roles=False,*,_owns_transaction=True,permission=None):
    """Use the same global user → membership → metadata lock order as BE05."""
    _guard(v,*roles,permission=permission,exact=exact_roles)
    with (service_transaction(v.session) if _owns_transaction else nullcontext()):
        identifiers=set(workers)|{v.principal.user_id}
        for table in ('users','site_memberships'):
            for identity in sorted(identifiers,key=lambda x:x.int):
                _lock(v,table,user_id=identity,read=identity not in workers)
        v.session.expire_all()
        actor=v.one('users',user_id=v.principal.user_id)
        member=v.one('site_memberships',user_id=v.principal.user_id)
        current_role = SQL_ROLES.get(member.role)
        if not actor.is_active or not member.is_active or current_role != v.principal.role or not has_role(
                current_role,roles,permission=permission,exact=exact_roles):
            raise HTTPException(403,'Права пользователя изменились; обновите сессию')
        yield


def _revision(row,expected):
    if row.revision!=expected:
        raise HTTPException(409,'REVISION_CONFLICT: данные изменились; обновите форму')


def _audit(v,table,identity,action,after):
    v.repo.add('audit_events',site_id=v.principal.site_id,actor_type='user',actor_user_id=v.principal.user_id,
        entity_type=table,entity_id=identity,action=action,after_snapshot=json.loads(json.dumps(
            dict(after, actor_role=v.principal.role),default=_json_value)))


def _equipment(v,identity,lock=False):
    rows=_lock(v,'equipment',equipment_id=identity) if lock else v.rows('equipment',equipment_id=identity)
    if not rows:
        raise HTTPException(404,'Оборудование не найдено')
    return rows[0]


def equipment_response(row, *, imported_at=None):
    data = {key: getattr(row, key) for key in (
        'equipment_id', 'site_id', 'system_id', 'parent_equipment_id',
        'equipment_type_id', 'asset_code', 'name', 'serial_number',
        'commissioned_on', 'location', 'properties', 'status', 'revision',
    )}
    props = row.properties if isinstance(getattr(row, 'properties', None), dict) else {}
    created_at = props.get('imported_at') or getattr(row, 'created_at', None) or imported_at
    if created_at is not None:
        data['created_at'] = created_at.isoformat() if hasattr(created_at, 'isoformat') else str(created_at)
    return data


def schedule_import_dates(v, rows):
    """Fallback import dates from the source analysis for older provisional cards."""
    needed = set()
    for row in rows:
        props = row.properties if isinstance(getattr(row, 'properties', None), dict) else {}
        if props.get('imported_at'):
            continue
        try:
            needed.add(str(UUID(str(props.get('analysis_id')))))
        except (TypeError, ValueError, AttributeError):
            continue
    if not needed:
        return {}
    result = v.session.execute(text("""SELECT analysis_id, created_at FROM workbook_analysis_runs
        WHERE site_id=:site AND analysis_id=ANY(CAST(:ids AS uuid[]))"""),
        dict(site=v.principal.site_id, ids=list(needed))).mappings().all()
    return {str(row['analysis_id']): row['created_at'].isoformat()
            for row in result if row['created_at'] is not None}


def _schedule_imported_at(row, dates):
    props = row.properties if isinstance(getattr(row, 'properties', None), dict) else {}
    try:
        key = str(UUID(str(props.get('analysis_id'))))
    except (TypeError, ValueError, AttributeError):
        return None
    return dates.get(key)


def save_system(v,command:SystemCreate):
    """Called inside the owner's transaction, including a verified document import."""
    _guard(v,permission="create_system",exact=True)
    v.session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),{'key':f'catalog:{v.principal.site_id}'})
    row=v.repo.add('engineering_systems',site_id=v.principal.site_id,**command.model_dump())
    v.session.flush()
    _audit(v,'engineering_systems',row.system_id,'create',dict(revision=row.revision))
    return dict(id=row.system_id,name=row.name,code=row.code,system_group=row.system_group,revision=row.revision)


def save_equipment(v,data,identity=None,*,_locked=False):
    with (nullcontext() if _locked else _edit(v,roles=('chief_engineer','admin','dispatcher'),exact_roles=True,permission='edit_equipment')):
        # Serializes hierarchy changes and uniqueness checks for this site's catalog.
        v.session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),{'key':f'catalog:{v.principal.site_id}'})
        row=_equipment(v,identity,True) if identity else None
        if row:
            _revision(row,data.expected_revision)
            current={key:getattr(row,key) for key in ('system_id','equipment_type_id','parent_equipment_id','asset_code','name','serial_number','commissioned_on','location','status')}
            current['data_origin']=row.properties.get('data_origin','customer')
            current['properties']=row.properties
            supplied=data.model_dump(exclude={'expected_revision'},exclude_unset=True)
            if supplied.get('properties',{}).get('data_origin') is not None:
                current['data_origin']=supplied['properties']['data_origin']
            if 'data_origin' in supplied and 'properties' not in supplied:
                current['properties']=dict(row.properties,data_origin=supplied['data_origin'])
            try:
                data=EquipmentCreate.model_validate({**current,**supplied})
            except ValidationError:
                raise HTTPException(422,'Проверьте сохранённые параметры оборудования') from None
        system=v.one('engineering_systems',system_id=data.system_id)
        if not system.is_active:
            raise HTTPException(422,'Система выведена из эксплуатации')
        if data.equipment_type_id is not None:
            v.one('equipment_types',equipment_type_id=data.equipment_type_id)
        parent_id=data.parent_equipment_id
        seen={identity} if identity else set()
        while parent_id:
            if parent_id in seen:
                raise HTTPException(422,'Циклическая иерархия оборудования')
            seen.add(parent_id)
            parent=_equipment(v,parent_id)
            if parent.system_id!=data.system_id:
                raise HTTPException(422,'Родительское оборудование должно относиться к той же системе')
            parent_id=parent.parent_equipment_id
        if row and data.system_id!=row.system_id and v.rows('rule_equipment',equipment_id=identity):
            raise HTTPException(409,'Оборудование с регламентами нельзя переносить в другую систему')
        if row and data.status!='active':
            _ensure_equipment_idle(v,identity)
        values=data.model_dump(exclude={'expected_revision','data_origin'})
        values['properties']=dict(data.properties,data_origin=data.data_origin)
        if row:
            if row.properties.get('data_origin')!=data.data_origin and v.rows('rule_equipment',equipment_id=identity):
                raise HTTPException(409,'Происхождение оборудования с регламентами изменить нельзя')
            for key,value in values.items(): setattr(row,key,value)
            row.revision+=1
        else:
            row=v.repo.add('equipment',site_id=v.principal.site_id,**values)
        v.session.flush()
        _audit(v,'equipment',row.equipment_id,'update' if identity else 'create',dict(revision=row.revision,status=row.status))
        from .source_import import enqueue_revision, next_revision
        enqueue_revision(
            v.session, site_id=v.principal.site_id, actor_id=v.principal.user_id,
            scope='maintenance_catalog',
            source_revision=next_revision(v.session, site_id=v.principal.site_id, scope='maintenance_catalog'),
            source_sha256=None, entity_type='equipment', entity_id=row.equipment_id,
            change_type='text_change', payload=dict(name=row.name, status=row.status),
        )
        return equipment_response(row)


def _ensure_equipment_idle(v,equipment_id):
    for link in v.rows('work_order_equipment',equipment_id=equipment_id):
        order=v.one('work_orders',work_order_id=link.work_order_id)
        if order.status not in ('completed','cancelled'):
            raise HTTPException(409,'У оборудования есть незавершённые задания; сначала завершите или отмените их')


def exposed_pattern(rule):
    raw=configured_pattern(rule)
    if raw is None:return None
    try:return CalendarPattern.model_validate_json(json.dumps(raw,default=str)).model_dump(mode="json")
    except ValidationError:return None


def service_configurations(v,equipment_id,*,include_effectivity=False):
    equipment = _equipment(v,equipment_id)
    if include_effectivity:
        binding_model, rule_model = (v.models[name] for name in ('rule_equipment', 'maintenance_rules'))
        bindings = v.session.scalars(select(binding_model).where(
            binding_model.site_id == v.principal.site_id, binding_model.equipment_id == equipment_id,
        ).options(joinedload(binding_model.rule).joinedload(rule_model.edition)))
    else:
        bindings = v.rows('rule_equipment',equipment_id=equipment_id)
    rows=[]
    for binding in bindings:
        rule=binding.rule
        parameters=rule.schedule_parameters
        if parameters.get('superseded_binding') or parameters.get('catalog_publication_id') or parameters.get('archived_from_workbook'):
            continue
        op=rule.operation
        metadata=parameters.get('operation_metadata',{})
        rows.append(dict(binding_id=binding.binding_id,operation_id=op.operation_template_id,
            revision=binding.revision,rule_version=rule.rule_version,code=metadata.get('code',op.code),
            title=metadata.get('title',op.title),instructions=metadata.get('instructions',op.description or op.title),
            maintenance_type=v.one('maintenance_types',maintenance_type_id=op.maintenance_type_id).name,
            pattern=exposed_pattern(rule),basis=parameters.get('calendar_basis',parameters.get('basis')) or 'fixed_calendar',valid_from=binding.valid_from,valid_until=binding.valid_to,
            crew_size=rule.required_people,norm_value=str(rule.norm_hours) if rule.norm_hours is not None else None,norm_unit=parameters.get('norm_unit','unconfirmed'),
            duration_minutes=parameters.get('planning_duration_minutes'),allowed_lead_days=parameters.get('allowed_lead_days',0),
            qualification_ids=[r.skill_id for r in v.rows('rule_required_skills',maintenance_rule_id=rule.maintenance_rule_id)],
            checklist=[dict(source_item_key=parameters.get('checklist_metadata',{}).get(str(r.checklist_template_id),{}).get('source_item_key'),source_refs=parameters.get('checklist_metadata',{}).get(str(r.checklist_template_id),{}).get('source_refs',[]),text=r.prompt,answer_kind={'checkbox':'boolean','number':'number','text':'text','photo':'boolean'}[r.input_kind],
                unit=r.unit_code,required=r.is_required,
                visual_verifiability=parameters.get('checklist_metadata',{}).get(str(r.checklist_template_id),{}).get('visual_verifiability','not_verifiable'),
                 photo_required=parameters.get('checklist_metadata',{}).get(str(r.checklist_template_id),{}).get('photo_required',r.input_kind=='photo'),
                 **photo_policy_field(parameters.get('checklist_metadata',{}).get(str(r.checklist_template_id),{})))
                for r in checklist_for_rule(v,op.operation_template_id,parameters)],
             enabled=rule.publication_status=='published',source_text=rule.source_text,methodology_ref=parameters.get('methodology_ref'),measurement_requirements=parameters.get('measurement_requirements',[]),required_acts=parameters.get('required_acts',[])))
        if "executions_per_day" in parameters:
            rows[-1]["executions_per_day"]=parameters["executions_per_day"]
        if include_effectivity:
            edition = rule.edition
            ends = [day for day in (binding.valid_to, rule.active_until, edition.effective_to) if day is not None]
            rows[-1].update(publication_status=rule.publication_status, edition_approved=edition.is_approved,
                            operation_available=op.is_active and equipment.status != 'retired',
                            effective_from=max(binding.valid_from, rule.active_from, edition.effective_from),
                            effective_until=min(ends, default=None))
    return rows


def _retained_photo_policies(v, old_rule, incoming):
    if old_rule is None or all('photo_policy' in item.model_fields_set for item in incoming):
        return {}
    params = old_rule.schedule_parameters
    metadata = params.get('checklist_metadata', {})
    if not any(row.get('photo_policy') is not None for row in metadata.values()):
        return {}

    def key(source, prompt, kind, unit):
        return ('source', source) if source else ('checklist', prompt, kind, unit)

    previous = defaultdict(list)
    for item in checklist_for_rule(v, old_rule.operation_template_id, params):
        meta = metadata.get(str(item.checklist_template_id), {})
        kind = {'checkbox': 'boolean', 'number': 'number', 'text': 'text', 'photo': 'boolean'}[item.input_kind]
        previous[key(meta.get('source_item_key'), item.prompt, kind, item.unit_code)].append(meta.get('photo_policy'))
    next_items = defaultdict(list)
    for index, item in enumerate(incoming, 1):
        next_items[key(item.source_item_key, item.text, item.answer_kind, item.unit)].append((index, item))

    retained = {}
    for identity, policies in previous.items():
        if not any(policy is not None for policy in policies):
            continue
        matches = next_items.get(identity, [])
        if matches and all('photo_policy' in item.model_fields_set for _, item in matches):
            continue
        if len(matches) != 1 or len(policies) != 1:
            raise HTTPException(409, 'Нельзя однозначно перенести фотополитику. Укажите её явно для изменённого чек-листа.')
        retained[matches[0][0]] = policies[0]
    return retained


def save_service(v,equipment_id,data,binding_id=None,*,_locked=False):
    if not has_role(v.principal.role,("chief_engineer","admin"),exact=True,permission='edit_service'):
        raise HTTPException(403,"Регламент изменяет главный инженер")
    if data.enabled and not permits(v.principal.role,'approve_service'):
        raise HTTPException(403,"Публикация требует отдельного согласования")
    with (nullcontext() if _locked else _edit(v,roles=("chief_engineer","admin"),exact_roles=True,permission='edit_service')):
        v.session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),{'key':f'catalog:{v.principal.site_id}'})
        eq=_equipment(v,equipment_id,True)
        if data.enabled and data.pattern.frequency=="yearly_count" and data.pattern.annual_policy=="from_anchor" and (not eq.commissioned_on or data.pattern.anchor_date!=eq.commissioned_on):
            raise HTTPException(422,"Для отсчёта от ввода нужна подтверждённая дата ввода, совпадающая с опорной датой")
        old=None
        if binding_id:
            old=v.one('rule_equipment',binding_id=binding_id,equipment_id=equipment_id)
            _lock(v,'rule_equipment',binding_id=binding_id)
            if (permission_profile() == 'mvp' and not permits(v.principal.role,'approve_service')
                    and old.rule.publication_status == 'published'):
                raise HTTPException(403,'Утверждённый регламент изменяется только отдельным согласованием')
            if old.rule.schedule_parameters.get('catalog_publication_id'):
                raise HTTPException(409,'Утверждённая версия каталога неизменяема; подготовьте новый план')
            if old.rule.schedule_parameters.get('superseded_binding'):
                raise HTTPException(409,'Эта редакция уже заменена. Откройте актуальную настройку обслуживания.')
            if "executions_per_day" in old.rule.schedule_parameters and "executions_per_day" not in data.model_fields_set:
                raise HTTPException(409,'Укажите кратность выполнения явно при изменении этой редакции.')
            if data.expected_revision is None:
                raise HTTPException(422,'Для изменения нужна ревизия настройки')
            _revision(old,data.expected_revision)
            # Version changes never silently invalidate already generated work.
            for entry in v.rows('schedule_entries',binding_id=binding_id):
                if entry.regulatory_deadline_on>=data.valid_from and any(o.status!='cancelled' for o in v.rows('work_orders',schedule_entry_id=entry.schedule_entry_id)):
                    raise HTTPException(409,'С этой даты уже есть задания. Выберите более позднюю дату или отмените будущие задания')
            op=old.rule.operation
            if data.operation_id is not None and data.operation_id!=op.operation_template_id:
                raise HTTPException(422,'Нельзя подменить операцию существующей настройки')
            if data.code!=op.code:
                raise HTTPException(422,'Код операции постоянен. Для другого кода создайте отдельное обслуживание')
            _lock(v,'operation_templates',operation_template_id=op.operation_template_id)
            version=max(r.rule_version for r in v.rows('maintenance_rules',operation_template_id=op.operation_template_id))+1
        else:
            typ=next((t for t in v.rows('maintenance_types') if t.name==data.maintenance_type),None)
            if not typ: raise HTTPException(422,'Не задан вид обслуживания')
            if data.operation_id:
                op=v.one('operation_templates',operation_template_id=data.operation_id)
                _lock(v,'operation_templates',operation_template_id=data.operation_id)
                if any(r.schedule_parameters.get('catalog_publication_id') for r in v.rows('maintenance_rules',operation_template_id=op.operation_template_id)):
                    raise HTTPException(409,'Конечная процедура каталога не преобразуется в периодический регламент; подготовьте отдельный источник и план')
                if op.system_id!=eq.system_id or not op.is_active or data.code!=op.code:
                    raise HTTPException(422,'Выберите активную операцию той же инженерной системы и сохраните её код')
                version=max((r.rule_version for r in v.rows('maintenance_rules',operation_template_id=op.operation_template_id)),default=0)+1
            else:
                op=v.repo.add('operation_templates',site_id=eq.site_id,system_id=eq.system_id,code=data.code,
                    title=data.title,description=data.instructions,maintenance_type_id=typ.maintenance_type_id)
                version=1
        if data.enabled and (old is not None or data.operation_id is not None):
            binding_model, rule_model = (v.models[name] for name in ('rule_equipment', 'maintenance_rules'))
            siblings = v.session.scalars(select(binding_model).join(binding_model.rule).where(
                binding_model.site_id==eq.site_id, binding_model.equipment_id==eq.equipment_id,
                rule_model.operation_template_id==op.operation_template_id, rule_model.publication_status=='published',
            ).options(joinedload(binding_model.rule).joinedload(rule_model.edition)))
            for binding in siblings:
                if old is not None and binding.binding_id==old.binding_id:
                    continue
                rule,edition=binding.rule,binding.rule.edition
                if not edition.is_approved or (data.executions_per_day==1 and not legacy_slot_issue(rule)):
                    continue
                starts=max(binding.valid_from,rule.active_from,edition.effective_from)
                ends=min((bound for bound in (binding.valid_to,rule.active_until,edition.effective_to) if bound is not None),
                         default=date.max)
                if max(starts,data.valid_from)<=min(ends,data.valid_until or date.max):
                    raise HTTPException(409,'Редакции одной операции на оборудовании пересекаются. Измените действующую привязку или выберите непересекающиеся сроки.')
        if old and 'checklist_ids' not in old.rule.schedule_parameters:
            checks={}
            for check in v.rows('checklist_templates',operation_template_id=op.operation_template_id):
                if check.item_code not in checks or checks[check.item_code].template_version<check.template_version:
                    checks[check.item_code]=check
            old.rule.schedule_parameters=dict(old.rule.schedule_parameters,checklist_ids=[str(c.checklist_template_id) for c in checks.values()])
        if v.one('maintenance_types',maintenance_type_id=op.maintenance_type_id).name!=data.maintenance_type:
            raise HTTPException(422,'Для изменения вида ТО создайте отдельную операцию')
        retained_policies = _retained_photo_policies(v, old.rule if old else None, data.checklist)
        for skill in data.qualification_ids: v.one('skills',skill_id=skill)
        document=v.repo.add('regulation_documents',site_id=eq.site_id,title=data.title,
            source_kind='demo' if eq.properties.get('data_origin')=='synthetic_demo' else 'internal')
        edition=v.repo.add('regulation_editions',site_id=eq.site_id,regulation_document_id=document.regulation_document_id,
            edition_code=f'v{version}',effective_from=data.valid_from,effective_to=data.valid_until,is_approved=data.enabled,approved_by=v.principal.user_id if data.enabled else None)
        checks=[];check_metadata={}
        for index,item in enumerate(data.checklist,1):
            check=v.repo.add('checklist_templates',site_id=eq.site_id,operation_template_id=op.operation_template_id,
                item_code=f'web-{index}',template_version=version,prompt=item.text,input_kind={'boolean':'checkbox','number':'number','text':'text'}[item.answer_kind],
                unit_code=item.unit,is_required=item.required,position=index)
            checks.append(str(check.checklist_template_id))
            check_metadata[str(check.checklist_template_id)]=dict(visual_verifiability=item.visual_verifiability,photo_required=item.photo_required,source_item_key=item.source_item_key,source_refs=item.source_refs)
            policy = item.photo_policy.model_dump() if item.photo_policy is not None else retained_policies.get(index)
            if policy is not None:
                check_metadata[str(check.checklist_template_id)]['photo_policy'] = policy
        parameters=dict(methodology_ref=data.methodology_ref,measurement_requirements=[json.loads(r.model_dump_json()) for r in data.measurement_requirements],required_acts=data.required_acts,calendar_pattern=json.loads(data.pattern.model_dump_json()),norm_unit=data.norm_unit,
            calendar_basis=data.basis,
            planning_duration_minutes=data.duration_minutes,duration_basis='configured:explicit-duration',
            allowed_lead_days=data.allowed_lead_days,checklist_ids=checks,checklist_metadata=check_metadata,
            operation_metadata=dict(code=data.code,title=data.title,instructions=data.instructions))
        frequency=data.pattern.frequency
        if data.executions_per_day>1:parameters['executions_per_day']=data.executions_per_day
        rule=v.repo.add('maintenance_rules',site_id=eq.site_id,system_id=eq.system_id,operation_template_id=op.operation_template_id,
            regulation_edition_id=edition.regulation_edition_id,supersedes_rule_id=old.maintenance_rule_id if old else None,rule_version=version,
            period_unit=frequency if frequency in ('day','month','quarter','year') else 'year' if frequency in ('dates','yearly_count') else 'day',
            period_count=data.pattern.interval,occurrences_per_period=data.pattern.count_per_year or data.executions_per_day,scheduling_mode='calendar_window',
            source_text=pattern_description(data.pattern)+(f'; выполнений за выбранный день: {data.executions_per_day}' if data.executions_per_day>1 else ''),
            source_ref=f'configured:{document.regulation_document_id}',schedule_parameters=parameters,
            required_people=data.crew_size,norm_hours=data.norm_value,norm_hours_basis='total_person_hours' if data.norm_unit=='person_hour' else 'per_person',
            active_from=data.valid_from,active_until=data.valid_until,publication_status='published' if data.enabled else 'draft',
            data_origin=eq.properties.get('data_origin','customer'))
        for skill in data.qualification_ids:
            v.repo.add('rule_required_skills',site_id=eq.site_id,maintenance_rule_id=rule.maintenance_rule_id,
                skill_id=skill,minimum_holders=data.crew_size)
        new=v.repo.add('rule_equipment',site_id=eq.site_id,system_id=eq.system_id,maintenance_rule_id=rule.maintenance_rule_id,
            equipment_id=eq.equipment_id,valid_from=data.valid_from,valid_to=data.valid_until)
        if old:
            if data.valid_from<=old.valid_from:
                old.rule.publication_status='archived'
            else:
                end=data.valid_from-timedelta(days=1)
                old.valid_to=min(old.valid_to,end) if old.valid_to is not None else end
            old.revision+=1
            old.rule.schedule_parameters=dict(old.rule.schedule_parameters,superseded_binding=str(new.binding_id))
        eq.revision+=1
        v.session.flush()
        _audit(v,'rule_equipment',new.binding_id,'configure',dict(equipment_id=equipment_id,version=version,previous_binding_id=binding_id))
        from .source_import import enqueue_revision, next_revision
        enqueue_revision(
            v.session, site_id=v.principal.site_id, actor_id=v.principal.user_id,
            scope='maintenance_catalog',
            source_revision=next_revision(v.session, site_id=v.principal.site_id, scope='maintenance_catalog'),
            source_sha256=None, entity_type='rule_equipment', entity_id=new.binding_id,
            change_type='text_change',
            payload=dict(title=data.title, instructions=data.instructions, code=data.code),
        )
        return next(r for r in service_configurations(v,equipment_id) if r['binding_id']==new.binding_id)


def register_routes(app,views,db):
    @app.post(PREFIX+'/management/calendar-pattern/preview')
    def pattern_preview(command:PatternPreview,v=Depends(views)):
        _guard(v,'director','admin','dispatcher','engineer')
        try:
            pairs=occurrence_pairs(command.pattern,date(command.year,command.month,1),date(command.year,command.month,monthrange(command.year,command.month)[1]))
            days=[day for _,day in pairs]
        except ValueError as exc:
            raise HTTPException(422,str(exc)) from None
        return dict(dates=days,occurrences=[dict(source_date=source,date=day) for source,day in pairs],explanation=pattern_description(command.pattern),timezone=v.principal.timezone)

    @app.get(PREFIX+'/management/catalog')
    def catalog(v=Depends(views)):
        _guard(v,'director','admin','dispatcher','engineer')
        from .planning import legacy_source_query
        types={r.maintenance_type_id:r.name for r in v.rows('maintenance_types')}
        operations=v.session.scalars(legacy_source_query(v,'operation_templates')).all()
        return dict(systems=[dict(id=r.system_id,code=r.code,name=r.name,system_group=r.system_group,revision=r.revision) for r in v.rows('engineering_systems') if r.is_active],
            equipment_types=[dict(id=r.equipment_type_id,code=r.code,name=r.name) for r in v.rows('equipment_types')],
            operations=[dict(id=r.operation_template_id,system_id=r.system_id,code=r.code,title=r.title,instructions=r.description or r.title,
                maintenance_type=types[r.maintenance_type_id]) for r in operations if r.is_active],
            skills=[dict(id=r.skill_id,code=r.code,name=r.name,validity_required=r.validity_required) for r in v.rows('skills')])

    @app.post(PREFIX+'/management/systems',status_code=201)
    def system_create(command:SystemCreate,v=Depends(views)):
        with _edit(v,permission="create_system"):
            return save_system(v,command)

    @app.post(PREFIX+'/management/equipment-types',status_code=201)
    def type_create(command:NamedReference,v=Depends(views)):
        with _edit(v,roles=SITE_ACCESS_MANAGERS,permission='site_access'):
            row=v.repo.add('equipment_types',**command.model_dump())
            return dict(id=row.equipment_type_id,name=row.name,code=row.code)

    @app.get(PREFIX+'/equipment')
    def equipment_list(limit:int=100,offset:int=0,status:str|None=None,v=Depends(views)):
        if not 1<=limit<=100 or offset<0: raise HTTPException(422,'Некорректная пагинация')
        Equipment=v.models['equipment']
        filters=[Equipment.site_id==v.principal.site_id]
        if v.principal.role=='executor':
            visible=v.visible_equipment_ids()
            filters.append(Equipment.equipment_id.in_(visible))
        if status is not None:
            filters.append(Equipment.status==status)
        total=v.session.scalar(select(func.count()).select_from(Equipment).where(*filters))
        page_rows=v.session.scalars(select(Equipment).where(*filters).order_by(
            Equipment.asset_code,Equipment.equipment_id).limit(limit).offset(offset)).all()
        dates = schedule_import_dates(v, page_rows)
        return dict(items=[equipment_response(r, imported_at=_schedule_imported_at(r, dates)) for r in page_rows],
                    total=total, limit=limit, offset=offset)

    @app.get(PREFIX+'/equipment/{equipment_id}')
    def equipment_get(equipment_id:UUID,v=Depends(views)):
        if v.principal.role=='executor' and equipment_id not in v.visible_equipment_ids(): raise HTTPException(404,'Оборудование не найдено')
        row = _equipment(v, equipment_id)
        dates = schedule_import_dates(v, [row])
        return equipment_response(row, imported_at=_schedule_imported_at(row, dates))

    @app.post(PREFIX+'/equipment',status_code=201)
    def equipment_create(command:EquipmentCreate,v=Depends(views)):
        return save_equipment(v,command)

    @app.patch(PREFIX+'/equipment/{equipment_id}')
    def equipment_update(equipment_id:UUID,command:EquipmentEdit,v=Depends(views)):
        return save_equipment(v,command,equipment_id)

    @app.delete(PREFIX+'/equipment/{equipment_id}',status_code=204)
    def equipment_retire(equipment_id:UUID,expected_revision:int,v=Depends(views)):
        with _edit(v):
            row=_equipment(v,equipment_id,True)
            _revision(row,expected_revision)
            _ensure_equipment_idle(v,equipment_id)
            row.status='retired';row.revision+=1
            _audit(v,'equipment',equipment_id,'retire',dict(revision=row.revision))

    @app.get(PREFIX+'/equipment/{equipment_id}/service-configurations')
    def configs(equipment_id:UUID,include_effectivity:bool=False,v=Depends(views)):
        _guard(v,'director','admin','dispatcher','engineer','executor')
        if v.principal.role=='executor' and equipment_id not in v.visible_equipment_ids():raise HTTPException(404,'Оборудование не найдено')
        return service_configurations(v,equipment_id,include_effectivity=include_effectivity)

    @app.post(PREFIX+'/equipment/{equipment_id}/service-configurations',status_code=201)
    def config_create(equipment_id:UUID,command:ServiceConfiguration,v=Depends(views)):
        return save_service(v,equipment_id,command)

    @app.put(PREFIX+'/equipment/{equipment_id}/service-configurations/{binding_id}')
    def config_update(equipment_id:UUID,binding_id:UUID,command:ServiceConfiguration,v=Depends(views)):
        return save_service(v,equipment_id,command,binding_id)

    register_workforce_routes(app,views,db)


def worker_intervals(v,member,start,end):
    tz=v.principal.timezone
    intervals=[dict(start_at=r.starts_at,end_at=r.ends_at,status=r.status) for r in v.rows('availability_slots',user_id=member.user_id) if r.is_active]
    diagnostics=[]
    for rule in v.rows('employee_shift_rules',user_id=member.user_id):
        rows,issues=expand_shift(rule,start,end,tz)
        intervals.extend(rows);diagnostics.extend(issues)
    return employment_availability(intervals,member.employed_from,member.employed_until,tz),diagnostics


def _validate_bookings(v,user_ids):
    """Editing availability/role cannot silently invalidate an existing reservation."""
    from app.assignment.selection import _merge,_subtract
    now=datetime.now(timezone.utc)
    for user_id in user_ids:
        member=v.one('site_memberships',user_id=user_id)
        for row in v.rows('work_assignments',user_id=user_id):
            order=v.one('work_orders',work_order_id=row.work_order_id)
            if row.status in ('cancelled','declined','finished') or order.status in ('completed','cancelled'):
                continue
            if not member.is_active or SQL_ROLES.get(member.role)!='executor':
                raise HTTPException(409,'У работника есть активные назначения; сначала измените их состав')
            if not row.start_at or not row.end_at:
                raise HTTPException(409,'У работника есть назначение без точного времени; сначала уточните его')
            if row.end_at<=now: continue
            tz=ZoneInfo(v.principal.timezone)
            intervals,_=worker_intervals(v,member,row.start_at.astimezone(tz).date(),row.end_at.astimezone(tz).date())
            available=_merge([(r['start_at'].astimezone(timezone.utc),r['end_at'].astimezone(timezone.utc)) for r in intervals if r['status']=='available'])
            free=_subtract(available,[(r['start_at'].astimezone(timezone.utc),r['end_at'].astimezone(timezone.utc)) for r in intervals if r['status']=='unavailable'])
            if not any(a<=row.start_at.astimezone(timezone.utc) and row.end_at.astimezone(timezone.utc)<=b for a,b in free):
                raise HTTPException(409,'Изменение пересекает подтверждённое назначение; сначала переназначьте работу')
            required=order.operation_snapshot.get('qualification_ids',[])
            facts={str(r.skill_id):r for r in v.rows('user_skills',user_id=user_id)}
            for identity in required:
                fact=facts.get(str(identity))
                skill=v.one('skills',skill_id=UUID(str(identity)))
                if not fact or not fact.verified_at or fact.verified_at>now or (skill.validity_required and not fact.valid_until) or (fact.valid_until and fact.valid_until<(row.end_at-timedelta(microseconds=1)).astimezone(tz).date()):
                    raise HTTPException(409,'Изменение допуска затрагивает подтверждённую работу; сначала переназначьте её')


def _sync_training_worker(v,site_id,user_id,role,active):
    """Keep the explicit school worker allowlist in step with staff access."""
    is_training=v.session.scalar(text("SELECT is_training FROM sites WHERE site_id=:site"),
                                 dict(site=site_id))
    if not is_training:
        return
    if active and SQL_ROLES.get(role,role)=='executor':
        exists=v.session.scalar(text("""SELECT 1 FROM training_site_workers
            WHERE site_id=:site AND user_id=:user"""),dict(site=site_id,user=user_id))
        if exists:
            return
        slot=int(v.session.scalar(text("""SELECT COALESCE(max(slot),0)+1 FROM training_site_workers
            WHERE site_id=:site"""),dict(site=site_id)) or 1)
        v.session.execute(text("""INSERT INTO training_site_workers(site_id,slot,user_id)
            VALUES (:site,:slot,:user) ON CONFLICT (user_id) DO NOTHING"""),
            dict(site=site_id,slot=slot,user=user_id))
    else:
        v.session.execute(text("DELETE FROM training_site_workers WHERE site_id=:site AND user_id=:user"),
                          dict(site=site_id,user=user_id))


def workforce_view(v):
    _guard(v,'director','admin','dispatcher','engineer')
    # Read-only projection: batch rows instead of one query per employee.
    members=v.prefetch('site_memberships','user_id')
    manages_access=has_role(v.principal.role,SITE_ACCESS_MANAGERS,exact=True,permission='site_access')
    pending=v.rows('employment_applications',status='pending') if manages_access else []
    user_ids={m.user_id for m in members}|{a.user_id for a in pending}
    users=v.models['users']
    records=v.session.scalars(select(users).where(users.user_id.in_(user_ids))).all()
    v._task_rows[('users','user_id')]={r.user_id:[r] for r in records}
    for table,key in (('user_skills','user_id'),('employee_shift_rules','user_id'),('availability_slots','user_id'),('crew_members','crew_id')):v.prefetch(table,key)
    v.prefetch('crews');v.prefetch('skills')
    training_slots=dict(v.session.execute(text("""SELECT user_id,slot FROM training_site_workers
        WHERE site_id=:site"""),dict(site=v.principal.site_id)).all())
    staff=[]
    for member in v.rows('site_memberships'):
        user=v.one('users',user_id=member.user_id)
        staff.append(dict(user_id=user.user_id,full_name=user.full_name,email=user.email,
            role=SQL_ROLES.get(member.role,member.role),is_active=member.is_active and user.is_active,
            membership_is_active=member.is_active,account_is_active=user.is_active,revision=member.revision,
            membership_revision=member.revision,account_revision=getattr(user,'revision',1),
            training_slot=training_slots.get(user.user_id),
            employed_from=member.employed_from,employed_until=member.employed_until,
            qualifications=[dict(skill_id=r.skill_id,verified_at=r.verified_at,valid_until=r.valid_until,revision=r.revision) for r in v.rows('user_skills',user_id=user.user_id)],
            shifts=[dict(shift_rule_id=r.shift_rule_id,label=r.label,pattern=r.calendar_pattern,valid_from=r.valid_from,
                valid_until=r.valid_until,starts_local=r.starts_local,ends_local=r.ends_local,status=r.status,is_active=r.is_active,revision=r.revision)
                for r in v.rows('employee_shift_rules',user_id=user.user_id)],
            exceptions=[dict(id=r.availability_id,start_at=r.starts_at,end_at=r.ends_at,status=r.status,reason=r.reason,revision=r.revision)
                for r in v.rows('availability_slots',user_id=user.user_id) if r.is_active]))
    applications=[]
    for row in pending:
        user=v.one('users',user_id=row.user_id)
        applications.append(dict(application_id=row.application_id,user_id=row.user_id,full_name=user.full_name,email=user.email,revision=row.revision))
    return dict(capabilities=dict(edit_workforce=has_role(v.principal.role,OPERATIONAL_EDIT_ROLES),
                                  manage_access=manages_access),
        staff=sorted(staff,key=lambda r:(r['full_name'],str(r['user_id']))),applications=applications,
        crews=[dict(id=r.crew_id,name=r.name,is_active=r.is_active,revision=r.revision,
            members=[dict(user_id=m.user_id,valid_from=m.valid_from,valid_to=m.valid_to) for m in v.rows('crew_members',crew_id=r.crew_id)]) for r in v.rows('crews')],
        skills=[dict(id=r.skill_id,code=r.code,name=r.name,validity_required=r.validity_required) for r in v.rows('skills')],timezone=v.principal.timezone)


def register_workforce_routes(app,views,db):
    @app.post('/api/v1/auth/register',status_code=201)
    def register(command:Registration,request:Request,session=Depends(db)):
        origin=request.headers.get('origin')
        if origin and origin.rstrip('/')!=str(request.base_url).rstrip('/'):
            raise HTTPException(403,'Недопустимый origin')
        site=session.execute(text('SELECT j.site_id FROM site_join_codes j JOIN sites s USING(site_id) WHERE j.code=:code AND s.is_active'),{'code':command.company_code}).scalar()
        if site is None: raise HTTPException(422,'Неверный код компании')
        identity=uuid4()
        with service_transaction(session):
            session.execute(text('INSERT INTO users(user_id,full_name,email,password_hash) VALUES (:id,:name,:email,:password)'),
                dict(id=identity,name=command.full_name,email=command.email.lower(),password=hash_password(command.password)))
            session.execute(text('INSERT INTO employment_applications(site_id,user_id) VALUES (:site,:user)'),dict(site=site,user=identity))
        return dict(status='pending',message='Учётная запись создана. Главный инженер или администратор выдаст роль и доступ к объекту.')

    @app.get(PREFIX+'/users/me')
    def me(v=Depends(views)):
        return v.principal.profile()

    def own_user_for_update(v):
        cls=v.models['users']
        return v.session.scalar(select(cls).where(cls.user_id==v.principal.user_id).with_for_update())

    @app.patch(PREFIX+'/users/me/email')
    def update_email(command:AccountEmailUpdate,v=Depends(views)):
        user=own_user_for_update(v)
        if not user or not verify_password(command.current_password,user.password_hash):
            raise HTTPException(400,'Неверный текущий пароль')
        user.email=command.email.lower();user.revision+=1
        try: v.session.commit()
        except IntegrityError:
            v.session.rollback()
            raise HTTPException(409,'Этот email уже зарегистрирован')
        return dict(v.principal.profile(),email=user.email)

    @app.post(PREFIX+'/users/me/password')
    def update_password(command:AccountPasswordUpdate,request:Request,v=Depends(views)):
        user=own_user_for_update(v)
        if not user or not verify_password(command.current_password,user.password_hash):
            raise HTTPException(400,'Неверный текущий пароль')
        user.password_hash=hash_password(command.new_password);user.revision+=1
        v.session.execute(text('DELETE FROM fixrate_sessions WHERE user_id=:user AND token_hash<>:token'),
            dict(user=v.principal.user_id,token=digest(request.cookies.get(COOKIE,''))))
        v.session.commit()
        return {'updated':True}

    @app.get(PREFIX+'/users')
    def users(v=Depends(views)):
        _guard(v,*SITE_ACCESS_MANAGERS,permission='site_access')
        return workforce_view(v)['staff']

    @app.get(PREFIX+'/users/roles')
    def roles(v=Depends(views)):
        return [dict(role=role,label=label) for role,label in [('director','Руководитель: просмотр и SLA'),('chief_engineer','Главный инженер: регламенты, назначения, приёмка и доступы'),('admin','Администратор: сотрудники, роли, справочники'),
            ('dispatcher','Диспетчер: обслуживание, смены, предложения и подтверждение назначений'),
            ('engineer','Инженер: прогнозы и приёмка'),('executor','Исполнитель: только назначенные работы')]]

    @app.get(PREFIX+'/users/{user_id}/roles')
    def user_roles(user_id:UUID,v=Depends(views)):
        if user_id!=v.principal.user_id: _guard(v,*SITE_ACCESS_MANAGERS,permission='site_access')
        row=v.one('site_memberships',user_id=user_id)
        return [dict(site_id=row.site_id,user_id=user_id,role=SQL_ROLES.get(row.role),is_active=row.is_active)]

    @app.get(PREFIX+'/management/workforce')
    def workforce(v=Depends(views)):
        return workforce_view(v)

    @app.get(PREFIX+'/management/enrollment')
    def enrollment(v=Depends(views)):
        _guard(v,*SITE_ACCESS_MANAGERS,permission='site_access')
        rows=v.rows('site_join_codes')
        return dict(code=rows[0].code if rows else None)

    @app.post(PREFIX+'/management/enrollment')
    def enrollment_create(v=Depends(views)):
        from sqlalchemy.dialects.postgresql import insert
        with _edit(v,roles=SITE_ACCESS_MANAGERS,permission='site_access'):
            table=v.models['site_join_codes'].__table__
            v.session.execute(insert(table).values(site_id=v.principal.site_id).on_conflict_do_nothing())
            return dict(code=v.one('site_join_codes').code)

    @app.post(PREFIX+'/management/applications/{application_id}/decision')
    def application_decision(application_id:UUID,command:ApplicationDecision,v=Depends(views)):
        row=v.one('employment_applications',application_id=application_id)
        with _edit(v,{row.user_id},roles=SITE_ACCESS_MANAGERS,permission='site_access'):
            row=_lock(v,'employment_applications',application_id=application_id)[0]
            _revision(row,command.expected_revision)
            if row.status!='pending': raise HTTPException(409,'Заявка уже рассмотрена')
            if command.decision=='accepted':
                if v.rows('site_memberships',user_id=row.user_id): raise HTTPException(409,'Сотрудник уже добавлен')
                if not role_is_enabled(command.role):
                    raise HTTPException(403,'Роль отключена серверным профилем')
                v.repo.add('site_memberships',site_id=row.site_id,user_id=row.user_id,role=command.role,is_active=command.is_active,
                    employed_from=command.employed_from,employed_until=command.employed_until)
                v.session.flush()
                account_active=bool(v.session.scalar(text("SELECT is_active FROM users WHERE user_id=:user"),
                    dict(user=row.user_id)))
                _sync_training_worker(v,row.site_id,row.user_id,command.role,command.is_active and account_active)
            row.status=command.decision;row.revision+=1;row.decided_at=datetime.now(timezone.utc);row.decided_by=v.principal.user_id
            _audit(v,'employment_applications',application_id,'decide',dict(status=row.status,role=command.role if command.decision=='accepted' else None))
            return dict(status=row.status)

    @app.put(PREFIX+'/management/staff/{user_id}')
    def staff_edit(user_id:UUID,command:EmploymentEdit,v=Depends(views)):
        with _edit(v,{user_id},roles=SITE_ACCESS_MANAGERS,permission='site_access'):
            row=v.one('site_memberships',user_id=user_id)
            _revision(row,command.expected_revision)
            if not role_is_enabled(command.role):
                raise HTTPException(403,'Роль отключена серверным профилем')
            enabled_managers = tuple(role for role in SITE_ACCESS_MANAGERS
                if role_is_enabled(role))
            if row.is_active and SQL_ROLES.get(row.role) in enabled_managers and (command.role not in enabled_managers or not command.is_active):
                # Serialize revocations even when two managers change different memberships.
                v.session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                    {"key":f"site-access:{v.principal.site_id}"})
                members, users = v.models['site_memberships'], v.models['users']
                other_manager = select(members.user_id).join(users, users.user_id == members.user_id).where(
                    members.site_id == v.principal.site_id, members.user_id != user_id,
                    members.role.in_(enabled_managers), members.is_active, users.is_active,
                ).exists()
                if not v.session.scalar(select(other_manager)):
                    raise HTTPException(409,'На объекте должен остаться главный инженер или администратор с доступом')
            changes=command.model_dump(exclude={'expected_revision'},exclude_unset=True)
            try:
                # Validate the effective period, including preserved fields.
                # A role-only edit must not erase employment metadata.
                EmploymentEdit.model_validate({**command.model_dump(exclude={'employed_from','employed_until'}),
                    'employed_from':changes.get('employed_from',row.employed_from),
                    'employed_until':changes.get('employed_until',row.employed_until)})
            except ValidationError:
                raise HTTPException(422,'Дата окончания трудоустройства не может быть раньше даты начала') from None
            for key,value in changes.items():setattr(row,key,value)
            row.revision+=1;v.session.flush();_validate_bookings(v,{user_id})
            account_active=bool(v.session.scalar(text("SELECT is_active FROM users WHERE user_id=:user"),
                dict(user=user_id)))
            _sync_training_worker(v,v.principal.site_id,user_id,row.role,row.is_active and account_active)
            if not row.is_active:
                v.session.execute(text("""DELETE FROM fixrate_sessions
                    WHERE user_id=:user AND site_id=:site"""),
                    dict(user=user_id,site=v.principal.site_id))
            _audit(v,'site_memberships',user_id,'update',dict(role=row.role,is_active=row.is_active,revision=row.revision))
            return dict(revision=row.revision)

    @app.post(PREFIX+'/management/staff',status_code=201)
    def staff_create(command:StaffCreate,v=Depends(views)):
        if not role_is_enabled(command.role):
            raise HTTPException(403,'Роль отключена серверным профилем')
        with _edit(v,roles=SITE_ACCESS_MANAGERS,permission='site_access'):
            site=v.principal.site_id
            email=command.email.lower()
            if v.session.scalar(text("SELECT 1 FROM users WHERE lower(email)=:email"),dict(email=email)):
                raise HTTPException(409,'Этот email уже зарегистрирован')
            identity=uuid4()
            try:
                v.session.execute(text("""INSERT INTO users(user_id,full_name,email,password_hash,is_active)
                    VALUES (:id,:name,:email,:password,:active)"""),
                    dict(id=identity,name=command.full_name,email=email,
                         password=hash_password(command.password),active=command.is_active))
                v.session.flush()
                v.session.execute(text("""INSERT INTO site_memberships
                    (site_id,user_id,role,is_active,employed_from,employed_until)
                    VALUES (:site,:id,:role,:active,:from_date,:until_date)"""),
                    dict(site=site,id=identity,role=command.role,active=command.is_active,
                         from_date=command.employed_from,until_date=command.employed_until))
                v.session.flush()
            except IntegrityError:
                raise HTTPException(409,'Этот email уже зарегистрирован') from None
            _sync_training_worker(v,site,identity,command.role,command.is_active)
            member=v.one('site_memberships',user_id=identity)
            _audit(v,'site_memberships',identity,'create',dict(role=command.role,is_active=command.is_active,
                revision=member.revision,full_name=command.full_name,email=email))
            return dict(user_id=identity,revision=member.revision)

    @app.put(PREFIX+'/management/staff/{user_id}/account')
    def staff_account_update(user_id:UUID,command:StaffAccountEdit,v=Depends(views)):
        with _edit(v,{user_id},roles=SITE_ACCESS_MANAGERS,permission='site_access'):
            member=v.one('site_memberships',user_id=user_id)
            user=v.one('users',user_id=user_id)
            _revision(user,command.expected_revision)
            if not command.is_active:
                if user_id==v.principal.user_id:
                    raise HTTPException(409,'Нельзя отключить собственную учётную запись.')
                enabled_managers=tuple(role for role in SITE_ACCESS_MANAGERS
                    if role_is_enabled(role))
                if member.is_active and SQL_ROLES.get(member.role) in enabled_managers:
                    v.session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                        {"key":f"site-access:{v.principal.site_id}"})
                    members,users=v.models['site_memberships'],v.models['users']
                    other_manager=select(members.user_id).join(users,users.user_id==members.user_id).where(
                        members.site_id==v.principal.site_id,members.user_id!=user_id,
                        members.role.in_(enabled_managers),members.is_active,users.is_active,
                    ).exists()
                    if not v.session.scalar(select(other_manager)):
                        raise HTTPException(409,'На объекте должен остаться главный инженер или администратор с доступом')
            try:
                user.full_name=command.full_name
                user.email=command.email.lower()
                user.is_active=command.is_active
                user.revision+=1
                v.session.flush()
            except IntegrityError:
                raise HTTPException(409,'Этот email уже зарегистрирован') from None
            if not command.is_active:
                v.session.execute(text("DELETE FROM fixrate_sessions WHERE user_id=:user"),dict(user=user_id))
            _sync_training_worker(v,v.principal.site_id,user_id,member.role,
                member.is_active and command.is_active)
            _audit(v,'users',user_id,'account_update',dict(full_name=user.full_name,email=user.email,
                is_active=user.is_active,revision=user.revision))
            return dict(revision=user.revision,full_name=user.full_name,email=user.email,is_active=user.is_active)

    @app.post(PREFIX+'/management/staff/{user_id}/credentials')
    def staff_reset_password(user_id:UUID,command:StaffPasswordReset,v=Depends(views)):
        with _edit(v,{user_id},roles=SITE_ACCESS_MANAGERS,permission='site_access'):
            v.one('site_memberships',user_id=user_id)
            if user_id==v.principal.user_id:
                raise HTTPException(409,'Свой пароль измените в профиле.')
            user=v.one('users',user_id=user_id)
            _revision(user,command.expected_revision)
            user.password_hash=hash_password(command.password);user.revision+=1
            v.session.flush()
            v.session.execute(text("DELETE FROM fixrate_sessions WHERE user_id=:user"),dict(user=user_id))
            _audit(v,'users',user_id,'credentials_reset',dict(revision=user.revision))
            return dict(revision=user.revision)

    @app.post(PREFIX+'/management/staff/{user_id}/shifts',status_code=201)
    def shift_create(user_id:UUID,command:ShiftInput,v=Depends(views)):
        with _edit(v,{user_id}):
            member=v.one('site_memberships',user_id=user_id)
            if SQL_ROLES.get(member.role)!='executor': raise HTTPException(422,'Смены назначаются сотруднику с ролью исполнителя')
            values=command.model_dump(exclude={'pattern'});values['calendar_pattern']=json.loads(command.pattern.model_dump_json())
            row=v.repo.add('employee_shift_rules',site_id=v.principal.site_id,user_id=user_id,**values)
            _validate_bookings(v,{user_id})
            _audit(v,'employee_shift_rules',row.shift_rule_id,'create',dict(user_id=user_id,label=row.label))
            return dict(id=row.shift_rule_id,revision=row.revision)

    @app.put(PREFIX+'/management/staff/{user_id}/shifts/{shift_id}')
    def shift_update(user_id:UUID,shift_id:UUID,command:ShiftEdit,v=Depends(views)):
        with _edit(v,{user_id}):
            rows=_lock(v,'employee_shift_rules',user_id=user_id,shift_rule_id=shift_id)
            if not rows: raise HTTPException(404,'Смена не найдена')
            row=rows[0];_revision(row,command.expected_revision)
            for key,value in command.model_dump(exclude={'pattern','expected_revision'}).items(): setattr(row,key,value)
            row.calendar_pattern=json.loads(command.pattern.model_dump_json());row.revision+=1
            v.session.flush();_validate_bookings(v,{user_id})
            _audit(v,'employee_shift_rules',shift_id,'update',dict(revision=row.revision))
            return dict(revision=row.revision)

    @app.post(PREFIX+'/management/staff/{user_id}/availability',status_code=201)
    def availability(user_id:UUID,command:AvailabilityInput,v=Depends(views)):
        from .assignment import local_time
        tz=ZoneInfo(v.principal.timezone)
        start,end=local_time(command.start_local,tz),local_time(command.end_local,tz)
        if end<=start or end-start>timedelta(days=366): raise HTTPException(422,'Нужен положительный интервал до 366 дней')
        with _edit(v,{user_id}):
            v.one('site_memberships',user_id=user_id)
            row=v.repo.add('availability_slots',site_id=v.principal.site_id,user_id=user_id,starts_at=start,ends_at=end,status=command.status,reason=command.reason)
            _validate_bookings(v,{user_id})
            _audit(v,'availability_slots',row.availability_id,'create',dict(status=row.status,user_id=user_id))
            return dict(id=row.availability_id)

    @app.get(PREFIX+'/management/staff/{user_id}/calendar')
    def employee_calendar(user_id:UUID,start:date,end:date,v=Depends(views)):
        if user_id!=v.principal.user_id: _guard(v,'director','admin','dispatcher','engineer')
        if end<start or end-start>timedelta(days=366) or start.year<2000 or end.year>2100: raise HTTPException(422,'Диапазон календаря до 366 дней, 2000–2100 годы')
        intervals,issues=worker_intervals(v,v.one('site_memberships',user_id=user_id),start,end)
        tz=ZoneInfo(v.principal.timezone)
        left=datetime.combine(start,time.min,tz);right=datetime.combine(end+timedelta(days=1),time.min,tz)
        return dict(intervals=[r for r in intervals if r['end_at']>left and r['start_at']<right],diagnostics=issues,timezone=str(tz))

    @app.post(PREFIX+'/management/staff/{user_id}/availability/{availability_id}/cancel')
    def cancel_availability(user_id:UUID,availability_id:UUID,expected_revision:int,v=Depends(views)):
        with _edit(v,{user_id}):
            rows=_lock(v,'availability_slots',user_id=user_id,availability_id=availability_id)
            if not rows: raise HTTPException(404,'Исключение не найдено')
            row=rows[0];_revision(row,expected_revision)
            row.is_active=False;row.revision+=1;v.session.flush();_validate_bookings(v,{user_id})
            _audit(v,'availability_slots',availability_id,'cancel',dict(revision=row.revision))
            return dict(revision=row.revision)

    @app.post(PREFIX+'/management/skills',status_code=201)
    def skill_create(command:SkillInput,v=Depends(views)):
        with _edit(v):
            row=v.repo.add('skills',**command.model_dump())
            return dict(id=row.skill_id,name=row.name)

    @app.put(PREFIX+'/management/staff/{user_id}/qualifications/{skill_id}')
    def qualification(user_id:UUID,skill_id:UUID,command:QualificationInput,v=Depends(views)):
        from .assignment import local_time
        verified=local_time(command.verified_local,ZoneInfo(v.principal.timezone)) if command.verified_local else command.verified_at
        if verified>datetime.now(timezone.utc): raise HTTPException(422,'Дата проверки допуска не может быть в будущем')
        with _edit(v,{user_id}):
            v.one('site_memberships',user_id=user_id)
            skill=v.one('skills',skill_id=skill_id)
            if skill.validity_required and not command.valid_until: raise HTTPException(422,'У допуска требуется срок действия')
            if command.valid_until and command.valid_until<verified.astimezone(ZoneInfo(v.principal.timezone)).date(): raise HTTPException(422,'Допуск истекает раньше проверки')
            rows=v.rows('user_skills',user_id=user_id,skill_id=skill_id)
            if rows:
                if command.expected_revision is None: raise HTTPException(409,'Для изменения допуска нужна его текущая ревизия')
                _revision(rows[0],command.expected_revision)
                rows[0].verified_at=verified;rows[0].valid_until=command.valid_until
                rows[0].revision+=1
            else:
                if command.expected_revision is not None: raise HTTPException(409,'Допуск изменился; перечитайте данные')
                v.repo.add('user_skills',site_id=v.principal.site_id,user_id=user_id,skill_id=skill_id,verified_at=verified,valid_until=command.valid_until)
            v.session.flush();_validate_bookings(v,{user_id})
            _audit(v,'user_skills',user_id,'update',dict(skill_id=skill_id))
            return dict(status='saved')

    @app.post(PREFIX+'/management/staff/{user_id}/qualifications/{skill_id}/revoke')
    def revoke_qualification(user_id:UUID,skill_id:UUID,command:Revision,v=Depends(views)):
        with _edit(v,{user_id}):
            row=v.one('user_skills',user_id=user_id,skill_id=skill_id)
            _revision(row,command.expected_revision)
            previous=dict(verified_at=row.verified_at,valid_until=row.valid_until,revision=row.revision)
            row.verified_at=None;row.valid_until=None;row.revision+=1
            v.session.flush();_validate_bookings(v,{user_id})
            _audit(v,'user_skills',user_id,'revoke',dict(skill_id=skill_id,revision=row.revision,previous=previous))
            return dict(revision=row.revision)

    def crew_save(v,command,crew_id=None):
        existing=v.one('crews',crew_id=crew_id) if crew_id else None
        ids={m.user_id for m in command.members}|{m.user_id for m in v.rows('crew_members',crew_id=crew_id)} if crew_id else {m.user_id for m in command.members}
        with _edit(v,ids):
            if existing:
                row=_lock(v,'crews',crew_id=crew_id)[0];_revision(row,command.expected_revision)
                for assignment in v.rows('work_assignments',crew_id=crew_id):
                    order=v.one('work_orders',work_order_id=assignment.work_order_id)
                    if assignment.status not in ('cancelled','declined','finished') and order.status not in ('completed','cancelled'):
                        member=next((m for m in command.members if m.user_id==assignment.user_id),None)
                        tz=ZoneInfo(v.principal.timezone)
                        if not command.is_active or not member or not assignment.start_at or not assignment.end_at or member.valid_from>assignment.start_at.astimezone(tz).date() or (member.valid_to and member.valid_to<(assignment.end_at-timedelta(microseconds=1)).astimezone(tz).date()):
                            raise HTTPException(409,'Изменение бригады затрагивает подтверждённые назначения')
                row.name=command.name;row.is_active=command.is_active;row.revision+=1
                cls=v.models['crew_members'];v.session.execute(delete(cls).where(cls.site_id==v.principal.site_id,cls.crew_id==crew_id))
            else: row=v.repo.add('crews',site_id=v.principal.site_id,name=command.name,is_active=command.is_active)
            for member in command.members:
                employee=v.one('site_memberships',user_id=member.user_id)
                if not employee.is_active or SQL_ROLES.get(employee.role)!='executor': raise HTTPException(422,'Участник бригады должен быть активным исполнителем')
                v.repo.add('crew_members',site_id=v.principal.site_id,crew_id=row.crew_id,**member.model_dump())
            _audit(v,'crews',row.crew_id,'update' if crew_id else 'create',dict(name=row.name,revision=row.revision,members=[m.model_dump() for m in command.members]))
            return dict(id=row.crew_id,revision=row.revision)

    @app.post(PREFIX+'/management/crews',status_code=201)
    def crew_create(command:CrewInput,v=Depends(views)):
        return crew_save(v,command)

    @app.put(PREFIX+'/management/crews/{crew_id}')
    def crew_update(crew_id:UUID,command:CrewEdit,v=Depends(views)):
        return crew_save(v,command,crew_id)
