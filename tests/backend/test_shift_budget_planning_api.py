"""Shift policy snapshots, real queue round trips and stale adoption on test PG."""
from datetime import date, time
from decimal import Decimal
import json
from uuid import UUID, uuid4

from sqlalchemy import text

from tests.backend.test_draft_plans import prepare, save, worker, BASE
from tests.backend.test_management import managed
from tests.backend.test_optimization_api import queued, finish, PATH
from tests.backend.test_runtime_integration import runtime
from tests.backend.test_shift_budget_planning import BUDGET, POLICY


def setup(managed, shift=True):
    engine, _, _, _, ids = managed
    admin, _, _, _, _, request = prepare(managed)
    request["ends_on"] = "2027-01-10"
    if shift:
        request["policy"] = dict(POLICY, shift_budget=BUDGET)
    person = worker(managed, "TEST ONLY shift policy worker")
    source = uuid4()
    with engine.begin() as conn:
        conn.execute(text("""INSERT INTO employee_shift_rules
            (shift_rule_id,site_id,user_id,label,calendar_pattern,valid_from,starts_local,ends_local)
            VALUES (:rule,:site,:person,'TEST ONLY explicit shift',CAST(:pattern AS jsonb),:valid,:start,:end)"""),
            dict(rule=source, site=ids["site"], person=person, valid=date(2027, 1, 1), start=time(8), end=time(8),
                 pattern=json.dumps(dict(frequency="dates", anchor_date="2027-01-01",
                                         dates=["2027-01-02", "2027-01-11"]))))
    return admin, request, person, source


def enqueue_shift(managed):
    admin, request, person, source = setup(managed)
    record, _, _ = save(admin, request)
    response = admin.post(BASE + f"/{record['draft_id']}/optimization-runs", json=dict(
        expected_revision=1, idempotency_key=str(uuid4()), options=dict(time_limit_seconds=3)))
    assert response.status_code == 202, response.text
    return admin, record, response.json(), person, source


def test_enriched_workers_survive_saved_snapshot_queue_and_load_without_lookahead_fund(queued):
    engine, _, _, _, _ = queued
    admin, record, run, person, source = enqueue_shift(queued)
    with engine.connect() as conn:
        stored = conn.execute(text("""SELECT resource_snapshot,validation_snapshot FROM planning_draft_versions
            WHERE draft_id=:draft AND revision=1"""), dict(draft=record["draft_id"])).mappings().one()
        job = conn.scalar(text("SELECT input_snapshot FROM draft_optimization_runs WHERE run_id=:run"), dict(run=run["run_id"]))
    facts = stored["resource_snapshot"]["workers"][0]
    assert facts["worker_id"] == person and facts["actual_shift_data_complete"] is True
    assert len(facts["actual_shifts"]) == 1
    assert facts["actual_shifts"][0]["source_rule_ids"] == [str(source)]
    assert facts["actual_shifts"][0]["start_at"] == "2027-01-02T03:00:00Z"
    assert facts["actual_shifts"][0]["end_at"] == "2027-01-03T03:00:00Z"
    assert job["resources"]["workers"] == stored["resource_snapshot"]["workers"]
    assert stored["validation_snapshot"]["shift_budget_summary"]["shift_count"] == 1
    assert stored["validation_snapshot"]["shift_budget_summary"]["available_budget_seconds"] == "52800"
    outcome = finish(engine, run["run_id"])["result"]
    assert outcome["optimized"]["coverage_status"] == "FEASIBLE"
    applied = admin.post(PATH + run["run_id"] + "/apply", json=dict(
        expected_revision=1, kind="optimized", reason="TEST ONLY reviewed shift plan"))
    assert applied.status_code == 200, applied.text
    load = admin.post(BASE + f"/{record['draft_id']}/load-preview")
    assert load.status_code == 200, load.text
    summary = load.json()["shift_budget_summary"]
    assert summary["shift_count"] == 1 and summary["assigned_seconds"] == "10800"
    assert Decimal(summary["remaining_budget_seconds"]) == 42000
    assert all(day["available_person_hours"] is None and day["deficit_person_hours"] is None for day in load.json()["days"])
    assert load.json()["totals"]["available_person_hours"] is None


def test_live_shift_edit_blocks_optimization_apply_without_new_revision(queued):
    engine, _, _, _, _ = queued
    admin, record, run, _, source = enqueue_shift(queued)
    finish(engine, run["run_id"])
    with engine.begin() as conn:
        conn.execute(text("UPDATE employee_shift_rules SET starts_local='09:00',revision=revision+1 WHERE shift_rule_id=:id"),
                     dict(id=source))
    response = admin.post(PATH + run["run_id"] + "/apply", json=dict(
        expected_revision=1, kind="optimized", reason="TEST ONLY stale actual shift"))
    assert response.status_code == 409, response.text
    assert admin.get(BASE + f"/{record['draft_id']}/versions").json()["total"] == 1


def test_shift_policy_revision_preserves_old_legacy_snapshot_and_locked_placement(managed):
    engine, _, _, _, _ = managed
    admin, request, person, _ = setup(managed, shift=False)
    record, _, preview = save(admin, request)
    identity = record["draft_id"]
    root = preview["items"][0]["occurrence_id"]
    original = admin.get(BASE + f"/{identity}/occurrences/{root}/segments").json()["items"][0]
    locked = dict(original, start_at="2027-01-02T08:00:00+05:00", end_at="2027-01-02T11:00:00+05:00",
                  worker_ids=[person], locked=True)
    response = admin.post(BASE + f"/{identity}/segments", json=dict(
        expected_revision=1, occurrence_id=root, segments=[locked], reason="TEST ONLY locked original"))
    assert response.status_code == 200, response.text
    command = dict(expected_revision=2, idempotency_key=str(uuid4()), reason="TEST ONLY explicit shift fund",
                   policy=dict(POLICY, shift_budget=BUDGET))
    changed = admin.post(BASE + f"/{identity}/policy", json=command)
    assert changed.status_code == 200, changed.text
    assert changed.json()["revision"] == 3
    assert admin.post(BASE + f"/{identity}/policy", json=command).json() == changed.json()
    with engine.connect() as conn:
        rows = conn.execute(text("""SELECT revision,source_snapshot,resource_snapshot,segments FROM planning_draft_versions
            WHERE draft_id=:draft AND revision IN (2,3) ORDER BY revision"""), dict(draft=identity)).mappings().all()
    assert "shift_budget" not in rows[0]["source_snapshot"]["input"]["policy"]
    assert "actual_shifts" not in rows[0]["resource_snapshot"]["workers"][0]
    assert rows[1]["source_snapshot"]["input"]["policy"]["shift_budget"] == BUDGET
    assert rows[0]["segments"] == rows[1]["segments"] and rows[1]["segments"][0]["locked"] is True
