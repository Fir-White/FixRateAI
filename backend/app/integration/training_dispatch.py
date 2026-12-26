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
from .training_order_replacement import (
    cancel_unstarted_training_orders,
    format_blocking_orders_message,
    format_foreign_conflict_message,
    format_replace_confirmation_message,
    inspect_previous_orders,
)


def roster(v,lock=False):
    args=dict(site=v.principal.site_id)
    is_training=v.session.scalar(text("SELECT is_training FROM sites WHERE site_id=:site AND is_active"),args)
    if is_training is None:
        return {}
    if is_training:
        query="""SELECT slot,user_id FROM training_site_workers w JOIN sites USING(site_id)
            WHERE site_id=:site AND is_training AND sites.is_active ORDER BY slot"""
        rows=v.session.execute(text(query+(" FOR UPDATE OF w" if lock else "")),args).all()
        if not rows:
            return {}
        if lock:
            lock_workers(v,{r.user_id for r in rows})
        valid=set(v.session.scalars(text("""SELECT m.user_id FROM site_memberships m JOIN users u USING(user_id)
            JOIN training_site_workers w USING(site_id,user_id)
            WHERE site_id=:site AND m.is_active AND u.is_active AND m.role IN ('executor','technician')
            AND NOT EXISTS (SELECT FROM site_memberships other WHERE other.user_id=m.user_id
                            AND other.site_id<>m.site_id AND other.is_active)"""),args).all())
        if not valid or valid!={r.user_id for r in rows}:
            return {}
        return {r.slot:r.user_id for r in rows}
    return {}


def available_workers(v):
    """All active employees available on each working day (model A).

    The training allowlist is authoritative when provisioned. For site previews
    without an allowlist we expose active executor memberships, or one
    conditional worker so a draft can still be calculated without a roster.
    """
    site=v.principal.site_id
    workers=roster(v)
    if workers:
        names=dict(v.session.execute(text("SELECT user_id,full_name FROM users WHERE user_id=ANY(CAST(:ids AS uuid[]))"),
            dict(site=site,ids=list(workers.values()))).all())
        return [dict(slot=slot,name=names.get(identity) or f'Сотрудник {slot}')
                for slot,identity in sorted(workers.items())]
    rows=v.session.execute(text("""SELECT m.user_id,u.full_name FROM site_memberships m JOIN users u USING(user_id)
        WHERE m.site_id=:site AND m.is_active AND u.is_active AND m.role IN ('executor','technician')
        ORDER BY u.full_name,u.user_id"""),dict(site=site)).all()
    if rows:
        return [dict(slot=index,name=row.full_name)
                for index,row in enumerate(rows,1)]
    return [dict(slot=1,name='Сотрудник 1')]


def _service_target_and_instructions(system_name: str, task: dict | None, selected_points: list[int] | None):
    if not task:
        return system_name, None
    parts = task.get("parts") or []
    point_titles = [
        p["title"]
        for p in parts
        if p.get("hours") and (not selected_points or p["row"] in selected_points)
    ]
    check_titles = [p["title"] for p in parts if not p.get("hours")]
    if point_titles and len(parts) > 1:
        shown = ", ".join(point_titles[:4])
        if len(point_titles) > 4:
            shown += f" (+{len(point_titles) - 4})"
        target = f"{system_name} · {shown}"
    elif task.get("section"):
        target = f"{system_name} · {task['section']}"
    else:
        target = system_name

    lines = []
    if check_titles and len(parts) > 1:
        lines.append("Проверки по комплексу:")
        lines.extend(f"• {c}" for c in check_titles)
    if point_titles and len(parts) > 1:
        lines.append("Обслуживаемые узлы / точки:")
        lines.extend(f"• {pt}" for pt in point_titles)
    return target, ("\n".join(lines) if lines else None)


def fingerprint(workers):
    return sha256(str(sorted(workers.items())).encode()).hexdigest() if workers else None


