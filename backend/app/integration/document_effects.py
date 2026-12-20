"""Domain writes from verified registry literals, never from model labels alone."""
from collections import Counter, defaultdict
from dataclasses import asdict
import json

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.document_analysis.gigachat import Claim
from app.document_analysis.ir import build_ir
from app.schemas.management import EquipmentCreate, EquipmentEdit
from app.schemas.registry import SystemCreate
from app.security.permissions import permits
from app.security.sessions import Principal
from app.workbook_cells import CELL, column_index
from .management import _audit, save_equipment, save_system
from .projections import Views
from .workbook_grid import FIELDS, REQUIRED


_ALIASES={"Инв. №":"Инвентарный номер","Инвентарный №":"Инвентарный номер",
          "Наименование оборудования":"Название","Наименование системы":"Система",
          "Шифр системы":"Код системы","Заводской номер":"Серийный номер"}


def verified_rows(document, title, sheet, site, proposals=None, disputed=()):
    if sheet.state!="visible":
        return
    fields={}
    rows=defaultdict(dict)
    for address,cell in sheet.cells.items():
        if not cell.text and cell.formula is None:
            continue
        col,row=CELL.fullmatch(address).groups()
        rows[int(row)][col]=cell
    allowed=REQUIRED|{"Система","Серийный номер","ID здания","Происхождение","Расположение"}
    # Sweep merged intervals without expanding a full-column merge into a million rows.
    spans=sorted((int(CELL.fullmatch(ref.split(":")[0])[2]),int(CELL.fullmatch(ref.split(":")[-1])[2]))
                 for ref in sheet.merges)
    previous=merged_until=span=0
    for row,cells in sorted(rows.items()):
        while span<len(spans) and spans[span][0]<=row:
            merged_until=max(merged_until,spans[span][1])
            span+=1
        if row!=previous+1:
            fields={}
        previous=row
        if row<=merged_until or sheet.rows.get(row,{}).get("hidden"):
            fields={}
            continue
        labels={_ALIASES.get(cell.text,cell.text) for cell in cells.values()}
        if labels & allowed:
            fields={}
            catalog=(row==1 and {"Код системы","Система"}<=labels<={"Код системы","Система","ID здания"}
                     and not sheet.merges and all(c.text in {"Код системы","Система","Наименование системы","ID здания"}
                                                  for c in cells.values()))
            if ((catalog or REQUIRED<=labels<=allowed) and len(labels)==len(cells)
                    and all(cell.formula is None and cell.source_type in ("inlineStr","s","str")
                            for cell in cells.values())
                    and not any(hidden and lo<=column_index(col)<=hi
                                for lo,hi,hidden,_ in sheet.columns for col in cells)):
                fields={FIELDS[_ALIASES.get(cell.text,cell.text)]:col for col,cell in cells.items()}
                needs_mapping=any(cell.text in _ALIASES for cell in cells.values())
                header_row=str(row)
            continue
        if not fields or cells.keys()-set(fields.values()):
            fields={}
            continue
        if (title,str(row)) in disputed or (title,header_row) in disputed:
            continue
        evidence={}
        try:
            for field,col in fields.items():
                if col not in cells and field in ("serial_number","system_name","location") and not catalog:
                    continue
                cell=cells[col]
                if (cell.source_type not in ("inlineStr","s","str") or not cell.text.strip()
                        or cell.text!=cell.text.strip() or cell.text.startswith(("=","+","-","@"))
                        or cell.text in allowed or len(cell.text)>(256 if field in ("name","system_name") else 128)):
                    raise ValueError
                header=sheet.cells[col+header_row].text
                document.evidence(title,col+header_row,header,0,len(header))
                evidence[field]=dict(header=col+header_row,**asdict(document.evidence(
                    title,col+str(row),cell.text,0,len(cell.text))))
        except (KeyError,ValueError):
            fields={}
            continue
        if "site_id" in evidence and evidence["site_id"]["text"]!=str(site):
            continue
        if "data_origin" in evidence and evidence["data_origin"]["text"]!="synthetic_demo":
            continue
        if catalog:
            key=evidence["system_code"]
            node,=build_ir(document,{"key":(title,key["address"])},
                           [Claim(anchor="key",quote=key["text"],kind="system")])
            node["verified_system"]=dict(fields=evidence,row=row,policy="system-literal-v1")
            node["attributes"]={"system_name":evidence["system_name"]}
            yield node
            continue
        key=evidence["asset_code"]
        node,=build_ir(document,{"key":(title,key["address"])},
                       [Claim(anchor="key",quote=key["text"],kind="equipment")])
        if needs_mapping:
            candidate=(proposals or {}).get(node["id"],{})
            attrs=candidate.get("attributes",{})
            if (set(attrs)!=set(evidence)-{"asset_code"} or any(
                    attrs[k]["sheet"]!=title or attrs[k]["address"]!=evidence[k]["address"] for k in attrs)):
                continue
            rule=candidate.get("rule")
            if rule and (rule["key"].split(":")[1]!=key["header"] or any(
                    f["field"] not in fields or f["anchor"].split(":")[1]!=fields[f["field"]]+header_row
                    for f in rule["fields"])):
                continue
        node["verified_row"]=dict(fields=evidence,row=row,columns=fields,policy="registry-literal-v1")
        yield node


