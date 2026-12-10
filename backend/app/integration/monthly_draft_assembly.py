"""Persist exact placements as a new common draft, never as an authorization to release."""
import json
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import TimeoutError
from sqlalchemy.orm import Session

from app.schemas.portfolio import planning_input
from app.scheduling.draft_validator import digest
from app.scheduling.monthly_draft_check import check_monthly_union
from .draft_plans import check_segment_budget, checked, clean, generator_version, persist, source_snapshot
from .monthly_draft_check import load_monthly_union
from .projections import Views
from .workbooks import require_editor
from .workbook_mark_evidence import frozen_evidence as _evidence, verify_frozen_evidence


def protected_assembly_receipt(v, record):
    protected = v.session.scalar(text("""
        SELECT coalesce(jsonb_array_length(source_snapshot->'workbook_evidence'),0)>0
        FROM planning_draft_versions WHERE site_id=:site AND draft_id=:draft AND revision=:rev
    """), dict(site=v.principal.site_id, draft=record["draft_id"], rev=record["revision"]))
    if protected:
        require_editor(v)


def assembly_origin(ref, stored_row):
    return clean(dict(draft_id=ref.draft_id, revision=ref.revision, title=stored_row["title"],
                      starts_on=stored_row["starts_on"], ends_on=stored_row["ends_on"], import_id=stored_row["import_id"],
                      snapshot_sha256=digest(dict(snapshot=stored_row["snapshot"],
                                                  occurrences=stored_row["occurrences"],
                                                  segments=stored_row["segments"]))))


def assemble(v, annual, command, request_sha):
    roots, selected, stored = load_monthly_union(v, annual, command.months, for_assembly=True)
    segments = [segment for month in selected for segment in month.segments]
    check_segment_budget(segments)
    compatibility = check_monthly_union(roots, selected)
    if not compatibility["consistent"]:
        raise HTTPException(422, f'Месячные версии не согласуются с годом: замечаний {compatibility["total_issues"]}. '
                                 'Откройте отчёт годовой сверки.')
    yearly = stored[annual.draft_id]
    snapshot = yearly["snapshot"]
    facts = snapshot.get("workbook_evidence") or []
    claims = snapshot["input"].get("workbook_evidence") or []
    if claims or facts:
        require_editor(v)
    year_evidence = _evidence(claims, facts, roots)
    for month in selected:
        frozen = stored[month.ref.draft_id]["snapshot"]
        month_evidence = _evidence(frozen.get("claims") or [], frozen.get("workbook_evidence") or [], month.occurrences)
        if any(year_evidence.get(key) != fact for key, fact in month_evidence.items()):
            raise HTTPException(422, 'Месячные версии содержат ссылки Excel, не совпадающие с годовым эталоном')

    # Do not silently bless a stale requirement or use the monthly resource snapshots.
    generation = planning_input(snapshot["input"])
    # Read after taking the catalog lock, in one MVCC snapshot. In the writer's
    # READ COMMITTED transaction, personnel and equipment queries can see different bookings.
    engine = v.session.get_bind().execution_options(isolation_level="REPEATABLE READ",postgresql_readonly=True)
    try:
        with Session(engine) as reader:
            facts_view = Views(reader,v.models,v.principal)
            live_source = source_snapshot(facts_view, generation)
            if (snapshot["generator_version"] != generator_version(generation)
                    or snapshot["source_digest"] != digest(clean(live_source))):
                raise HTTPException(409, 'Годовой источник изменился. Подготовьте актуальный годовой черновик.')
            if year_evidence:
                verify_frozen_evidence(facts_view, claims=claims, facts=facts, roots=roots, source=live_source)
            report, resources = checked(facts_view, snapshot, roots, segments, capture=True)
    except TimeoutError:
        raise HTTPException(503, 'Не удалось получить согласованный снимок ресурсов. Повторите сохранение.') from None
    if report.status != "valid":
        messages = '; '.join(dict.fromkeys(issue.message for issue in report.issues[:3]))
        raise HTTPException(409, f'Текущая проверка размещений не пройдена: {messages}')
    snapshot = snapshot | {"monthly_assembly": dict(annual=assembly_origin(annual, yearly),
        months=[assembly_origin(month.ref, stored[month.ref.draft_id]) for month in selected])}
    if len(json.dumps(snapshot).encode()) > 24 * 1024 * 1024:
        raise HTTPException(422, 'Годовой снимок слишком велик для сохранения')
    return persist(v, draft_id=uuid4(), revision=1, title=command.title, reason=command.reason,
                   snapshot=snapshot, sha=digest(dict(snapshot=snapshot, actor=str(v.principal.user_id))),
                   occurrences=roots, segments=segments, report=report, resource_snapshot=resources,
                   key=command.idempotency_key, request_sha=request_sha, action="monthly_assembly")
