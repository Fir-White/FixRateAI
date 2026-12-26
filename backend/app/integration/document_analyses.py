"""Register immutable source versions and local analysis jobs in one site transaction."""
from hashlib import sha256
import json
from typing import Literal
from uuid import UUID, uuid5

from fastapi import Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from app.catalog_excel import MAX_FILE
from app.security.permissions import analysis_digest_role, chief_equivalent_roles, is_chief_equivalent
from app.config import RuntimeSettings
from app.document_analysis.gigachat import (analysis_digest, auto_release_enabled, release_available,
                                                released_checksums)
from app.workbooks import workbook_filename
from .management import _audit, _edit
from .source_operations import backfill_school_registry, bind_registry, register_school_source
from .workbooks import _persist_original, require_editor, read_version
from app.document_analysis.extract import extract


BASE = "/api/v1/maintenance/document-analyses"
_READ_RUN = """SELECT r.*,w.filename,w.analysis_only,EXISTS (
    SELECT 1 FROM document_batch_members m JOIN document_batch_members other USING(site_id,batch_id)
    JOIN workbook_analysis_runs sibling ON sibling.site_id=other.site_id AND sibling.analysis_id=other.analysis_id
    WHERE m.site_id=r.site_id AND m.analysis_id=r.analysis_id AND sibling.state IN ('running','queued')
) AS batch_pending,EXISTS (
    SELECT 1 FROM workbook_analysis_runs active WHERE active.site_id=r.site_id AND active.book_id=r.book_id
      AND active.state IN ('running','queued')
) AS active_sibling FROM workbook_analysis_runs r JOIN source_workbooks w USING(site_id,book_id)"""


def _deletable(row):
    return (bool(row["analysis_only"]) and row["state"] not in ("queued", "running")
            and not row["active_sibling"])


class CancelAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    expected_revision: int = Field(ge=1, le=2147483647)


class PermanentDeleteAnalysis(CancelAnalysis):
    acknowledge_permanent: Literal[True]
    password: str = Field(min_length=1, max_length=1024)
    delete_token: str | None = Field(default=None, min_length=16, max_length=128)


class ExistingAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    book_id: UUID
    version: int = Field(ge=1, le=2147483647)
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    external_consent: bool = False
    include_analysis: bool = False


class RetryAnalysis(CancelAnalysis):
    external_consent: bool = False
    accept_duplicate_charge: bool = Field(default=False,strict=True)


class ConfirmEvidence(BaseModel):
    model_config=ConfigDict(extra="forbid",str_strip_whitespace=True)
    request_id: UUID
    equipment_id: UUID
    equipment_revision: int = Field(ge=1,le=2147483647)
    preview_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    reason: str = Field(min_length=1,max_length=1000)


def _external_ai_available(site_id) -> bool:
    from app import ai_settings
    settings = RuntimeSettings.from_environment().document_ai
    return bool(
        not settings.local_only
        and settings.provider != "local"
        and ai_settings.credentials_configured(site_id)
    )


def _public_run(row):
    return dict(analysis_id=str(row["analysis_id"]), book_id=str(row["book_id"]), version=row["version"],
                source_sha256=row["source_sha256"], state=row["state"], revision=row["revision"],
                attempt=row["attempt"], external_consent=row["external_consent"],
                manifest=row["manifest"], error_code=row["error_code"],
                created_at=row["created_at"], updated_at=row["updated_at"])


def _material_matches(session,site,analysis,rows):
    # Re-read the current site evidence for this page only. A later workbook
    # can resolve an old specification without re-running a paid generation.
    materials=[node["material"] for node in rows if "material" in node]
    if not materials:
        return
    # An unfinished document may contain a conflicting price. Do not present
    # an apparently resolved observation before the site evidence is complete.
    if session.scalar(text("""SELECT EXISTS(SELECT 1 FROM workbook_analysis_runs r
        WHERE r.site_id=:site AND (r.state IN ('queued','running') OR (
            (r.state IN ('failed','cancelled') OR r.manifest->>'blocks_total'<>r.manifest->>'blocks_finished'
             OR r.manifest->'issues' ? 'UNVERIFIED_EVIDENCE')
            AND NOT EXISTS (SELECT 1 FROM workbook_analysis_runs replacement
                WHERE replacement.site_id=r.site_id AND replacement.book_id=r.book_id
                  AND replacement.version>=r.version AND replacement.created_at>r.created_at
                  AND replacement.state IN ('partial','completed')
                  AND replacement.manifest->>'blocks_total'=replacement.manifest->>'blocks_finished'
                  AND NOT (replacement.manifest->'issues' ? 'UNVERIFIED_EVIDENCE')
                  AND (NOT r.external_consent OR replacement.manifest->>'provider'='gigachat'))
        )))"""),dict(site=site)):
        for material in materials:
            material.update(state="waiting",price=None)
        return
    params=dict(site=site,analysis=analysis,keys=list({m["key"] for m in materials}),
                codes=list({m["asset_code"] for m in materials if "asset_code" in m}))
    prices=session.execute(text("""
        SELECT b.node->'material'->>'key' AS key,
            count(DISTINCT b.node->'material'->>'price') AS variants,
            min(b.node->'material'->>'price') AS price,
            min(r.analysis_id::text) FILTER (WHERE b.node->'material' ? 'price') AS price_analysis_id,
            bool_or(r.analysis_id=:analysis) AS current
        FROM workbook_analysis_blocks b JOIN workbook_analysis_runs r USING(site_id,analysis_id)
        WHERE b.site_id=:site AND b.node ? 'material' AND b.node->'material'->>'key'=ANY(:keys)
          AND r.state IN ('partial','completed') AND NOT (r.manifest ? 'undone')
          AND b.node->'evidence'->>'sha256'=r.source_sha256
          AND NOT EXISTS (SELECT 1 FROM source_workbook_versions newer WHERE newer.site_id=r.site_id
              AND newer.book_id=r.book_id AND newer.version>r.version)
        GROUP BY b.node->'material'->>'key'"""),params).mappings()
    by_key={r["key"]:r for r in prices}
    equipment=dict(session.execute(text("""
        SELECT DISTINCT e.asset_code,e.equipment_id FROM equipment e
        JOIN engineering_systems s USING(site_id,system_id)
        JOIN source_workbook_equipment l USING(site_id,equipment_id)
        JOIN source_workbooks w USING(site_id,book_id)
        JOIN audit_events a ON a.site_id=l.site_id AND a.entity_type='source_workbook_equipment'
            AND a.action='link_document_evidence' AND a.after_snapshot->>'equipment_id'=e.equipment_id::text
            AND a.after_snapshot->>'book_id'=l.book_id::text AND a.after_snapshot->>'version'=l.version::text
            AND a.after_snapshot->'registry'->>'revision'=e.revision::text
        JOIN workbook_analysis_runs ar ON ar.site_id=a.site_id AND ar.analysis_id=a.entity_id
        WHERE e.site_id=:site AND e.status='active' AND s.is_active AND w.analysis_only AND NOT (ar.manifest ? 'undone')
          AND NOT EXISTS (SELECT 1 FROM document_registry_conflicts c
              WHERE c.site_id=e.site_id AND c.asset_code=e.asset_code)
          AND e.asset_code=ANY(:codes) AND NOT EXISTS (SELECT 1 FROM source_workbook_versions newer
              WHERE newer.site_id=l.site_id AND newer.book_id=l.book_id AND newer.version>l.version)
        """),params).all()) if params["codes"] else {}
    for m in materials:
        price=by_key.get(m["key"])
        if not price or not price["current"]:
            m["state"]="historical"
            continue
        target=equipment.get(m.get("asset_code"))
        m.update(equipment_id=target,state="waiting")
        if price["variants"]>1:
            m.update(state="conflict",price=None)
        elif price["variants"]==1:
            m.update(price=price["price"],price_analysis_id=price["price_analysis_id"],currency="RUB")
            if target:
                m["state"]="matched"


