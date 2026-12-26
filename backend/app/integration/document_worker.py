"""Local extraction stage. A manifest alone never authorizes domain changes."""
import asyncio
from contextlib import contextmanager
from dataclasses import replace
import json
import logging
import os
from threading import Event, Thread
from uuid import uuid4

from sqlalchemy import text

from app.document_analysis.extract import extract
from app.document_analysis.engineering import interpret_document
from app.workbook_cells import CELL
from app.document_analysis.semantics import analyze_local, AnalysisLimit
from app.document_analysis.gigachat import GigaChat, DocumentBudget, ProviderError
from app.document_analysis.gigachat import Claim, analysis_digest, auto_release_enabled, released_cells, technical_cells
from app.document_analysis.ir import build_ir, bind_material_rows
from app.config import RuntimeSettings
from app.security.permissions import chief_equivalent_roles, permits
from app.security.sessions import role_is_enabled


log = logging.getLogger("app.document_analysis")
_CURRENT = """analysis_id=:analysis_id AND site_id=:site_id AND requested_by=:requested_by
    AND state='running' AND claim_token=:claim_token AND lease_until>clock_timestamp()"""


def claim(engine, *, site_id=None,external=None):
    with engine.begin() as conn:
        row = conn.execute(text("""SELECT analysis_id,attempt,manifest ? 'external_requests' AS dispatched FROM workbook_analysis_runs
            WHERE (CAST(:site AS uuid) IS NULL OR site_id=:site)
              AND (CAST(:external AS boolean) IS NULL OR external_consent=:external)
              AND (state='queued' OR (state='running' AND lease_until<=now()))
            ORDER BY created_at,analysis_id FOR UPDATE SKIP LOCKED LIMIT 1"""), {"site":site_id,"external":external}).mappings().first()
        if not row:
            return None
        if row["attempt"] >= 3 or row["dispatched"]:
            conn.execute(text("""UPDATE workbook_analysis_runs SET state='failed',error_code=:reason,
                claim_token=NULL,lease_until=NULL,updated_at=now(),revision=revision+1
                WHERE analysis_id=:analysis_id"""), dict(row,reason="EXTERNAL_OUTCOME_UNKNOWN" if row["dispatched"] else "WORKER_LOST"))
            return None
        return dict(conn.execute(text("""UPDATE workbook_analysis_runs SET state='running',attempt=attempt+1,
            revision=revision+1,claim_token=:token,lease_until=now()+interval '45 seconds',updated_at=now()
            WHERE analysis_id=:id RETURNING analysis_id,site_id,requested_by,claim_token,attempt,external_consent"""),
            dict(id=row["analysis_id"],token=uuid4())).mappings().one())


def _authorized(conn, job):
    roles = [role for role in chief_equivalent_roles() if role_is_enabled(role) and permits(role, "edit_source_workbook")]
    if not roles:return False
    row = conn.execute(text("""SELECT (u.is_active AND m.is_active AND s.is_active) AS active,m.role
        FROM users u JOIN site_memberships m ON m.user_id=u.user_id AND m.site_id=:site_id
        JOIN sites s ON s.site_id=m.site_id WHERE u.user_id=:requested_by FOR SHARE OF u,m,s"""), job).mappings().first()
    return bool(row and row["active"] and row["role"] in roles)


def _finish(conn, job, *, manifest=None, error=None):
    # Acquire the row before evaluating clock_timestamp: UPDATE can otherwise
    # wait on a row lock after its original predicate evaluation.
    row = conn.execute(text("""SELECT lease_until > clock_timestamp() AS valid
        FROM workbook_analysis_runs WHERE analysis_id=:analysis_id AND site_id=:site_id
          AND requested_by=:requested_by AND state='running' AND claim_token=:claim_token
        FOR UPDATE"""), job).mappings().first()
    if not row or not conn.scalar(text("SELECT lease_until > clock_timestamp() FROM workbook_analysis_runs WHERE analysis_id=:analysis_id"), job):
        return False
    finished=bool(conn.execute(text(f"""UPDATE workbook_analysis_runs SET state=:state,
        manifest=(manifest-'dispatch_pending') || CAST(:manifest AS jsonb),error_code=:error,claim_token=NULL,lease_until=NULL,
        revision=revision+1,updated_at=now() WHERE {_CURRENT}"""),
        dict(job, manifest=json.dumps(manifest or {}), error=error, state="failed" if error else "partial")).rowcount)
    if finished and error!="ACCESS_REVOKED":
        conn.execute(text("""INSERT INTO maintenance_notifications(site_id,user_id,event_key,message)
            VALUES (:site_id,:requested_by,:event,:message) ON CONFLICT DO NOTHING"""),
            dict(job,event=f"document-analysis:{job['analysis_id']}",
                 message="Не удалось завершить анализ Excel. Откройте документ для проверки." if error
                 else "Анализ книги Excel завершён. Проверьте результат и замечания."))
    return finished


