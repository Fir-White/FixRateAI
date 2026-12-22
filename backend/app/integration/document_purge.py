"""Chief-engineer-only permanent deletion of an uploaded Excel document and its DB artifacts.

The operation is transactional. It removes the immutable workbook versions, all analysis
runs of the book, clarification decisions, stored plans, generated orders together with
their execution rows, document-owned draft regulations/rules and, when no other owner
uses them, templates, systems and equipment created from the document. The audit trail
of the final action is retained as the deletion receipt.
"""
from hashlib import sha256
import json
from uuid import UUID, uuid5

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from app.security.sessions import verify_password
from .management import _audit


_ZERO = UUID(int=0)

_TOKEN_QUERIES = (
    ("versions", """SELECT version,sha256,created_at FROM source_workbook_versions
        WHERE site_id=:site AND book_id=:book ORDER BY version"""),
    ("runs", """SELECT analysis_id,state,revision,attempt,error_code,updated_at,manifest->>'undone' AS undone
        FROM workbook_analysis_runs WHERE site_id=:site AND book_id=:book ORDER BY analysis_id"""),
    ("plans", """SELECT t.analysis_id,t.revision,t.created_at FROM training_plan_versions t
        WHERE t.site_id=:site AND t.analysis_id IN (
            SELECT analysis_id FROM workbook_analysis_runs WHERE site_id=:site AND book_id=:book)
        ORDER BY t.analysis_id,t.revision"""),
    ("orders", """SELECT w.work_order_id,w.status,w.revision FROM work_orders w
        WHERE w.site_id=:site AND w.operation_snapshot->>'analysis_id' IN (
            SELECT analysis_id::text FROM workbook_analysis_runs WHERE site_id=:site AND book_id=:book)
        ORDER BY w.work_order_id"""),
    ("assignments", """SELECT a.work_order_id,a.user_id,a.status,a.actual_person_hours
        FROM work_assignments a WHERE a.site_id=:site AND a.work_order_id IN (
            SELECT work_order_id FROM work_orders WHERE site_id=:site
              AND operation_snapshot->>'analysis_id' IN (
                SELECT analysis_id::text FROM workbook_analysis_runs WHERE site_id=:site AND book_id=:book))
        ORDER BY a.work_order_id,a.user_id"""),
    ("reports", """SELECT r.work_report_id,r.work_order_id,r.revision_no,r.status,r.comment
        FROM work_reports r WHERE r.site_id=:site AND r.work_order_id IN (
            SELECT work_order_id FROM work_orders WHERE site_id=:site
              AND operation_snapshot->>'analysis_id' IN (
                SELECT analysis_id::text FROM workbook_analysis_runs WHERE site_id=:site AND book_id=:book))
        ORDER BY r.work_report_id"""),
    ("consumptions", """SELECT c.consumption_id,c.work_order_id,c.status,c.quantity,c.task_revision,c.supersedes_consumption_id
        FROM work_consumptions c WHERE c.site_id=:site AND c.work_order_id IN (
            SELECT work_order_id FROM work_orders WHERE site_id=:site
              AND operation_snapshot->>'analysis_id' IN (
                SELECT analysis_id::text FROM workbook_analysis_runs WHERE site_id=:site AND book_id=:book))
        ORDER BY c.consumption_id"""),
    ("clarifications", """SELECT decision_id,clarification_id,scope_key,status,revision,updated_at
        FROM document_clarifications WHERE site_id=:site AND analysis_id IN (
            SELECT analysis_id FROM workbook_analysis_runs WHERE site_id=:site AND book_id=:book)
        ORDER BY decision_id"""),
    ("effects", """SELECT analysis_id,block_id,equipment_id,system_id,action,revision
        FROM document_import_effects WHERE site_id=:site AND analysis_id IN (
            SELECT analysis_id FROM workbook_analysis_runs WHERE site_id=:site AND book_id=:book)
        ORDER BY analysis_id,block_id"""),
    ("decisions", """SELECT decision_id,analysis_id,block_id,equipment_id,equipment_revision,confirmed_by,created_at
        FROM document_decisions WHERE site_id=:site AND analysis_id IN (
            SELECT analysis_id FROM workbook_analysis_runs WHERE site_id=:site AND book_id=:book)
        ORDER BY decision_id"""),
)