def _approved_scope(v,row,month):
    from calendar import monthrange
    from datetime import date
    from app.security.permissions import permits
    from .workbook_source_links import _ELIGIBLE
    if not permits(v.principal.role,"edit_plan"):
        raise HTTPException(403,"Нет права на подготовку плана.")
    if row["manifest"].get("undone"):
        raise HTTPException(409,"Импорт отменён.")
    if row["batch_pending"] or row["state"] not in ("partial","completed"):
        raise HTTPException(409,"Дождитесь проверки документов.")
    start=date.fromisoformat(month+"-01")
    end=start.replace(day=monthrange(start.year,start.month)[1])
    params=dict(site=v.principal.site_id,id=row["analysis_id"],book=row["book_id"],version=row["version"],
                starts_on=start,ends_on=end)
    targets=v.session.execute(text("""
        WITH evidence AS (
            SELECT d.equipment_id,d.equipment_revision AS revision FROM document_decisions d
            WHERE d.site_id=:site AND d.analysis_id=:id
            UNION
            SELECT l.equipment_id,(a.after_snapshot->'registry'->>'revision')::int
            FROM source_workbook_equipment l JOIN audit_events a ON a.site_id=l.site_id
                AND a.action='link_document_evidence' AND a.entity_type='source_workbook_equipment'
                AND a.after_snapshot->>'equipment_id'=l.equipment_id::text
                AND a.after_snapshot->>'book_id'=l.book_id::text AND a.after_snapshot->>'version'=l.version::text
                AND a.after_snapshot->'evidence'->>'sheet'=l.sheet_name
                AND (a.after_snapshot->'registry'->>'row')::int=l.row_number
            JOIN workbook_analysis_runs ar ON ar.site_id=a.site_id AND ar.analysis_id=a.entity_id
            WHERE l.site_id=:site AND l.book_id=:book AND l.version=:version AND NOT (ar.manifest ? 'undone')
            UNION
            SELECT equipment_id,revision FROM document_import_effects WHERE site_id=:site AND analysis_id=:id
        )
        SELECT x.equipment_id,x.revision,e.revision=x.revision AND e.status='active' AND s.is_active
            AND NOT EXISTS (SELECT 1 FROM document_registry_conflicts conflict
                WHERE conflict.site_id=e.site_id AND conflict.asset_code=e.asset_code) AS valid
        FROM evidence x LEFT JOIN equipment e ON e.site_id=:site AND e.equipment_id=x.equipment_id
        LEFT JOIN engineering_systems s ON s.site_id=e.site_id AND s.system_id=e.system_id
        WHERE NOT EXISTS (SELECT 1 FROM source_workbook_versions v WHERE v.site_id=:site
            AND v.book_id=:book AND v.version>:version)"""),params).all()
    if not targets or not all(valid for _,_,valid in targets):
        raise HTTPException(409,"Нет актуального состава оборудования. Проверьте версию и связи.")
    eligible=_ELIGIBLE.replace("<=:checked_on","<=:ends_on").replace(":checked_on<=",":starts_on<=")
    bindings=v.session.execute(text(eligible+""" AND b.equipment_id=ANY(CAST(:equipment AS uuid[]))
        AND (least(b.valid_to,r.active_until,d.effective_to) IS NULL OR
          greatest(b.valid_from,r.active_from,d.effective_from)<=least(b.valid_to,r.active_until,d.effective_to))
        ORDER BY b.binding_id LIMIT 501"""),dict(params,equipment=[target for target,_,_ in targets])).mappings().all()
    if len(bindings)>500:
        raise HTTPException(422,"Больше 500 нормативных привязок. Состав не был сокращён.")
    if {b["equipment_id"] for b in bindings}!={target for target,_,_ in targets}:
        raise HTTPException(409,"Не для всего оборудования есть утверждённые регламенты на этот месяц.")
    basis=dict(params,targets=sorted((str(k),rev) for k,rev,_ in targets),
               bindings=[str(b["binding_id"]) for b in bindings],sha=row["source_sha256"])
    scope=dict(analysis_id=row["analysis_id"],book_id=row["book_id"],version=row["version"],
               source_sha256=row["source_sha256"],
               scope_sha256=sha256(json.dumps(basis,sort_keys=True,default=str).encode()).hexdigest())
    return dict(starts_on=start,ends_on=end,include_regulations=True,catalog=None,document_scope=scope,
                binding_ids=[b["binding_id"] for b in bindings])


def verify_document_scope(v,request):
    require_editor(v)
    scope=request.document_scope
    row=v.session.execute(text(_READ_RUN+" WHERE r.site_id=:site AND r.analysis_id=:id"),
        dict(site=v.principal.site_id,id=scope.analysis_id)).mappings().first()
    if not row:
        raise HTTPException(404,"Основание расчёта недоступно.")
    current=_approved_scope(v,row,request.starts_on.isoformat()[:7])
    if (current["document_scope"]!=scope.model_dump() or not request.binding_ids or request.catalog
            or current["starts_on"]!=request.starts_on or current["ends_on"]!=request.ends_on
            or set(current["binding_ids"])!=set(request.binding_ids)):
        raise HTTPException(409,"Состав по документу изменился. Выполните расчёт заново.")