def _apply_system_catalog(v,records,names,connected,stats):
    unlocked=set()
    if not permits(v.principal.role,"create_system"):
        return unlocked
    current={r.code:r for r in v.session.execute(text("""SELECT code,name,system_id AS id,revision,is_active
        FROM engineering_systems WHERE site_id=:site AND code=ANY(:codes) FOR SHARE"""),
        dict(site=v.principal.site_id,codes=list(names)))}
    for record in records:
        node=record["node"]
        aid=record["analysis_id"]
        code=node["value"]
        if (aid not in connected or record["requested_by"]!=v.principal.user_id or
                not record["analysis_only"] or "system_effect" in node):
            continue
        system=current.get(code)
        name=node["verified_system"]["fields"]["system_name"]["text"]
        if len(names[code])!=1 or (system and (not system.is_active or system.name!=name)):
            stats[aid]["registry_conflicts"]+=1
            continue
        action="system_support"
        if system is None:
            try:
                command=SystemCreate(code=code,name=name)
            except ValidationError:
                stats[aid]["registry_review"]+=1
                continue
            from types import SimpleNamespace
            system=SimpleNamespace(**save_system(v,command),is_active=True)
            current[code]=system
            stats[aid]["created_systems"]+=1
            action="system_create"
        unlocked.add(code)
        effect=dict(action=action,system_id=str(system.id),revision=system.revision)
        v.session.execute(text("""UPDATE workbook_analysis_blocks SET node=node||jsonb_build_object(
            'system_effect',CAST(:effect AS jsonb)) WHERE site_id=:site AND analysis_id=:id AND block_id=:block"""),
            dict(site=v.principal.site_id,id=aid,block=record["block_id"],effect=json.dumps(effect)))
        _audit(v,"workbook_analysis_runs",aid,"document_"+action,dict(block_id=record["block_id"],**effect))
    return unlocked


