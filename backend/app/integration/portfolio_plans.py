"""Immutable drafts from the reviewed common requirements ledger.

Regulations retain real binding/rule/edition IDs. No live orders are written.
"""
from datetime import datetime,time,timedelta
from decimal import Decimal
from typing import Annotated
from uuid import UUID,uuid4,uuid5
from zoneinfo import ZoneInfo
import json
from fastapi import Depends,HTTPException,Query,Response
from pydantic import Field
from sqlalchemy import text
from app.schemas.draft_plans import DraftList,DraftRecord,WorkOccurrence,WorkSegment
from app.schemas.portfolio import AssembleMonthlyDraft,DraftRevisionRef,MonthlyDraftCheck,PortfolioInput,PortfolioPreview,SavePortfolio,WorkbookEvidencePage
from app.scheduling.draft_generator import expand
from app.scheduling.draft_validator import digest
from . import requirements
from .draft_plans import clean,checked,persist,metadata,get_version,_lock_catalog,EDIT_ROLES
from .catalog_imports import READ_ROLES
from .management import PREFIX,_guard,_edit
from .assignment import local_time
from .workbook_mark_evidence import verify_evidence
from .workbooks import lock_book, require_editor
from sqlalchemy.orm import Session
from .projections import Views
from .monthly_draft_check import saved_monthly_check
from .monthly_draft_assembly import assemble, protected_assembly_receipt

BASE=PREFIX+'/portfolio-plans'
GENERATOR_VERSION='portfolio-occurrences-v1'
MonthRevision = Annotated[str, Field(pattern=r'^[0-9a-fA-F-]{36}:[1-9][0-9]{0,9}$')]


def capture(v,request):
    result,items,facts,issues=requirements.preview(v,request.requirements,capture=True)
    equipment={str(row['equipment']['equipment_id']):row['equipment'] for row in facts.get('bindings',[])}
    if 'catalog' in facts:equipment.update(facts['catalog']['source']['equipment'])
    entries=[x.model_dump(mode='json',exclude={'execution_slot'} if x.execution_slot in (None,1) else set()) for x in items]
    source=clean(dict(site_id=v.principal.site_id,timezone=result['timezone'],equipment=equipment,summary=result['summary'],
        requirements=entries,facts=facts,issues=issues))
    # The read-only ledger hashes its observation day. A saved future plan must
    # survive midnight when the actual facts and requirement states did not
    # change; overdue transitions and newly accepted/issued work still differ.
    source['requirements_sha256']=digest(source)
    return source