def delete_token(session, site, book_id):
    """Deterministic snapshot token so stale confirmations cannot erase new data."""
    snapshot = {}
    for name, sql in _TOKEN_QUERIES:
        rows = session.execute(text(sql), dict(site=site, book=book_id)).mappings().all()
        snapshot[name] = [dict(row) for row in rows]
    return sha256(json.dumps(snapshot, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def _one(session, sql, **params):
    return session.scalar(text(sql), params)


def _delete(session, counts, key, sql, **params):
    result = session.execute(text(sql), params)
    counts[key] = counts.get(key, 0) + max(result.rowcount or 0, 0)
    return result.rowcount or 0


def _delete_order_graph(session, site, order_ids, counts):
    if not order_ids:
        return
    reports = list(session.scalars(text("""
        SELECT work_report_id FROM work_reports
        WHERE site_id=:site AND work_order_id=ANY(CAST(:orders AS uuid[])) FOR UPDATE
    """), dict(site=site, orders=list(order_ids))).all())
    ids = dict(site=site, orders=list(order_ids), reports=reports or [_ZERO])
    _delete(session, counts, "ai_quality_checks", """
        DELETE FROM ai_quality_checks WHERE site_id=:site AND
        (work_order_id=ANY(CAST(:orders AS uuid[])) OR work_report_id=ANY(CAST(:reports AS uuid[])))
    """, **ids)
    _delete(session, counts, "acceptance_reviews", """
        DELETE FROM acceptance_reviews WHERE site_id=:site AND
        (work_order_id=ANY(CAST(:orders AS uuid[])) OR work_report_id=ANY(CAST(:reports AS uuid[])))
    """, **ids)
    _delete(session, counts, "checklist_results", """
        DELETE FROM checklist_results WHERE site_id=:site AND
        (work_order_id=ANY(CAST(:orders AS uuid[])) OR work_report_id=ANY(CAST(:reports AS uuid[])))
    """, **ids)
    _delete(session, counts, "evidence_files", """
        DELETE FROM evidence_files WHERE site_id=:site AND
        (work_order_id=ANY(CAST(:orders AS uuid[])) OR work_report_id=ANY(CAST(:reports AS uuid[])))
    """, **ids)
    _delete(session, counts, "work_readings", """
        DELETE FROM work_readings WHERE site_id=:site AND
        (work_order_id=ANY(CAST(:orders AS uuid[])) OR work_report_id=ANY(CAST(:reports AS uuid[])))
    """, **ids)
    _delete(session, counts, "work_consumptions", """
        DELETE FROM work_consumptions WHERE site_id=:site AND
        (work_order_id=ANY(CAST(:orders AS uuid[])) OR work_report_id=ANY(CAST(:reports AS uuid[])))
    """, **ids)
    _delete(session, counts, "work_assignments", """
        DELETE FROM work_assignments WHERE site_id=:site AND work_order_id=ANY(CAST(:orders AS uuid[]))
    """, **ids)
    _delete(session, counts, "work_order_equipment", """
        DELETE FROM work_order_equipment WHERE site_id=:site AND work_order_id=ANY(CAST(:orders AS uuid[]))
    """, **ids)
    _delete(session, counts, "maintenance_notifications", """
        DELETE FROM maintenance_notifications WHERE site_id=:site AND work_order_id=ANY(CAST(:orders AS uuid[]))
    """, **ids)
    _delete(session, counts, "published_catalog_tasks", """
        DELETE FROM published_catalog_tasks WHERE site_id=:site AND work_order_id=ANY(CAST(:orders AS uuid[]))
    """, **ids)
    _delete(session, counts, "schedule_rows", """
        DELETE FROM source_workbook_schedule_rows WHERE site_id=:site AND work_order_id=ANY(CAST(:orders AS uuid[]))
    """, **ids)
    _delete(session, counts, "work_reports", """
        DELETE FROM work_reports WHERE site_id=:site AND work_order_id=ANY(CAST(:orders AS uuid[]))
    """, **ids)
    _delete(session, counts, "orders", """
        DELETE FROM work_orders WHERE site_id=:site AND work_order_id=ANY(CAST(:orders AS uuid[]))
    """, **ids)


def _delete_owned_rules(session, site, run_texts, doc_refs, counts):
    rules = session.execute(text("""
        SELECT m.maintenance_rule_id,m.publication_status,m.regulation_edition_id
        FROM maintenance_rules m
        WHERE m.site_id=:site AND (
            m.schedule_parameters->>'analysis_id' = ANY(CAST(:runs AS text[]))
            OR m.source_ref LIKE ANY(CAST(:patterns AS text[]))
            OR m.regulation_edition_id IN (
                SELECT e.regulation_edition_id FROM regulation_editions e
                JOIN regulation_documents d USING(site_id,regulation_document_id)
                WHERE d.site_id=:site AND d.external_reference = ANY(CAST(:doc_refs AS text[]))
            )
        )
        ORDER BY m.maintenance_rule_id FOR UPDATE
    """), dict(site=site, runs=run_texts, patterns=[f"document-analysis:{run}:%" for run in run_texts],
               doc_refs=doc_refs)).mappings().all()
    if not rules:
        return []
    rule_ids = [row["maintenance_rule_id"] for row in rules]
    edition_ids = sorted({row["regulation_edition_id"] for row in rules if row["regulation_edition_id"]})
    if any(row["publication_status"] != "draft" for row in rules):
        raise HTTPException(409, "Документ породил утверждённые или архивные регламенты; полное удаление невозможно.")
    blocked = _one(session, """
        SELECT EXISTS(SELECT 1 FROM schedule_entries WHERE site_id=:site AND maintenance_rule_id=ANY(CAST(:rules AS uuid[])))
            OR EXISTS(SELECT 1 FROM work_orders WHERE site_id=:site AND maintenance_rule_id=ANY(CAST(:rules AS uuid[])))
            OR EXISTS(SELECT 1 FROM forecast_runs WHERE site_id=:site AND maintenance_rule_id=ANY(CAST(:rules AS uuid[])))
            OR EXISTS(SELECT 1 FROM orchestration_decisions WHERE site_id=:site AND maintenance_rule_id=ANY(CAST(:rules AS uuid[])))
            OR EXISTS(SELECT 1 FROM maintenance_rules WHERE site_id=:site AND supersedes_rule_id=ANY(CAST(:rules AS uuid[])))
    """, site=site, rules=rule_ids)
    if blocked:
        raise HTTPException(409, "Правила документа уже используются в календаре, нарядах или других версиях; полное удаление невозможно.")
    _delete(session, counts, "rule_required_skills", """
        DELETE FROM rule_required_skills WHERE site_id=:site AND maintenance_rule_id=ANY(CAST(:rules AS uuid[]))
    """, site=site, rules=rule_ids)
    _delete(session, counts, "rule_equipment", """
        DELETE FROM rule_equipment WHERE site_id=:site AND maintenance_rule_id=ANY(CAST(:rules AS uuid[]))
    """, site=site, rules=rule_ids)
    _delete(session, counts, "rules", """
        DELETE FROM maintenance_rules WHERE site_id=:site AND maintenance_rule_id=ANY(CAST(:rules AS uuid[]))
    """, site=site, rules=rule_ids)
    return edition_ids


def _delete_regulation_documents(session, site, run_texts, doc_refs, edition_ids, counts):
    documents = set(session.scalars(text("""
        SELECT regulation_document_id FROM regulation_documents
        WHERE site_id=:site AND external_reference=ANY(CAST(:doc_refs AS text[])) FOR UPDATE
    """), dict(site=site, doc_refs=doc_refs)).all())
    if edition_ids:
        documents.update(session.scalars(text("""
            SELECT DISTINCT regulation_document_id FROM regulation_editions
            WHERE site_id=:site AND regulation_edition_id=ANY(CAST(:editions AS uuid[]))
        """), dict(site=site, editions=edition_ids)).all())
    for document_id in sorted(documents, key=str):
        remaining = _one(session, """
            SELECT count(*) FROM maintenance_rules m
            JOIN regulation_editions e USING(site_id,regulation_edition_id)
            WHERE m.site_id=:site AND e.regulation_document_id=:document
        """, site=site, document=document_id)
        if remaining:
            raise HTTPException(409, "На регламент документа ссылаются другие правила; полное удаление невозможно.")
        _delete(session, counts, "regulation_editions", """
            DELETE FROM regulation_editions WHERE site_id=:site AND regulation_document_id=:document
        """, site=site, document=document_id)
        _delete(session, counts, "regulation_documents", """
            DELETE FROM regulation_documents WHERE site_id=:site AND regulation_document_id=:document
        """, site=site, document=document_id)


def _delete_created_equipment(session, site, book_id, created, counts):
    if not created:
        return
    created_ids = sorted(created, key=str)
    rows = session.execute(text("""
        SELECT equipment_id,asset_code,revision,status FROM equipment
        WHERE site_id=:site AND equipment_id=ANY(CAST(:ids AS uuid[])) FOR UPDATE
    """), dict(site=site, ids=created_ids)).mappings().all()
    edited = sorted(row["asset_code"] for row in rows
                    if row["revision"] != created[row["equipment_id"]] or row["status"] != "active")
    if edited:
        raise HTTPException(409, f"Созданное документом оборудование изменено вручную ({', '.join(edited)}); полное удаление невозможно.")
    blocked = _one(session, """
        SELECT string_agg(asset_code,', ') FROM equipment e
        WHERE e.site_id=:site AND e.equipment_id=ANY(CAST(:ids AS uuid[])) AND (
            EXISTS(SELECT 1 FROM document_import_effects f WHERE f.site_id=:site AND f.equipment_id=e.equipment_id)
            OR EXISTS(SELECT 1 FROM document_decisions d WHERE d.site_id=:site AND d.equipment_id=e.equipment_id)
            OR EXISTS(SELECT 1 FROM rule_equipment b WHERE b.site_id=:site AND b.equipment_id=e.equipment_id)
            OR EXISTS(SELECT 1 FROM source_workbook_equipment l WHERE l.site_id=:site AND l.equipment_id=e.equipment_id
                AND NOT (l.book_id=:book))
            OR EXISTS(SELECT 1 FROM work_order_equipment a WHERE a.site_id=:site AND a.equipment_id=e.equipment_id)
            OR EXISTS(SELECT 1 FROM work_readings r WHERE r.site_id=:site AND r.equipment_id=e.equipment_id)
            OR EXISTS(SELECT 1 FROM forecast_runs f WHERE f.site_id=:site AND f.equipment_id=e.equipment_id)
            OR EXISTS(SELECT 1 FROM incident_reports i WHERE i.site_id=:site AND i.equipment_id=e.equipment_id)
            OR EXISTS(SELECT 1 FROM technical_instruction_revisions t WHERE t.site_id=:site AND t.equipment_id=e.equipment_id)
            OR EXISTS(SELECT 1 FROM procurement_line_versions p WHERE p.site_id=:site AND p.equipment_id=e.equipment_id)
            OR EXISTS(SELECT 1 FROM work_consumptions w WHERE w.site_id=:site AND w.equipment_id=e.equipment_id)
            OR EXISTS(SELECT 1 FROM published_catalog_obligations p WHERE p.site_id=:site AND p.equipment_id=e.equipment_id)
            OR EXISTS(SELECT 1 FROM evidence_files v WHERE v.site_id=:site AND v.equipment_id=e.equipment_id)
            OR EXISTS(SELECT 1 FROM equipment_components ec WHERE ec.site_id=:site AND ec.equipment_id=e.equipment_id
                AND ec.position_code NOT LIKE 'EXCEL-R%')
            OR EXISTS(SELECT 1 FROM component_lifecycle_commands c WHERE c.site_id=:site
                AND (c.equipment_id=e.equipment_id OR EXISTS (
                    SELECT 1 FROM equipment_components ec WHERE ec.site_id=:site
                      AND ec.component_id=c.old_component_id AND ec.equipment_id=e.equipment_id)))
            OR EXISTS(SELECT 1 FROM equipment child WHERE child.site_id=:site AND child.parent_equipment_id=e.equipment_id)
        )
    """, site=site, ids=created_ids, book=book_id)
    if blocked:
        raise HTTPException(409, f"Созданное документом оборудование уже используется в других разделах ({blocked}); полное удаление невозможно.")
    _delete(session, counts, "equipment", """
        DELETE FROM equipment WHERE site_id=:site AND equipment_id=ANY(CAST(:ids AS uuid[]))
    """, site=site, ids=created_ids)


def _delete_owned_templates(session, site, template_ids, counts):
    if not template_ids:
        return
    ordered = sorted(template_ids, key=str)
    protected = set(session.scalars(text("""
        SELECT DISTINCT t.operation_template_id FROM operation_templates t
        WHERE t.site_id=:site AND t.operation_template_id=ANY(CAST(:ids AS uuid[])) AND (
            EXISTS(SELECT 1 FROM site_source_operations f WHERE f.site_id=:site AND f.operation_template_id=t.operation_template_id)
            OR EXISTS(SELECT 1 FROM maintenance_rules m WHERE m.site_id=:site AND m.operation_template_id=t.operation_template_id)
            OR EXISTS(SELECT 1 FROM technical_instruction_operations i WHERE i.site_id=:site AND i.operation_id=t.operation_template_id)
            OR EXISTS(SELECT 1 FROM checklist_templates ct JOIN checklist_results cr
                USING(site_id,checklist_template_id) WHERE ct.site_id=:site AND ct.operation_template_id=t.operation_template_id)
        )
    """), dict(site=site, ids=ordered)).all())
    deletable = [template_id for template_id in ordered if template_id not in protected]
    if protected:
        counts["preserved_templates"] = len(protected)
    if not deletable:
        return
    edited = session.scalars(text("""
        SELECT code FROM operation_templates
        WHERE site_id=:site AND operation_template_id=ANY(CAST(:ids AS uuid[]))
          AND (metadata_revision > 1 OR is_active = false)
        ORDER BY code
    """), dict(site=site, ids=deletable)).all()
    if edited:
        raise HTTPException(409, f"Созданные документом шаблоны работ изменены вручную ({', '.join(edited)}); полное удаление невозможно.")
    _delete(session, counts, "checklist_templates", """
        DELETE FROM checklist_templates WHERE site_id=:site AND operation_template_id=ANY(CAST(:ids AS uuid[]))
    """, site=site, ids=deletable)
    _delete(session, counts, "operation_templates", """
        DELETE FROM operation_templates WHERE site_id=:site AND operation_template_id=ANY(CAST(:ids AS uuid[]))
    """, site=site, ids=deletable)


def _delete_owned_systems(session, site, system_ids, system_revisions, counts):
    if not system_ids:
        return
    ordered = sorted(system_ids, key=str)
    protected = set(session.scalars(text("""
        SELECT DISTINCT s.system_id FROM engineering_systems s
        WHERE s.site_id=:site AND s.system_id=ANY(CAST(:ids AS uuid[])) AND (
            EXISTS(SELECT 1 FROM operation_templates o WHERE o.site_id=:site AND o.system_id=s.system_id)
            OR EXISTS(SELECT 1 FROM equipment e WHERE e.site_id=:site AND e.system_id=s.system_id)
            OR EXISTS(SELECT 1 FROM work_orders o WHERE o.site_id=:site AND o.system_id=s.system_id)
            OR EXISTS(SELECT 1 FROM incident_reports i WHERE i.site_id=:site AND i.system_id=s.system_id)
            OR EXISTS(SELECT 1 FROM document_import_effects f WHERE f.site_id=:site AND f.system_id=s.system_id)
            OR EXISTS(SELECT 1 FROM site_source_operations f WHERE f.site_id=:site AND f.system_id=s.system_id)
            OR EXISTS(SELECT 1 FROM workbook_analysis_blocks b WHERE b.site_id=:site
                AND b.node->'system_effect'->>'system_id'=s.system_id::text)
        )
    """), dict(site=site, ids=ordered)).all())
    deletable = [system_id for system_id in ordered if system_id not in protected]
    rows = session.execute(text("""
        SELECT system_id,name,revision,is_active FROM engineering_systems
        WHERE site_id=:site AND system_id=ANY(CAST(:ids AS uuid[])) FOR UPDATE
    """), dict(site=site, ids=deletable or [_ZERO])).mappings().all()
    edited = [row["name"] for row in rows
              if row["revision"] != system_revisions.get(row["system_id"], 1) or not row["is_active"]]
    if edited:
        raise HTTPException(409, f"Созданные документом системы изменены вручную ({', '.join(edited)}); полное удаление невозможно.")
    if protected:
        counts["preserved_systems"] = len(protected)
    if deletable:
        _delete(session, counts, "systems", """
            DELETE FROM engineering_systems WHERE site_id=:site AND system_id=ANY(CAST(:ids AS uuid[]))
        """, site=site, ids=deletable)


def permanent_delete(v, analysis_id, expected_revision, password, request_id, expected_token):
    site, actor = v.principal.site_id, v.principal.user_id
    session = v.session
    user_hash = _one(session, "SELECT password_hash FROM users WHERE user_id=:id", id=actor)
    if not verify_password(password, user_hash):
        raise HTTPException(403, "Неверный пароль главного инженера.")
    receipt = uuid5(site, f"document-permanent-delete:{actor}:{request_id}")
    intent = dict(analysis_id=str(analysis_id), expected_revision=expected_revision,
                  acknowledge_permanent=True, delete_token=expected_token)
    session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"), {"key": str(receipt)})
    prior = _one(session, """
        SELECT after_snapshot FROM audit_events
        WHERE site_id=:site AND actor_user_id=:actor AND entity_type='workbook_analysis_runs'
          AND entity_id=:receipt AND action='permanent_delete'
    """, site=site, actor=actor, receipt=receipt)
    if prior:
        if prior.get("intent") != intent:
            raise HTTPException(409, "Ключ повтора использован с другими параметрами.")
        return prior["response"]
    found = session.execute(text("""
        SELECT book_id FROM workbook_analysis_runs WHERE site_id=:site AND analysis_id=:id
    """), dict(site=site, id=analysis_id)).mappings().first()
    if not found:
        raise HTTPException(404, "Документ не найден.")
    book_id = found["book_id"]
    # Catalog first (matches training plans and the worker); the book row uses NOWAIT so a
    # concurrent editor holding book -> catalog cannot deadlock with this transaction.
    session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                    {"key": f"catalog:{site}"})
    try:
        book = session.execute(text("""
            SELECT book_id,filename,original_sha256,analysis_only FROM source_workbooks
            WHERE site_id=:site AND book_id=:book FOR UPDATE NOWAIT
        """), dict(site=site, book=book_id)).mappings().first()
    except OperationalError as error:
        if getattr(error.orig, "sqlstate", None) != "55P03":
            raise
        raise HTTPException(409, "Документ сейчас изменяется другим действием. Повторите удаление через несколько секунд.") from None
    if not book:
        raise HTTPException(404, "Документ не найден.")
    if not book["analysis_only"]:
        raise HTTPException(409, "Полное удаление доступно только для документов, загруженных в разделе «Документы объекта».")
    session.execute(text("""
        SELECT version FROM source_workbook_versions
        WHERE site_id=:site AND book_id=:book ORDER BY version FOR UPDATE
    """), dict(site=site, book=book_id))
    runs = session.execute(text("""
        SELECT analysis_id,state,revision,manifest,error_code FROM workbook_analysis_runs
        WHERE site_id=:site AND book_id=:book FOR UPDATE
    """), dict(site=site, book=book_id)).mappings().all()
    requested = next((row for row in runs if row["analysis_id"] == analysis_id), None)
    if not requested:
        raise HTTPException(404, "Документ не найден.")
    if requested["revision"] != expected_revision:
        raise HTTPException(409, "Документ изменился. Обновите страницу и подтвердите удаление ещё раз.")
    if any(row["state"] in ("queued", "running") for row in runs):
        raise HTTPException(409, "Дождитесь завершения анализа или остановите его перед удалением.")
    if any(row["error_code"] == "EXTERNAL_OUTCOME_UNKNOWN" for row in runs):
        raise HTTPException(409, "По документу есть неопределённый внешний вызов GigaChat. Удаление остановлено до сверки; обратитесь к администратору объекта.")
    manual_changes = _one(session, """
        SELECT EXISTS(SELECT 1 FROM source_workbook_schedule_rows WHERE site_id=:site AND book_id=:book)
            OR EXISTS(SELECT 1 FROM source_workbook_equipment l
                WHERE l.site_id=:site AND l.book_id=:book AND NOT EXISTS (
                    SELECT 1 FROM audit_events a JOIN workbook_analysis_runs r
                        ON a.site_id=r.site_id AND a.entity_id=r.analysis_id
                    WHERE a.site_id=:site AND a.entity_type='source_workbook_equipment'
                      AND a.action='link_document_evidence' AND r.book_id=l.book_id AND r.version<=l.version
                      AND a.after_snapshot->>'equipment_id'=l.equipment_id::text
                      AND a.after_snapshot->'evidence'->>'sheet'=l.sheet_name
                      AND a.after_snapshot->'registry'->>'row'=l.row_number::text))
    """, site=site, book=book_id)
    if manual_changes:
        raise HTTPException(409, "Книга содержит ручные изменения реестра или синхронизированный график ППР. Удаление источника остановлено, чтобы не потерять связанные данные.")

    run_ids = [row["analysis_id"] for row in runs]
    run_texts = [str(identity) for identity in run_ids]
    doc_refs = [f"document-analysis:{identity}" for identity in run_texts]
    params = dict(site=site, runs=run_ids, run_texts=run_texts, book=book_id)
    # Lock the execution graph before the final token check: reports/consumptions
    # use order -> report and consumption -> order respectively.
    scope = dict(site=site, run_texts=run_texts)
    def lock_rows(sql, params):
        try:
            return session.execute(text(sql), params).all()
        except OperationalError as error:
            if getattr(error.orig, "sqlstate", None) != "55P03":
                raise
            raise HTTPException(409, "Наряд или отчёт документа сейчас изменяется другим действием. Повторите удаление через несколько секунд.") from None

    lock_rows("""
        SELECT consumption_id FROM work_consumptions WHERE site_id=:site AND work_order_id IN (
            SELECT work_order_id FROM work_orders WHERE site_id=:site
              AND operation_snapshot->>'analysis_id'=ANY(CAST(:run_texts AS text[])))
        ORDER BY consumption_id FOR UPDATE NOWAIT
    """, scope)
    order_ids = {row[0] for row in lock_rows("""
        SELECT work_order_id FROM work_orders
        WHERE site_id=:site AND operation_snapshot->>'analysis_id'=ANY(CAST(:run_texts AS text[]))
        ORDER BY work_order_id FOR UPDATE NOWAIT
    """, scope)}
    if order_ids:
        lock_rows("""
            SELECT work_report_id FROM work_reports WHERE site_id=:site
              AND work_order_id=ANY(CAST(:orders AS uuid[])) ORDER BY work_report_id FOR UPDATE NOWAIT
        """, dict(site=site, orders=list(order_ids)))
    if not expected_token or expected_token != delete_token(session, site, book_id):
        raise HTTPException(409, "Состояние документа изменилось. Обновите страницу и подтвердите удаление ещё раз.")
    if order_ids and _one(session, """
        SELECT EXISTS(SELECT 1 FROM equipment_components ec WHERE ec.site_id=:site AND (
            ec.replacement_work_order_id=ANY(CAST(:orders AS uuid[]))
            OR ec.replacement_work_report_id IN (SELECT work_report_id FROM work_reports
                WHERE site_id=:site AND work_order_id=ANY(CAST(:orders AS uuid[])))))
    """, site=site, orders=list(order_ids)):
        raise HTTPException(409, "На замену деталей оборудования ссылаются наряды или отчёты удаляемой книги; полное удаление невозможно.")
    counts = {
        "book_versions": int(_one(session, """
            SELECT count(*) FROM source_workbook_versions WHERE site_id=:site AND book_id=:book
        """, site=site, book=book_id) or 0),
        "blocks": int(_one(session, """
            SELECT count(*) FROM workbook_analysis_blocks WHERE site_id=:site AND analysis_id=ANY(CAST(:runs AS uuid[]))
        """, site=site, runs=run_ids) or 0),
        "source_operations": int(_one(session, """
            SELECT count(*) FROM site_source_operations WHERE site_id=:site AND analysis_id=ANY(CAST(:runs AS uuid[]))
        """, site=site, runs=run_ids) or 0),
        "clarifications": int(_one(session, """
            SELECT count(*) FROM document_clarifications WHERE site_id=:site AND analysis_id=ANY(CAST(:runs AS uuid[]))
        """, site=site, runs=run_ids) or 0),
    }

    # Only templates actually created by this document may be removed; reused
    # registry templates stay even when the document was linked to them.
    template_ids = set(session.scalars(text("""
        SELECT entity_id FROM audit_events WHERE site_id=:site AND entity_type='operation_templates'
          AND action='import_school_operation' AND after_snapshot->>'analysis_id'=ANY(CAST(:run_texts AS text[]))
    """), params).all())
    created_runs = [row["analysis_id"] for row in runs
                    if int((row["manifest"] or {}).get("school_system_created") or 0) > 0]
    system_ids = set()
    system_revisions = {}
    if created_runs:
        for system_id, revision in session.execute(text("""
            SELECT system_id,max(system_revision) FROM site_source_operations
            WHERE site_id=:site AND analysis_id=ANY(CAST(:runs AS uuid[])) AND system_id IS NOT NULL
            GROUP BY system_id
        """), dict(site=site, runs=created_runs)).all():
            system_ids.add(system_id)
            system_revisions[system_id] = revision
    for system_id, revision in session.execute(text("""
        SELECT (node->'system_effect'->>'system_id')::uuid, (node->'system_effect'->>'revision')::int
        FROM workbook_analysis_blocks WHERE site_id=:site AND analysis_id=ANY(CAST(:runs AS uuid[]))
          AND node->'system_effect'->>'action'='system_create'
          AND node->'system_effect'->>'system_id' IS NOT NULL
    """), dict(site=site, runs=run_ids)).all():
        system_ids.add(system_id)
        system_revisions[system_id] = revision
    for system_id, revision in session.execute(text("""
        SELECT DISTINCT system_id,system_revision FROM document_import_effects
        WHERE site_id=:site AND analysis_id=ANY(CAST(:runs AS uuid[])) AND system_created
    """), dict(site=site, runs=run_ids)).all():
        system_ids.add(system_id)
        system_revisions[system_id] = revision
    _delete_order_graph(session, site, order_ids, counts)

    edition_ids = _delete_owned_rules(session, site, run_texts, doc_refs, counts)
    _delete_regulation_documents(session, site, run_texts, doc_refs, edition_ids, counts)

    effects = session.execute(text("""
        SELECT equipment_id,action,revision,before_value FROM document_import_effects
        WHERE site_id=:site AND analysis_id=ANY(CAST(:runs AS uuid[])) FOR UPDATE
    """), params).mappings().all()
    for effect in effects:
        if effect["action"] == "fill_serial" and isinstance(effect["before_value"], dict):
            before = effect["before_value"].get("serial_number")
            exclusive = _one(session, """
                SELECT NOT EXISTS(SELECT 1 FROM document_import_effects f WHERE f.site_id=:site
                        AND f.equipment_id=:equipment AND f.analysis_id<>ALL(CAST(:runs AS uuid[]))
                        AND (f.action<>'create' OR f.after_value->>'serial_number' IS NOT NULL))
                    AND NOT EXISTS(SELECT 1 FROM document_decisions d WHERE d.site_id=:site
                        AND d.equipment_id=:equipment AND d.analysis_id<>ALL(CAST(:runs AS uuid[])))
            """, site=site, equipment=effect["equipment_id"], runs=run_ids)
            if not exclusive:
                continue
            session.execute(text("""
                UPDATE equipment SET serial_number=:serial,revision=revision+1
                WHERE site_id=:site AND equipment_id=:equipment AND revision=:revision
                  AND status='active' AND serial_number IS NOT NULL
            """), dict(site=site, equipment=effect["equipment_id"], revision=effect["revision"], serial=before))
    _delete(session, counts, "document_import_effects", """
        DELETE FROM document_import_effects WHERE site_id=:site AND analysis_id=ANY(CAST(:runs AS uuid[]))
    """, **params)
    _delete(session, counts, "document_decisions", """
        DELETE FROM document_decisions WHERE site_id=:site AND analysis_id=ANY(CAST(:runs AS uuid[]))
    """, **params)

    _delete(session, counts, "plans", """
        DELETE FROM training_plan_versions WHERE site_id=:site AND analysis_id=ANY(CAST(:runs AS uuid[]))
    """, **params)
    _delete(session, counts, "notifications", """
        DELETE FROM maintenance_notifications WHERE site_id=:site
          AND event_key = ANY(CAST(:events AS text[]))
    """, site=site, events=[f"document-analysis:{identity}" for identity in run_texts])
    _delete(session, counts, "analyses", """
        DELETE FROM workbook_analysis_runs WHERE site_id=:site AND analysis_id=ANY(CAST(:runs AS uuid[]))
    """, **params)
    # Historical catalog provenance (migration 047) is append-only and is kept.
    _delete(session, counts, "editor_sessions", """
        DELETE FROM source_workbook_editor_sessions WHERE site_id=:site AND book_id=:book
    """, site=site, book=book_id)
    _delete(session, counts, "books", """
        DELETE FROM source_workbooks WHERE site_id=:site AND book_id=:book
    """, site=site, book=book_id)

    created_equipment = {effect["equipment_id"]: effect["revision"]
                         for effect in effects if effect["action"] == "create"}
    _delete_created_equipment(session, site, book_id, created_equipment, counts)
    _delete_owned_templates(session, site, template_ids, counts)
    _delete_owned_systems(session, site, system_ids, system_revisions, counts)

    response = dict(deleted=True, analysis_id=str(analysis_id), book_id=str(book_id),
                    filename=book["filename"], counts=counts)
    _audit(v, "workbook_analysis_runs", receipt, "permanent_delete",
           dict(intent=intent, response=response))
    return response
