"""Explicit analyst workflows; no generated measurements or implicit approvals."""
from __future__ import annotations
from datetime import date,datetime,time,timedelta,timezone
from decimal import Decimal
from typing import Literal
from urllib.parse import quote
from uuid import UUID
from io import BytesIO
from zipfile import ZipFile, ZIP_DEFLATED
from xml.sax.saxutils import escape
import json

from fastapi import Depends, HTTPException, UploadFile, File, Form
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, AwareDatetime, model_validator
from sqlalchemy import select, text, delete, update, or_
from sqlalchemy.dialects.postgresql import insert
from app.db.session import service_transaction
from app.security.sessions import Principal, has_role
from app.security.permissions import permission_profile, permits
from .instruction_rag import ENTITY_TYPE as INSTRUCTION_EVENT

PREFIX='/api/v1/maintenance'

class Strict(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)

class ReadingInput(Strict):
    equipment_id: UUID
    parameter_code: str=Field(min_length=1,max_length=128)
    value: Decimal=Field(allow_inf_nan=False,max_digits=18,decimal_places=6)
    unit: str=Field(min_length=1,max_length=64)
    measured_at: AwareDatetime
    phase: Literal['before','after']

class ExecutionInput(Strict):
    started_at: AwareDatetime | None = None
    performed_at: AwareDatetime | None = None
    person_hours: Decimal | None = Field(default=None,gt=0,le=10000,allow_inf_nan=False)
    @model_validator(mode='after')
    def coherent(self):
        if (self.performed_at and self.started_at and self.performed_at<self.started_at) or (self.performed_at and self.performed_at>datetime.now(timezone.utc)) or (self.started_at and self.started_at>datetime.now(timezone.utc)):
            raise ValueError('execution timestamps must be ordered and not in the future')
        return self

class LateExecution(Strict):
    expected_revision: int=Field(gt=0)
    reason: str=Field(min_length=1,max_length=2000)
    until: AwareDatetime

class ForecastSelection(Strict):
    selected_date: date
    reason: str=Field(min_length=1,max_length=2000)

class Reason(Strict):
    expected_revision: int=Field(gt=0)
    reason: str=Field(min_length=1,max_length=2000)


def audit(v,order,action,details,actor_type="user"):
    v.repo.add('audit_events',site_id=v.principal.site_id,actor_type=actor_type,actor_user_id=v.principal.user_id if actor_type=='user' else None,
        entity_type='work_orders',entity_id=order.work_order_id,action=action,
        after_snapshot=json.loads(json.dumps(details,default=str)))


def notify_event(v,order,event,roles):
    if 'maintenance_notifications' not in v.models.classes: return
    members=[m for m in v.rows('site_memberships') if m.is_active and m.role in roles]
    assigned={a.user_id for a in v.rows('work_assignments',work_order_id=order.work_order_id) if a.status not in ('cancelled','declined')}
    table=v.models['maintenance_notifications'].__table__
    for member in members:
        if member.role in ('executor','technician') and member.user_id not in assigned: continue
        v.session.execute(insert(table).values(site_id=order.site_id,user_id=member.user_id,
            work_order_id=order.work_order_id,event_key=f'{order.work_order_id}:{order.revision}:{event}',
            message={'overdue':'Просрочено ТО','assigned':'Вам назначено ТО','rescheduled':'Изменено время назначенного ТО','rework':'Отчёт возвращён на доработку',
                      'submitted':'Фотоотчёт ожидает приёмки','accepted':'Работа принята',
                       'order_updated':'Обновлены плановые данные назначенного ТО',
                       'instructions_changed':'Изменены инструкции назначенного ТО'}.get(event,event))
             .on_conflict_do_nothing(index_elements=['site_id','user_id','event_key']))


def notification_scope(v):
    from .component_replacement_reminders import NOTICE_PREFIX
    from .configured_reminders import NOTICE_PREFIX as CONFIGURED_PREFIX, visibility

    table = v.models["maintenance_notifications"]
    site_id, user_id = v.principal.site_id, v.principal.user_id
    visible = table.event_key.not_like(f"{NOTICE_PREFIX}%")
    if v.principal.role == "chief_engineer":
        members, users, sites = (v.models[key] for key in ("site_memberships", "users", "sites"))
        still_chief = select(1).select_from(members).join(users, users.user_id == members.user_id).join(
            sites, sites.site_id == members.site_id,
        ).where(members.site_id == site_id, members.user_id == user_id, members.role == "chief_engineer",
                members.is_active, users.is_active, sites.is_active).exists()
        visible = or_(visible, still_chief)
    configured = table.event_key.not_like(f"{CONFIGURED_PREFIX}%")
    if v.principal.role == "chief_engineer":
        configured = or_(configured, visibility(site_id,user_id))
    documents=table.event_key.not_like("document-analysis:%")
    if v.principal.role=="chief_engineer":
        from app.security.permissions import permits
        if permits(v.principal.role,"edit_source_workbook"):
            documents=or_(documents,still_chief)
    return table, (table.site_id == site_id, table.user_id == user_id, visible, configured,documents)