def apply_verified(conn,models,job,connected):
    resumed=[]
    if not connected or not permits("chief_engineer","edit_equipment"):
        return resumed
    # Consider all live evidence, but never apply a different author's pending command.
    records=conn.execute(text("""
        SELECT b.analysis_id,b.block_id,b.node,r.requested_by,r.manifest,w.analysis_only,
               f.action AS applied
        FROM workbook_analysis_blocks b JOIN workbook_analysis_runs r USING(site_id,analysis_id)
        JOIN source_workbooks w USING(site_id,book_id)
        LEFT JOIN document_import_effects f USING(site_id,analysis_id,block_id)
        WHERE b.site_id=:site_id AND (b.node ? 'verified_row' OR b.node ? 'verified_system')
          AND r.state IN ('partial','completed')
          AND r.manifest->'issues'='["SEMANTIC_REVIEW_REQUIRED"]'::jsonb
          AND r.manifest->>'blocks_finished'=r.manifest->>'blocks_total'
          AND b.node->'evidence'->>'sha256'=r.source_sha256 AND NOT (r.manifest ? 'undone')
          AND NOT EXISTS (SELECT 1 FROM source_workbook_versions newer WHERE newer.site_id=r.site_id
              AND newer.book_id=r.book_id AND newer.version>r.version)
        ORDER BY r.source_sha256,b.block_id,b.analysis_id
    """),job).mappings().all()
    groups=defaultdict(list)
    names=defaultdict(set)
    catalogs=[]
    for record in records:
        if "verified_system" in record["node"]:
            catalogs.append(record)
            names[record["node"]["value"]].add(record["node"]["verified_system"]["fields"]["system_name"]["text"])
            continue
        values={k:f["text"] for k,f in record["node"]["verified_row"]["fields"].items()}
        groups[values["asset_code"]].append((record,values))
        if "system_name" in values:
            names[values["system_code"]].add(values["system_name"])
    if not groups and not catalogs:
        return resumed
    actor=Principal(job["requested_by"],job["site_id"],"chief_engineer","","","","UTC")
    stats=defaultdict(Counter)
    unlocked={values["system_code"] for group in groups.values() for r,values in group
              if r["analysis_id"] in connected and values.get("system_name")}
    def priority(item):
        code,entries=item
        establishes=any("system_name" in d and r["analysis_id"] in connected for r,d in entries)
        return (not establishes,code)
    with Session(bind=conn,join_transaction_mode="create_savepoint") as session,session.begin():
        v=Views(session,models,actor)
        if catalogs:
            unlocked.update(_apply_system_catalog(v,catalogs,names,connected,stats))
        for code,entries in sorted(groups.items(),key=priority):
            pending=[(r,d) for r,d in entries if not r["applied"] and r["requested_by"]==actor.user_id
                     and r["analysis_only"] and (r["analysis_id"] in connected or
                         (r["node"].get("awaiting_system") and d["system_code"] in unlocked))]
            if not pending:
                continue
            identities={(d["system_code"],d["name"]) for _,d in entries}
            origins={d.get("data_origin","customer") for _,d in entries}
            serials={d["serial_number"] for _,d in entries if "serial_number" in d}
            places={d["location"] for _,d in entries if "location" in d}
            system_code=pending[0][1]["system_code"]
            if len(identities)!=1 or len(origins)>1 or len(serials)>1 or len(places)>1 or len(names[system_code])>1:
                for r,_ in pending:
                    stats[r["analysis_id"]]["registry_conflicts"]+=1
                continue
            # Rows carrying a system name can establish the parent before sparse rows.
            pending.sort(key=lambda pair:("system_name" not in pair[1],"serial_number" not in pair[1]))
            for record,values in pending:
                try:
                    with session.begin_nested():
                        changes=_apply_one(v,record,values)
                except ValidationError:
                    changes={"registry_review":1}
                counts=stats[record["analysis_id"]]
                if record["node"].get("awaiting_system"):
                    if record["analysis_id"] not in connected and any(changes.get(k) for k in
                            ("created_equipment","updated_equipment","unchanged_equipment")):
                        resumed.append(f'{record["analysis_id"]}:{record["block_id"]}')
                    if not counts:
                        counts.update({k:record["manifest"].get(k,0) for k in (
                            "registry_waiting","created_equipment","updated_equipment","unchanged_equipment",
                            "registry_conflicts","registry_review")})
                    counts["registry_waiting"]-=1
                counts.update(changes)
    for identity,counts in stats.items():
        conn.execute(text("""UPDATE workbook_analysis_runs SET manifest=manifest||CAST(:counts AS jsonb),
            revision=revision+1,updated_at=now() WHERE site_id=:site AND analysis_id=:id"""),
            dict(site=actor.site_id,id=identity,counts=json.dumps(counts)))
    return resumed