def _reserve(engine, job, checksum, digest, tokens):
    # Commit the reservation before transport. Never replay a possibly billed
    # generation automatically if this worker loses its lease.
    with engine.begin() as conn:
        if conn.scalar(text("""SELECT 1 FROM workbook_analysis_runs old JOIN workbook_analysis_runs active
                ON active.site_id=old.site_id AND active.analysis_id=:analysis_id
                WHERE old.site_id=:site_id AND old.source_sha256=:sha AND old.error_code='EXTERNAL_OUTCOME_UNKNOWN'
                AND (active.manifest->>'billing_parent' IS DISTINCT FROM old.analysis_id::text
                  OR old.requested_by<>active.requested_by OR old.book_id<>active.book_id OR old.version<>active.version
                  OR active.manifest ? 'external_requests') LIMIT 1"""),dict(job,sha=checksum)):
            raise ProviderError("outcome_unknown")
        if (not _authorized(conn,job) or
                digest!=analysis_digest(job["site_id"],checksum,"chief_engineer",True)):
            raise ProviderError("cancelled")
        updated=conn.execute(text(f"""UPDATE workbook_analysis_runs SET manifest=manifest ||
            jsonb_build_object('external_requests',COALESCE((manifest->>'external_requests')::int,0)+1,
              'reserved_tokens',COALESCE((manifest->>'reserved_tokens')::int,0)+:tokens)
            WHERE {_CURRENT} AND external_consent AND source_sha256=:sha AND input_digest=:digest"""),
            dict(job,tokens=tokens,sha=checksum,digest=digest))
        if not updated.rowcount:
            raise ProviderError("cancelled")


def _region_result(engine,job,checksum,digest,fingerprint,reply=None,*,template=False):
    # Never put source text or the provider response into a public progress manifest.
    params=dict(job,sha=checksum,digest=digest,key=fingerprint)
    with engine.begin() as conn:
        if (not _authorized(conn,job) or digest!=analysis_digest(job["site_id"],checksum,"chief_engineer",True)
                or not conn.scalar(text(f"""SELECT 1 FROM workbook_analysis_runs WHERE {_CURRENT}
                    AND external_consent AND source_sha256=:sha AND input_digest=:digest FOR UPDATE"""),params)):
            raise ProviderError("cancelled")
        if template and reply is None:
            row=conn.execute(text("""SELECT c.reply->'column_roles' AS roles,old.input_digest,old.source_sha256
                FROM document_region_results c JOIN workbook_analysis_runs old USING(site_id,analysis_id)
                WHERE c.site_id=:site_id AND c.payload_sha256=:key AND old.requested_by=:requested_by
                  AND old.external_consent AND old.state IN ('partial','completed')
                  AND NOT (old.manifest ? 'undone') AND c.reply ? 'column_roles'
                ORDER BY c.created_at DESC LIMIT 1"""),params).mappings().first()
            if row and row["input_digest"]==analysis_digest(job["site_id"],row["source_sha256"],"chief_engineer",True):
                return row["roles"]
            return None
        if reply is None:
            return conn.scalar(text("""SELECT c.reply FROM document_region_results c
                JOIN workbook_analysis_runs old USING(site_id,analysis_id)
                JOIN workbook_analysis_runs current_run USING(site_id,book_id,version,requested_by,input_digest,source_sha256)
                WHERE c.site_id=:site_id AND c.payload_sha256=:key AND current_run.analysis_id=:analysis_id
                  AND old.external_consent AND old.state IN ('partial','completed','failed')
                  AND NOT (old.manifest ? 'undone')
                ORDER BY c.created_at DESC LIMIT 1"""),params)
        conn.execute(text("""INSERT INTO document_region_results(site_id,analysis_id,payload_sha256,reply)
            VALUES (:site_id,:analysis_id,:key,CAST(:reply AS jsonb)) ON CONFLICT DO NOTHING"""),
            dict(params,reply=json.dumps({"column_roles":reply} if template else reply)))


