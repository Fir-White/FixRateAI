"""Separate synthetic mutation oracle; the read-only shift oracle stays strict."""
from copy import deepcopy
from decimal import Decimal
from hashlib import sha256
import json
from uuid import UUID

from tests.fixtures.shift_budget_e2e import TABLES, prepare_shift_budget, snapshot_shift_budget

WIDTHS = (1440, 768, 390, 320)


def prepare_shift_policy_editor(engine, base_url, password):
    return prepare_shift_budget(engine, base_url, password)


def validate_shift_policy_editor(fixture, after):
    before = fixture["baseline"]
    additions = {}
    for table in TABLES:
        if table not in ("planning_draft_versions", "audit_events"):
            assert after[table] == before[table], f"Unexpected mutation of {table}"
            continue
        key = "version_id" if table == "planning_draft_versions" else "audit_event_id"
        old = {row[key]: row for row in before[table]}
        current = {row[key]: row for row in after[table]}
        assert len(current) == len(after[table]), f"Duplicate {table} identity"
        assert all(current.get(identity) == row for identity, row in old.items()), f"Changed old {table} row"
        additions[table] = [row for identity, row in current.items() if identity not in old]
        assert len(additions[table]) == 8, f"Expected exactly eight new {table} rows"

    base = next(row for row in before["planning_draft_versions"]
                if row["draft_id"] == fixture["draftId"] and row["revision"] == 2)
    roots, segments = base["occurrences"], base["segments"]
    assert len(roots) == len(segments) == 1
    assert Decimal(roots[0]["total_person_hours"]) * 60 == 840
    assert segments[0]["locked"] and len(segments[0]["worker_ids"]) == 1
    new = additions["planning_draft_versions"]
    revisions = {row["revision"]: row for row in new if row["draft_id"] == fixture["draftId"]}
    assert set(revisions) == {3, 4, 5, 6}
    creations = {row["title"]: row for row in new if row["draft_id"] != fixture["draftId"]}
    assert set(creations) == {f"TESTONLY shift editor{width}" for width in WIDTHS}
    assert len({row["draft_id"] for row in creations.values()}) == 4
    old_drafts = {row["draft_id"] for row in before["planning_draft_versions"]}
    assert not old_drafts.intersection(row["draft_id"] for row in creations.values())
    assert len({row["idempotency_key"] for row in new}) == 8

    for index, width in enumerate(WIDTHS):
        for edited, row in ((True, revisions[index + 3]), (False, creations[f"TESTONLY shift editor{width}"])):
            planned, accounted = (870 - index * 10, 1320) if edited else (450, 600)
            assert row["created_by"] == base["created_by"] and row["site_id"] == fixture["siteId"]
            assert row["import_id"] is None
            assert (row["starts_on"], row["ends_on"]) == (base["starts_on"], base["ends_on"])
            assert row["parent_revision"] == (index + 2 if edited else None)
            assert row["revision"] == (index + 3 if edited else 1)
            assert row["reason"] == f"TESTONLY shift {'policy' if edited else 'create'} {width}"
            assert not edited or row["title"] == base["title"]
            UUID(row["idempotency_key"])
            for key in ("input_sha256", "request_sha256"):
                assert len(row[key]) == 64 and int(row[key], 16) >= 0
            snapshot = row["source_snapshot"]
            assert snapshot["source"] == base["source_snapshot"]["source"]
            assert snapshot["source_digest"] == base["source_snapshot"]["source_digest"]
            assert snapshot["generator_version"] == base["source_snapshot"]["generator_version"]
            policy = snapshot["input"]["policy"]
            assert policy["format_version"] == 2
            assert policy["capacity_hours_per_24h"] is None
            assert policy["shift_budget"] == dict(format_version=1, accounted_minutes=accounted,
                planned_minutes=planned, booking_charge_rule="all_known_intervals")
            assert policy["capacity_status"] == "confirmed" and policy["capacity_confirmed"] is True
            assert policy["capacity_ref"] == ("TEST ONLY explicit 22h fund; no universal default"
                                            if edited else "TESTONLY explicit UI funds")
            for key in ("access_mode", "access_ref", "access_status", "service_windows",
                        "day_start_minute", "night_start_minute"):
                expected = "TESTONLY UI access" if key == "access_ref" and not edited else base["source_snapshot"]["input"]["policy"][key]
                assert policy[key] == expected
            requirements = snapshot["input"]["requirements"]
            expected = deepcopy(base["source_snapshot"]["input"]["requirements"])
            if not edited:
                expected["binding_ids"] = []
            assert requirements == expected
            expected_snapshot = deepcopy(base["source_snapshot"])
            expected_snapshot["input"]["requirements"] = expected
            expected_policy = expected_snapshot["input"]["policy"]
            expected_policy["shift_budget"] = dict(format_version=1, accounted_minutes=accounted,
                planned_minutes=planned, booking_charge_rule="all_known_intervals")
            if not edited:
                expected_policy.update(capacity_ref="TESTONLY explicit UI funds", access_ref="TESTONLY UI access")
            assert snapshot == expected_snapshot
            # Independent canonical JSON calculation, not the production digest helper.
            canonical = lambda value: sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            actor = base["created_by"]
            assert row["input_sha256"] == canonical(dict(snapshot=expected_snapshot, actor=actor))
            command = (dict(expected_revision=index+2, policy=expected_policy,
                reason=row["reason"], idempotency_key=row["idempotency_key"]) if edited else dict(
                input=expected_snapshot["input"], preview_sha256=row["input_sha256"],
                title=row["title"], reason=row["reason"], idempotency_key=row["idempotency_key"]))
            expected_request = dict(actor=actor, command=command)
            if edited:
                expected_request["draft_id"] = fixture["draftId"]
            assert row["request_sha256"] == canonical(expected_request)
            assert row["occurrences"] == roots
            assert row["segments"] == (segments if edited else [
                dict(segments[0], start_at=None, end_at=None, worker_ids=[], locked=False)])
            assert row["summary"] == base["summary"]
            assert {k: v for k, v in row["resource_snapshot"].items() if k != "as_of"} == {
                k: v for k, v in base["resource_snapshot"].items() if k != "as_of"}
            budget = row["validation_snapshot"]["shift_budget_summary"]
            assigned = 50400 if edited else 0
            assert budget["shift_count"] == 1
            assert Decimal(budget["available_budget_seconds"]) == planned * 60
            assert Decimal(budget["assigned_seconds"]) == assigned
            assert Decimal(budget["remaining_budget_seconds"]) == planned * 60 - assigned
            assert Decimal(budget["excess_seconds"]) == 0

    audits = {row["entity_id"]: row for row in additions["audit_events"]}
    assert set(audits) == {row["version_id"] for row in new}
    for row in new:
        audit = audits[row["version_id"]]
        assert audit["action"] == ("change_policy" if row["revision"] > 1 else "create")
        assert audit["actor_type"] == "user" and audit["actor_user_id"] == base["created_by"]
        assert audit["entity_type"] == "planning_draft_versions" and audit["site_id"] == fixture["siteId"]
        assert audit["before_snapshot"] is None
        assert audit["after_snapshot"] == dict(draft_id=row["draft_id"], revision=row["revision"],
            source_sha256=row["input_sha256"], status=row["validation_snapshot"]["status"], actor_role="chief_engineer")
    assert not after["schedule_entries"] and not after["work_orders"]
    return dict(versions=11, additions=8, audit_additions=8, immutable_tables=12,
                baseline_preserved=True, calendar_entries=0, work_orders=0, before=before, after=after)


def check_shift_policy_editor(engine, fixture):
    return validate_shift_policy_editor(fixture, snapshot_shift_budget(engine, fixture["siteId"]))
