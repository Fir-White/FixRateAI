"""Authorized instructions for an order, pinned once physical execution begins."""
import json
from uuid import UUID

from fastapi import Depends, HTTPException, Response
from sqlalchemy import text

from ml_service.app.rag import AntiHallucinationGuardrail, Citation, RetrievalQuery
from .technical_instructions import CACHE, _not_found, _params, _read
from .management import PREFIX, _guard

SNAPSHOT_KEY = "instruction_revisions"
TASK_INSTRUCTIONS = PREFIX + "/tasks/{task_id}/instructions"
MISSING = ("Для наряда не найден утверждённый документ. Сверьте требования с ответственным инженером. "
           "Отсутствие документа не разрешает выполнять потенциально опасную работу.")
READ_ROLES = ("chief_engineer", "engineer", "executor")


def _scope(order):
    return "frozen" if order.started_at is not None or order.status not in ("draft", "clarification", "assigned") else "current"


def _applicable(v, order):
    rule = order.rule
    if rule is None:
        return []
    rows = v.session.execute(text("""
        WITH current AS (
            SELECT DISTINCT ON (r.document_id) r.document_id,r.revision,r.title,r.edition_label,
                r.effective_from,r.equipment_id,r.model,r.manufacturer,r.status
            FROM technical_instruction_revisions r
            WHERE r.site_id=:site AND r.approved_at IS NOT NULL
                AND r.effective_from<=CAST(now() AT TIME ZONE :timezone AS date)
                AND EXISTS (SELECT 1 FROM technical_instruction_operations prior
                            WHERE prior.site_id=r.site_id AND prior.operation_id=:operation
                              AND prior.document_id=r.document_id)
            ORDER BY r.document_id,r.revision DESC
        )
        SELECT r.document_id,r.revision,r.title,r.edition_label,r.effective_from,r.equipment_id
        FROM current r JOIN technical_instruction_operations link
            ON link.site_id=:site AND link.operation_id=:operation
              AND link.document_id=r.document_id AND link.revision=r.revision
        WHERE r.status='approved' AND ((r.equipment_id IS NULL AND r.model IS NULL AND r.manufacturer IS NULL)
            OR EXISTS (
                SELECT 1 FROM work_order_equipment a
                JOIN equipment e USING(site_id,equipment_id)
                WHERE a.site_id=:site AND a.work_order_id=:order AND (
                    r.equipment_id=e.equipment_id OR (
                        r.equipment_id IS NULL
                        AND (r.model IS NULL OR lower(trim(e.properties->>'model'))=lower(r.model))
                        AND (r.manufacturer IS NULL OR lower(trim(e.properties->>'manufacturer'))=lower(r.manufacturer))
                    )
                )
            ))
        ORDER BY r.title,r.document_id LIMIT 101
    """), _params(v, operation=rule.operation_template_id, order=order.work_order_id,
                  timezone=v.principal.timezone)).mappings().all()
    if len(rows) > 100:
        raise HTTPException(409, "Для наряда подходит слишком много инструкций. Уточните привязки.")
    return [dict(document_id=str(row["document_id"]), revision=row["revision"], title=row["title"],
                 edition_label=row["edition_label"], effective_from=row["effective_from"].isoformat(),
                 equipment_id=str(row["equipment_id"]) if row["equipment_id"] else None)
            for row in rows]


def for_order(v, order):
    state = _scope(order)
    items = _applicable(v, order) if state == "current" else order.operation_snapshot.get(SNAPSHOT_KEY, [])
    return {"scope": state, "items": items, "warning": None if items else MISSING}


def freeze_for_start(v, order):
    if _scope(order) == "current":
        items = _applicable(v, order)
        if items:
            order.operation_snapshot = {**order.operation_snapshot, SNAPSHOT_KEY: items}


def search_for_task(v, task_id, query, limit):
    _guard(v, *READ_ROLES, exact=True)
    order = v.task(task_id)
    instructions = for_order(v, order)
    search = RetrievalQuery(query=query, top_k=limit, site_id=str(v.principal.site_id), user_role=v.principal.role)
    if not instructions["items"]:
        return AntiHallucinationGuardrail.evaluate(search, []).model_copy(update={
            "context_text": MISSING, "limitations": [MISSING],
        })
    rows = v.session.execute(text("""
        WITH selected AS (
            SELECT document_id,revision
            FROM jsonb_to_recordset(CAST(:items AS jsonb)) AS i(document_id uuid,revision integer)
        ), query AS (
            SELECT lower(:query) AS literal,websearch_to_tsquery('russian',:query) AS lexemes
        )
        SELECT r.document_id,r.revision,r.title,p.part->>'text' AS snippet,
            p.part->>'section' AS section,p.part->>'page' AS page,
            ts_rank_cd(to_tsvector('russian',concat_ws(' ',r.title,p.part->>'section',p.part->>'text')),query.lexemes)
                + CASE WHEN strpos(lower(concat_ws(' ',p.part->>'section',p.part->>'text')),query.literal)>0
                       THEN 2.0 ELSE 0 END AS score
        FROM selected JOIN technical_instruction_revisions r USING(document_id,revision)
        CROSS JOIN LATERAL jsonb_array_elements(r.parts) WITH ORDINALITY AS p(part,nr)
        CROSS JOIN query
        WHERE r.site_id=:site AND r.approved_at IS NOT NULL
        ORDER BY score DESC,p.nr,r.document_id LIMIT :limit
    """), _params(v, items=json.dumps(instructions["items"], ensure_ascii=False), query=query, limit=limit)).mappings().all()
    citations = []
    for row in rows:
        location = TASK_INSTRUCTIONS.format(task_id=task_id) + f"/{row['document_id']}"
        if row["page"]:
            location += f"#page={row['page']}"
        section = row["section"] or (f"Страница {row['page']}" if row["page"] else row["title"])
        snippet = row["snippet"]
        if len(snippet) > 1800:
            match = snippet.casefold().find(query.casefold())
            start = max(0, match - 450)
            snippet = ("… " if start else "") + snippet[start:start + 1800] + " …"
        citations.append(Citation(
            document_id=str(row["document_id"]), document_title=row["title"], source_revision=str(row["revision"]),
            section_title=section, section_path=section, source_ref=location, snippet=snippet,
            relevance_score=float(row["score"]),
        ))
    result = AntiHallucinationGuardrail.evaluate(search, citations)
    if rows and not any(row["score"] > 0 for row in rows):
        result = result.model_copy(update={"limitations": [
            "Точного совпадения не найдено; показаны фрагменты применимых документов.",
            *result.limitations,
        ]})
    return result


def register_routes(app, views):
    @app.get(TASK_INSTRUCTIONS)
    def list_task_instructions(task_id: UUID, response: Response, v=Depends(views)):
        _guard(v, *READ_ROLES, exact=True)
        response.headers.update(CACHE)
        return for_order(v, v.task(task_id))

    @app.get(TASK_INSTRUCTIONS + "/{document_id}")
    def read_task_instruction(task_id: UUID, document_id: UUID, response: Response, v=Depends(views)):
        _guard(v, *READ_ROLES, exact=True)
        response.headers.update(CACHE)
        items = for_order(v, v.task(task_id))["items"]
        item = next((item for item in items if item["document_id"] == str(document_id)), None)
        if item is None:
            raise _not_found()
        row = _read(v, document_id, item["revision"])
        return {key: row[key] for key in ("document_id", "revision", "title", "edition_label", "effective_from",
                                          "parts", "warnings", "source_ref")}