def _registry_columns(document, title, sheet):
    from .workbook_grid import REQUIRED, FIELDS
    if sheet.state!="visible" or sheet.rows.get(1,{}).get("hidden") or sheet.merges:
        return {}
    found={}
    for address,cell in sheet.cells.items():
        match=CELL.fullmatch(address)
        # Origin-bearing tables must pass the full verified-row path, never the legacy matcher.
        if cell.text=="Происхождение" or (match and match[2]!="1" and cell.text in REQUIRED):
            return {}
        if not match or match[2]!="1" or cell.text not in REQUIRED|{"ID здания","Серийный номер","Система"}:
            continue
        field=FIELDS[cell.text]
        if field in found:
            return {}
        try:
            document.evidence(title,address,cell.text,0,len(cell.text))
        except ValueError:
            return {}
        found[field]=match[1]
    return found if all(FIELDS[label] in found for label in REQUIRED) else {}


def _registry_basis(document,title,sheet,columns,address,target):
    from app.workbook_cells import column_index
    col,row=CELL.fullmatch(address).groups()
    if (col!=columns.get("asset_code") or row=="1" or sheet.rows.get(int(row),{}).get("hidden")
            or any(first<=column_index(c)<=last for first,last,hidden,_ in sheet.columns if hidden
                   for c in columns.values())):
        return None
    values={}
    for field,c in columns.items():
        cell=sheet.cells.get(c+row)
        if field=="serial_number" and (not cell or not cell.text):
            continue
        if not cell or not cell.text:
            return None
        document.evidence(title,c+row,cell.text,0,len(cell.text))
        values[field]=cell.text
    if "site_id" in values and values["site_id"]!=str(target["site_id"]):
        return {"foreign_site":True}
    if any(value!=target[field] for field,value in values.items()
           if field!="site_id" and (field!="serial_number" or target[field])):
        return {"conflict":True}
    return dict(row=int(row),columns=columns,equipment_id=str(target["equipment_id"]),revision=target["revision"])


