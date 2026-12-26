"""Version-bound confirmed demand. Does not write to planning, inventory or orders."""
from datetime import date
import hashlib
import json
from typing import Literal
from uuid import UUID, uuid4

from fastapi import Depends, HTTPException, Query, Response
from fastapi.encoders import jsonable_encoder
from sqlalchemy import text

from app.db.session import service_transaction
from app.schemas.procurement import ProcurementLineCommand, PurchaseDay
from .draft_plans import get_version
from .management import PREFIX, _audit, _edit, _guard
from .registry import catalog_lock, component, component_response, visible_equipment
from .procurement_estimate import source_key, purchase_on, summarize

BASE=PREFIX+'/procurement/{draft_id}/versions/{plan_revision}'
MAX_LINES=1000


def _sheet(v,draft_id,plan_revision,lock):
    return v.session.execute(text('''SELECT * FROM procurement_sheets
        WHERE site_id=:site AND draft_id=:draft AND plan_revision=:revision FOR '''+lock),
        dict(site=v.principal.site_id,draft=draft_id,revision=plan_revision)).mappings().first()


def _require_sheet(v,draft_id,plan_revision):
    sheet=_sheet(v,draft_id,plan_revision,'SHARE')
    if not sheet:
        raise HTTPException(404,'Для этой точной версии плана ведомость ещё не подтверждена')
    return sheet


def _latest(v,sheet):
    return [dict(row) for row in v.session.execute(text('''SELECT DISTINCT ON (source_key) *
        FROM procurement_line_versions WHERE site_id=:site AND sheet_id=:sheet
        ORDER BY source_key,line_revision DESC'''),dict(site=v.principal.site_id,sheet=sheet['sheet_id'])).mappings()]


def line_response(row):
    result=dict(row)
    result['quantity']=f"{row['quantity']:.3f}"
    result['unit_price']=f"{row['unit_price']:.2f}" if row['unit_price'] is not None else None
    policy=PurchaseDay(day=row['purchase_day'],month_end_rule=row['purchase_month_end_rule']) if row['purchase_day'] is not None else None
    result['purchase_day']=policy.model_dump() if policy else None
    result.pop('purchase_month_end_rule')
    result['purchase_on']=purchase_on(row['needed_on'],row['lead_time_months'],policy)
    result['currency']='RUB'
    return jsonable_encoder(result)


def _source_snapshot(v,version,source):
    root=None
    if source.kind=='component':
        part=component(v,source.component_id,True)
        equipment_id=part.equipment_id
        facts=component_response(v,part)
        snapshot=dict(component={key:facts[key] for key in ('component_id','equipment_id','revision','name',
            'position_code','installed_on','removed_on','resource_limit','resource_basis','calendar_resource',
            'current_usage','usage_unit','normative_replacement')})
    else:
        equipment_id=source.equipment_id
        snapshot={}
    if source.occurrence_id is not None:
        root=next((r for r in version['occurrences'] if r.get('occurrence_id')==str(source.occurrence_id)),None)
        if not root or root.get('site_id')!=str(v.principal.site_id) or str(equipment_id) not in root.get('equipment_ids',[]):
            raise HTTPException(422,'Источник должен быть корневой работой этой версии и относиться к выбранному оборудованию')
        snapshot['occurrence']=root
    equipment=visible_equipment(v,equipment_id)
    snapshot['equipment']=dict(equipment_id=str(equipment_id),asset_code=equipment.asset_code,name=equipment.name,revision=equipment.revision)
    snapshot['draft_id']=str(version['draft_id'])
    snapshot['plan_revision']=version['revision']
    return equipment_id,jsonable_encoder(snapshot)