def _apply_one(v,record,values):
    params=dict(site=v.principal.site_id,code=values["asset_code"],system=values["system_code"],
                id=record["analysis_id"],block=record["block_id"])
    db=v.session
    asset=db.execute(text("""SELECT equipment_id,system_id,name,serial_number,location,status,revision,properties
        FROM equipment WHERE site_id=:site AND asset_code=:code FOR UPDATE"""),params).mappings().first()
    system=db.execute(text("""SELECT system_id AS id,name,is_active,revision FROM engineering_systems
        WHERE site_id=:site AND code=:system FOR UPDATE"""),params).mappings().first()
    serial=values.get("serial_number")
    if asset and asset["properties"].get("data_origin","customer")!=values.get("data_origin","customer"):
        return {"registry_review":1}
    if ((system and (not system["is_active"] or values.get("system_name",system["name"])!=system["name"]))
            or (asset and (not system or asset["system_id"]!=system["id"] or asset["status"]!="active"
                or asset["name"]!=values["name"] or values.get("location",asset["location"])!=asset["location"]
                or (serial and asset["serial_number"] not in (None,serial))))):
        return {"registry_conflicts":1}
    stats=Counter()
    if not system:
        if "system_name" not in values or not permits(v.principal.role,"create_system"):
            db.execute(text("""UPDATE workbook_analysis_blocks SET node=node||jsonb_build_object('awaiting_system',true)
                WHERE site_id=:site AND analysis_id=:id AND block_id=:block"""),params)
            return {"registry_waiting":1}
        system=save_system(v,SystemCreate(code=params["system"],name=values["system_name"]))
        stats["created_systems"]=1
    action="support"
    if not asset:
        asset=save_equipment(v,EquipmentCreate(system_id=system["id"],asset_code=params["code"],
            name=values["name"],serial_number=serial,location=values.get("location"),
            data_origin=values.get("data_origin","customer")),_locked=True)
        stats["created_equipment"]=1
        action="create"
    elif serial and asset["serial_number"] is None:
        # Only an unchanged original creation snapshot proves this field was never manually cleared.
        pristine=db.scalar(text("""SELECT EXISTS(SELECT 1 FROM document_import_effects f
            JOIN workbook_analysis_runs r USING(site_id,analysis_id)
            WHERE f.site_id=:site AND f.equipment_id=:asset AND f.revision=:rev AND f.action='create'
              AND NOT (r.manifest ? 'undone') AND f.after_value->'serial_number'='null'::jsonb)"""),
            dict(params,asset=asset["equipment_id"],rev=asset["revision"]))
        if not pristine:
            return {"registry_review":1}
        asset=save_equipment(v,EquipmentEdit(expected_revision=asset["revision"],serial_number=serial),
                             asset["equipment_id"],_locked=True)
        action="fill_serial"
        stats["updated_equipment"]=1
    else:
        stats["unchanged_equipment"]=1
    basis=record["node"]["verified_row"]
    registry=dict(row=basis["row"],columns=basis["columns"],equipment_id=str(asset["equipment_id"]),
                  revision=asset["revision"])
    params.update(asset=asset["equipment_id"],sid=system["id"],created=bool(stats["created_systems"]),
                  srev=system["revision"],action=action,rev=asset["revision"],registry=json.dumps(registry),
                  before='{"serial_number":null}' if action=="fill_serial" else None,
                  after=json.dumps(dict(name=asset["name"],serial_number=asset["serial_number"],asset_code=params["code"])))
    db.execute(text("""INSERT INTO document_import_effects(site_id,analysis_id,block_id,equipment_id,system_id,
        system_created,system_revision,action,revision,before_value,after_value) VALUES
        (:site,:id,:block,:asset,:sid,:created,:srev,:action,:rev,CAST(:before AS jsonb),CAST(:after AS jsonb))"""),params)
    db.execute(text("""UPDATE workbook_analysis_blocks SET node=(node-'awaiting_system')||jsonb_build_object('registry',CAST(:registry AS jsonb))
        WHERE site_id=:site AND analysis_id=:id AND block_id=:block"""),params)
    _audit(v,"workbook_analysis_runs",params["id"],"document_"+action,
           dict(block_id=params["block"],registry=registry,system_id=str(system["id"]),fields=basis["fields"]))
    return stats