def _apply_links(conn,job,models=None):
    """Apply a complete connected package before projecting evidence links."""
    if not permits("chief_engineer","edit_equipment"):
        return
    conn.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                 {"key":f"catalog:{job['site_id']}"})
    barrier="""
        WITH RECURSIVE connected(analysis_id) AS (
            SELECT analysis_id FROM document_batch_members WHERE site_id=:site_id AND analysis_id=:analysis_id
            UNION
            SELECT other.analysis_id FROM connected c JOIN document_batch_members m USING(analysis_id)
            JOIN document_batch_members other USING(site_id,batch_id) WHERE m.site_id=:site_id
        ), ready AS (
            SELECT bool_and(r.state IN ('completed','partial') AND r.requested_by=:requested_by
                AND coalesce(r.manifest->>'blocks_finished'=r.manifest->>'blocks_total',false)
                AND r.manifest->'issues'='["SEMANTIC_REVIEW_REQUIRED"]'::jsonb) AS ok
            FROM connected JOIN workbook_analysis_runs r USING(analysis_id) WHERE r.site_id=:site_id
        )"""
    resumed=[]
    if models is not None:
        from .document_effects import apply_verified
        connected=set(conn.scalars(text(barrier+" SELECT analysis_id FROM connected WHERE (SELECT ok FROM ready)"),job))
        resumed=apply_verified(conn,models,job,connected)
    conn.execute(text(barrier+""", candidates AS (
            SELECT r.site_id,r.book_id,r.version,r.analysis_id,b.block_id,b.node,
                b.node->'evidence'->>'sheet' AS sheet_name,(b.node->'registry'->>'row')::int AS row_number,
                e.equipment_id
            FROM workbook_analysis_runs r JOIN workbook_analysis_blocks b USING(site_id,analysis_id)
            JOIN source_workbooks w USING(site_id,book_id)
            JOIN equipment e ON e.site_id=r.site_id AND e.asset_code=b.node->>'value'
                AND e.equipment_id=(b.node->'registry'->>'equipment_id')::uuid
                AND e.revision=(b.node->'registry'->>'revision')::int
            JOIN engineering_systems s ON s.site_id=e.site_id AND s.system_id=e.system_id
            WHERE r.site_id=:site_id AND w.analysis_only AND e.status='active' AND s.is_active
              AND NOT (r.manifest ? 'undone')
              AND (NOT (b.node ? 'verified_row') OR EXISTS (SELECT 1 FROM document_import_effects f
                  WHERE f.site_id=b.site_id AND f.analysis_id=b.analysis_id AND f.block_id=b.block_id))
              AND b.node ? 'registry' AND b.node->'evidence'->>'sha256'=r.source_sha256
              AND (SELECT ok FROM ready) AND (r.analysis_id IN (SELECT analysis_id FROM connected)
                  OR (r.requested_by=:requested_by AND (r.analysis_id::text||':'||b.block_id::text)
                      =ANY(CAST(:resumed AS text[]))))
              AND NOT EXISTS (SELECT 1 FROM document_registry_conflicts conflict
                  WHERE conflict.site_id=r.site_id AND conflict.asset_code=e.asset_code)
              AND NOT EXISTS (SELECT 1 FROM source_workbook_versions v
                  WHERE v.site_id=r.site_id AND v.book_id=r.book_id AND v.version>r.version)
            FOR SHARE OF e,s,w
        ), inserted AS (
            INSERT INTO source_workbook_equipment(site_id,book_id,version,sheet_name,row_number,equipment_id)
            SELECT site_id,book_id,version,sheet_name,row_number,equipment_id FROM candidates
            ON CONFLICT DO NOTHING RETURNING *
        ), audit AS (
            INSERT INTO audit_events(site_id,actor_type,actor_user_id,entity_type,entity_id,action,after_snapshot)
            SELECT site_id,'system',:requested_by,'source_workbook_equipment',analysis_id,'link_document_evidence',
                jsonb_build_object('block_id',block_id,'equipment_id',equipment_id,'book_id',book_id,'version',version,
                                   'evidence',node->'evidence','registry',node->'registry')
            FROM inserted JOIN candidates USING(site_id,book_id,version,sheet_name,row_number,equipment_id)
            RETURNING entity_id
        )
        UPDATE workbook_analysis_runs r SET manifest=manifest || jsonb_build_object('linked_rows',a.total),
            revision=revision+1,updated_at=now()
        FROM (SELECT entity_id,count(*) AS total FROM audit GROUP BY entity_id) a
        WHERE r.site_id=:site_id AND r.analysis_id=a.entity_id"""),dict(job,resumed=resumed))