def register_routes(app,views):
    @app.get(BASE)
    def read_sheet(draft_id:UUID,plan_revision:int, response:Response,
        month:str|None=Query(None,pattern=r'^[0-9]{4}-(0[1-9]|1[0-2])$'),
        view:Literal['lines','groups']='lines',offset:int=Query(0,ge=0),limit:int=Query(25,ge=1,le=100),v=Depends(views)):
        _guard(v,'chief_engineer','director',permission='procurement_read',exact=True)
        response.headers['Cache-Control']='private, no-store'
        if plan_revision<1 or (month is not None and month.startswith('0000')):
            raise HTTPException(422,'Нужна точная положительная версия и допустимый месяц')
        with service_transaction(v.session):
            version=get_version(v,draft_id,plan_revision,full=False)
            sheet=_require_sheet(v,draft_id,plan_revision)
            rows=[line_response(row) for row in _latest(v,sheet) if row['active']]
            selected=[row for row in rows if month is None or row['needed_on'] is None or row['needed_on'].startswith(month)]
            summary=summarize(selected)
            items=selected if view=='lines' else summary['groups']
            return dict(sheet=jsonable_encoder(dict(sheet)),plan_title=version['title'],starts_on=version['starts_on'],ends_on=version['ends_on'],
                view=view,month=month,items=items[offset:offset+limit],total=len(items),offset=offset,limit=limit,
                totals=summary['totals'],horizon_totals=summarize(rows)['totals'])

    @app.get(BASE+'/history')
    def history(draft_id:UUID,plan_revision:int,response:Response,
        source_key:str=Query(...,pattern=r'^[a-f0-9]{64}$'),offset:int=Query(0,ge=0),limit:int=Query(25,ge=1,le=100),v=Depends(views)):
        _guard(v,'chief_engineer','director',permission='procurement_read',exact=True)
        response.headers['Cache-Control']='private, no-store'
        if plan_revision<1:raise HTTPException(422,'Нужна точная положительная версия')
        with service_transaction(v.session):
            sheet=_require_sheet(v,draft_id,plan_revision)
            args=dict(site=v.principal.site_id,sheet=sheet['sheet_id'],key=source_key,offset=offset,limit=limit)
            total=v.session.scalar(text('''SELECT count(*) FROM procurement_line_versions
                WHERE site_id=:site AND sheet_id=:sheet AND source_key=:key'''),args)
            rows=v.session.execute(text('''SELECT * FROM procurement_line_versions
                WHERE site_id=:site AND sheet_id=:sheet AND source_key=:key
                ORDER BY line_revision DESC OFFSET :offset LIMIT :limit'''),args).mappings()
            return dict(sheet=jsonable_encoder(dict(sheet)),source_key=source_key,items=[line_response(r) for r in rows],
                total=total,offset=offset,limit=limit)

    @app.put(BASE+'/lines')
    def upsert_line(draft_id:UUID,plan_revision:int,command:ProcurementLineCommand,response:Response,v=Depends(views)):
        response.headers['Cache-Control']='private, no-store'
        if plan_revision<1:raise HTTPException(422,'Нужна точная положительная версия')
        with _edit(v,roles=('chief_engineer','director'),exact_roles=True,permission='confirm_procurement'):
            catalog_lock(v)
            version=get_version(v,draft_id,plan_revision)
            equipment_id,snapshot=_source_snapshot(v,version,command.source)
            sheet=_sheet(v,draft_id,plan_revision,'UPDATE')
            request_sha=hashlib.sha256(json.dumps(dict(draft_id=str(draft_id),plan_revision=plan_revision,
                command=command.model_dump(mode='json')),ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
            args=dict(site=v.principal.site_id,actor=v.principal.user_id,key=command.idempotency_key)
            if sheet:
                args['sheet']=sheet['sheet_id']
                old=v.session.execute(text('''SELECT request_sha256,response_snapshot FROM procurement_command_receipts
                    WHERE site_id=:site AND actor_user_id=:actor AND sheet_id=:sheet AND idempotency_key=:key'''),args).mappings().first()
                if old:
                    if old['request_sha256']!=request_sha:raise HTTPException(409,'Ключ повтора использован для другой потребности')
                    return old['response_snapshot']
            current=sheet['revision'] if sheet else 0
            if current!=command.expected_sheet_revision:
                raise HTTPException(409,'REVISION_CONFLICT: ведомость изменилась; проверьте актуальную редакцию')
            key=source_key(command)
            latest=_latest(v,sheet) if sheet else []
            previous=next((row for row in latest if row['source_key']==key),None)
            if previous is None and len(latest)>=MAX_LINES:
                raise HTTPException(422,'В ведомости не более 1000 уникальных позиций; выберите меньший горизонт')
            sheet_id=sheet['sheet_id'] if sheet else uuid4()
            if sheet:
                v.session.execute(text('UPDATE procurement_sheets SET revision=revision+1 WHERE site_id=:site AND sheet_id=:sheet'),
                    dict(site=v.principal.site_id,sheet=sheet_id))
            else:
                v.session.execute(text('''INSERT INTO procurement_sheets(sheet_id,site_id,draft_id,plan_revision,revision,created_by)
                    VALUES (:sheet,:site,:draft,:plan_revision,1,:actor)'''),
                    dict(sheet=sheet_id,site=v.principal.site_id,draft=draft_id,plan_revision=plan_revision,actor=v.principal.user_id))
            params=command.model_dump(exclude={'expected_sheet_revision','idempotency_key','purchase_day','source'})
            policy=command.purchase_day
            params.update(id=uuid4(),site=v.principal.site_id,sheet=sheet_id,sheet_revision=current+1,
                source_key=key,line_revision=(previous['line_revision'] if previous else 0)+1,equipment=equipment_id,
                source=json.dumps(command.source.model_dump(mode='json')),snapshot=json.dumps(snapshot),
                day=policy.day if policy else None,edge=policy.month_end_rule if policy else None,actor=v.principal.user_id)
            row=v.session.execute(text('''INSERT INTO procurement_line_versions
                (line_version_id,site_id,sheet_id,sheet_revision,source_key,line_revision,source,source_snapshot,equipment_id,
                item_code,modification,unit,name,quantity,quantity_basis,needed_on,unit_price,price_basis,price_on,
                lead_time_months,purchase_day,purchase_month_end_rule,active,recorded_by)
                VALUES (:id,:site,:sheet,:sheet_revision,:source_key,:line_revision,CAST(:source AS jsonb),CAST(:snapshot AS jsonb),:equipment,
                :item_code,:modification,:unit,:name,:quantity,:quantity_basis,:needed_on,:unit_price,:price_basis,:price_on,
                :lead_time_months,:day,:edge,:active,:actor) RETURNING *'''),params).mappings().one()
            result=dict(sheet_id=str(sheet_id),draft_id=str(draft_id),plan_revision=plan_revision,sheet_revision=current+1,line=line_response(row))
            _audit(v,'procurement_sheets',sheet_id,'confirm_demand',dict(before_line=line_response(previous) if previous else None,after=result))
            v.session.execute(text('''INSERT INTO procurement_command_receipts(site_id,actor_user_id,sheet_id,idempotency_key,request_sha256,response_snapshot)
                VALUES (:site,:actor,:sheet,:key,:sha,CAST(:response AS jsonb))'''),
                dict(site=v.principal.site_id,actor=v.principal.user_id,sheet=sheet_id,key=command.idempotency_key,sha=request_sha,response=json.dumps(result)))
            return result