def register_routes(app, views):
    @app.post(BASE, status_code=202)
    def create(response: Response, request_id: UUID = Form(...), file: list[UploadFile] = File(...),
               external_consent: bool = Form(False,description="Явное разрешение передать содержимое загружаемых книг GigaChat для этого запуска; возможна плата"), v=Depends(views)):
        require_editor(v)
        if not file or len(file)>10:
            raise HTTPException(413, "Допускается не более 10 файлов.")
        size = 0
        content = []
        for entry in file:
            data = entry.file.read(MAX_FILE+1)
            if external_consent and not release_available(v.principal.site_id,sha256(data).hexdigest()):
                raise HTTPException(409,"Нет допуска на внешнюю обработку технических ячеек этой версии.")
            size += len(data)
            if len(data)>MAX_FILE or size>4*MAX_FILE:
                raise HTTPException(413, "Превышен допустимый размер файлов.")
            content.append((entry.filename or "", data))
        response.headers["Cache-Control"] = "private, no-store"
        return dict(items=register_batch(v, request_id, content, external_consent=external_consent))

    @app.post(BASE+"/existing",status_code=202)
    def create_existing(command: ExistingAnalysis,response: Response,v=Depends(views)):
        require_editor(v)
        if command.external_consent and not release_available(v.principal.site_id,command.source_sha256):
            raise HTTPException(409,"Внешний анализ временно недоступен: не настроен допуск и фильтрация содержимого.")
        response.headers["Cache-Control"]="private, no-store"
        return register_existing(v,command.request_id,command.book_id,command.version,command.source_sha256,
                                 external_consent=command.external_consent,
                                 include_analysis=command.include_analysis)

    @app.get(BASE)
    def listing(response: Response, offset: int = Query(0,ge=0,le=1000000),overview:bool=False,
                training:bool=False,group_books:bool=False,book_id:UUID|None=None,v=Depends(views)):
        require_editor(v)
        response.headers["Cache-Control"]="private, no-store"
        params = dict(site=v.principal.site_id,offset=offset)
        if training:
            from app.security.permissions import permits
            if not permits(v.principal.role,"edit_plan"):
                raise HTTPException(403,"Нет права на подготовку плана.")
            items=v.session.execute(text("""WITH latest AS (
                SELECT DISTINCT ON (t.analysis_id) t.analysis_id,t.revision,t.created_at
                FROM training_plan_versions t JOIN workbook_analysis_runs r USING(site_id,analysis_id)
                WHERE t.site_id=:site AND NOT (r.manifest ? 'undone')
                  AND coalesce(r.error_code,'') NOT IN ('ACCESS_REVOKED','INVALID_SOURCE')
                ORDER BY t.analysis_id,t.revision DESC
            ), page AS (
                SELECT *,count(*) OVER () AS total FROM latest
                ORDER BY created_at DESC,analysis_id LIMIT 10 OFFSET :offset
            )
            SELECT p.analysis_id,p.revision,p.total,w.filename,t.snapshot->>'month' AS month,
                t.snapshot->>'action'='assign' AS assigned,
                t.snapshot->>'state' AS state,(t.snapshot->>'order_count')::int AS order_count,
                jsonb_array_length(t.snapshot->'loads') AS shift_count,
                jsonb_array_length(t.snapshot->'jobs') AS job_count,
                t.snapshot->'jobs'->0->>'start' AS first_start,r.state='cancelled' AS stopped
            FROM page p JOIN training_plan_versions t USING(analysis_id,revision)
            JOIN workbook_analysis_runs r USING(site_id,analysis_id)
            JOIN source_workbooks w USING(site_id,book_id)
            WHERE t.site_id=:site ORDER BY p.created_at DESC,p.analysis_id"""),params).mappings().all()
            landing={}
            if not items and not offset:
                landing=dict(v.session.execute(text("""SELECT
                    (SELECT analysis_id FROM workbook_analysis_runs WHERE site_id=:site
                     AND state<>'cancelled' AND NOT (manifest ? 'undone') ORDER BY created_at DESC LIMIT 1) AS latest,
                    NOT EXISTS (SELECT FROM equipment WHERE site_id=:site)
                    AND NOT EXISTS (SELECT FROM operation_templates WHERE site_id=:site)
                    AND NOT EXISTS (SELECT FROM schedule_plans WHERE site_id=:site)
                    AND NOT EXISTS (SELECT FROM work_orders WHERE site_id=:site) AS empty_site
                    """),params).mappings().one())
            return dict(**landing,items=[{k:v for k,v in item.items() if k!="total"} for item in items],
                        total=items[0]["total"] if items else 0)
        params["book"] = book_id
        selection = """SELECT analysis_id FROM workbook_analysis_runs
            WHERE site_id=:site AND (CAST(:book AS uuid) IS NULL OR book_id=:book)"""
        if group_books:
            selection = """SELECT DISTINCT ON (book_id) analysis_id FROM workbook_analysis_runs
                WHERE site_id=:site AND (CAST(:book AS uuid) IS NULL OR book_id=:book)
                ORDER BY book_id,version DESC,created_at DESC,analysis_id DESC"""
        rows = v.session.execute(text("WITH selected AS ("+selection+"), page AS ("+_READ_RUN+""" WHERE r.site_id=:site
            AND r.analysis_id IN (SELECT analysis_id FROM selected)
            ORDER BY r.created_at DESC,r.analysis_id LIMIT 25 OFFSET :offset)
            SELECT page.*,training.revision AS training_revision,training.state AS training_state FROM page
            LEFT JOIN LATERAL (SELECT t.revision,t.snapshot->>'state' AS state FROM training_plan_versions t
                WHERE t.site_id=page.site_id AND t.analysis_id=page.analysis_id ORDER BY t.revision DESC LIMIT 1)
                training ON true ORDER BY page.created_at DESC,page.analysis_id"""),params).mappings()
        total = v.session.scalar(text("SELECT count(*) FROM ("+selection+") selected"),params)
        external_auto = auto_release_enabled()
        external_releases = released_checksums(v.principal.site_id)
        summary = {
            "external_available": (external_auto or bool(external_releases)) and _external_ai_available(v.principal.site_id),
            "external_release_sha256": external_releases,
            "external_release_all": external_auto,
        }
        if overview and not offset and is_chief_equivalent(v.principal.role):
            summary["overview"]=dict(v.session.execute(text("""SELECT
                (SELECT count(*) FROM engineering_systems WHERE site_id=:site AND is_active) AS systems,
                (SELECT count(*) FROM equipment WHERE site_id=:site AND status='active') AS equipment,
                (SELECT count(*) FROM operation_templates WHERE site_id=:site AND is_active) AS operations,
                (SELECT count(*) FROM regulation_documents WHERE site_id=:site) AS regulations,
                (SELECT count(*) FROM site_memberships WHERE site_id=:site AND is_active) AS members,
                (SELECT count(*) FROM document_registry_conflicts WHERE site_id=:site) AS conflicts
                """),params).mappings().one())
        return dict(items=[dict(_public_run(row),filename=row["filename"],batch_pending=row["batch_pending"],
                                training_revision=row["training_revision"],training_state=row["training_state"],
                                deletable=_deletable(row))
                           for row in rows],total=total,**summary)

    @app.get(BASE+"/{analysis_id}")
    def get_analysis(analysis_id: UUID, response: Response,
                     month: str|None=Query(None,pattern=r"^(20[0-9]{2}|21[0-9]{2}|2200)-(0[1-9]|1[0-2])$"),
                     v=Depends(views)):
        require_editor(v)
        row = v.session.execute(text(_READ_RUN+" WHERE r.site_id=:site AND r.analysis_id=:id"),
                                dict(site=v.principal.site_id,id=analysis_id)).mappings().first()
        if not row:
            raise HTTPException(404,"Анализ не найден.")
        response.headers["Cache-Control"]="private, no-store"
        deletable=_deletable(row)
        from .document_purge import delete_token
        result=dict(_public_run(row),filename=row["filename"],batch_pending=row["batch_pending"],
                    deletable=deletable,
                    delete_token=(delete_token(v.session,v.principal.site_id,row["book_id"]) if deletable else None))
        if row["state"]=="cancelled":
            result["training_revision"]=v.session.scalar(text("""SELECT max(revision) FROM training_plan_versions
                WHERE site_id=:site AND analysis_id=:id"""),dict(site=v.principal.site_id,id=analysis_id))
        if month:
            result["approved_scope"]=_approved_scope(v,row,month)
        return result

    def _load_source_calendar(analysis_id: UUID, response: Response, v, *, allow_undone_history: bool = False):
        from app.document_analysis.source_calendar import source_calendar
        from app.security.permissions import permits
        require_editor(v)
        if not permits(v.principal.role,"edit_plan"):
            raise HTTPException(403,"Нет права на подготовку плана.")
        response.headers["Cache-Control"]="private, no-store"
        params=dict(site=v.principal.site_id,id=analysis_id)
        row=v.session.execute(text(_READ_RUN+" WHERE r.site_id=:site AND r.analysis_id=:id"),params).mappings().first()
        if not row:
            raise HTTPException(404,"Анализ не найден.")
        # This read and the isolated educational solver use only the original XLSX.
        # The registry, approved scope and production publication keep their batch barriers.
        stopped=row["state"]=="cancelled"
        undone=bool(row["manifest"].get("undone"))
        has_assigned_history = bool(allow_undone_history and undone and v.session.scalar(text("""
            SELECT 1 FROM training_plan_versions
            WHERE site_id=:site AND analysis_id=:id AND snapshot->>'action'='assign' LIMIT 1"""), params))
        if (row["error_code"] in ("ACCESS_REVOKED","INVALID_SOURCE")
                or (undone and not has_assigned_history)
                or (stopped and not v.session.scalar(text("""SELECT 1 FROM training_plan_versions
                    WHERE site_id=:site AND analysis_id=:id LIMIT 1"""),params))):
            raise HTTPException(409,"Основание расчёта недоступно.")
        original=v.session.execute(text("""SELECT content,
              EXISTS (SELECT 1 FROM source_workbook_versions n WHERE n.site_id=w.site_id
                 AND n.book_id=w.book_id AND n.version>w.version
                 AND (n.sha256 IS DISTINCT FROM w.sha256 OR n.content IS DISTINCT FROM w.content)) AS replaced
            FROM source_workbook_versions w
            WHERE site_id=:site AND book_id=:book AND version=:version AND sha256=:sha"""),
            dict(params,book=row["book_id"],version=row["version"],sha=row["source_sha256"])).first()
        if not original or sha256(original.content).hexdigest()!=row["source_sha256"] or (original.replaced and not v.session.scalar(text("""SELECT 1 FROM training_plan_versions
                WHERE site_id=:site AND analysis_id=:id LIMIT 1"""),params)):
            raise HTTPException(409,"Версия книги изменилась.")
        site_meta = v.session.execute(
            text("SELECT is_training, timezone FROM sites WHERE site_id=:site"), params
        ).mappings().one()
        try:
            from app.document_analysis.source_calendar import PARSER_VERSION
            from .source_operations import load
            plan=load(v.session,params,row["source_sha256"])
            from .training_plans import _version
            current_plan=_version(v,analysis_id)
            has_versions=bool(current_plan)
            if (plan is None or plan.get("parser_version") != PARSER_VERSION
                    or (not has_versions and (not plan.get("source") or not plan.get("training") or not plan.get("fields")))):
                computed = source_calendar(
                    bytes(original.content),
                    row["source_sha256"],
                    site=v.principal.site_id,
                    training_site=True,
                    timezone=site_meta["timezone"],
                )
                if computed is not None and (plan is None or computed.get("source")):
                    plan = computed
            if plan:
                bind_registry(v.session,params,plan)
                from .document_clarifications import resolve_effective_plan
                resolved=resolve_effective_plan(
                    v, analysis_id, plan, bytes(original.content), row["source_sha256"],
                    training_site=True, timezone=site_meta["timezone"],
                )
                if resolved is not plan:
                    plan=resolved
                    if plan.get("source"):
                        bind_registry(v.session,params,plan)
                from .training_dispatch import roster, available_workers
                plan["workers"]=available_workers(v)
                plan["worker_count"]=len(plan["workers"])
                plan["worker_slots"]=[item["slot"] for item in plan["workers"]]
                active=bool(site_meta["is_training"] and plan.get("training") and not
                            (stopped or undone or original.replaced or plan.get("registry_issue")))
                matching=current_plan and current_plan.get("source_sha256")==row["source_sha256"]
                planned={j["row"] for j in current_plan["jobs"]} if matching else set()
                state=current_plan["state"] if matching else "empty"
                crew=bool(active and planned and roster(v))
                for task in plan["tasks"]:
                    if not task.get("readiness"):
                        continue
                    available=active and task["row"] in planned and bool(task.get("operation_id"))
                    status="blocked"
                    if available and state=="released":
                        status="assigned" if current_plan.get("action")=="assign" else "available" if crew else "needs_roster"
                    elif active:
                        status="needs_release" if available else "needs_plan"
                    task["readiness"].update(assignment=status,release=available and state=="approved",
                                             released=available and state=="released")
                meaning=row["manifest"].get("engineering",{})
                if "categories" in meaning and not undone and plan.get("sha256")==row["source_sha256"]:
                    from app.document_analysis.engineering import reconcile_schedule
                    reconcile_schedule(plan,meaning)
                plan.update(replaced=original.replaced,stopped=stopped or undone,book_version=row["version"])
                from .document_clarifications import attach_clarification_revisions
                attach_clarification_revisions(v.session, v.principal.site_id, analysis_id, plan)
            return dict(calendar=plan)
        except (ValueError,KeyError,OverflowError):
            raise HTTPException(422,"Проверьте параметры месяца, смены и длительности в исходном графике.") from None

    @app.get(BASE+"/{analysis_id}/source-calendar")
    def source_calendar_preview(analysis_id: UUID,response: Response,v=Depends(views)):
        return _load_source_calendar(analysis_id, response, v)

    from .document_clarifications import register_clarification_routes
    register_clarification_routes(app,views,BASE,_load_source_calendar)
    from .document_staffing import register_staffing_routes
    register_staffing_routes(app,views,BASE,_load_source_calendar)

    from .training_plans import register_training
    register_training(app,views,BASE+"/{analysis_id}/training-plan",_load_source_calendar)

    @app.get(BASE+"/{analysis_id}/candidates")
    def candidates(analysis_id: UUID, response: Response, offset: int = Query(0,ge=0,le=1000000),
                   limit: int = Query(50,ge=1,le=100), view: str=Query("all",pattern="^(all|applied|review)$"), v=Depends(views)):
        require_editor(v)
        params=dict(site=v.principal.site_id,id=analysis_id,offset=offset,limit=limit)
        if not v.session.scalar(text("SELECT 1 FROM workbook_analysis_runs WHERE site_id=:site AND analysis_id=:id"),params):
            raise HTTPException(404,"Анализ не найден.")
        params["view"]=view
        projection="""WITH calendar_rows AS (
            SELECT o.sheet,p->>'row' AS row_number,o.operation->>'title_cell' AS title_cell,
                CASE WHEN (o.operation->'issues') ? 'unmarked' OR (o.operation->>'reason'='Нет отметок на месяц'
                     AND o.operation->>'frequency' ~ '^[0-9]+/год$') THEN NULL
                     ELSE o.operation->>'reason' END AS issue
            FROM site_source_operations o
            CROSS JOIN LATERAL jsonb_array_elements(o.operation->'parts') p
            WHERE o.site_id=:site AND o.analysis_id=:id
        ), projected AS (
            SELECT b.node,b.block_id,
                CASE WHEN cr.title_cell=b.node->'evidence'->>'address' THEN cr.issue END AS calendar_issue,
                CASE
                WHEN r.manifest ? 'undone' THEN 'withdrawn'
                WHEN b.node ? 'foreign_site' OR b.node ? 'registry_conflict' OR c.asset_code IS NOT NULL THEN 'conflict'
                WHEN f.action IS NOT NULL AND (e.revision<>f.revision OR e.status<>'active') THEN 'changed'
                WHEN f.action IS NOT NULL THEN f.action
                WHEN b.node ? 'system_effect' THEN CASE WHEN s.is_active AND
                    s.revision::text=b.node->'system_effect'->>'revision'
                    THEN b.node->'system_effect'->>'action' ELSE 'changed' END
                WHEN d.decision_id IS NOT NULL THEN 'confirmed'
                WHEN b.node ? 'awaiting_system' THEN 'waiting'
                WHEN sc.analysis_id IS NOT NULL AND NOT (b.node ? 'reason') AND (
                    (b.node->>'kind'='system' AND b.node->>'value'=sc.basis->>'system'
                     AND b.node->'evidence'->>'sheet'=sc.basis->>'source')
                    OR (cr.row_number IS NOT NULL AND
                        (cr.issue IS NULL OR cr.title_cell<>b.node->'evidence'->>'address')
                        AND ((b.node ? 'column_rule' AND b.node->>'kind' IN
                             ('mark','duration','periodicity','norm','operation'))
                             OR (b.node->>'kind' IN ('operation','point') AND
                                 regexp_replace(cr.title_cell,'[0-9]+$','')=
                                 regexp_replace(b.node->'evidence'->>'address','[0-9]+$',''))))
                ) THEN 'calendar'
                ELSE 'review' END AS effect
            FROM workbook_analysis_blocks b JOIN workbook_analysis_runs r USING(site_id,analysis_id)
            LEFT JOIN document_import_effects f USING(site_id,analysis_id,block_id)
            LEFT JOIN document_decisions d USING(site_id,analysis_id,block_id)
            LEFT JOIN site_source_calendars sc ON sc.site_id=b.site_id AND sc.analysis_id=b.analysis_id
                AND sc.basis->>'sha256'=r.source_sha256 AND jsonb_array_length(sc.basis->'days')>0
            LEFT JOIN calendar_rows cr ON cr.sheet=b.node->'evidence'->>'sheet'
                AND cr.row_number=substring(b.node->'evidence'->>'address','[0-9]+$')
            LEFT JOIN equipment e ON e.site_id=f.site_id AND e.equipment_id=f.equipment_id
            LEFT JOIN engineering_systems s ON s.site_id=b.site_id AND s.system_id=(b.node->'system_effect'->>'system_id')::uuid
            LEFT JOIN document_registry_conflicts c ON c.site_id=b.site_id AND b.node->>'kind'='equipment'
                AND c.asset_code=b.node->>'value'
            WHERE b.site_id=:site AND b.analysis_id=:id
        ), filtered AS (
            SELECT * FROM projected WHERE :view='all' OR
                (:view='applied' AND effect IN ('create','fill_serial','support','confirmed','system_create','system_support')) OR
                (:view='review' AND effect IN ('conflict','review','changed','waiting'))
        ) """
        rows=v.session.scalars(text(projection+"""SELECT node||jsonb_build_object('effect',effect)||
            CASE WHEN calendar_issue IS NULL THEN '{}'::jsonb ELSE jsonb_build_object('calendar_issue',calendar_issue) END
            FROM filtered ORDER BY block_id LIMIT :limit OFFSET :offset"""),params).all()
        _material_matches(v.session,v.principal.site_id,analysis_id,rows)
        total=v.session.scalar(text(projection+"SELECT count(*) FROM filtered"),params)
        response.headers["Cache-Control"]="private, no-store"
        return dict(items=rows,total=total,offset=offset)

    @app.get(BASE+"/{analysis_id}/candidates/{block_id}/matches")
    def candidate_matches(analysis_id: UUID, block_id: str, response: Response, v=Depends(views)):
        result=_current_match(analysis_id,block_id,response,v)
        if result["state"]=="exact":
            saved=v.session.execute(text("""SELECT decision_id,preview_sha256 FROM document_decisions
                WHERE site_id=:site AND analysis_id=:id AND block_id=:block"""),
                dict(site=v.principal.site_id,id=analysis_id,block=block_id)).mappings().first()
            if saved:
                result["decision_id"]=saved["decision_id"]
                result["state"]="confirmed" if result.pop("preview_sha256")==saved["preview_sha256"] else "conflict"
            else:
                # Same immutable evidence and target revision only. No automatic confirmation.
                target=result["matches"][0]
                prior=v.session.scalar(text("""SELECT old.analysis_id FROM document_decisions d
                    JOIN workbook_analysis_runs old USING(site_id,analysis_id)
                    JOIN workbook_analysis_runs current_run USING(site_id,book_id,version,source_sha256,input_digest)
                    WHERE d.site_id=:site AND current_run.analysis_id=:id AND d.block_id=:block
                    AND d.equipment_id=:equipment AND d.equipment_revision=:rev AND d.confirmed_by=:actor
                    AND old.state IN ('partial','completed') AND NOT (old.manifest ? 'undone')
                    ORDER BY old.created_at DESC LIMIT 1"""),
                    dict(site=v.principal.site_id,id=analysis_id,block=block_id,actor=v.principal.user_id,
                         equipment=target["equipment_id"],rev=target["revision"]))
                if prior:
                    result["previous_analysis_id"]=str(prior)
        return result

    def _current_match(analysis_id,block_id,response,v):
        from app.document_analysis.extract import extract
        require_editor(v)
        if len(block_id)!=64 or any(c not in "0123456789abcdef" for c in block_id):
            raise HTTPException(404,"Кандидат не найден.")
        params=dict(site=v.principal.site_id,id=analysis_id,block=block_id)
        locked=v.session.scalar(text("""SELECT src.book_id FROM source_workbooks src
            JOIN workbook_analysis_runs r ON r.site_id=src.site_id AND r.book_id=src.book_id
            WHERE r.site_id=:site AND r.analysis_id=:id FOR SHARE OF src"""),params)
        if not locked:
            raise HTTPException(404,"Кандидат не найден.")
        row=v.session.execute(text("""SELECT b.node,r.source_sha256,r.version,w.content,r.manifest ? 'undone' AS undone,
            (SELECT max(n.version) FROM source_workbook_versions n
                WHERE n.site_id=r.site_id AND n.book_id=r.book_id) AS latest
            FROM workbook_analysis_blocks b JOIN workbook_analysis_runs r USING(site_id,analysis_id)
            JOIN source_workbook_versions w ON w.site_id=r.site_id AND w.book_id=r.book_id AND w.version=r.version
            WHERE b.site_id=:site AND b.analysis_id=:id AND b.block_id=:block"""),params).mappings().first()
        if not row:
            raise HTTPException(404,"Кандидат не найден.")
        response.headers["Cache-Control"]="private, no-store"
        if row["undone"] or row["version"]!=row["latest"]:
            return dict(state="historical",matches=[])
        node=row["node"]
        if node.get("foreign_site") or node.get("registry_conflict"):
            return dict(state="conflict",matches=[])
        try:
            evidence=node["evidence"]
            canonical={key:node[key] for key in ("kind","value","status","evidence")}
            expected=sha256(json.dumps(canonical,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()
            if (node.get("kind")!="equipment" or node.get("status")!="review"
                    or node.get("id")!=block_id or expected!=block_id or
                    node.get("value")!=evidence["text"] or evidence["sha256"]!=row["source_sha256"]):
                return dict(state="unknown",matches=[])
            doc=extract(bytes(row["content"]),expected_sha256=row["source_sha256"],site=v.principal.site_id)
            doc.evidence(evidence["sheet"],evidence["address"],evidence["text"],evidence["start"],evidence["end"])
            cell=doc.sheets[evidence["sheet"]].cells[evidence["address"]]
            if evidence["start"]!=0 or evidence["end"]!=len(cell.text):
                return dict(state="unknown",matches=[])
        except (KeyError,TypeError,ValueError):
            raise HTTPException(409,"Исходное свидетельство изменилось или недоступно.") from None
        if v.session.scalar(text("""SELECT EXISTS(SELECT 1 FROM document_registry_conflicts
            WHERE site_id=:site AND asset_code=:code)"""),dict(site=v.principal.site_id,code=node["value"])):
            return dict(state="conflict",matches=[])
        matches=v.session.execute(text("""SELECT e.equipment_id,e.asset_code,e.name,e.revision,e.system_id
            FROM equipment e JOIN engineering_systems s ON s.site_id=e.site_id AND s.system_id=e.system_id
            WHERE e.site_id=:site AND e.status='active' AND s.is_active AND e.asset_code=:code"""),
            dict(site=v.principal.site_id,code=node["value"])).mappings().all()
        result=dict(state="exact" if len(matches)==1 else "unknown",matches=[dict(item) for item in matches])
        if len(matches)==1:
            target=matches[0]
            basis=dict(analysis_id=str(analysis_id),block_id=block_id,source_sha256=row["source_sha256"],
                       version=row["version"],equipment_id=str(target["equipment_id"]),equipment_revision=target["revision"])
            result["preview_sha256"]=sha256(json.dumps(basis,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        return result

    @app.post(BASE+"/{analysis_id}/candidates/{block_id}/matches/confirm")
    def confirm_match(analysis_id: UUID, block_id: str, command: ConfirmEvidence,request: Request,response: Response,v=Depends(views)):
        from app.security.sessions import authenticate
        require_editor(v)
        site,actor=v.principal.site_id,v.principal.user_id
        identity=uuid5(site,f"document-link:{actor}:{command.request_id}")
        intent=dict(analysis_id=str(analysis_id),block_id=block_id,**command.model_dump(mode="json",exclude={"request_id"}))
        with _edit(v,roles=("chief_engineer",),exact_roles=True,permission="edit_source_workbook"):
            current_principal=authenticate(request,v.session,lock=True)
            if (current_principal.user_id,current_principal.site_id,current_principal.role)!=(actor,site,v.principal.role):
                raise HTTPException(403,"Контекст доступа изменился.")
            if not v.session.scalar(text("SELECT is_active FROM sites WHERE site_id=:site FOR SHARE"),{"site":site}):
                raise HTTPException(403,"Объект недоступен.")
            v.session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),{"key":str(identity)})
            receipt=v.session.scalar(text("""SELECT after_snapshot FROM audit_events WHERE site_id=:site
                AND actor_user_id=:actor AND entity_type='document_decisions' AND entity_id=:identity AND action='confirm'"""),
                dict(site=site,actor=actor,identity=identity))
            if receipt:
                if receipt["intent"]!=intent:raise HTTPException(409,"Ключ повтора использован с другими параметрами.")
                return receipt["response"]
            source=v.session.scalar(text("""SELECT src.book_id FROM source_workbooks src
                JOIN workbook_analysis_runs r ON r.site_id=src.site_id AND r.book_id=src.book_id
                WHERE r.site_id=:site AND r.analysis_id=:id FOR UPDATE OF src"""),dict(site=site,id=analysis_id))
            if not source:raise HTTPException(404,"Источник не найден.")
            target=v.session.execute(text("""SELECT equipment_id,revision FROM equipment
                WHERE site_id=:site AND equipment_id=:id FOR UPDATE"""),dict(site=site,id=command.equipment_id)).mappings().first()
            if not target:raise HTTPException(404,"Оборудование не найдено.")
            current=_current_match(analysis_id,block_id,response,v)
            if (current["state"]!="exact" or current.get("preview_sha256")!=command.preview_sha256
                    or str(current["matches"][0]["equipment_id"])!=str(command.equipment_id)
                    or target["revision"]!=command.equipment_revision):
                raise HTTPException(409,"Источник или оборудование изменились. Повторите проверку.")
            params=dict(site=site,analysis=analysis_id,block=block_id,equipment=command.equipment_id,
                        revision=command.equipment_revision,preview=command.preview_sha256,reason=command.reason,actor=actor)
            decision=v.session.execute(text("""INSERT INTO document_decisions
                (site_id,analysis_id,block_id,equipment_id,equipment_revision,preview_sha256,reason,confirmed_by)
                VALUES (:site,:analysis,:block,:equipment,:revision,:preview,:reason,:actor)
                ON CONFLICT (site_id,analysis_id,block_id) DO NOTHING RETURNING decision_id"""),params).scalar()
            if decision is None:
                existing=v.session.execute(text("""SELECT decision_id,equipment_id,equipment_revision,preview_sha256,reason FROM document_decisions
                    WHERE site_id=:site AND analysis_id=:analysis AND block_id=:block"""),
                    params).mappings().one()
                if (existing["equipment_id"]!=command.equipment_id or existing["equipment_revision"]!=command.equipment_revision or
                        existing["preview_sha256"]!=command.preview_sha256 or existing["reason"]!=command.reason):
                    raise HTTPException(409,"Связь уже подтверждена с другим основанием.")
                decision=existing["decision_id"]
            result=dict(decision_id=str(decision),analysis_id=str(analysis_id),block_id=block_id,
                        equipment_id=str(command.equipment_id),state="confirmed")
            _audit(v,"document_decisions",identity,"confirm",dict(intent=intent,response=result))
            response.headers["Cache-Control"]="private, no-store"
            return result

    @app.get(BASE+"/{analysis_id}/decisions/{decision_id}")
    def read_decision(analysis_id: UUID,decision_id: UUID,response: Response,v=Depends(views)):
        require_editor(v)
        row=v.session.execute(text("""SELECT decision_id,analysis_id,block_id,equipment_id,equipment_revision,preview_sha256
            FROM document_decisions WHERE site_id=:site AND analysis_id=:analysis AND decision_id=:decision"""),
            dict(site=v.principal.site_id,analysis=analysis_id,decision=decision_id)).mappings().first()
        if not row:raise HTTPException(404,"Решение не найдено.")
        response.headers["Cache-Control"]="private, no-store"
        return dict(row)

    @app.post(BASE+"/{analysis_id}/cancel")
    def cancel(analysis_id: UUID, command: CancelAnalysis, response: Response, v=Depends(views)):
        require_editor(v)
        site, actor = v.principal.site_id, v.principal.user_id
        receipt = uuid5(site,f"document-cancel:{actor}:{command.request_id}")
        with _edit(v, roles=("chief_engineer",), exact_roles=True, permission="edit_source_workbook"):
            if not v.session.scalar(text("SELECT is_active FROM sites WHERE site_id=:site FOR SHARE"),{"site":site}):
                raise HTTPException(403,"Объект недоступен.")
            v.session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),{"key":str(receipt)})
            prior = v.session.scalar(text("""SELECT after_snapshot FROM audit_events WHERE site_id=:site
                AND actor_user_id=:actor AND entity_type='workbook_analysis_runs' AND entity_id=:receipt
                AND action='cancel'"""),dict(site=site,actor=actor,receipt=receipt))
            intent = dict(analysis_id=str(analysis_id),expected_revision=command.expected_revision)
            if prior:
                if prior["intent"] != intent:
                    raise HTTPException(409,"Ключ повтора использован с другими параметрами.")
                return prior["response"]
            row = v.session.execute(text("""SELECT * FROM workbook_analysis_runs WHERE site_id=:site
                AND analysis_id=:id FOR UPDATE"""),dict(site=site,id=analysis_id)).mappings().first()
            if not row:
                raise HTTPException(404,"Анализ не найден.")
            if row["revision"] != command.expected_revision or row["state"] not in ("queued","running"):
                raise HTTPException(409,"Состояние анализа изменилось. Обновите страницу.")
            changed = v.session.execute(text("""UPDATE workbook_analysis_runs SET state='cancelled',
                error_code=CASE WHEN manifest ? 'dispatch_pending' THEN 'EXTERNAL_OUTCOME_UNKNOWN' ELSE error_code END,
                claim_token=NULL,lease_until=NULL,revision=revision+1,updated_at=now()
                WHERE site_id=:site AND analysis_id=:id RETURNING *"""),dict(site=site,id=analysis_id)).mappings().one()
            result = _public_run(changed)
            # Audit snapshots are JSON; normalize datetimes before serializing.
            from fastapi.encoders import jsonable_encoder
            _audit(v,"workbook_analysis_runs",receipt,"cancel",dict(intent=intent,response=jsonable_encoder(result)))
            response.headers["Cache-Control"]="private, no-store"
            return result

    @app.post(BASE+"/{analysis_id}/undo")
    def undo(analysis_id: UUID, command: CancelAnalysis, response: Response, v=Depends(views)):
        from fastapi.encoders import jsonable_encoder
        from .document_effects import undo_import
        from app.security.permissions import permits
        require_editor(v)
        if not permits(v.principal.role,"edit_equipment") or not permits(v.principal.role,"create_system"):
            raise HTTPException(403,"Недостаточно прав для отмены импорта.")
        site,actor=v.principal.site_id,v.principal.user_id
        receipt=uuid5(site,f"document-undo:{actor}:{command.request_id}")
        params=dict(site=site,actor=actor,receipt=receipt,id=analysis_id)
        intent=dict(analysis_id=str(analysis_id),expected_revision=command.expected_revision)
        response.headers["Cache-Control"]="private, no-store"
        with _edit(v,permission="edit_source_workbook"):
            if not v.session.scalar(text("SELECT is_active FROM sites WHERE site_id=:site FOR SHARE"),params):
                raise HTTPException(403,"Объект недоступен.")
            v.session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),dict(key=f"catalog:{site}"))
            prior=v.session.scalar(text("""SELECT after_snapshot FROM audit_events WHERE site_id=:site AND
                actor_user_id=:actor AND entity_type='workbook_analysis_runs' AND entity_id=:receipt AND action='undo'"""),params)
            if prior:
                if prior["intent"]!=intent:
                    raise HTTPException(409,"Ключ повтора использован с другими параметрами.")
                return prior["response"]
            row=v.session.execute(text(_READ_RUN+" WHERE r.site_id=:site AND r.analysis_id=:id FOR UPDATE OF r"),
                                  params).mappings().first()
            if not row:
                raise HTTPException(404,"Анализ не найден.")
            if (row["revision"]!=command.expected_revision or row["manifest"].get("undone")
                    or row["state"] not in ("partial","completed") or row["batch_pending"]):
                raise HTTPException(409,"Импорт изменился или ещё не завершён.")
            changes=undo_import(v,analysis_id)
            updated=v.session.execute(text("""UPDATE workbook_analysis_runs SET manifest=manifest||CAST(:changes AS jsonb),
                revision=revision+1,updated_at=now() WHERE site_id=:site AND analysis_id=:id RETURNING *"""),
                dict(params,changes=json.dumps(changes))).mappings().one()
            result=jsonable_encoder(_public_run(updated))
            _audit(v,"workbook_analysis_runs",receipt,"undo",dict(intent=intent,response=result))
            return result

    @app.post(BASE+"/{analysis_id}/delete")
    def delete_analysis(analysis_id: UUID, command: PermanentDeleteAnalysis, response: Response, v=Depends(views)):
        from .document_purge import permanent_delete
        require_editor(v)
        response.headers["Cache-Control"]="private, no-store"
        with _edit(v, roles=("chief_engineer",), exact_roles=True, permission="edit_source_workbook"):
            return permanent_delete(v, analysis_id, command.expected_revision,
                                    command.password, command.request_id, command.delete_token)

    @app.post(BASE+"/{analysis_id}/retry",status_code=202)
    def retry(analysis_id: UUID, command: RetryAnalysis, response: Response, v=Depends(views)):
        require_editor(v)
        site, actor = v.principal.site_id, v.principal.user_id
        receipt = uuid5(site,f"document-retry:{actor}:{command.request_id}")
        intent = dict(analysis_id=str(analysis_id),expected_revision=command.expected_revision)
        if command.external_consent:
            intent["external_consent"]=True
        if command.accept_duplicate_charge:
            intent["accept_duplicate_charge"]=True
        with _edit(v,roles=("chief_engineer",),exact_roles=True,permission="edit_source_workbook"):
            site_row = v.session.execute(text("SELECT is_active, is_training FROM sites WHERE site_id=:site FOR SHARE"),{"site":site}).mappings().first()
            if not site_row or not site_row["is_active"]:
                raise HTTPException(403,"Объект недоступен.")
            v.session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),{"key":str(receipt)})
            v.session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),{"key":f"catalog:{site}"})
            prior = v.session.scalar(text("""SELECT after_snapshot FROM audit_events WHERE site_id=:site
                AND actor_user_id=:actor AND entity_type='workbook_analysis_runs' AND entity_id=:receipt
                AND action='retry'"""),dict(site=site,actor=actor,receipt=receipt))
            if prior:
                if prior["intent"] != intent:
                    raise HTTPException(409,"Ключ повтора использован с другими параметрами.")
                return prior["response"]
            row = v.session.execute(text("""SELECT * FROM workbook_analysis_runs WHERE site_id=:site
                AND analysis_id=:id FOR UPDATE"""),dict(site=site,id=analysis_id)).mappings().first()
            if not row:
                raise HTTPException(404,"Анализ не найден.")
            if row["revision"] != command.expected_revision or row["state"] not in ("cancelled","failed","partial","completed"):
                raise HTTPException(409,"Состояние анализа изменилось. Обновите страницу.")
            if command.accept_duplicate_charge:
                if (not command.external_consent or not row["external_consent"] or row["requested_by"]!=actor
                        or row["error_code"]!="EXTERNAL_OUTCOME_UNKNOWN" or row["state"]!="failed"
                        or row["manifest"].get("billing_parent")):
                    raise HTTPException(409,"Нужно отдельное согласие автора на один платный повтор.")
                if v.session.scalar(text("""SELECT EXISTS(SELECT 1 FROM workbook_analysis_runs
                    WHERE site_id=:site AND source_sha256=:sha AND
                    (manifest ? 'billing_parent' OR state IN ('queued','running') OR
                     (analysis_id<>:id AND error_code='EXTERNAL_OUTCOME_UNKNOWN')))"""),
                    dict(site=site,sha=row["source_sha256"],id=analysis_id)):
                    raise HTTPException(409,"Повтор уже использован или требуется сверка оплаты.")
            elif row["external_consent"]:
                _check_billing(v,row["source_sha256"])
            if row["external_consent"] and not command.external_consent:
                raise HTTPException(422,"Повторная отправка в GigaChat требует отдельного подтверждения.")
            if row["external_consent"] and (not release_available(site,row["source_sha256"]) or
                    row["input_digest"]!=analysis_digest(site,row["source_sha256"],analysis_digest_role(v.principal.role),True)):
                raise HTTPException(409,"Внешний анализ временно недоступен: не настроен допуск и фильтрация содержимого.")
            if command.external_consent and not row["external_consent"]:
                raise HTTPException(422,"Для внешнего анализа создайте новый запуск с явным согласием.")
            run = v.session.execute(text("""INSERT INTO workbook_analysis_runs
                (site_id,book_id,version,source_sha256,requested_by,input_digest,external_consent,consent_at)
                VALUES (:site,:book,:version,:sha,:actor,:digest,:consent,CASE WHEN :consent THEN now() ELSE NULL END)
                ON CONFLICT (site_id,book_id,version,input_digest) WHERE state IN ('queued','running') DO NOTHING
                RETURNING *"""),dict(site=site,book=row["book_id"],version=row["version"],
                    sha=row["source_sha256"],actor=actor,digest=row["input_digest"],consent=row["external_consent"])).mappings().first()
            if run is None:
                raise HTTPException(409,"Анализ этой версии уже выполняется.")
            if command.accept_duplicate_charge:
                run=v.session.execute(text("""UPDATE workbook_analysis_runs SET manifest=manifest ||
                    jsonb_build_object('billing_parent',CAST(:parent AS text)) WHERE analysis_id=:id AND site_id=:site
                    RETURNING *"""),dict(id=run["analysis_id"],site=site,parent=str(analysis_id))).mappings().one()
            original=read_version(v,row["book_id"],row["version"],include_content=True,include_analysis=True)
            register_school_source(v,run["analysis_id"],original["content"],row["source_sha256"],_locked=True)
            if row["state"] in ("cancelled","failed") and row["requested_by"]==actor:
                v.session.execute(text("""UPDATE document_batch_members SET analysis_id=:new
                    WHERE site_id=:site AND analysis_id=:old"""),
                    dict(site=site,old=analysis_id,new=run["analysis_id"]))
            from fastapi.encoders import jsonable_encoder
            result = jsonable_encoder(_public_run(run))
            _audit(v,"workbook_analysis_runs",receipt,"retry",dict(intent=intent,response=result))
            response.headers["Cache-Control"]="private, no-store"
            return result