def process(engine, job, models=None, shutdown=None):
    from app import ai_settings
    with engine.begin() as conn:
        if not _authorized(conn, job):
            return _finish(conn, job, error="ACCESS_REVOKED")
        source = conn.execute(text(f"""SELECT content, source_sha256, r.input_digest,r.manifest ? 'billing_parent' AS single_request FROM source_workbook_versions
            JOIN (SELECT * FROM workbook_analysis_runs WHERE {_CURRENT}) r
            USING (site_id,book_id,version)"""), job).mappings().first()
        if not source:
            return False
        site_meta = conn.execute(text("""SELECT is_training, timezone, EXISTS (
            SELECT 1 FROM site_source_calendars WHERE site_id=:site_id AND analysis_id=:analysis_id
              AND basis->>'sha256'=:checksum) AS calendar_saved
            FROM sites WHERE site_id=:site_id"""), dict(job, checksum=source["source_sha256"])).mappings().one()
        stored_ai_model = conn.execute(text("SELECT model FROM site_ai_settings WHERE site_id=:site_id"), job).scalar()
        stored_ai_credentials, _ = ai_settings.credentials(job["site_id"])
        saved_calendar=None
        if site_meta["calendar_saved"] and job["external_consent"]:
            from .source_operations import load
            saved_calendar=load(conn,dict(site=job["site_id"],id=job["analysis_id"]),source["source_sha256"])
        codes={row["asset_code"]:row for row in conn.execute(text("""SELECT e.asset_code,e.equipment_id,
            e.name,e.revision,e.site_id,e.serial_number,s.code AS system_code,s.name AS system_name FROM equipment e
            JOIN engineering_systems s ON s.site_id=e.site_id AND s.system_id=e.system_id
            WHERE e.site_id=:site_id AND e.status='active' AND s.is_active"""),job).mappings()}

    # Do not hold database locks while reading ZIP/XML. Recheck access and the
    # exact claim after parsing, even if the user only cancelled a moment ago.
    try:
        document = extract(bytes(source["content"]), expected_sha256=source["source_sha256"],site=job["site_id"])
        from app.document_analysis.source_calendar import from_document
        from .source_operations import store
        try:
            calendar = None if site_meta["calendar_saved"] else from_document(
                document, training_site=bool(site_meta["is_training"]), timezone=site_meta["timezone"])
        except (ValueError,KeyError,OverflowError):
            calendar=None  # The preview reports invalid calendar parameters separately.
        if calendar:
            with engine.begin() as conn:
                if not _authorized(conn,job) or not conn.scalar(text(
                        f"SELECT true FROM workbook_analysis_runs WHERE {_CURRENT} FOR UPDATE"),job):
                    return False
                store(conn,job["site_id"],job["analysis_id"],calendar)
        settings=RuntimeSettings.from_environment().document_ai if job["external_consent"] else None
        if settings:
            settings=ai_settings.apply_document_model(settings,stored_ai_model)
            settings=replace(settings,credentials=stored_ai_credentials)
            if source["single_request"]:
                settings=replace(settings,max_requests=1,retries=0)
        release=None
        if settings:
            release=(technical_cells(document) if auto_release_enabled()
                     else released_cells(job["site_id"],document.sha256))
        local_reason = None
        if settings and (settings.local_only or settings.provider == "local"):
            local_reason = "EXTERNAL_DISABLED"
        elif settings and not settings.credentials:
            local_reason = "EXTERNAL_NOT_CONFIGURED"
        elif settings and (not release or source["input_digest"]!=analysis_digest(
                job["site_id"],document.sha256,"chief_engineer",True)):
            local_reason = "EXTERNAL_SCOPE_POLICY_REQUIRED"
        if job["external_consent"] and not local_reason:
            cancel, stop = shutdown or Event(), Event()
            monitor=Thread(target=_monitor,args=(engine,job,cancel,stop),daemon=True)
            monitor.start()
            try:
                dispatched=False
                latest={}
                def reserve(tokens):
                    nonlocal dispatched
                    _reserve(engine,job,document.sha256,source["input_digest"],tokens)
                    dispatched=True
                budget=DocumentBudget(settings,before_send=reserve)
                def publish(progress):
                    latest.update(progress)
                    with engine.begin() as conn:
                        if (not _authorized(conn,job) or source["input_digest"]!=analysis_digest(
                                job["site_id"],document.sha256,"chief_engineer",True)
                                or not conn.execute(text(f"""UPDATE workbook_analysis_runs SET
                                    manifest=jsonb_set(manifest,'{{progress}}',CAST(:progress AS jsonb)),
                                    updated_at=now() WHERE {_CURRENT} AND external_consent
                                    AND input_digest=:digest AND source_sha256=:sha"""),
                                    dict(job,progress=json.dumps(progress),digest=source["input_digest"],
                                         sha=document.sha256)).rowcount):
                            raise ProviderError("cancelled")
                with GigaChat(settings) as provider:
                    @contextmanager
                    def before_dispatch():
                        with engine.begin() as conn:
                            if (not _authorized(conn,job) or cancel.is_set() or
                                    source["input_digest"]!=analysis_digest(job["site_id"],document.sha256,"chief_engineer",True)
                                    or not conn.scalar(text(f"""UPDATE workbook_analysis_runs
                                        SET manifest=manifest || jsonb_build_object('dispatch_pending',true,'sent_at',clock_timestamp())
                                        WHERE {_CURRENT} AND external_consent AND input_digest=:digest
                                        AND source_sha256=:sha RETURNING 1"""),
                                        dict(job,digest=source["input_digest"],sha=document.sha256))):
                                raise ProviderError("cancelled")
                            yield
                    def received():
                        with engine.begin() as conn:
                            if not conn.execute(text(f"""UPDATE workbook_analysis_runs
                                SET manifest=manifest-'dispatch_pending' WHERE {_CURRENT}"""),job).rowcount:
                                raise ProviderError("cancelled")
                    provider.received=received
                    provider.before_dispatch=before_dispatch
                    provider.checkpoint=lambda key,reply=None:_region_result(
                        engine,job,document.sha256,source["input_digest"],key,reply)
                    provider.template=lambda key,roles=None:_region_result(
                        engine,job,document.sha256,source["input_digest"],key,roles,template=True)
                    semantic=interpret_document(document,provider,budget=budget,cancel=cancel,
                                                release=release,deadline=float("inf"),progress=publish,
                                                calendar=saved_calendar or calendar)
                    semantic["reused_blocks"]=provider.reused_blocks
                semantic["provider"]="gigachat"
                if not semantic["issues"]:
                    bind_material_rows(document,semantic["nodes"])
                if not semantic["blocks_finished"]:
                    local=analyze_local(document)
                    if semantic["blocks_total"]:
                        semantic["nodes"]=local["nodes"]+semantic["nodes"]
                    else:
                        semantic=local
                        semantic["issues"].append("NO_RELEASED_CELLS")
            except ProviderError as exc:
                if dispatched or str(exc) not in ("quota","unavailable") or cancel.is_set():
                    raise
                semantic=analyze_local(document)
                semantic["issues"].append("EXTERNAL_"+str(exc).upper())
            finally:
                stop.set()
                monitor.join(timeout=5)
        else:
            semantic = analyze_local(document)
            if local_reason:
                semantic["issues"].append(local_reason)
        # Exact registry codes are evidence-backed candidates, never a write to
        # equipment and never proof that a whole document has been reconciled.
        known={node["id"]:node for node in semantic["nodes"]}
        disputed={(n["evidence"]["sheet"],CELL.fullmatch(n["evidence"]["address"])[2])
                  for n in known.values() if n["kind"] in ("ambiguity","conflict","duplicate")}
        for relation in semantic["relations"]:
            known[relation["source_id"]].setdefault("relations",[]).append(relation)
        for sheet_name,sheet in document.sheets.items():
            columns=_registry_columns(document,sheet_name,sheet)
            if (sheet_name,"1") in disputed:
                columns={}
            if models is not None:
                from .document_effects import verified_rows
                for node in verified_rows(document,sheet_name,sheet,job["site_id"],known,disputed):
                    if "verified_system" in node:
                        known.setdefault(node["id"],node).update(verified_system=node["verified_system"],
                                                               attributes=node["attributes"])
                    else:
                        known.setdefault(node["id"],node).update(verified_row=node["verified_row"])
            for address,cell in sheet.cells.items():
                if cell.text not in codes or (sheet_name,CELL.fullmatch(address)[2]) in disputed:
                    continue
                try:
                    for node in build_ir(document,{"code":(sheet_name,address)},
                                         [Claim(anchor="code",quote=cell.text,kind="equipment")]):
                        candidate=known.setdefault(node["id"],node)
                        basis=_registry_basis(document,sheet_name,sheet,columns,address,codes[cell.text])
                        if basis and basis.get("foreign_site"):
                            candidate["foreign_site"]=True
                        elif basis and basis.get("conflict"):
                            candidate["registry_conflict"]=True
                        elif basis and (models is None or "verified_row" in candidate):
                            candidate["registry"]=basis
                except ValueError:
                    continue
        semantic["nodes"]=[known[key] for key in sorted(known)]
        sheets = [dict(name=name, state=sheet.state, rows=len(sheet.rows), cells=len(sheet.cells),
                       merges=len(sheet.merges), formulas=sum(c.formula is not None for c in sheet.cells.values()))
                  for name, sheet in document.sheets.items()]
        manifest = dict(schema=1, calendar_schema=1, source_sha256=document.sha256, date_system=document.date_system,
                        sheets=sheets, blocks_total=semantic["blocks_total"], blocks_finished=semantic["blocks_finished"],
                        stage="semantic_candidates", provider=semantic["provider"],reused_blocks=semantic.get("reused_blocks",0),
                        mapped=semantic.get("mapped",0),
                        issues=["SEMANTIC_REVIEW_REQUIRED"] + semantic["issues"],
                        relation_count=len(semantic["relations"]),candidate_count=len(semantic["nodes"]))
        if "engineering" in semantic:
            manifest["engineering"]=semantic["engineering"]
            publish(dict(latest,done=latest["steps"]-1,stage="save"))
            manifest["progress"]=dict(latest,done=latest["steps"],stage="complete")
        error = None
    except AnalysisLimit:
        manifest, error = None, "ANALYSIS_LIMIT"
    except ProviderError as exc:
        reason=str(exc)
        safe={"invalid_response","output_limit","authorization","quota","model_denied","unsupported","unavailable","invalid_ca_bundle","outcome_unknown"}
        manifest, error = None, "EXTERNAL_"+reason.upper() if reason in safe else "EXTERNAL_ANALYSIS_FAILED"
    except ValueError:
        manifest, error = None, "INVALID_SOURCE"
    with engine.begin() as conn:
        if not _authorized(conn, job):
            return _finish(conn, job, error="ACCESS_REVOKED")
        if not error:
            conn.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                         {"key":f"catalog:{job['site_id']}"})
        finished = _finish(conn, job, manifest=manifest, error=error)
        if finished and not error:
            conn.execute(text("""INSERT INTO workbook_analysis_blocks (site_id,analysis_id,block_id,node)
                VALUES (:site_id,:analysis_id,:id,CAST(:node AS jsonb))"""),
                [dict(site_id=job["site_id"],analysis_id=job["analysis_id"],id=node["id"],
                      node=json.dumps(node,ensure_ascii=False)) for node in semantic["nodes"]]) if semantic["nodes"] else None
            _apply_links(conn,job,models)
        return finished


