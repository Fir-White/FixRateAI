"""Real PostgreSQL regressions for reviewer-raised shift integration defects."""
from contextlib import closing
from datetime import datetime, timezone
import json
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.integration.draft_plans import checked
from app.integration.projections import Views
from app.schemas.draft_plans import AllowedInterval
from tests.backend.test_draft_resource_shift_capture import capture_fixture
from tests.backend.test_management import managed
from tests.backend.test_runtime_integration import runtime
from tests.backend.test_shift_budget_planning import case, payload
from tests.backend.test_shift_budget_planning_api import setup
from tests.backend.test_draft_plans import BASE, save, worker
from tests.backend.test_publication import PATH, approve, publishing, profile


@pytest.mark.parametrize("windows,expected_shifts", [
    ([("2027-01-31T20:00:00Z", "2027-02-01T08:00:00Z")], 1),
    ([("2027-01-15T20:00:00Z", "2027-01-16T08:00:00Z")], 1),
    ([("2027-01-31T20:00:00Z", "2027-02-01T08:00:00Z"),
      ("2027-02-10T20:00:00Z", "2027-02-11T08:00:00Z")], 1),
    ([("2027-02-01T20:00:00Z", "2027-02-02T08:00:00Z")], 2),
])
def test_capture_ends_at_relevant_night_window_not_an_extra_full_day(capture_fixture, windows, expected_shifts):
    engine, app, ids, principal = capture_fixture
    with engine.begin() as conn:
        conn.execute(text("UPDATE employee_shift_rules SET calendar_pattern=CAST(:pattern AS jsonb) WHERE shift_rule_id=:rule"),
                     dict(rule=ids["shift"], pattern=json.dumps(dict(
                         frequency="dates", anchor_date="2027-01-01", dates=["2027-01-31", "2027-02-01"]))))
    root, segment, _, settings = case(60)
    root = root.model_copy(update=dict(site_id=ids["site"], allowed_intervals=[
        AllowedInterval(start_at=datetime.fromisoformat(left), end_at=datetime.fromisoformat(right)) for left, right in windows]))
    segment = segment.model_copy(update=dict(start_at=None, end_at=None, worker_ids=[]))
    snapshot = payload(root, segment, [], settings)["source_snapshot"]
    with app.state.factory() as session:
        report, facts = checked(Views(session, app.state.models, principal), snapshot, [root], [segment],
                                capture=True, exclude_order_ids=[ids["order"]])
    assert report.shift_budget_summary.shift_count == expected_shifts
    assert report.shift_budget_summary.available_budget_seconds == 52800 * expected_shifts
    assert len(facts["workers"][0]["actual_shifts"]) == expected_shifts
    assert facts["workers"][0]["actual_shifts"][0]["start_at"] == "2027-01-31T08:00:00Z"
    assert facts["workers"][0]["actual_shifts"][0]["end_at"] == "2027-02-01T08:00:00Z"


@pytest.mark.parametrize("assigned_shift_known", [True, False])
def test_published_start_checks_actual_crew_not_unassigned_unknown_employee(managed, monkeypatch, assigned_shift_known):
    import app.main as main_module
    import app.integration.analyst as analyst
    import app.integration.published_execution as execution
    instant = datetime(2027, 1, 2, 4, tzinfo=timezone.utc)
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)
    engine, _, _, local_login, ids = managed
    admin, request, person, source = setup(managed)
    record, _, preview = save(admin, request)
    identity = record["draft_id"]
    root = preview["items"][0]["occurrence_id"]
    segment = admin.get(BASE + f"/{identity}/occurrences/{root}/segments").json()["items"][0]
    placement = admin.post(BASE + f"/{identity}/placements", json=dict(
        expected_revision=1, segment_id=segment["segment_id"], start_local="2027-01-02T09:00",
        end_local="2027-01-02T12:00", worker_ids=[person], locked=False, unlock=False,
        reason="TEST ONLY assigned shift-backed work"))
    assert placement.status_code == 200, placement.text
    prepared = admin.post(BASE + f"/{identity}/publication-proposals", json=dict(
        expected_revision=placement.json()["revision"], idempotency_key=str(uuid4()),
        reason="TEST ONLY finite shift-backed release", scope_note="TEST ONLY selected source row",
        profiles=[profile(request["row_numbers"][0])]))
    assert prepared.status_code == 201, prepared.text
    proposal = approve(admin, prepared.json())
    published = admin.chief.post(PATH + proposal["proposal_id"] + "/publish", json=publishing(proposal))
    assert published.status_code == 200, published.text
    with engine.connect() as conn:
        task = str(conn.scalar(text("SELECT work_order_id FROM work_orders WHERE site_id=:site"), ids))
    # B joins only after publication, has physical availability but no shift
    # source, and is not assigned to this task.
    worker(managed, "TEST ONLY unrelated active unknown-shift employee")
    if not assigned_shift_known:
        with engine.begin() as conn:
            conn.execute(text("UPDATE employee_shift_rules SET is_active=false WHERE shift_rule_id=:id"), dict(id=source))
    for module in (execution, main_module, analyst):
        monkeypatch.setattr(module, "datetime", Clock)
    with closing(local_login(person + "@example.test")) as technician:
        response = technician.post("/api/v1/maintenance/tasks/" + task + "/start", json=dict(expected_revision=1))
    assert response.status_code == (200 if assigned_shift_known else 409), response.text
    if assigned_shift_known:
        assert response.json()["task"]["state"] == "in_progress"
    else:
        with engine.connect() as conn:
            assert conn.scalar(text("SELECT status FROM work_orders WHERE work_order_id=:id"), dict(id=task)) == "assigned"
