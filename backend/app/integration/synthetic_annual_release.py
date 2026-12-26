"""Verify exact synthetic annual provenance; this is not a customer release policy."""
from datetime import date

from fastapi import HTTPException
from pydantic import ValidationError

from app.schemas.draft_plans import MonthlyAssemblyOrigin
from app.schemas.portfolio import DraftRevisionRef
from app.scheduling.draft_validator import digest
from app.scheduling.monthly_draft_check import check_monthly_union
from .monthly_draft_assembly import assembly_origin
from .monthly_draft_check import load_monthly_union

MAX_SYNTHETIC_ANNUAL_SEGMENTS = 732


def draft_only():
    return HTTPException(409, 'MONTHLY_ASSEMBLY_DRAFT_ONLY: выпуск собранного годового черновика недоступен')


def verify_annual_release(v, draft, roots, segments, year):
    """Reconstruct the signed provenance from scoped saved revisions, not a client digest."""
    snapshot = draft['source_snapshot']
    if (draft['revision'] != 1 or draft['import_id'] is not None
            or (draft['starts_on'], draft['ends_on']) != (date(year, 1, 1), date(year, 12, 31))
            or not 1 <= len(segments) == len(roots) <= MAX_SYNTHETIC_ANNUAL_SEGMENTS
            or {segment.occurrence_id for segment in segments} != {root.occurrence_id for root in roots}
            or any(root.source_kind != 'regulation' or root.import_id is not None for root in roots)
            or 'workbook_evidence' in snapshot or 'workbook_evidence' in snapshot['input']
            or snapshot['input'].get('requirements', {}).get('catalog') is not None):
        raise draft_only()
    source = snapshot['source']
    equipment = source.get('equipment', {})
    bindings = source.get('facts', {}).get('bindings', [])
    if (not equipment or not bindings or 'catalog' in source['facts']
            or any(asset.get('properties', {}).get('data_origin') != 'synthetic_demo' for asset in equipment.values())
            or any(row['rule'].get('data_origin') != 'synthetic_demo' for row in bindings)
            or any(root.source_row is not None or root.decision_revision is not None or root.source_cells or root.included_rows
                   for root in roots)):
        raise draft_only()
    try:
        manifest = MonthlyAssemblyOrigin.model_validate(snapshot['monthly_assembly'])
        if any(ref.ends_on is None for ref in [manifest.annual,*manifest.months]):
            raise HTTPException(409,'PLAN_STALE: для выпуска нужна новая сборка с закреплёнными границами периодов')
        annual = DraftRevisionRef(draft_id=manifest.annual.draft_id, revision=manifest.annual.revision)
        months = [DraftRevisionRef(draft_id=row.draft_id, revision=row.revision) for row in manifest.months]
        expected, selected, stored = load_monthly_union(v, annual, months, for_assembly=True)
    except (HTTPException, ValidationError):
        raise HTTPException(409, 'PLAN_STALE: исходные версии годовой сборки изменились') from None
    if not all(row['regulations_only'] is True for row in stored.values()):
        raise draft_only()
    year_row = stored[annual.draft_id]
    reconstructed = dict(annual=assembly_origin(annual, year_row),
        months=[assembly_origin(row.ref, stored[row.ref.draft_id]) for row in selected])
    if (reconstructed != snapshot['monthly_assembly']
            or year_row['starts_on'].year != year
            or year_row['snapshot'] != {k:val for k,val in snapshot.items() if k != 'monthly_assembly'}
            or roots != expected or segments != [part for month in selected for part in month.segments]
            or not check_monthly_union(expected, selected)['consistent']):
        raise HTTPException(409, 'PLAN_STALE: состав не совпадает с точными исходниками годовой сборки')
    return dict(format_version=1, year=year, manifest=reconstructed,
        month_ends_on=[month.ends_on.isoformat() for month in selected],
        snapshot_sha256=digest(dict(snapshot=snapshot, occurrences=draft['occurrences'], segments=draft['segments'])))