def _monitor(engine, job, cancel, stop):
    """Renew only a still-authorized lease; any failed check cancels transport."""
    while not stop.wait(0.5):
        try:
            with engine.begin() as conn:
                if not _authorized(conn,job):
                    cancel.set()
                    return
                renewed=conn.execute(text(f"""UPDATE workbook_analysis_runs
                    SET lease_until=now()+interval '45 seconds',updated_at=now()
                    WHERE {_CURRENT}"""),job).rowcount
                if not renewed:
                    cancel.set()
                    return
        except Exception:
            cancel.set()
            return


async def run(app,*,external=None):
    engine = app.state.engine
    while True:
        try:
            job = await _drain_claim(engine,external)
            if job:
                await _drain_thread(process, engine, job, app.state.models, shutdown=Event())
                continue
        except Exception as exc:
            log.error("document_worker_failed type=%s", type(exc).__name__)
        await asyncio.sleep(3)


def _release_unstarted(engine, job):
    if not job:
        return
    with engine.begin() as conn:
        conn.execute(text("""UPDATE workbook_analysis_runs SET state='queued',claim_token=NULL,lease_until=NULL,
            attempt=greatest(attempt-1,0),revision=revision+1,updated_at=now()
            WHERE analysis_id=:analysis_id AND site_id=:site_id AND state='running' AND claim_token=:claim_token"""),job)


async def _drain_claim(engine,external=None):
    task = asyncio.create_task(asyncio.to_thread(claim, engine,**({} if external is None else {"external":external})))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        try:
            job = await _finish_despite_cancellation(task)
            release = asyncio.create_task(asyncio.to_thread(_release_unstarted, engine, job))
            await _finish_despite_cancellation(release)
        except Exception:
            log.exception("document_worker_release_failed")
        raise


async def _drain_thread(fn, *args, shutdown=None):
    task = asyncio.create_task(asyncio.to_thread(fn, *args, **({"shutdown":shutdown} if shutdown else {})))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        if shutdown:
            shutdown.set()
        try:
            await _finish_despite_cancellation(task)
        except Exception:
            log.exception("document_worker_shutdown_failed")
        raise


async def _finish_despite_cancellation(task):
    while True:
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            if task.done():
                return task.result()