def _check_billing(v,checksum):
    if v.session.scalar(text("""SELECT 1 FROM workbook_analysis_runs WHERE site_id=:site
            AND source_sha256=:sha AND error_code='EXTERNAL_OUTCOME_UNKNOWN' LIMIT 1"""),
            dict(site=v.principal.site_id,sha=checksum)):
        raise HTTPException(409,"Исход платного запроса неизвестен. Сначала проверьте расход у провайдера.")


def _check_run_author(v, run):
    # NOWAIT avoids reversing the global user/membership -> run lock order.
    # A concurrent role change either completes first or forces a safe retry.
    try:
        valid = v.session.scalar(text("""SELECT u.is_active AND m.is_active AND m.role = ANY(CAST(:roles AS text[]))
            FROM users u JOIN site_memberships m ON m.user_id=u.user_id AND m.site_id=:site WHERE u.user_id=:author FOR SHARE OF u,m NOWAIT"""),
            dict(site=v.principal.site_id,author=run["requested_by"],roles=list(chief_equivalent_roles())))
    except OperationalError as error:
        if getattr(error.orig, "sqlstate", None) != "55P03":
            raise
        raise HTTPException(409, "Права инициатора изменяются. Повторите запрос.") from None
    if not valid:
        raise HTTPException(409, "Права инициатора изменились. Повторите запрос.")