def dispatch(v,source,plan,expected,*,replace_previous_orders=False):
    db=v.session
    site=v.principal.site_id
    jobs=plan["jobs"]
    crews={t["row"]: max(1, int(t.get("crew") or 1)) for t in source["tasks"]}
    for job in jobs:
        crew=crews.get(job["row"],1)
        if crew>1:
            raise HTTPException(409,f"Строка {job['row']} требует {crew} исполнителей одновременно; "
                                     "учебная выдача одним сотрудником невозможна. Уточните состав бригады.")
    args=dict(site=site,sha=source["sha256"],name=source["system"])
    # Lock order: catalog:{site} -> roster(v, True) -> FOR UPDATE OF o (work_orders).
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),dict(key=f"catalog:{site}"))
    is_training=bool(db.scalar(text("SELECT is_training FROM sites WHERE site_id=:site"),dict(site=site)))
    workers=roster(v,True)
    if not workers or expected!=fingerprint(workers):
        raise HTTPException(409,"Проверьте состав учебных сотрудников и обновите план.")
    if source["timezone"]!=v.principal.timezone or not source["system"]:
        raise HTTPException(409,"Сверьте систему и часовой пояс объекта.")
    if sorted(j["id"] for j in jobs)!=sorted(j["id"] for j in segments(source)):
        raise HTTPException(409,"Изменился состав работ.")
    prev=inspect_previous_orders(db,site,plan["analysis_id"],source["source"],lock=True)
    if prev["blocking"]>0:
        raise HTTPException(409,format_blocking_orders_message(prev["blocking_orders"],prev["version"]))
    if prev["replaceable"]>0 and not replace_previous_orders:
        raise HTTPException(409,format_replace_confirmation_message(prev["replaceable"],prev["version"]))
    replaceable_ids=set(prev["replaceable_ids"])
    zone=ZoneInfo(source["timezone"])
    intervals={}
    busy_rows=db.execute(text("""SELECT wa.work_order_id,wa.site_id,wa.user_id,wa.start_at,wa.end_at,
            u.full_name AS worker_name,
            o.operation_snapshot->>'code' AS order_code,
            o.operation_snapshot->>'title' AS order_title
        FROM work_assignments wa
        LEFT JOIN users u ON u.user_id=wa.user_id
        LEFT JOIN work_orders o ON o.site_id=wa.site_id AND o.work_order_id=wa.work_order_id
        WHERE wa.user_id=ANY(:ids) AND wa.status IN ('assigned','active')"""),
        dict(ids=list(workers.values()))).mappings().all()
    busy=[row for row in busy_rows if row["work_order_id"] not in replaceable_ids]
    for j in jobs:
        start,end=[datetime.fromisoformat(j[k]).replace(tzinfo=zone) for k in ("start","end")]
        user=workers[j["worker"]]
        conflict=next(
            (row for row in busy if row["user_id"]==user and (not row["start_at"] or not row["end_at"] or row["start_at"]<end and row["end_at"]>start)),
            None,
        )
        if conflict is not None:
            raise HTTPException(409,format_foreign_conflict_message(
                worker_name=conflict["worker_name"],
                start_at=conflict["start_at"],
                end_at=conflict["end_at"],
                same_site=conflict["site_id"]==site,
                order_code=conflict["order_code"],
                order_title=conflict["order_title"],
                zone=zone,
            ))
        intervals[j["id"]]=(user,start,end)
    if db.scalar(text("""SELECT 1 FROM work_orders WHERE site_id=:site
            AND status<>'cancelled'
            AND operation_snapshot->>'training_source'=:sha LIMIT 1"""),args):
        raise HTTPException(409,"Наряды по этой книге уже выданы.")
    superseded=cancel_unstarted_training_orders(
        v,
        prev["replaceable_ids"],
        audit_action="training_superseded",
        audit_payload_builder=lambda _wid: dict(
            analysis_id=prev["analysis_id"],
            superseded_by_analysis_id=plan["analysis_id"],
            superseded_by_revision=plan["revision"],
            book_id=prev.get("book_id"),
            from_version=prev.get("version"),
            to_version=prev.get("current_version"),
        ),
    )
    system=source["system_id"]
    checks=[]
    templates={}
    tasks_by_row={t["row"]:t for t in source["tasks"]}
    for task in source["tasks"]:
        op=task["operation_id"]
        if op in templates:
            continue
        check=uuid4()
        prompt=f"Выполнить и подтвердить: {task['title']}"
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
    order_eq_links=[]
    eq_rows=db.execute(text("""SELECT l.row_number,e.equipment_id,e.asset_code,e.name,e.location
        FROM workbook_analysis_runs r
        JOIN source_workbook_equipment l USING(site_id,book_id,version)
        JOIN equipment e ON e.site_id=l.site_id AND e.equipment_id=l.equipment_id
        WHERE r.site_id=:site AND r.analysis_id=:analysis AND r.source_sha256=:sha
          AND l.sheet_name=:sheet AND e.system_id=:system AND e.status<>'retired'
        FOR SHARE OF l,e"""),
        dict(args,system=system,analysis=plan["analysis_id"],sheet=source["source"])).mappings().all()
    eq_by_row={r["row_number"]:r for r in eq_rows}
    year_num, month_num = map(int, source["month"].split("-"))
    for j in jobs:
        op,check,prompt=templates[j["operation_id"]]
        user,start,end=intervals[j["id"]]
        identity=uuid4()
        j["task_id"]=str(identity)
        task_meta = tasks_by_row.get(j["row"])
        service_target, instructions = _service_target_and_instructions(source["system"], task_meta, j.get("points"))
        win = j.get("window") or [j["day"], j["day"]]
        if win[0] == win[-1]:
            due_date_iso = end.astimezone(zone).date().isoformat()
            deadline_at = end
        else:
            due_day = datetime(year_num, month_num, win[-1], 23, 59, tzinfo=zone)
            deadline_at = max(end, due_day)
            due_date_iso = f"{year_num:04d}-{month_num:02d}-{win[-1]:02d}"
        snapshot=dict(data_origin="synthetic_demo" if is_training else "customer",training_source=args["sha"],
            **({"training_segment": j["id"]} if is_training else {"excel_segment": j["id"]}),
            analysis_id=plan["analysis_id"],revision=plan["revision"],row=j["row"],sheet=source["source"],
            book_id=prev.get("book_id"),book_version=prev.get("current_version") or source.get("book_version"),
            month=source["month"],
            training_slot=j["worker"],points=j.get("points"),minutes=j["minutes"],operation_template_id=str(op),
            planning_duration_minutes=j["duration"],norm_unit="elapsed_hour",
            title=j["title"],code=j["order"],maintenance_type=j["kind"],
            service_target=service_target,worksheet_due_date=due_date_iso,
            **({"instructions": instructions} if instructions else {}),
            checklist=[dict(id=str(check),text=prompt,answerKind="text",unit=None,required=True,
                            visualVerifiability="not_verifiable",photoRequired=False)])
        orders.append(dict(site=site,id=identity,system=system,actor=v.principal.user_id,user=user,
            start=start,end=end,deadline=deadline_at,hours=Decimal(str(j["minutes"]))/60,
            reason='Учебная симуляция, не производственный допуск' if is_training else 'План ТО из Excel',
            snapshot=json.dumps(snapshot,default=str)))
        point_rows = list(j.get("points") or [])
        if not point_rows and task_meta:
            point_rows = [p["row"] for p in (task_meta.get("parts") or []) if p.get("hours") and p.get("row")]
        seen_eq=set()
        for prow in [j["row"], *point_rows]:
            eq_row=eq_by_row.get(int(prow)) if prow is not None else None
            if eq_row and eq_row["equipment_id"] not in seen_eq:
                seen_eq.add(eq_row["equipment_id"])
                order_eq_links.append(dict(
                    site=site,system=system,order_id=identity,eq_id=eq_row["equipment_id"],
                    snap=json.dumps(dict(name=eq_row["name"],asset_code=eq_row["asset_code"],location=eq_row["location"]),ensure_ascii=False),
                ))
    db.execute(text("""INSERT INTO work_orders(site_id,work_order_id,system_id,origin,status,created_by,
        planned_start_at,planned_end_at,regulatory_deadline_at,required_people_snapshot,norm_hours_snapshot,norm_hours_basis_snapshot,operation_snapshot)
        VALUES (:site,:id,:system,'manual','assigned',:actor,:start,:end,:deadline,1,:hours,'per_person',CAST(:snapshot AS jsonb))"""),orders)
    if order_eq_links:
        db.execute(text("""INSERT INTO work_order_equipment(site_id,system_id,work_order_id,equipment_id,asset_snapshot)
            VALUES (:site,:system,:order_id,:eq_id,CAST(:snap AS jsonb))
            ON CONFLICT DO NOTHING"""),order_eq_links)
    db.execute(text("""INSERT INTO work_assignments(site_id,work_order_id,user_id,assigned_by,start_at,end_at,reason)
        VALUES (:site,:id,:user,:actor,:start,:end,:reason)"""),orders)
    for order in orders:
        _audit(v,"work_orders",order["id"],"training_assign",dict(analysis_id=plan["analysis_id"],revision=plan["revision"]))
    return superseded
