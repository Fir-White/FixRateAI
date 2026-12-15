"""Only explicitly provisioned, single-site school accounts can receive simulations."""
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
import json
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import text

from app.scheduling.training_plan import segments
from .assignments import lock_workers
from .management import _audit


def roster(v,lock=False):
    query="""SELECT slot,user_id FROM training_site_workers w JOIN sites USING(site_id)
        WHERE site_id=:site AND is_training AND sites.is_active ORDER BY slot"""
    args=dict(site=v.principal.site_id)
    rows=v.session.execute(text(query+(" FOR UPDATE OF w" if lock else "")),args).all()
    if len(rows)!=3:
        return {}
    if lock:
        lock_workers(v,{r.user_id for r in rows})
    valid=v.session.scalars(text("""SELECT m.user_id FROM site_memberships m JOIN users u USING(user_id)
        JOIN training_site_workers w USING(site_id,user_id)
        WHERE site_id=:site AND m.is_active AND u.is_active AND m.role='technician'
        AND NOT EXISTS (SELECT FROM site_memberships other WHERE other.user_id=m.user_id
                        AND other.site_id<>m.site_id AND other.is_active)"""),args).all()
    return {r.slot:r.user_id for r in rows} if len(valid)==3 else {}


def fingerprint(workers):
    return sha256(str(sorted(workers.items())).encode()).hexdigest() if workers else None


def dispatch(v,source,plan,expected):
    db=v.session
    site=v.principal.site_id
    workers=roster(v,True)
    if not workers or expected!=fingerprint(workers):
        raise HTTPException(409,"Для выдачи нужен действующий состав учебного объекта. Обновите план.")
    if source["timezone"]!=v.principal.timezone or not source["system"]:
        raise HTTPException(409,"Сверьте систему и часовой пояс объекта.")
    jobs=plan["jobs"]
    if sorted(j["id"] for j in jobs)!=sorted(j["id"] for j in segments(source)):
        raise HTTPException(409,"Изменился состав работ.")
    zone=ZoneInfo(source["timezone"])
    intervals={}
    busy=db.execute(text("""SELECT user_id,start_at,end_at FROM work_assignments
        WHERE user_id=ANY(:ids) AND status IN ('assigned','active')"""),dict(ids=list(workers.values()))).all()
    for j in jobs:
        start,end=[datetime.fromisoformat(j[k]).replace(tzinfo=zone) for k in ("start","end")]
        user=workers[j["worker"]]
        if any(u==user and (not a or not b or a<end and b>start) for u,a,b in busy):
            raise HTTPException(409,"У учебного исполнителя уже есть назначение. Наряды не выданы.")
        intervals[j["id"]]=(user,start,end)
    args=dict(site=site,sha=source["sha256"],name=source["system"])
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),dict(key=f"catalog:{site}"))
    if db.scalar(text("""SELECT 1 FROM work_orders WHERE site_id=:site
            AND operation_snapshot->>'training_source'=:sha LIMIT 1"""),args):
        raise HTTPException(409,"Наряды по этой книге уже выданы.")
    system=source["system_id"]
    checks=[]
    templates={}
    for task in source["tasks"]:
        op=task["operation_id"]
        if op in templates:
            continue
        check=uuid4()
        prompt=f"Учебная проверка: {task['title']}"
        templates[op]=(op,check,prompt)
        checks.append(dict(site=site,op=op,check=check,prompt=prompt))
    db.execute(text("""INSERT INTO checklist_templates(site_id,operation_template_id,checklist_template_id,item_code,prompt,input_kind)
        VALUES (:site,:op,:check,'school-report',:prompt,'text')
        ON CONFLICT (site_id,operation_template_id,item_code,template_version) DO NOTHING"""),checks)
    templates={str(r.operation_template_id):(r.operation_template_id,r.checklist_template_id,r.prompt)
        for r in db.execute(text("""SELECT operation_template_id,checklist_template_id,prompt FROM checklist_templates
            WHERE site_id=:site AND operation_template_id=ANY(CAST(:ops AS uuid[]))
            AND item_code='school-report' AND template_version=1 AND input_kind='text' AND is_required FOR SHARE"""),
            dict(site=site,ops=list(templates)))}
    if len(templates)!=len(checks):
        raise HTTPException(409,"Изменились учебные чек-листы.")
    orders=[]
    for j in jobs:
        op,check,prompt=templates[j["operation_id"]]
        user,start,end=intervals[j["id"]]
        identity=uuid4()
        j["task_id"]=str(identity)
        snapshot=dict(data_origin="synthetic_demo",training_source=args["sha"],training_segment=j["id"],
            analysis_id=plan["analysis_id"],revision=plan["revision"],row=j["row"],sheet=source["source"],
            training_slot=j["worker"],points=j.get("points"),minutes=j["minutes"],operation_template_id=str(op),
            planning_duration_minutes=j["duration"],norm_unit="elapsed_hour",
            title=f"Учебный · {j['order']} · {j['title']}",code=j["order"],maintenance_type=j["kind"],
            checklist=[dict(id=str(check),text=prompt,answerKind="text",unit=None,required=True,
                            visualVerifiability="not_verifiable",photoRequired=False)])
        orders.append(dict(site=site,id=identity,system=system,actor=v.principal.user_id,user=user,
            start=start,end=end,hours=Decimal(str(j["minutes"]))/60,snapshot=json.dumps(snapshot,default=str)))
    db.execute(text("""INSERT INTO work_orders(site_id,work_order_id,system_id,origin,status,created_by,
        planned_start_at,planned_end_at,required_people_snapshot,norm_hours_snapshot,norm_hours_basis_snapshot,operation_snapshot)
        VALUES (:site,:id,:system,'manual','assigned',:actor,:start,:end,1,:hours,'per_person',CAST(:snapshot AS jsonb))"""),orders)
    db.execute(text("""INSERT INTO work_assignments(site_id,work_order_id,user_id,assigned_by,start_at,end_at,reason)
        VALUES (:site,:id,:user,:actor,:start,:end,'Учебная симуляция, не производственный допуск')"""),orders)
    for order in orders:
        _audit(v,"work_orders",order["id"],"training_assign",dict(analysis_id=plan["analysis_id"],revision=plan["revision"]))