def register_batch(v, request_id: UUID, files: list[tuple[str, bytes]], *, external_consent: bool = False) -> list[dict]:
    require_editor(v)
    if not files or len(files) > 10 or sum(len(data) for _, data in files) > 4 * MAX_FILE:
        raise HTTPException(413, "Загрузите от 1 до 10 книг общим размером до 20 МиБ.")
    site, actor = v.principal.site_id, v.principal.user_id
    receipt = uuid5(site, f"document-analysis:{actor}:{request_id}")
    inputs = [(name, sha256(content).hexdigest()) for name, content in files]
    digest_input = json.dumps(inputs, ensure_ascii=False)
    digest = sha256((digest_input + (":external-consent" if external_consent else "")).encode()).hexdigest()
    originals = {}
    for (name, checksum), (_, content) in zip(inputs, files):
        try:
            workbook_filename(name)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
        if checksum not in originals:
            originals[checksum] = (name, content)

    with _edit(v, roles=("chief_engineer",), exact_roles=True, permission="edit_source_workbook"):
        site_row = v.session.execute(text("SELECT is_active, is_training FROM sites WHERE site_id=:site FOR SHARE"), {"site": site}).mappings().first()
        if not site_row or not site_row["is_active"]:
            raise HTTPException(403, "Объект недоступен.")
        v.session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"), {"key": str(receipt)})
        v.session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"), {"key": f"catalog:{site}"})
        previous = v.session.scalar(text("""SELECT after_snapshot FROM audit_events
            WHERE site_id=:site AND actor_user_id=:actor AND entity_type='workbook_analysis_runs'
            AND entity_id=:receipt AND action='register_batch'"""), dict(site=site, actor=actor, receipt=receipt))
        if previous:
            if previous["digest"] != digest:
                raise HTTPException(409, "Ключ повтора использован с другим пакетом.")
            if not v.session.scalar(text("""SELECT count(*) FROM workbook_analysis_runs
                    WHERE site_id=:site AND analysis_id=ANY(CAST(:ids AS uuid[]))"""),
                    dict(site=site, ids=[UUID(entry["analysis_id"]) for entry in previous["response"]])) == len(previous["response"]):
                raise HTTPException(409, "Прежний результат загрузки удалён; укажите новый ключ запроса.")
            for entry in previous["response"]:
                backfill_school_registry(v, UUID(entry["analysis_id"]), _locked=True)
            return previous["response"]

        registered = {}
        # Same lock order for overlapping batches, regardless of presentation order.
        for checksum in sorted(originals):
            if external_consent:
                _check_billing(v,checksum)
            filename, content = originals[checksum]
            if len(content)>MAX_FILE:
                raise HTTPException(413,"Размер книги превышает 5 МиБ.")
            try:
                name=workbook_filename(filename)
                sheets=extract(content,expected_sha256=checksum,site=site).sheets
            except ValueError as exc:
                raise HTTPException(422,str(exc)) from None
            if not any(c.text or c.formula is not None for s in sheets.values() for c in s.cells.values()):
                raise HTTPException(422,"В книге Excel нет заполненных ячеек. Добавьте данные и выберите файл снова.")
            book, inserted = _persist_original(v, name, content, sheets, "other", analysis=True)
            if not inserted and not v.session.scalar(text("""
                SELECT content=:data AND sha256=:sha FROM source_workbook_versions
                WHERE site_id=:site AND book_id=:book AND version=1 FOR KEY SHARE
            """), dict(site=site, book=book["book_id"], data=content, sha=checksum)):
                raise HTTPException(409, "Контрольная сумма оригинала изменилась.")
            params = dict(site=site, actor=actor, book=book["book_id"], sha=checksum,
                          digest=analysis_digest(site,checksum,analysis_digest_role(v.principal.role),external_consent),
                          consent=external_consent)
            if not inserted and len(originals)==1 and not external_consent:
                cached = v.session.execute(text("""
                    SELECT r.analysis_id,r.state,r.revision,r.manifest,r.requested_by,r.input_digest
                    FROM workbook_analysis_runs r
                    WHERE r.site_id=:site AND r.book_id=:book AND r.version=1 AND r.source_sha256=:sha
                      AND NOT EXISTS (SELECT 1 FROM source_workbook_versions w
                          WHERE w.site_id=:site AND w.book_id=:book AND w.version>1)
                    ORDER BY r.created_at DESC,r.analysis_id DESC LIMIT 1 FOR SHARE OF r
                """),params).mappings().first()
                if (cached and cached["requested_by"]==actor and cached["input_digest"]==params["digest"]
                        and cached["state"] in ("partial","completed") and not cached["manifest"].get("undone")
                        and cached["manifest"].get("blocks_finished")==cached["manifest"].get("blocks_total",-1)
                        and cached["manifest"].get("calendar_schema")==1):
                    registered[checksum]=dict(analysis_id=str(cached["analysis_id"]),book_id=str(book["book_id"]),
                        version=1,source_sha256=checksum,state=cached["state"],revision=cached["revision"])
                    continue
            v.session.execute(text("""UPDATE workbook_analysis_runs r
                SET state='failed',error_code='ACCESS_REVOKED',claim_token=NULL,lease_until=NULL,
                    revision=revision+1,updated_at=now()
                WHERE r.site_id=:site AND r.book_id=:book AND r.version=1
                  AND r.input_digest=:digest AND r.state IN ('queued','running')
                  AND NOT EXISTS (SELECT 1 FROM users u JOIN site_memberships m
                    ON m.user_id=u.user_id AND m.site_id=r.site_id
                    WHERE u.user_id=r.requested_by AND u.is_active AND m.is_active AND m.role = ANY(CAST(:roles AS text[])))"""), dict(params, roles=list(chief_equivalent_roles())))
            run = v.session.execute(text("""INSERT INTO workbook_analysis_runs
                (site_id,book_id,version,source_sha256,requested_by,input_digest,external_consent,consent_at)
                VALUES (:site,:book,1,:sha,:actor,:digest,:consent,CASE WHEN :consent THEN now() ELSE NULL END)
                ON CONFLICT (site_id,book_id,version,input_digest)
                    WHERE state IN ('queued','running') DO NOTHING
                RETURNING analysis_id,state,revision"""), params).mappings().first()
            if run is None:
                run = v.session.execute(text("""SELECT analysis_id,state,revision,requested_by FROM workbook_analysis_runs
                    WHERE site_id=:site AND book_id=:book AND version=1
                      AND input_digest=:digest AND state IN ('queued','running') FOR SHARE"""), params).mappings().first()
                if run is None:
                    raise HTTPException(409, "Анализ уже завершён. Повторите регистрацию.")
                _check_run_author(v,run)
                if len(originals)>1 and run["requested_by"]!=actor:
                    raise HTTPException(409,"Одна из книг уже анализируется другим инициатором. Дождитесь завершения.")
            registered[checksum] = dict(analysis_id=str(run["analysis_id"]), book_id=str(book["book_id"]),
                                        version=1, source_sha256=checksum, state=run["state"], revision=run["revision"])
        response = [registered[key] for key in originals]
        for checksum in sorted(originals):
            register_school_source(v,UUID(registered[checksum]["analysis_id"]),originals[checksum][1],checksum,_locked=True)
        v.session.execute(text("""INSERT INTO document_batch_members(site_id,batch_id,analysis_id)
            VALUES (:site,:batch,:analysis)"""),
            [dict(site=site,batch=receipt,analysis=entry["analysis_id"]) for entry in response])
        _audit(v, "workbook_analysis_runs", receipt, "register_batch", dict(digest=digest, response=response))
        return response