def generate(v,request):
    creation=None
    if request.workspace_scope is not None:
        from .workspace_composition import verify_creation_scope
        creation=verify_creation_scope(v,request)
    source=capture(v,request);roots=[];segments=[]
    issues=[dict(code=x['code'],message=(x.get('source_label','')+': ' if x.get('source_label') else '')+x['message'],row_number=x.get('source_row')) for x in source['issues']]
    new={x['requirement_id']:x for x in source['requirements'] if x['state']=='new'}
    if any(x['state']=='review' for x in source['requirements']):
        issues.append(dict(code='REQUIREMENTS_REVIEW',message='Уточните все спорные обязательства выбранного состава'))
    bindings={str(x['binding']['binding_id']):x for x in source['facts'].get('bindings',[])}
    tz=ZoneInfo(source['timezone'])
    for x in new.values():
        if x['source_kind']!='regulation':continue
        fact=bindings[x['binding_id']];rule=fact['rule'];parameters=rule['schedule_parameters']
        try:
            left=local_time(datetime.combine(datetime.fromisoformat(x['earliest_date']).date(),time.min),tz)
            right=local_time(datetime.combine(datetime.fromisoformat(x['due_date']).date()+timedelta(days=1),time.min),tz)
        except HTTPException:
            issues.append(dict(code='LOCAL_TIME_AMBIGUOUS',message='Переход часового пояса требует уточнения допустимых дат'));continue
        if x['person_hours'] is None or not parameters.get('planning_duration_minutes'):
            issues.append(dict(code='NORM_UNCONFIRMED',message='Подтвердите норму и длительность регламентной работы'));continue
        root=WorkOccurrence(occurrence_id=x['requirement_id'],site_id=source['site_id'],import_id=None,source_row=None,decision_revision=None,
            source_kind='regulation',binding_id=x['binding_id'],rule_id=x['rule_id'],regulation_id=x['regulation_id'],
             source_sha256=digest(fact),parser_version='approved-regulation-v1',source_cells=[],source_date=x['source_date'],source_slot='whole_day',
             execution_slot=x.get('execution_slot',1) if parameters.get('executions_per_day',1)>1 else None,
            date_basis='accepted_history' if parameters.get('calendar_basis',parameters.get('basis'))=='after_accepted_completion' else 'regulation_rule',
            title=x['title'],operation_code=x['operation_code'],maintenance_type=x['maintenance_type'],interpretation='ALLOWED_WINDOW',
            equipment_ids=x['equipment_ids'],earliest_date=x['earliest_date'],latest_date=x['due_date'],allowed_intervals=[dict(start_at=left,end_at=right)],
            total_person_hours=x['person_hours'],crew_size=x['crew_size'],splittable=False,min_segment_minutes=None,
            minimum_duration_minutes=parameters['planning_duration_minutes'],qualification_ids=x['qualification_ids'],qualifications_confirmed=True,
            included_rows=[],norm_ref=parameters.get('methodology_ref') or rule['source_ref'],norm_scope='per_asset',policy_note=x['explanation'])
        roots.append(root);segments.append(WorkSegment(segment_id=uuid5(root.occurrence_id,'initial:0'),occurrence_id=root.occurrence_id,
            equipment_ids=root.equipment_ids,person_hours=root.total_person_hours))
    if request.requirements.catalog:
        frozen=source['facts']['catalog']['source']
        # JSON snapshots have string object keys; the catalog generator uses row numbers.
        frozen=dict(frozen,operations={int(k):val for k,val in frozen['operations'].items()},decisions={int(k):val for k,val in frozen['decisions'].items()})
        catalog_roots,catalog_segments,_=expand(frozen,request.requirements.catalog)
        roots.extend(r for r in catalog_roots if str(r.occurrence_id) in new)
        segments.extend(s for s in catalog_segments if str(s.occurrence_id) in new)
    if not roots:issues.append(dict(code='NO_NEW_OCCURRENCES',message='Нет новых подтверждённых работ для сохранения'))
    if len(roots)>5000 or len(segments)>10000:raise HTTPException(422,'Сократите горизонт или состав черновика')
    normalized=request.model_dump(mode='json');normalized['requirements']['binding_ids'].sort()
    if normalized['requirements']['catalog']:normalized['requirements']['catalog']['row_numbers'].sort()
    snapshot=dict(generator_version=GENERATOR_VERSION,input=normalized,source=source,source_digest=digest(source))
    if creation is not None:
        snapshot["workspace_creation"]=creation
    if request.workbook_evidence:
        snapshot['workbook_evidence']=verify_evidence(v,request.workbook_evidence,source,{str(root.occurrence_id) for root in roots})
    if len(json.dumps(snapshot).encode())>24*1024*1024:raise HTTPException(422,'Снимок слишком велик: сократите горизонт или состав')
    preview=dict(input_sha256=digest(dict(snapshot=snapshot,actor=str(v.principal.user_id))),generator_version=GENERATOR_VERSION,
        total_occurrences=len(roots),total_segments=len(segments),total_person_hours=sum((r.total_person_hours for r in roots),Decimal(0)),
        selected_rows=source['summary']['selected_catalog_rows'],unselected_rows=source['summary']['unselected_catalog_rows'],
        can_save=bool(roots) and not issues and source['summary']['complete'],issues=issues[:25],total_issues=len(issues),items=roots[:25],
        excluded_occurrences=sum(x['state'] in ('existing','fulfilled') for x in source['requirements']),requirements_sha256=source['requirements_sha256'])
    if 'workbook_evidence' in snapshot:
        preview['workbook_evidence']=snapshot['workbook_evidence']
    return preview,snapshot,roots,segments


