"""Site-scoped reads of exact versions for the planning compatibility report."""
from datetime import date
import json

from fastapi import HTTPException
from sqlalchemy import text

from app.schemas.draft_plans import WorkOccurrence, WorkSegment
from app.scheduling.monthly_draft_check import MonthlyDraft, check_monthly_union
from .workbook_mark_evidence import frozen_evidence


def load_monthly_union(v, annual, months, *, for_assembly=False):
    refs = [annual, *months]
    if len({ref.draft_id for ref in refs}) != len(refs):
        raise HTTPException(422, 'Выберите разные черновики; у каждого укажите одну версию')

    # One statement sees one set of exact revisions and publication facts. Bound
    # decoded data before transfer; the annual reference contributes only roots.
    rows = v.session.execute(text("""
        WITH chosen AS MATERIALIZED (
            SELECT d.draft_id, d.revision, d.starts_on, d.ends_on, d.occurrences,d.title,d.import_id,
                   CASE WHEN d.draft_id<>:annual THEN d.segments END AS segments,
                   CASE WHEN :assemble AND d.draft_id=:annual THEN d.source_snapshot
                        WHEN :assemble THEN jsonb_build_object(
                            'workbook_evidence',d.source_snapshot->'workbook_evidence',
                            'claims',d.source_snapshot#>'{input,workbook_evidence}',
                            'source_digest',d.source_snapshot->'source_digest',
                            'generator_version',d.source_snapshot->'generator_version')
                         WHEN d.draft_id<>:annual THEN jsonb_build_object(
                             'workbook_evidence',d.source_snapshot->'workbook_evidence',
                             'claims',d.source_snapshot#>'{input,workbook_evidence}')
                    END AS snapshot,
                    CASE WHEN :assemble THEN (d.import_id IS NULL
                       AND NOT (d.source_snapshot ? 'workbook_evidence')
                       AND NOT ((d.source_snapshot->'input') ? 'workbook_evidence')
                       AND NOT ((d.source_snapshot#>'{source,facts}') ?| ARRAY['catalog','catalog_tasks'])
                       AND d.source_snapshot#>'{input,requirements,catalog}' = 'null'::jsonb) END AS regulations_only,
                    EXISTS (SELECT 1 FROM draft_publications p
                           WHERE p.site_id=d.site_id AND p.draft_id=d.draft_id AND p.revision=d.revision) AS published
            FROM jsonb_to_recordset(CAST(:refs AS jsonb)) AS r(draft_id uuid, revision integer)
            JOIN planning_draft_versions d USING (draft_id,revision)
            WHERE d.site_id=:site AND (d.draft_id<>:annual OR d.import_id IS NULL)
        ), budget AS (
            SELECT sum(octet_length(occurrences::text)+coalesce(octet_length(segments::text),0)
                        +coalesce(octet_length(snapshot::text),0))<=33554432
                   AND sum(coalesce(jsonb_array_length(segments),0))<=10000 AS fits
            FROM chosen
        )
          SELECT draft_id,revision,starts_on,ends_on,published,title,import_id,regulations_only,
                CASE WHEN fits THEN occurrences END AS occurrences,
                CASE WHEN fits THEN segments END AS segments,
                CASE WHEN fits THEN snapshot END AS snapshot
        FROM chosen CROSS JOIN budget
     """), dict(site=v.principal.site_id, annual=annual.draft_id,assemble=for_assembly,
               refs=json.dumps([ref.model_dump(mode='json') for ref in refs]))).mappings().all()
    if len(rows) != len(refs):
        raise HTTPException(404, 'Одна или несколько версий плана не найдены')
    if any(row['occurrences'] is None for row in rows):
        raise HTTPException(422, 'Слишком большой набор снимков для проверки')

    index = {row['draft_id']: row for row in rows}
    year_row = index[annual.draft_id]
    year = year_row['starts_on'].year
    year_start, year_end = date(year, 1, 1), date(year, 12, 31)
    if (year_row['starts_on'], year_row['ends_on']) != (year_start, year_end):
        raise HTTPException(422, 'Годовой эталон должен охватывать календарный год')
    expected = [WorkOccurrence.model_validate(root) for root in year_row['occurrences']]
    if (not expected or len({root.occurrence_id for root in expected}) != len(expected)
            or any(not year_start <= root.source_date <= year_end for root in expected)):
        raise HTTPException(422, 'Годовой эталон должен содержать уникальные работы по исходным датам этого года')

    selected = []
    for ref in months:
        row = index[ref.draft_id]
        start, end = row['starts_on'], row['ends_on']
        if not (year_start <= start <= end <= year_end and start.month == end.month):
            raise HTTPException(422, 'Каждый месячный черновик должен лежать в одном месяце выбранного года')
        if row['published']:
            raise HTTPException(422, 'Выберите неопубликованные месячные версии')
        selected.append(MonthlyDraft(ref, start, end,
            [WorkOccurrence.model_validate(root) for root in row['occurrences']],
            [WorkSegment.model_validate(segment) for segment in row['segments']]))
    selected.sort(key=lambda item: (item.starts_on, item.ref.draft_id))
    return expected, selected, index


def _source_observations(year, selected, index):
    observed_months = set()
    undated = outside_year = invalid = 0
    for item in selected:
        snapshot = index[item.ref.draft_id]['snapshot']
        claims, facts = snapshot['claims'], snapshot['workbook_evidence']
        if claims is None and facts is None:
            continue
        if not (isinstance(claims, list) and isinstance(facts, list) and len(claims) == len(facts) <= 100):
            invalid += 1
            continue
        try:
            verified = frozen_evidence(claims, facts, item.occurrences)
            dates = [date.fromisoformat(fact['observed_on']) if fact['observed_on'] is not None else None
                     for fact in verified.values()]
        except (HTTPException, TypeError, ValueError):
            invalid += 1
            continue
        for observed in dates:
            if observed is None:
                undated += 1
            elif observed.year != year:
                outside_year += 1
            else:
                observed_months.add(observed.isoformat()[:7])
    return dict(year=year, months=sorted(observed_months), undated_facts=undated,
                outside_year_facts=outside_year, invalid_versions=invalid)


def saved_monthly_check(v, annual, months):
    expected, selected, index = load_monthly_union(v, annual, months)
    year = index[annual.draft_id]['starts_on'].year
    return dict(annual=annual, months=[item.ref for item in selected],
                source_observations=_source_observations(year, selected, index),
                **check_monthly_union(expected, selected))
