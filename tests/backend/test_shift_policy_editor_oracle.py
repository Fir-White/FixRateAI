"""Pure corruption probes for the independent browser SQL oracle."""
from copy import deepcopy
from hashlib import sha256
import json
from uuid import uuid4

import pytest

from tests.fixtures.shift_budget_e2e import TABLES
from tests.fixtures.shift_policy_editor_e2e import WIDTHS, validate_shift_policy_editor


def checksum(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def outcome():
    actor, site, draft = map(str, (uuid4(), uuid4(), uuid4()))
    policy = dict(format_version=2, capacity_hours_per_24h=None, capacity_status="confirmed",
        capacity_confirmed=True, capacity_ref="TEST ONLY explicit 22h fund; no universal default",
        shift_budget=dict(format_version=1, accounted_minutes=1320, planned_minutes=880,
                          booking_charge_rule="all_known_intervals"),
        access_mode="unrestricted", access_ref="TEST ONLY unrestricted access", access_status="confirmed",
        service_windows=[], day_start_minute=None, night_start_minute=None)
    source = dict(input=dict(kind="portfolio", requirements=dict(binding_ids=["TEST binding"]), policy=policy),
                  source=dict(requirements=["TEST normative source"]), source_digest="a"*64, generator_version="TEST")
    base = dict(version_id=str(uuid4()), draft_id=draft, site_id=site, import_id=None, revision=2,
        parent_revision=1, created_by=actor, starts_on="2027-01-31", ends_on="2027-02-01",
        title="TEST old plan", reason="TEST old placement", source_snapshot=source,
        occurrences=[dict(total_person_hours="14.000", occurrence_id="TEST root")],
        segments=[dict(start_at="TEST start", end_at="TEST end", locked=True, worker_ids=["TEST worker"])],
        summary=dict(total_person_hours="14.000"), resource_snapshot=dict(as_of="TEST old time", workers=[]))
    before = {table: [] for table in TABLES}
    before["planning_draft_versions"] = [
        dict(base, version_id=str(uuid4()), revision=1, parent_revision=None),
        base, dict(base, version_id=str(uuid4()), draft_id=str(uuid4()), revision=1, parent_revision=None)]
    fixture = dict(baseline=before, draftId=draft, siteId=site)
    after = deepcopy(before)
    for index, width in enumerate(WIDTHS):
        for edited in (True, False):
            row = deepcopy(base)
            row.update(version_id=str(uuid4()), idempotency_key=str(uuid4()),
                draft_id=draft if edited else str(uuid4()), revision=index+3 if edited else 1,
                parent_revision=index+2 if edited else None,
                title=base["title"] if edited else f"TESTONLY shift editor{width}",
                reason=f"TESTONLY shift {'policy' if edited else 'create'} {width}")
            p = row["source_snapshot"]["input"]["policy"]
            planned = 870-index*10 if edited else 450
            p["shift_budget"].update(accounted_minutes=1320 if edited else 600, planned_minutes=planned)
            if not edited:
                p.update(capacity_ref="TESTONLY explicit UI funds", access_ref="TESTONLY UI access")
                row["source_snapshot"]["input"]["requirements"]["binding_ids"] = []
                row["segments"] = [dict(base["segments"][0], start_at=None, end_at=None, worker_ids=[], locked=False)]
            row["input_sha256"] = checksum(dict(snapshot=row["source_snapshot"], actor=actor))
            command = (dict(expected_revision=index+2, policy=p, reason=row["reason"], idempotency_key=row["idempotency_key"])
                if edited else dict(input=row["source_snapshot"]["input"], preview_sha256=row["input_sha256"],
                    title=row["title"], reason=row["reason"], idempotency_key=row["idempotency_key"]))
            row["request_sha256"] = checksum(dict(actor=actor, command=command, **(dict(draft_id=draft) if edited else {})))
            assigned = 50400 if edited else 0
            row["validation_snapshot"] = dict(status="valid" if edited else "incomplete",
                shift_budget_summary=dict(shift_count=1, available_budget_seconds=str(planned*60),
                    assigned_seconds=str(assigned), remaining_budget_seconds=str(planned*60-assigned), excess_seconds="0"))
            after["planning_draft_versions"].append(row)
            after["audit_events"].append(dict(audit_event_id=str(uuid4()), entity_id=row["version_id"],
                site_id=site, entity_type="planning_draft_versions", actor_type="user", actor_user_id=actor,
                action="change_policy" if edited else "create", before_snapshot=None,
                after_snapshot=dict(draft_id=row["draft_id"], revision=row["revision"],
                    source_sha256=row["input_sha256"], status=row["validation_snapshot"]["status"], actor_role="chief_engineer")))
    return fixture, after


def test_valid_mutation_outcome():
    fixture, after = outcome()
    assert validate_shift_policy_editor(fixture, after)["versions"] == 11


@pytest.mark.parametrize("column", ["input_sha256", "request_sha256"])
def test_rejects_corrupt_hash_even_when_audit_agrees(column):
    fixture, after = outcome()
    row = after["planning_draft_versions"][3]
    row[column] = "0"*64
    if column == "input_sha256":
        after["audit_events"][0]["after_snapshot"]["source_sha256"] = row[column]
    with pytest.raises(AssertionError):
        validate_shift_policy_editor(fixture, after)


@pytest.mark.parametrize("table", TABLES)
def test_rejects_unexpected_table_addition(table):
    fixture, after = outcome()
    if table == "planning_draft_versions":
        after[table].append(dict(after[table][-1], version_id=str(uuid4())))
    elif table == "audit_events":
        after[table].append(dict(after[table][-1], audit_event_id=str(uuid4())))
    else:
        after[table].append(dict(TEST_ONLY="unexpected row"))
    with pytest.raises(AssertionError):
        validate_shift_policy_editor(fixture, after)