def _saved_receipt(v,response,key,request_sha):
    row=v.session.execute(text("""SELECT draft_id,revision,request_sha256 FROM planning_draft_versions
        WHERE site_id=:site AND idempotency_key=:key"""),
        dict(site=v.principal.site_id,key=key)).mappings().first()
    if row is None:
        return None
    if row['request_sha256']!=request_sha:
        raise HTTPException(409,'Этот ключ повтора уже использован для другого запроса')
    response.status_code=200
    return metadata(get_version(v,row['draft_id'],row['revision'],full=False))


def register_routes(app,views):
    @app.post(BASE+'/preview',response_model=PortfolioPreview)
    def preview(command:PortfolioInput,response:Response,v=Depends(views)):
        _guard(v,*EDIT_ROLES,permission='edit_plan');response.headers['Cache-Control']='private, no-store'
        if command.workspace_scope is not None:
            require_editor(v)
            engine=v.session.get_bind().execution_options(isolation_level="REPEATABLE READ",postgresql_readonly=True)
            with Session(engine) as session:
                return generate(Views(session,v.models,v.principal),command)[0]
        return generate(v,command)[0]

    @app.post(BASE,response_model=DraftRecord,status_code=201)
    def create(command:SavePortfolio,response:Response,v=Depends(views)):
        response.headers['Cache-Control']='private, no-store'
        with _edit(v,roles=EDIT_ROLES,exact_roles=True,permission='edit_plan'):
            request_sha=digest(dict(actor=str(v.principal.user_id),command=command.model_dump(mode='json')))
            key=command.idempotency_key
            context=command.input.workspace_scope
            if command.input.workbook_evidence or context is not None:
                require_editor(v)
                # Match C1/PПР lock order. An exact completed retry does not depend on the workbook still existing.
                replay=_saved_receipt(v,response,key,request_sha)
                if replay is not None:
                    return replay
                books={item.book_id for item in command.input.workbook_evidence}
                if context is not None:
                    from .planning_workspaces import _row
                    workspace=_row(v,context.workspace_id)
                    if workspace["revision"]!=context.expected_revision:
                        replay=_saved_receipt(v,response,key,request_sha)
                        if replay is not None:
                            return replay
                        raise HTTPException(409,"Подготовка изменилась. Повторите проверку состава.")
                    books.update(UUID(ref["book_id"]) for ref in workspace["source_refs"])
                try:
                    for book_id in sorted(books):
                        lock_book(v,book_id)
                except HTTPException as error:
                    # The initial save can commit while this request waits behind deletion.
                    if error.status_code==404:
                        replay=_saved_receipt(v,response,key,request_sha)
                        if replay is not None:
                            return replay
                    raise
            _lock_catalog(v)
            replay=_saved_receipt(v,response,key,request_sha)
            if replay is not None:
                return replay
            if context is not None:
                # The exact association is written atomically with the new immutable draft.
                workspace=_row(v,context.workspace_id,lock=True)
                if workspace["revision"]!=context.expected_revision:
                    raise HTTPException(409,"Подготовка изменилась. Повторите проверку состава.")
            result,snapshot,roots,segments=generate(v,command.input)
            if result['input_sha256']!=command.preview_sha256:raise HTTPException(409,'Состав или пользователь изменились. Повторите предпросмотр')
            if not result['can_save']:raise HTTPException(422,'Уточните замечания выбранного состава перед сохранением')
            report,facts=checked(v,snapshot,roots,segments,capture=True)
            record=persist(v,draft_id=uuid4(),revision=1,title=command.title,reason=command.reason,snapshot=snapshot,
                sha=result['input_sha256'],occurrences=roots,segments=segments,report=report,resource_snapshot=facts,
                key=command.idempotency_key,request_sha=request_sha)
            if context is not None:
                v.session.execute(text("""UPDATE planning_workspaces SET
                    selected_draft_id=:draft,selected_revision=:revision,selected_for_revision=revision+1,
                    selected_scope_sha256=:sha,revision=revision+1,updated_by=:actor,updated_at=clock_timestamp()
                    WHERE site_id=:site AND workspace_id=:workspace"""),
                    dict(site=v.principal.site_id,workspace=context.workspace_id,draft=record["draft_id"],
                         revision=record["revision"],sha=context.scope_sha256,actor=v.principal.user_id))
                from .management import _audit
                _audit(v,"planning_workspaces",context.workspace_id,"select_monthly_plan",
                       dict(draft_id=str(record["draft_id"]),plan_revision=record["revision"],
                            revision=context.expected_revision+1,scope_sha256=context.scope_sha256))
        return record

    @app.get(BASE,response_model=DraftList)
    def listing(response:Response,offset:int=Query(0,ge=0,le=1000000),v=Depends(views)):
        _guard(v,*READ_ROLES);params=dict(site=v.principal.site_id,offset=offset)
        rows=v.session.execute(text('''SELECT d.*,u.full_name AS author_name FROM
            (SELECT DISTINCT ON (draft_id) draft_id,revision,parent_revision,import_id,title,starts_on,ends_on,created_at,created_by,reason,input_sha256,summary
            FROM planning_draft_versions WHERE site_id=:site AND import_id IS NULL ORDER BY draft_id,revision DESC) d
            JOIN users u ON u.user_id=d.created_by ORDER BY d.created_at DESC,d.draft_id LIMIT 25 OFFSET :offset'''),params).mappings().all()
        total=v.session.scalar(text('SELECT count(DISTINCT draft_id) FROM planning_draft_versions WHERE site_id=:site AND import_id IS NULL'),params)
        response.headers['Cache-Control']='private, no-store'
        return dict(items=[metadata(r) for r in rows],total=total)

    @app.get(BASE+'/{identity}/monthly-check',response_model=MonthlyDraftCheck,response_model_exclude_none=True)
    def monthly_check(identity:UUID,response:Response,
                      annual_revision:int=Query(ge=1,le=2_147_483_647),
                      months:list[MonthRevision]=Query(min_length=1,max_length=12,description='Повторяемый draft_id:revision'),
                      v=Depends(views)):
        _guard(v,*READ_ROLES)
        try:
            refs=[]
            for value in months:
                draft,revision=value.split(':')
                refs.append(DraftRevisionRef(draft_id=UUID(draft),revision=int(revision)))
        except ValueError:
            raise HTTPException(422,'Укажите точные версии месяцев в формате draft_id:revision') from None
        response.headers['Cache-Control']='private, no-store'
        return saved_monthly_check(v,DraftRevisionRef(draft_id=identity,revision=annual_revision),refs)

    @app.post(BASE+'/{identity}/monthly-assembly',response_model=DraftRecord,status_code=201)
    def monthly_assembly(identity:UUID,command:AssembleMonthlyDraft,response:Response,v=Depends(views)):
        response.headers['Cache-Control']='private, no-store'
        with _edit(v,roles=EDIT_ROLES,exact_roles=True,permission='edit_plan'):
            _lock_catalog(v)
            normalized=command.model_dump(mode='json')
            normalized['months'].sort(key=lambda row: (row['draft_id'],row['revision']))
            request_sha=digest(dict(action='monthly_assembly',actor=str(v.principal.user_id),
                                    annual=str(identity),command=normalized))
            receipt=_saved_receipt(v,response,command.idempotency_key,request_sha)
            if receipt is not None:
                protected_assembly_receipt(v,receipt)
                return receipt
            return assemble(v,DraftRevisionRef(draft_id=identity,revision=command.annual_revision),command,request_sha)

    @app.get(BASE+'/{identity}/workbook-evidence',response_model=WorkbookEvidencePage)
    def workbook_evidence(identity:UUID,response:Response,revision:int=Query(ge=1),v=Depends(views)):
        _guard(v,*READ_ROLES)
        require_editor(v)
        found=v.session.execute(text("""SELECT source_snapshot->'workbook_evidence' AS evidence
            FROM planning_draft_versions WHERE site_id=:site AND draft_id=:id AND revision=:rev AND import_id IS NULL"""),
            dict(site=v.principal.site_id,id=identity,rev=revision)).mappings().first()
        if found is None:
            raise HTTPException(404,'Версия общего плана не найдена.')
        response.headers['Cache-Control']='private, no-store'
        return dict(items=found['evidence'] or [])