def register_existing(v, request_id: UUID, book_id: UUID, version: int, source_sha256: str, *, external_consent: bool = False, include_analysis: bool = False) -> dict:
    """Register exactly one previously shared immutable version, never latest implicitly."""
    require_editor(v)
    site, actor = v.principal.site_id, v.principal.user_id
    receipt = uuid5(site, f"document-existing:{actor}:{request_id}")
    request_digest = sha256(f"{book_id}:{version}:{source_sha256}{':external-consent' if external_consent else ''}".encode()).hexdigest()
    with _edit(v, roles=("chief_engineer",), exact_roles=True, permission="edit_source_workbook"):
        site_row = v.session.execute(text("SELECT is_active, is_training FROM sites WHERE site_id=:site FOR SHARE"), {"site":site}).mappings().first()
        if not site_row or not site_row["is_active"]:
            raise HTTPException(403, "Объект недоступен.")
        v.session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"), {"key":str(receipt)})
        v.session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"), {"key":f"catalog:{site}"})
        book = read_version(v, book_id, version, include_content=True, include_analysis=include_analysis)
        if book["sha256"] != source_sha256 or sha256(bytes(book["content"])).hexdigest() != source_sha256:
            raise HTTPException(409, "Контрольная сумма исходной версии не совпадает.")
        previous = v.session.scalar(text("""SELECT after_snapshot FROM audit_events
            WHERE site_id=:site AND actor_user_id=:actor AND entity_type='workbook_analysis_runs'
            AND entity_id=:receipt AND action='register_existing'"""), dict(site=site,actor=actor,receipt=receipt))
        if previous:
            if previous["digest"] != request_digest:
                raise HTTPException(409, "Ключ повтора использован с другими параметрами.")
            backfill_school_registry(v, UUID(previous["response"]["analysis_id"]), _locked=True)
            return previous["response"]
        if external_consent:
            _check_billing(v,source_sha256)
        params = dict(site=site,actor=actor,book=book_id,version=version,sha=source_sha256,
                      digest=analysis_digest(site,source_sha256,analysis_digest_role(v.principal.role),external_consent),
                      consent=external_consent)
        v.session.execute(text("""UPDATE workbook_analysis_runs r SET state='failed',error_code='ACCESS_REVOKED',
            claim_token=NULL,lease_until=NULL,revision=revision+1,updated_at=now()
            WHERE r.site_id=:site AND r.book_id=:book AND r.version=:version AND r.input_digest=:digest
              AND r.state IN ('queued','running') AND NOT EXISTS
              (SELECT 1 FROM users u JOIN site_memberships m ON m.user_id=u.user_id AND m.site_id=r.site_id
               WHERE u.user_id=r.requested_by AND u.is_active AND m.is_active AND m.role = ANY(CAST(:roles AS text[])))"""), dict(params, roles=list(chief_equivalent_roles())))
        run = v.session.execute(text("""INSERT INTO workbook_analysis_runs
            (site_id,book_id,version,source_sha256,requested_by,input_digest,external_consent,consent_at)
            VALUES (:site,:book,:version,:sha,:actor,:digest,:consent,CASE WHEN :consent THEN now() ELSE NULL END)
            ON CONFLICT (site_id,book_id,version,input_digest) WHERE state IN ('queued','running') DO NOTHING
            RETURNING analysis_id,state,revision"""),params).mappings().first()
        if run is None:
            run = v.session.execute(text("""SELECT analysis_id,state,revision,requested_by FROM workbook_analysis_runs
                WHERE site_id=:site AND book_id=:book AND version=:version AND input_digest=:digest
                AND state IN ('queued','running') FOR SHARE"""),params).mappings().first()
            if run is None:
                raise HTTPException(409,"Анализ уже завершён. Повторите регистрацию.")
            _check_run_author(v,run)
        result = dict(analysis_id=str(run["analysis_id"]),book_id=str(book_id),version=version,
                      source_sha256=source_sha256,state=run["state"],revision=run["revision"])
        register_school_source(v,run["analysis_id"],book["content"],source_sha256,_locked=True)
        _audit(v,"workbook_analysis_runs",receipt,"register_existing",dict(digest=request_digest,response=result))
        return result