def validate_execution(v,order,report,payload,submitting=False):
    links={l.equipment_id for l in v.rows('work_order_equipment',work_order_id=order.work_order_id)}
    requirements=order.operation_snapshot.get('measurement_requirements',[])
    if payload is not None:
        keys=set()
        for reading in payload.readings:
            key=(reading.equipment_id,reading.parameter_code,reading.phase)
            if key in keys or reading.equipment_id not in links or reading.measured_at>datetime.now(timezone.utc):
                raise HTTPException(422,'Проверьте оборудование, дату и уникальность показаний')
            keys.add(key)
            matching=[r for r in requirements if r.get('parameter_code')==reading.parameter_code]
            if not matching or any(r.get('unit')!=reading.unit for r in matching):
                raise HTTPException(422,'Параметр и единица должны соответствовать утверждённой методике')
            if payload.actual and payload.actual.started_at and payload.actual.performed_at and not payload.actual.started_at<=reading.measured_at<=payload.actual.performed_at:
                raise HTTPException(422,'Показание находится за пределами фактического выполнения')
        cls=v.models['work_readings']
        v.session.execute(delete(cls).where(cls.site_id==order.site_id,cls.work_report_id==report.work_report_id))
        for r in payload.readings:
            v.repo.add('work_readings',site_id=order.site_id,system_id=order.system_id,work_order_id=order.work_order_id,
                work_report_id=report.work_report_id,equipment_id=r.equipment_id,parameter_code=r.parameter_code,
                numeric_value=r.value,unit_code=r.unit,measured_at=r.measured_at,phase=r.phase,is_estimated=False)
        report.execution_context=json.loads(payload.actual.model_dump_json()) if payload.actual else {}
    if not submitting: return
    if order.operation_snapshot.get('methodology_ref') and not all(report.execution_context.get(k) for k in ("started_at","performed_at","person_hours")):
        raise HTTPException(422,'Укажите фактическое время и трудозатраты')
    readings=v.rows('work_readings',work_report_id=report.work_report_id)
    for req in requirements:
        if not req.get('required',True): continue
        for phase in req.get('phases',['before','after']):
            if not any(r.parameter_code==req['parameter_code'] and r.unit_code==req['unit'] and r.phase==phase for r in readings):
                raise HTTPException(422,f"Заполните протокол {req['parameter_code']} ({phase})")
    acts={p.verification_context.get('kind') for p in v.rows('evidence_files',work_report_id=report.work_report_id) if p.stage=='other'}
    if set(order.operation_snapshot.get('required_acts',[]))-acts:
        raise HTTPException(422,'Прикрепите обязательные акты или протоколы инструментальных проверок')


def late_acceptance_needs_chief(order, report_id, now):
    return bool(report_id and order.regulatory_deadline_at and now >= order.regulatory_deadline_at
                and order.exception_context.get('late_acceptance', {}).get('report_id') != str(report_id))


def validate_acceptance(v,order,report,payload):
    if payload.verdict!='accepted': return
    evidence=v.rows('evidence_files',work_report_id=report.work_report_id)
    required=set(order.operation_snapshot.get('required_acts',[]))
    verified={p.verification_context.get('kind') for p in evidence if p.stage=='other' and p.verification_context.get('verified_by')}
    if required-verified: raise HTTPException(422,'Контролёр должен проверить все обязательные акты')
    valid_refs={str(p.evidence_file_id) for p in evidence}
    if set(payload.additional_evidence_refs)-valid_refs: raise HTTPException(422,'Акт относится к другой попытке')
    now=datetime.now(timezone.utc)
    if order.regulatory_deadline_at and now>=order.regulatory_deadline_at:
        if permits(v.principal.role,'approve_exception') and payload.late_reason:
            order.exception_context=dict(order.exception_context,late_acceptance=dict(report_id=str(report.work_report_id),
                approved_by=str(v.principal.user_id),reason=payload.late_reason,approved_at=now.isoformat()))
        elif late_acceptance_needs_chief(order, report.work_report_id, now):
            reason = ('просроченная приёмка требует отдельного согласования вне оперативного профиля MVP'
                      if permission_profile() == 'mvp' else 'нужно разрешение главного инженера с причиной задержки')
            raise HTTPException(409, f'LATE_ACCEPTANCE_REQUIRES_CHIEF: {reason}')


def workbook(rows):
    """Minimal standards-based XLSX. All source strings are inline strings, never formulas."""
    def cell(col,row,value):
        name=''
        while col: col,rem=divmod(col-1,26);name=chr(65+rem)+name
        clean = ''.join(c for c in str(value if value is not None else '') if ord(c) >= 32 or c in '\t\n\r')
        return f'<c r="{name}{row}" t="inlineStr"><is><t xml:space="preserve">{escape(clean)}</t></is></c>'
    sheet='<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'+''.join('<row r="%d">'%i+''.join(cell(j,i,v) for j,v in enumerate(row,1))+'</row>' for i,row in enumerate(rows,1))+'</sheetData></worksheet>'
    files={
      '[Content_Types].xml':'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>',
      '_rels/.rels':'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>',
      'xl/workbook.xml':'<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="ТО" sheetId="1" r:id="rId1"/></sheets></workbook>',
      'xl/_rels/workbook.xml.rels':'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>',
      'xl/worksheets/sheet1.xml':sheet}
    data=BytesIO()
    with ZipFile(data,'w',ZIP_DEFLATED) as z:
        for name,value in files.items():z.writestr(name,value.encode())
    return data.getvalue()


