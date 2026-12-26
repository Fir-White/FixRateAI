"""Compatibility of immutable placements, not live resource or release validation."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, timezone

from app.schemas.draft_plans import WorkOccurrence, WorkSegment
from app.schemas.portfolio import DraftRevisionRef
from app.scheduling.draft_validator import overlap_witnesses


@dataclass(frozen=True)
class MonthlyDraft:
    ref: DraftRevisionRef
    starts_on: date
    ends_on: date
    occurrences: list[WorkOccurrence]
    segments: list[WorkSegment]


def check_monthly_union(annual: list[WorkOccurrence], months: list[MonthlyDraft]) -> dict:
    expected = {root.occurrence_id: root for root in annual}
    selected = defaultdict(list)
    reservations = defaultdict(list)
    counts = Counter()
    first_examples = {}
    other_examples = []
    seen_segments = set()

    def add(code, **facts):
        counts[code] += 1
        if code not in first_examples:
            first_examples[code] = dict(code=code, **facts)
        elif len(other_examples) < 25:
            other_examples.append(dict(code=code, **facts))

    for month in sorted(months, key=lambda item: (item.starts_on, item.ref.draft_id)):
        grouped = defaultdict(list)
        roots = {root.occurrence_id for root in month.occurrences}
        for segment in month.segments:
            identity = segment.occurrence_id
            ref = dict(draft_id=month.ref.draft_id, revision=month.ref.revision,
                       occurrence_id=identity, segment_id=segment.segment_id)
            if identity not in roots or segment.segment_id in seen_segments:
                add("INVALID_SEGMENTS", occurrence_id=identity, segment=ref)
            seen_segments.add(segment.segment_id)
            grouped[identity].append(segment)
            if segment.start_at is not None:
                interval = (segment.start_at.astimezone(timezone.utc), segment.end_at.astimezone(timezone.utc), ref)
                for code, resources in (("WORKER_OVERLAP", segment.worker_ids),
                                        ("EQUIPMENT_OVERLAP", segment.equipment_ids)):
                    for resource in resources:
                        reservations[code, resource].append(interval)

        for root in month.occurrences:
            identity = root.occurrence_id
            facts = dict(occurrence_id=identity, drafts=[month.ref])
            selected[identity].append(month.ref)
            if not month.starts_on <= root.source_date <= month.ends_on:
                add("OUTSIDE_SOURCE_PERIOD", **facts)
            if identity in expected and root != expected[identity]:
                add("OCCURRENCE_CHANGED", **facts)
            children = grouped[identity]
            if not children or any(child.start_at is None for child in children):
                add("UNPLACED_OCCURRENCE", **facts)
            if children and (
                (not root.splittable and len(children) != 1)
                or sum(child.person_hours for child in children) != root.total_person_hours
                or {asset for child in children for asset in child.equipment_ids} != set(root.equipment_ids)
                or any(child.start_at and len(child.worker_ids) != root.crew_size for child in children)
            ):
                add("INVALID_SEGMENTS", **facts)

    for identity in sorted(expected.keys() - selected.keys()):
        add("MISSING_OCCURRENCE", occurrence_id=identity)
    for identity in sorted(selected):
        if identity not in expected:
            add("UNEXPECTED_OCCURRENCE", occurrence_id=identity, drafts=selected[identity][:12])
        if len(selected[identity]) != 1:
            add("DUPLICATE_OCCURRENCE", occurrence_id=identity, drafts=selected[identity][:12])
    for (code, resource), entries in sorted(reservations.items()):
        for (_, previous_end, previous), (start, end, current) in overlap_witnesses(entries):
            add(code, resource_id=resource, previous_segment=previous, segment=current,
                overlap=dict(start_at=start, end_at=min(previous_end, end)))

    return dict(consistent=not counts, expected_occurrences=len(expected),
                accounted_once=sum(len(selected.get(identity, ())) == 1 for identity in expected),
                total_issues=sum(counts.values()), issue_counts=dict(counts),
                issues=[*first_examples.values(), *other_examples][:25])
