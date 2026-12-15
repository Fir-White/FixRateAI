"""Source facts, not approved rules. The parent analysis owns access and revocation."""
import json
from decimal import Decimal
from hashlib import sha256
from uuid import uuid4
from fastapi import HTTPException
from sqlalchemy import text

from app.document_analysis.source_calendar import source_calendar
from app.schemas.registry import SystemCreate
from .management import _audit,save_system


def register_school_source(v,analysis,content,checksum):
    """Part of the upload transaction. A worksheet cannot enable school mode."""
    db,site=v.session,v.principal.site_id
    params=dict(site=site,id=analysis)
    if not db.scalar(text("SELECT is_training FROM sites WHERE site_id=:site"),params):
        return
    if db.scalar(text("SELECT true FROM site_source_calendars WHERE site_id=:site AND analysis_id=:id"),params):
        return
    try:
        plan=source_calendar(bytes(content),checksum)
    except (ValueError,KeyError,OverflowError):
        return  # Keep the document; the preview exposes invalid calendar parameters.
    if not plan:
        return
    store(db,site,analysis,plan)
    if not plan["tasks"] or not plan.get("system") or len(plan["system"])>256:
        return
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),dict(key=f"catalog:{site}"))
    systems=db.execute(text("""SELECT system_id,revision,is_active FROM engineering_systems
        WHERE site_id=:site AND lower(name)=lower(:name) FOR SHARE"""),dict(params,name=plan["system"])).all()
    if len(systems)>1 or systems and not systems[0].is_active:
        return
    types=dict(db.execute(text("SELECT code,maintenance_type_id FROM maintenance_types")).all())
    pending={}
    rows=[]
    for task in plan["tasks"]:
        kind=task["kind"].upper().replace("ТО","TO")
        type_id=types.get(kind) or types.get("DEMO-"+kind)
        if kind not in ("TO1","TO2","TO3") or not type_id:
            continue
        # A reusable template describes the work, not a particular month or its marks.
        identity=[kind,task["section"],task["title"],[p["title"] for p in task["parts"]]]
        code="EDU-"+sha256(json.dumps(identity,ensure_ascii=False).encode()).hexdigest()
        pending[code]=dict(code=code,title=task["title"],kind=type_id)
        rows.append((task["row"],code))
    if not pending:
        return
    if systems:
        system,revision,_=systems[0]
    else:
        system=save_system(v,SystemCreate(name=plan["system"],
            code="EDU-"+sha256(plan["system"].encode()).hexdigest()[:20]))["id"]
        revision=1
    params.update(system=system,sysrev=revision,sheet=plan["source"])
    existing={r.code:r for r in db.execute(text("""SELECT code,operation_template_id,title,maintenance_type_id,
            metadata_revision,is_active FROM operation_templates
            WHERE site_id=:site AND system_id=:system AND code=ANY(:codes) FOR SHARE"""),
            dict(params,codes=list(pending)))}
    create=[]
    bindings={}
    for code,item in pending.items():
        previous=existing.get(code)
        if previous:
            if (previous.is_active and previous.title==item["title"] and previous.maintenance_type_id==item["kind"]):
                bindings[code]=(previous.operation_template_id,previous.metadata_revision)
        else:
            op=uuid4()
            bindings[code]=(op,1)
            create.append(dict(item,site=site,system=system,op=op))
    if create:
        db.execute(text("""INSERT INTO operation_templates(site_id,system_id,operation_template_id,code,title,maintenance_type_id)
            VALUES (:site,:system,:op,:code,:title,:kind)"""),create)
        for item in create:
            _audit(v,"operation_templates",item["op"],"import_school_operation",
                   dict(analysis_id=str(analysis),source_sha256=checksum,system_id=str(system)))
    links=[dict(params,row=row,op=bindings[code][0],rev=bindings[code][1]) for row,code in rows if code in bindings]
    if links:
        db.execute(text("""UPDATE site_source_operations SET system_id=:system,system_revision=:sysrev,
            operation_template_id=:op,operation_revision=:rev WHERE site_id=:site AND analysis_id=:id
            AND sheet=:sheet AND source_row=:row"""),links)


def bind_registry(db,params,plan,*,lock=False):
    """Use registered identities for every action, not just dispatch."""
    if not db.scalar(text("SELECT is_training FROM sites WHERE site_id=:site"),params):
        return
    query="""SELECT f.source_row,f.operation_template_id,f.system_id,o.title,s.name
        FROM site_source_operations f JOIN operation_templates o USING(site_id,system_id,operation_template_id)
        JOIN engineering_systems s USING(site_id,system_id)
        WHERE f.site_id=:site AND f.analysis_id=:id AND f.sheet=:sheet
        AND s.is_active AND o.is_active AND s.revision=f.system_revision
        AND o.metadata_revision=f.operation_revision AND o.title=f.operation->>'title'
        AND lower(s.name)=lower(:name) ORDER BY f.source_row"""
    found={r.source_row:r for r in db.execute(text(query+(" FOR SHARE OF f,o,s" if lock else "")),
        dict(params,sheet=plan["source"],name=plan.get("system")))}
    missing=[]
    for task in plan["tasks"]:
        record=found.get(task["row"])
        if not record:
            missing.append(str(task["row"]))
            continue
        plan["system"]=record.name
        plan["system_id"]=str(record.system_id)
        task.update(operation_id=str(record.operation_template_id),title=record.title)
    if missing:
        plan["registry_issue"]="Проверьте систему, вид ТО или изменения в реестре. Строки: "+", ".join(missing)
        if lock:
            raise HTTPException(409,plan["registry_issue"])
    plan["registered_count"]=len(found)


def store(db,site,analysis,plan):
    if not plan:
        return
    basis={k:v for k,v in plan.items() if k not in ("tasks","excluded")}
    params=dict(site=site,id=analysis,basis=json.dumps(basis,default=str))
    if not db.scalar(text("""INSERT INTO site_source_calendars(site_id,analysis_id,basis)
        VALUES (:site,:id,CAST(:basis AS jsonb)) ON CONFLICT DO NOTHING RETURNING true"""),params):
        return
    rows=[dict(site=site,id=analysis,sheet=op.get("sheet",plan["source"]),row=op["row"],
               data=json.dumps(op,default=str)) for op in plan["tasks"]+plan["excluded"]]
    if rows:
        db.execute(text("""INSERT INTO site_source_operations(site_id,analysis_id,sheet,source_row,operation)
            VALUES (:site,:id,:sheet,:row,CAST(:data AS jsonb))"""),rows)


def load(db,params,checksum):
    plan=db.scalar(text("""SELECT basis FROM site_source_calendars
        WHERE site_id=:site AND analysis_id=:id"""),params)
    if not plan or plan["sha256"]!=checksum:
        return None
    plan.update(tasks=[],excluded=[])
    for op in db.execute(text("""SELECT operation FROM site_source_operations
            WHERE site_id=:site AND analysis_id=:id ORDER BY sheet,source_row"""),params).scalars():
        plan["excluded" if "reason" in op else "tasks"].append(op)
    for item in [plan,*plan["tasks"],*plan["excluded"],*plan["days"],
                 *(job for day in plan["days"] for job in day["jobs"])]:
        for key in ("minutes","reserve"):
            if item.get(key) is not None:
                item[key]=Decimal(item[key])
    return plan