def register_analyst_routes(app,views,photo_path,editable):
    def chief(v):
        if not permits(v.principal.role,'approve_exception'):
            raise HTTPException(403,'Действие требует отдельного полномочия на согласование')
    def revise(order,payload):
        if order.revision!=payload.expected_revision:raise HTTPException(409,'REVISION_CONFLICT: обновите данные')

    @app.post(PREFIX+'/source/xlsx/preview')
    async def source_preview(file: UploadFile = File(...), v=Depends(views)):
        if not has_role(v.principal.role,('chief_engineer','admin'),exact=True):
            raise HTTPException(403, 'Импорт источника доступен главному инженеру')
        data = await file.read(10_485_761)
        if len(data) > 10_485_760:
            raise HTTPException(422, 'XLSX-файл слишком большой')
        try:
            from .source_import import parse_workbook, preview
            from starlette.concurrency import run_in_threadpool
            return await run_in_threadpool(lambda: preview(parse_workbook(data)))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    @app.post(PREFIX+'/source/xlsx/import')
    async def source_import(
        system_id: UUID = Form(...),
        effective_from: date = Form(...),
        file: UploadFile = File(...),
        v=Depends(views),
    ):
        if not permits(v.principal.role,'approve_exception'):
            raise HTTPException(403, 'Импорт источника выполняет главный инженер')
        from .source_import import import_workbook, read_upload
        from starlette.concurrency import run_in_threadpool
        _, workbook = await read_upload(file)
        def persist():
            with service_transaction(v.session):
                result = import_workbook(
                    v.session, v.principal, workbook, system_id, effective_from,
                    file.filename or 'source.xlsx',
                )
                v.session.flush()
                return result
        return await run_in_threadpool(persist)

    @app.get(PREFIX+'/source/xlsx/export')
    def source_export(source_sha256: str, v=Depends(views)):
        if not has_role(v.principal.role,('chief_engineer','admin'),exact=True):
            raise HTTPException(403, 'Экспорт источника доступен главному инженеру')
        source = v.session.execute(text("""
            SELECT source_name, source_rows, source_workbook
            FROM source_imports
            WHERE site_id=:site AND source_sha256=:sha
        """), {'site': v.principal.site_id, 'sha': source_sha256}).mappings().first()
        if source is None:
            raise HTTPException(404, 'Источник не найден')
        from .source_import import export_workbook
        filename = str(source['source_name'])[:200] or 'source.xlsx'
        if not filename.lower().endswith('.xlsx'):
            filename += '.xlsx'
        encoded_filename = quote(filename, safe='')
        original = source['source_workbook']
        content = bytes(original) if original is not None else export_workbook(source['source_rows'])
        return Response(
            content,
            media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            headers={'Content-Disposition': f"attachment; filename=\"source.xlsx\"; filename*=UTF-8''{encoded_filename}",
                     'Cache-Control': 'private, no-store'},
        )

    @app.get(PREFIX+'/source/revisions')
    def source_revisions(status: Literal['pending','published','failed']='pending', v=Depends(views)):
        if not has_role(v.principal.role,('chief_engineer','admin'),exact=True):
            raise HTTPException(403, 'Очередь индексации доступна главному инженеру')
        rows = v.session.execute(text("""
            SELECT event_id,scope,source_revision,source_sha256,entity_type,entity_id,
                   change_type,payload,status,created_at,published_at
            FROM source_revision_events
            WHERE site_id=:site AND status=:status
              AND entity_type<>:instruction
            ORDER BY created_at,event_id
        """), {'site': v.principal.site_id, 'status': status, 'instruction': INSTRUCTION_EVENT}).mappings().all()
        return [dict(row) for row in rows]

    @app.get(PREFIX+'/source/search')
    def source_search(q: str, limit: int=25, v=Depends(views)):
        if not has_role(v.principal.role,('chief_engineer','admin'),exact=True):
            raise HTTPException(403, 'Поиск по исходному каталогу доступен главному инженеру')
        q = q.strip()
        if not 1 <= len(q) <= 200:
            raise HTTPException(422, 'Поисковый запрос должен содержать от 1 до 200 символов')
        limit = min(max(limit, 1), 25)
        rows = v.session.execute(text("""
            SELECT source_sha256,source_revision,source_ref,search_text,
                   ts_rank(search_vector,plainto_tsquery('russian',:q)) AS rank
            FROM source_catalog_index
            WHERE site_id=:site
              AND search_vector @@ plainto_tsquery('russian',:q)
            ORDER BY rank DESC,source_ref
            LIMIT :limit
        """), {'site': v.principal.site_id, 'q': q, 'limit': limit}).mappings().all()
        return [dict(row) for row in rows]

    @app.post(PREFIX+'/source/revisions/{event_id}/published')
    def publish_source_revision(event_id: UUID, v=Depends(views)):
        if not has_role(v.principal.role,('chief_engineer','admin'),exact=True):
            raise HTTPException(403, 'Подтверждение индексации доступно главному инженеру')
        event = v.session.execute(text("""
            SELECT event_id,site_id,source_sha256,source_revision,entity_type
            FROM source_revision_events
            WHERE site_id=:site AND event_id=:event AND status='pending'
              AND entity_type<>:instruction
            FOR UPDATE
        """), {'site': v.principal.site_id, 'event': event_id, 'instruction': INSTRUCTION_EVENT}).mappings().first()
        if event is None:
            raise HTTPException(404, 'Событие не найдено или уже обработано')
        from .source_revision_worker import publish_event
        updated = publish_event(v.session, event)
        v.session.commit()
        return dict(updated)

    @app.get(PREFIX+'/checklist-catalog')
    def catalog(v=Depends(views)):
        if not has_role(v.principal.role,('admin','engineer','dispatcher')): raise HTTPException(403,'Нет права редактирования регламентов')
        from pathlib import Path
        return json.loads((Path(__file__).resolve().parents[1]/'data/checklist_catalog.json').read_text(encoding='utf-8'))

    @app.get(PREFIX+'/notifications')
    def inbox(response: Response, v=Depends(views)):
        from .task_instructions import PROPOSAL_NOTICE_PREFIX
        response.headers["Cache-Control"] = "private, no-store"
        notifications, scope = notification_scope(v)
        rows = v.session.scalars(select(notifications).where(*scope)
            .order_by(notifications.created_at.desc()).limit(100)).all()
        from .configured_reminders import NOTICE_PREFIX as CONFIGURED_PREFIX, navigation
        links=navigation(v.session,v.principal.site_id,v.principal.user_id,
            [n.event_key for n in rows if n.event_key.startswith(CONFIGURED_PREFIX)])
        links.update({n.event_key:"/planning?mode=documents&analysis="+n.event_key.split(":",1)[1]
                      for n in rows if n.event_key.startswith("document-analysis:")})
        return [dict(id=str(n.notification_id),message=n.message,taskId=str(n.work_order_id) if n.work_order_id else None,
                     createdAt=n.created_at,readAt=n.read_at, **({"navigateTo":links[n.event_key]} if n.event_key in links else {}), **(
                         {"instructionProposalId": n.event_key.removeprefix(PROPOSAL_NOTICE_PREFIX)}
                         if n.event_key.startswith(PROPOSAL_NOTICE_PREFIX) else {}
                     )) for n in rows]

    @app.post(PREFIX+'/notifications/read-all')
    def read_all_notifications(v=Depends(views)):
        notifications, scope = notification_scope(v)
        result = v.session.execute(update(notifications).where(
            *scope,
            notifications.read_at.is_(None),
        ).values(read_at=datetime.now(timezone.utc)))
        v.session.commit()
        return {'read': True, 'count': result.rowcount}

    @app.post(PREFIX+'/notifications/clear')
    def clear_notifications(v=Depends(views)):
        notifications, scope = notification_scope(v)
        result = v.session.execute(delete(notifications).where(*scope))
        v.session.commit()
        return {'cleared': True, 'count': result.rowcount}

    @app.post(PREFIX+'/notifications/{identity}/delete')
    def delete_notification(identity:UUID,v=Depends(views)):
        notifications, scope = notification_scope(v)
        result = v.session.execute(delete(notifications).where(*scope, notifications.notification_id == identity))
        if not result.rowcount:
            raise HTTPException(404, "Ресурс не найден")
        v.session.commit()
        return {'deleted': True}

    @app.post(PREFIX+'/notifications/{identity}/read')
    def read_notification(identity:UUID,v=Depends(views)):
        notifications, scope = notification_scope(v)
        result = v.session.execute(update(notifications).where(*scope, notifications.notification_id == identity)
                                   .values(read_at=datetime.now(timezone.utc)))
        if not result.rowcount:
            raise HTTPException(404, "Ресурс не найден")
        v.session.commit()
        return {'read': True}

    @app.post(PREFIX+'/tasks/{task_id}/late-authorization')
    def late_authorization(task_id:UUID,payload:Reason,v=Depends(views)):
        chief(v);order=v.task(task_id,lock=True);revise(order,payload)
        reports=sorted(v.rows('work_reports',work_order_id=task_id),key=lambda r:r.revision_no)
        if order.status!='in_review' or not reports:raise HTTPException(409,'Нет отправленной попытки')
        grant=dict(report_id=str(reports[-1].work_report_id),approved_by=str(v.principal.user_id),reason=payload.reason,approved_at=datetime.now(timezone.utc).isoformat())
        order.exception_context=dict(order.exception_context,late_acceptance=grant);order.revision+=1
        audit(v,order,'authorize_late_acceptance',grant);v.session.commit();return v.bundle(order)

    @app.post(PREFIX+'/tasks/{task_id}/reopen')
    def reopen(task_id:UUID,payload:Reason,v=Depends(views)):
        chief(v);order=v.task(task_id,lock=True);revise(order,payload)
        if order.status!='completed':raise HTTPException(409,'Открыть повторно можно только принятое задание')
        # Previous accepted reports/reviews remain immutable and downloadable.
        order.status='rework';order.revision+=1
        audit(v,order,'reopen',dict(reason=payload.reason,previous_completed_at=order.completed_at))
        notify_event(v,order,'rework',('executor','technician'));v.session.commit();return v.bundle(order)

    @app.get(PREFIX+'/tasks/{task_id}/attempts')
    def attempts(task_id:UUID,v=Depends(views)):
        v.task(task_id)
        return [v.report_view(r) for r in sorted(v.rows('work_reports',work_order_id=task_id),key=lambda r:r.revision_no)]

    @app.post(PREFIX+'/tasks/{task_id}/acts')
    def upload_act(task_id:UUID,expected_revision:int=Form(...),kind:str=Form(...),file:UploadFile=File(...),v=Depends(views)):
        from uuid import uuid4
        import hashlib
        from app.files import validate_upload
        from app.storage import safe_storage_path
        order,report=editable(v,task_id,expected_revision)
        if kind not in order.operation_snapshot.get('required_acts',[]):raise HTTPException(422,'Тип акта не указан в регламенте')
        data=file.file.read(10_485_761)
        try:mime=validate_upload(data,file.filename,file.content_type)
        except Exception:raise HTTPException(422,'Прикрепите скан акта JPEG/PNG/WebP до 10 МиБ') from None
        identity=uuid4();key=f'{order.site_id}/{identity}'
        path=safe_storage_path(app.state.settings.photo_storage_root,key)
        try:
            path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
            v.repo.add('evidence_files',evidence_file_id=identity,site_id=order.site_id,work_order_id=task_id,
                work_report_id=report.work_report_id,uploaded_by=v.principal.user_id,stage='other',storage_key=key,
                mime_type=mime,file_size=len(data),sha256=hashlib.sha256(data).hexdigest(),verification_context={'kind':kind})
            order.revision+=1;audit(v,order,'upload_act',dict(id=identity,kind=kind));v.session.commit()
        except BaseException:
            path.unlink(missing_ok=True);raise
        return v.bundle(order)

    @app.post(PREFIX+'/tasks/{task_id}/acts/{identity}/verify')
    def verify_act(task_id:UUID,identity:UUID,payload:Reason,v=Depends(views)):
        if not has_role(v.principal.role,('engineer',)):raise HTTPException(403,'Нужен контролёр')
        order=v.task(task_id,lock=True);revise(order,payload)
        evidence=v.one('evidence_files',evidence_file_id=identity,work_order_id=task_id,stage='other')
        if order.status!='in_review' or evidence.work_report_id!=max(v.rows('work_reports',work_order_id=task_id),key=lambda r:r.revision_no).work_report_id:
            raise HTTPException(409,'Проверяйте акт текущей отправленной попытки')
        if evidence.uploaded_by==v.principal.user_id:raise HTTPException(403,'Нельзя подтверждать свой акт')
        evidence.verification_context=dict(evidence.verification_context,verified_by=str(v.principal.user_id),reason=payload.reason,verified_at=datetime.now(timezone.utc).isoformat())
        order.revision+=1;audit(v,order,'verify_act',evidence.verification_context);v.session.commit();return v.bundle(order)

    @app.get(PREFIX+'/plans')
    def plans(year:int,month:int,v=Depends(views)):
        return [dict(id=str(p.schedule_plan_id),revision=p.revision,status=p.status,approvedBy=str(p.approved_by) if p.approved_by else None,approvedAt=p.approved_at) for p in v.rows('schedule_plans',period_year=year,period_month=month)]

    @app.post(PREFIX+'/plans/{identity}/approve')
    def approve_plan(identity:UUID,payload:Reason,v=Depends(views)):
        from .calendar import guard_legacy_month_slots
        from .management import _edit
        from .planning import catalog_token
        from .registry import lock_registry_catalog
        chief(v);cls=v.models['schedule_plans']
        with _edit(v,roles=(v.principal.role,),exact_roles=True,permission='approve_exception'):
            lock_registry_catalog(v.session, v.principal.site_id)
            row=v.session.scalar(select(cls).where(cls.site_id==v.principal.site_id,cls.schedule_plan_id==identity).with_for_update())
            if row is None:raise HTTPException(404,'План не найден')
            revise(row,payload)
            if row.status!='draft':raise HTTPException(409,'Утверждается только черновик плана')
            guard_legacy_month_slots(v, row.period_year, row.period_month)
            row.status='approved';row.approved_by=v.principal.user_id;row.approved_at=datetime.now(timezone.utc)
            row.source_snapshot=dict(row.source_snapshot,approved_catalog_token=catalog_token(v),approval_reason=payload.reason,approved_rule_versions=sorted(str(b.maintenance_rule_id) for b in v.rows("rule_equipment") if b.rule.publication_status=="published" and not b.rule.schedule_parameters.get("superseded_binding")))
            v.repo.add('audit_events',site_id=row.site_id,actor_type='user',actor_user_id=v.principal.user_id,
                entity_type='schedule_plans',entity_id=identity,action='approve',after_snapshot=dict(reason=payload.reason))
        return dict(status='approved')

    @app.get(PREFIX+'/overview')
    def overview(v=Depends(views)):
        if v.principal.role not in ('director','chief_engineer','engineer','dispatcher','admin'):raise HTTPException(403,'Нет доступа к сводке')
        sites=[v.one('sites',site_id=v.principal.site_id)]
        if v.principal.role=='director':
            members=v.models['site_memberships'];sitecls=v.models['sites']
            sites=v.session.scalars(select(sitecls).join(members,members.site_id==sitecls.site_id).where(members.user_id==v.principal.user_id,members.role=='director',members.is_active,sitecls.is_active)).all()
        result=[]
        now=datetime.now(timezone.utc)
        for site in sites:
            params=dict(site=site.site_id,tz=site.timezone,now=now)
            counts=v.session.execute(text("""
                SELECT count(*) AS jobs,
                       count(*) FILTER (WHERE regulatory_deadline_at IS NOT NULL AND regulatory_deadline_at<:now
                           AND status NOT IN ('completed','cancelled')) AS overdue
                FROM work_orders WHERE site_id=:site
            """),params).mappings().one()
            sla=v.session.execute(text("""
                SELECT count(*) FILTER (WHERE r.decision='accepted') AS accepted,
                       count(*) FILTER (WHERE r.decision='accepted' AND o.regulatory_deadline_at IS NOT NULL) AS eligible,
                       count(*) FILTER (WHERE r.decision='accepted' AND o.regulatory_deadline_at IS NOT NULL
                           AND r.reviewed_at<=o.regulatory_deadline_at) AS ontime
                FROM acceptance_reviews r
                LEFT JOIN work_orders o ON o.site_id=r.site_id AND o.work_order_id=r.work_order_id
                WHERE r.site_id=:site
            """),params).mappings().one()
            reports=v.session.execute(text("""
                SELECT count(*) AS reports, sum((execution_context->>'person_hours')::numeric) AS hours
                FROM work_reports
                WHERE site_id=:site AND submitted_at IS NOT NULL
                  AND coalesce(execution_context->>'person_hours','')<>''
            """),params).mappings().one()
            norms=v.session.execute(text("""
                SELECT count(*) AS jobs,
                       sum(CASE WHEN operation_snapshot->>'norm_unit'='elapsed_hour'
                           THEN norm_hours_snapshot*required_people_snapshot ELSE norm_hours_snapshot END) AS hours
                FROM work_orders
                WHERE site_id=:site AND status<>'cancelled'
                  AND operation_snapshot->>'norm_unit' IN ('person_hour','elapsed_hour')
            """),params).mappings().one()
            loads={}
            for row in v.session.execute(text("""
                SELECT to_char(planned_start_at AT TIME ZONE :tz,'YYYY-MM-DD') AS day,
                       sum((operation_snapshot->>'planning_duration_minutes')::numeric*required_people_snapshot) AS minutes
                FROM work_orders
                WHERE site_id=:site AND planned_start_at IS NOT NULL
                  AND operation_snapshot ? 'planning_duration_minutes'
                  AND operation_snapshot->'planning_duration_minutes'
                      NOT IN ('null'::jsonb,'false'::jsonb,'0'::jsonb,'0.0'::jsonb,'""'::jsonb)
                GROUP BY 1 ORDER BY 1
            """),params).mappings():
                if row.minutes is None:
                    continue
                loads[row.day] = int(row.minutes) if row.minutes == int(row.minutes) else float(row.minutes)
            result.append(dict(siteId=str(site.site_id),siteName=site.name,jobs=int(counts['jobs']),accepted=int(sla['accepted']),
                slaOnTime=int(sla['ontime']),slaEligible=int(sla['eligible']),
                plannedNormPersonHours=str(norms['hours']) if int(norms['jobs']) else None,confirmedNormJobs=int(norms['jobs']),
                actualPersonHours=str(reports['hours']) if int(reports['reports']) and reports['hours'] is not None else None,
                actualReports=int(reports['reports']),loadPersonMinutes=loads,overdue=int(counts['overdue'])))
        return result

    @app.get(PREFIX+'/export.xlsx')
    def export(year:int,month:int,kind:Literal['schedule','orders']='schedule',v=Depends(views)):
        if v.principal.role not in ('director','chief_engineer','engineer','dispatcher','admin'):raise HTTPException(403,'Нет права экспорта')
        from calendar import monthrange
        if not 2000<=year<=2100 or not 1<=month<=12:raise HTTPException(422,'Некорректный месяц')
        if kind=='orders':
            rows=[['Задание','Операция','Оборудование','Статус','Срок','Численность','Норма','Единица']]
            orders=v.rows('work_orders')
            v.prepare_task_views(orders)
            for order in orders:
                task=v.task_view(order)
                if task['mandatoryDueDate'] and task['mandatoryDueDate'].startswith(f'{year:04}-{month:02}'):
                    rows.append([task['code'],task['title'],task['equipmentName'],task['state'],task['mandatoryDueDate'],task['crewSize'],task['normHours'],task['normUnit']])
        else:
            rows=[['Оборудование','Операция','Частота','Численность','Норма','Единица']+list(range(1,monthrange(year,month)[1]+1))]
            from .calendar import preview_calendar,refuse_legacy_slots
            preview=preview_calendar(v,year,month)
            for entry in preview['diagnostics']:refuse_legacy_slots(entry['code'])
            for binding in v.rows('rule_equipment'):
                if binding.rule.schedule_parameters.get('superseded_binding'):continue
                rule=binding.rule
                dates={int(i.get('sourceDate',i['mandatoryDueDate'])[-2:]):i['occurrenceDate'] for i in preview['items'] if i['bindingId']==str(binding.binding_id)}
                rows.append([binding.equipment.name,rule.operation.code,rule.source_text,rule.required_people,rule.norm_hours,rule.schedule_parameters.get('norm_unit','unconfirmed')]+[(('ПЛАН → '+dates[d]) if dates[d]!=f'{year:04}-{month:02}-{d:02}' else 'ПЛАН') if d in dates else '' for d in range(1,monthrange(year,month)[1]+1)])
        return Response(workbook(rows),media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',headers={'Content-Disposition':f'attachment; filename="maintenance-{kind}-{year}-{month:02}.xlsx"','Cache-Control':'private, no-store'})

    @app.get(PREFIX+'/schedule-matrix')
    def matrix(year:int,month:int,v=Depends(views)):
        if not 2000<=year<=2100 or not 1<=month<=12:raise HTTPException(422,'Некорректный месяц')
        from .calendar import preview_calendar
        preview=preview_calendar(v,year,month)
        result=[]
        visible=v.visible_equipment_ids() if v.principal.role=='executor' else None
        for b in v.rows('rule_equipment'):
            if b.rule.schedule_parameters.get('superseded_binding') or (visible is not None and b.equipment_id not in visible):continue
            r=b.rule;eq=b.equipment
            system=v.one('engineering_systems',system_id=eq.system_id)
            parent=v.one('equipment',equipment_id=eq.parent_equipment_id) if eq.parent_equipment_id else None
            result.append(dict(bindingId=str(b.binding_id),system=system.name,complex=parent.name if parent else None,
                equipment=eq.name,equipmentId=str(eq.equipment_id),code=r.operation.code,title=r.operation.title,
                frequency=r.source_text,crewSize=r.required_people,normValue=str(r.norm_hours) if r.norm_hours is not None else None,
                normUnit=r.schedule_parameters.get('norm_unit','unconfirmed'),published=r.publication_status=='published' and r.edition.is_approved,
                dates=[i.get('sourceDate',i['mandatoryDueDate']) for i in preview['items'] if i['bindingId']==str(b.binding_id)],
                transfers={i.get('sourceDate',i['mandatoryDueDate']):i['occurrenceDate'] for i in preview['items'] if i['bindingId']==str(b.binding_id) and i.get('sourceDate',i['mandatoryDueDate'])!=i['occurrenceDate']}))
        return dict(rows=result,diagnostics=preview['diagnostics'],year=year,month=month)

    @app.post(PREFIX+'/comparisons/{run_id}/confirm')
    def confirm_forecast(run_id:UUID,command:ForecastSelection,v=Depends(views)):
        if not has_role(v.principal.role,('engineer','dispatcher')):raise HTTPException(403,'Решение подтверждает инженер')
        from zoneinfo import ZoneInfo
        from app.schemas.maintenance import ForecastSnapshot
        from .assignments import _lock
        from .forecasting import binding_input,make_snapshot
        from .management import _edit

        decisions=[d for d in v.rows('orchestration_decisions') if d.comparison_snapshot.get('ui',{}).get('runId')==str(run_id)]
        if not decisions:raise HTTPException(404,'Сравнение не найдено')
        decision_id=decisions[0].orchestration_decision_id
        rows=_lock(v,'orchestration_decisions',orchestration_decision_id=decision_id)
        if not rows:raise HTTPException(404,'Сравнение не найдено')
        decision=rows[0];ui=decision.comparison_snapshot['ui']
        roles=('engineer','dispatcher')
        tz=ZoneInfo(v.principal.timezone)
        day=command.selected_date
        due=date.fromisoformat(ui['mandatoryDueDate']) if ui.get('mandatoryDueDate') else None
        early=due is not None and day<due
        if early and not permits(v.principal.role,'approve_exception'):raise HTTPException(403,'Ранняя некалиброванная рекомендация требует отдельного согласования')
        existing=[a for a in v.rows('audit_events',entity_id=decision_id) if a.action=='confirm_forecast']
        if existing:
            with _edit(v,roles=roles,_owns_transaction=False):
                saved=existing[-1].after_snapshot
                if saved['selected_date']!=str(day) or saved['reason']!=command.reason:raise HTTPException(409,'Решение уже подтверждено; для нового решения повторите прогноз')
                return dict({key:value for key,value in saved.items() if key!='actor_role'},replayed=True)
        if due is None or day>due or day<datetime.now(tz).date():raise HTTPException(422,'Нельзя выбрать дату позже обязательного срока или в прошлом')
        if early and (ui['ai']['status']!='ok' or ui['ai'].get('recommendedDate')!=str(day)):
            raise HTTPException(422,'У AI нет такой подтверждаемой рекомендации')
        inputrow=v.one('forecast_runs',forecast_run_id=decision.rule_forecast_id)
        original=ForecastSnapshot.model_validate_json(json.dumps(inputrow.input_snapshot))

        def lock_and_recheck_snapshot():
            for table, column, identity in (
                    ('sites','site_id',v.principal.site_id),
                    ('equipment','equipment_id',original.equipment.equipment_id),
                    ('maintenance_rules','maintenance_rule_id',original.rule.rule_version_id),
                    ('regulation_editions','regulation_edition_id',original.rule.regulation_version_id),
                    ('operation_templates','operation_template_id',original.operation.operation_id)):
                if not _lock(v,table,read=True,**{column:identity}):
                    raise HTTPException(409,'STALE_SNAPSHOT: источник прогноза изменился')
            bindings=_lock(v,'rule_equipment',binding_id=original.binding_id,read=True)
            if not bindings or bindings[0].equipment_id!=original.equipment.equipment_id or bindings[0].maintenance_rule_id!=original.rule.rule_version_id:
                raise HTTPException(409,'STALE_SNAPSHOT: привязка изменилась')
            binding=bindings[0]
            # Review can change a report from another order on the same equipment without
            # updating the equipment row. Lock those report rows before re-reading history.
            links=v.models['work_order_equipment']
            reports=v.models['work_reports']
            order_ids=select(links.work_order_id).where(links.site_id==v.principal.site_id,
                                                       links.equipment_id==binding.equipment_id)
            v.session.scalars(select(reports.work_report_id).where(reports.site_id==v.principal.site_id,
                reports.work_order_id.in_(order_ids)).order_by(reports.work_report_id).with_for_update(read=True)).all()
            current=make_snapshot(v,binding_input(v,binding,as_of=original.as_of),original.earliest_date,
                                  original.mandatory_due_date,as_of=original.as_of,snapshot_id=original.snapshot_id,
                                  source_day=original.source_occurrence_date)
            if current.content_sha256!=original.content_sha256:
                raise HTTPException(409,'STALE_SNAPSHOT: пересчитайте рекомендации на актуальных данных')
            return binding
        task_id=None
        earliest=date.fromisoformat(ui['earliestDate']) if ui.get('earliestDate') else due
        if early and day<earliest:
            with _edit(v,roles=roles,_owns_transaction=False):
                pass
            binding=lock_and_recheck_snapshot()
            # An extra approved inspection must not discharge tomorrow's daily obligation.
            from .incidents import IncidentSelection
            incident=v.repo.add('incident_reports',site_id=v.principal.site_id,system_id=binding.system_id,equipment_id=binding.equipment_id,
                reported_by=v.principal.user_id,description='Досрочное ТО по AI-рекомендации: '+command.reason,
                ai_result_snapshot=dict(source_comparison=str(run_id)))
            v.session.flush()
            # Reuse the same fully validated chief approval path as manual incidents.
            task_id=app.state.create_incident_task(incident.incident_report_id,IncidentSelection(binding_id=binding.binding_id,planned_date=day,reason=command.reason),v,commit=False)['taskId']
        else:
            entries=[e for e in v.rows('schedule_entries',binding_id=original.binding_id) if e.regulatory_deadline_on==due and e.status=='planned' and (original.source_occurrence_date is None or e.source_date==original.source_occurrence_date)]
            if len(entries)!=1:raise HTTPException(409,'Создайте единственное регламентное задание перед подтверждением')
            entry_id=entries[0].schedule_entry_id
            orders=v.models['work_orders']
            order_ids=v.session.scalars(select(orders.work_order_id).where(
                orders.site_id==v.principal.site_id,orders.schedule_entry_id==entry_id).limit(2)).all()
            if len(order_ids)!=1:raise HTTPException(409,'Не найден единственный наряд для подтверждения')
            order=v.task(order_ids[0],lock=True)
            with _edit(v,roles=roles,_owns_transaction=False):
                pass
            if order.status not in ('draft','assigned') or order.schedule_entry_id!=entry_id:
                raise HTTPException(409,'Работа уже начата, завершена или отвязана от графика')
            binding=lock_and_recheck_snapshot()
            calendar=v.models['schedule_entries']
            entry=v.session.scalar(select(calendar).where(calendar.site_id==v.principal.site_id,
                calendar.schedule_entry_id==entry_id).with_for_update().execution_options(populate_existing=True))
            if (entry is None or entry.binding_id!=binding.binding_id or entry.regulatory_deadline_on!=due
                    or entry.status!='planned' or (original.source_occurrence_date is not None
                        and entry.source_date!=original.source_occurrence_date)):
                raise HTTPException(409,'Календарное вхождение изменилось, пересчитайте сравнение')
            if order.status=='assigned' and entry.planned_date!=day:raise HTTPException(409,'Перед изменением даты снимите назначение и повторите подбор')
            if any(moment and moment.astimezone(tz).date()!=day for moment in (order.planned_start_at,entry.planned_at)):
                raise HTTPException(409,'У наряда уже есть плановый интервал. Измените дату через таблицу нарядов ТО.')
            entry.planned_date=day;task_id=str(order.work_order_id);order.revision+=1
            order.exception_context=dict(order.exception_context,confirmed_forecast=dict(run_id=str(run_id),selected_date=str(day),reason=command.reason,by=str(v.principal.user_id)))
        saved=dict(selected_date=str(day),reason=command.reason,approved_by=str(v.principal.user_id),taskId=task_id,extra_maintenance=bool(early and day<earliest))
        v.repo.add('audit_events',site_id=v.principal.site_id,actor_type='user',actor_user_id=v.principal.user_id,
            entity_type='orchestration_decisions',entity_id=decision.orchestration_decision_id,action='confirm_forecast',
            after_snapshot=dict(saved,actor_role=v.principal.role))
        v.session.commit();return saved

    @app.post(PREFIX+'/tasks/{task_id}/late-execution')
    def permit_late_execution(task_id:UUID,command:LateExecution,v=Depends(views)):
        chief(v);order=v.task(task_id,lock=True);revise(order,command)
        now=datetime.now(timezone.utc)
        if order.status not in ('draft','assigned','in_progress','rework') or not order.regulatory_deadline_at or order.regulatory_deadline_at>=now:
            raise HTTPException(409,'Разрешение выдаётся для незакрытой просроченной работы')
        if not now<command.until<=now+timedelta(days=30):raise HTTPException(422,'Укажите явное окно не более 30 суток')
        grant=dict(until=command.until.isoformat(),approved_by=str(v.principal.user_id),reason=command.reason,approved_at=now.isoformat())
        order.exception_context=dict(order.exception_context,late_execution=grant);order.revision+=1
        if order.overdue_since_at is None:order.overdue_since_at=order.regulatory_deadline_at
        audit(v,order,'authorize_late_execution',grant);v.session.commit();return v.bundle(order)