def undo_import(v,analysis_id):
    """Compensate only unmodified effects without another owner. Keep evidence and receipts."""
    db=v.session
    params=dict(site=v.principal.site_id,id=analysis_id)
    stats=Counter()
    dispatched=db.execute(text("""SELECT work_order_id, status
        FROM work_orders WHERE site_id=:site AND operation_snapshot->>'analysis_id'=:analysis_text
        ORDER BY work_order_id FOR UPDATE"""),
        dict(params,analysis_text=str(analysis_id))).mappings().all()
    if any(order["status"] not in ("assigned","cancelled") for order in dispatched):
        raise HTTPException(409,"По выданным нарядам уже начато выполнение. Отмена импорта недоступна.")
    active_orders=[order["work_order_id"] for order in dispatched if order["status"]=="assigned"]
    if active_orders:
        db.execute(text("""UPDATE work_assignments SET status='cancelled', released_at=now()
            WHERE site_id=:site AND work_order_id=ANY(CAST(:ids AS uuid[]))
              AND status IN ('assigned','active')"""),dict(params,ids=active_orders))
        db.execute(text("""UPDATE work_orders SET status='cancelled', revision=revision+1
            WHERE site_id=:site AND work_order_id=ANY(CAST(:ids AS uuid[]))
              AND status='assigned'"""),dict(params,ids=active_orders))
        for wid in active_orders:
            _audit(v,"work_orders",wid,"undo_training_assign",dict(analysis_id=str(analysis_id)))
        stats["cancelled_orders"]=len(active_orders)
    rows=db.execute(text("""SELECT f.*,e.revision AS current_revision,e.status,e.serial_number
        FROM document_import_effects f JOIN equipment e USING(site_id,equipment_id)
        JOIN workbook_analysis_runs r USING(site_id,analysis_id)
        WHERE f.site_id=:site AND (f.analysis_id=:id OR
          (r.manifest ? 'undone' AND f.action<>'support' AND EXISTS (
            SELECT 1 FROM document_import_effects current_effect WHERE current_effect.site_id=:site
              AND current_effect.analysis_id=:id AND current_effect.equipment_id=f.equipment_id)))
        ORDER BY f.equipment_id,f.revision DESC FOR UPDATE OF e"""),params).mappings().all()
    for row in rows:
        if row["action"]=="support" or row["status"]=="retired":
            continue
        key=dict(params,asset=row["equipment_id"],created=row["action"]=="create",serial=row["serial_number"])
        protected=db.scalar(text("""SELECT EXISTS(
            SELECT 1 FROM document_import_effects f JOIN workbook_analysis_runs r USING(site_id,analysis_id)
                JOIN workbook_analysis_blocks b USING(site_id,analysis_id,block_id)
                WHERE f.site_id=:site AND f.equipment_id=:asset AND f.analysis_id<>:id AND NOT (r.manifest ? 'undone')
                AND (:created OR b.node->'verified_row'->'fields'->'serial_number'->>'text'=CAST(:serial AS text))
            UNION ALL SELECT 1 FROM document_decisions WHERE site_id=:site AND equipment_id=:asset
            UNION ALL SELECT 1 FROM rule_equipment WHERE site_id=:site AND equipment_id=:asset
            UNION ALL SELECT 1 FROM equipment WHERE site_id=:site AND parent_equipment_id=:asset
            UNION ALL SELECT 1 FROM equipment_components WHERE site_id=:site AND equipment_id=:asset
            UNION ALL SELECT 1 FROM work_order_equipment WHERE site_id=:site AND equipment_id=:asset
            UNION ALL SELECT 1 FROM incident_reports WHERE site_id=:site AND equipment_id=:asset
            UNION ALL SELECT 1 FROM work_readings WHERE site_id=:site AND equipment_id=:asset
            UNION ALL SELECT 1 FROM forecast_runs WHERE site_id=:site AND equipment_id=:asset
            UNION ALL SELECT 1 FROM technical_instruction_revisions WHERE site_id=:site AND equipment_id=:asset
            UNION ALL SELECT 1 FROM procurement_line_versions WHERE site_id=:site AND equipment_id=:asset
            UNION ALL SELECT 1 FROM work_consumptions WHERE site_id=:site AND equipment_id=:asset
            UNION ALL SELECT 1 FROM published_catalog_obligations WHERE site_id=:site AND equipment_id=:asset
            UNION ALL SELECT 1 FROM source_workbook_equipment l WHERE l.site_id=:site AND l.equipment_id=:asset
                AND NOT EXISTS (SELECT 1 FROM audit_events a JOIN workbook_analysis_runs r
                    ON a.site_id=r.site_id AND a.entity_id=r.analysis_id
                    WHERE a.site_id=:site AND a.entity_type='source_workbook_equipment'
                      AND a.action='link_document_evidence' AND r.book_id=l.book_id AND r.version=l.version
                      AND a.after_snapshot->>'equipment_id'=l.equipment_id::text
                      AND a.after_snapshot->'evidence'->>'sheet'=l.sheet_name
                      AND a.after_snapshot->'registry'->>'row'=l.row_number::text
                      AND (r.analysis_id=:id OR r.manifest ? 'undone' OR NOT :created))
        )"""),key)
        if (protected or row["current_revision"]!=row["revision"] or row["status"]!="active"
                or row["serial_number"]!=row["after_value"]["serial_number"]):
            stats["preserved_equipment"]+=1
            continue
        created=row["action"]=="create"
        change={"status":"retired"} if created else row["before_value"]
        save_equipment(v,EquipmentEdit(expected_revision=row["revision"],**change),row["equipment_id"],_locked=True)
        stats["retired_equipment" if created else "restored_equipment"]+=1
    catalogs=db.execute(text("""SELECT analysis_id,true AS system_created,
            (node->'system_effect'->>'system_id')::uuid AS system_id,
            (node->'system_effect'->>'revision')::int AS system_revision
        FROM workbook_analysis_blocks WHERE site_id=:site AND analysis_id=:id
          AND node->'system_effect'->>'action'='system_create'"""),params).mappings().all()
    for row in [*rows,*catalogs]:
        if not row["system_created"]:
            continue
        changed=db.scalar(text("""UPDATE engineering_systems s SET is_active=false,revision=revision+1
            WHERE site_id=:site AND system_id=:system AND revision=:revision AND is_active
              AND NOT EXISTS (SELECT 1 FROM workbook_analysis_blocks b JOIN workbook_analysis_runs r USING(site_id,analysis_id)
                  WHERE b.site_id=:site AND b.analysis_id<>:id AND NOT (r.manifest ? 'undone')
                    AND b.node->'system_effect'->>'system_id'=s.system_id::text)
              AND NOT EXISTS (SELECT 1 FROM equipment e WHERE e.site_id=:site AND e.system_id=:system
                AND (e.status<>'retired' OR NOT EXISTS (SELECT 1 FROM document_import_effects f
                  WHERE f.site_id=:site AND f.analysis_id=:id AND f.equipment_id=e.equipment_id AND f.action='create')))
              AND NOT EXISTS (SELECT 1 FROM operation_templates WHERE site_id=:site AND system_id=:system)
              AND NOT EXISTS (SELECT 1 FROM work_orders WHERE site_id=:site AND system_id=:system)
              AND NOT EXISTS (SELECT 1 FROM incident_reports WHERE site_id=:site AND system_id=:system)
            RETURNING revision"""),dict(params,id=row["analysis_id"],system=row["system_id"],revision=row["system_revision"]))
        if changed:
            stats["retired_systems"]+=1
            _audit(v,"engineering_systems",row["system_id"],"undo_import",dict(revision=changed,analysis_id=str(analysis_id)))
    return dict(stats,undone=True)
