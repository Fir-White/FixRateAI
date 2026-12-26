"""Synthetic read-only shift-budget browser state and full-row SQL oracles."""
from datetime import date, datetime, time
import json
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import text

from tests.backend.test_draft_plans import worker
from tests.backend.test_management import config, equipment
from tests.fixtures.browser_site import browser_site


TABLES = (
    "site_memberships", "employee_shift_rules", "availability_slots", "equipment",
    "planning_draft_versions", "draft_optimization_runs", "draft_publication_proposals",
    "draft_publications", "published_catalog_tasks", "schedule_plans", "schedule_entries",
    "work_orders", "work_assignments", "audit_events",
)


def snapshot_shift_budget(engine, site_id):
    assert engine.url.database.startswith("fixrate_test_")
    assert engine.url.host in ("127.0.0.1", "localhost")
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as conn:
        with conn.begin():
            conn.exec_driver_sql("SET TRANSACTION READ ONLY")
            return {table: conn.scalar(text(f"""
                SELECT coalesce(jsonb_agg(to_jsonb(t) ORDER BY to_jsonb(t)::text),'[]'::jsonb)
                FROM {table} t WHERE site_id=:site
            """), dict(site=site_id)) for table in TABLES}


def prepare_shift_budget(engine, base_url, password):
    year = datetime.now(ZoneInfo("Asia/Yekaterinburg")).year + 1
    day = date(year, 1, 31)
    until = date(year, 2, 1)
    with browser_site(engine, base_url, password, label="TEST ONLY whole-shift read") as (managed, chief_email):
        ids = managed[4]
        chief = managed[2].chief
        director = uuid4()
        director_email = f"shift-director-{ids['marker']}@example.test"
        asset = equipment(managed[2], ids)
        rule = chief.post(f"/api/v1/maintenance/equipment/{asset['equipment_id']}/service-configurations", json=config(
            day, code="TEST-SHIFT-READ", title="TEST ONLY shift-backed inspection", crew_size=1,
            norm_value="14.000", duration_minutes=840))
        rule.raise_for_status()
        person = worker(managed, "TEST ONLY shift technician",
                        starts_at=f"{day}T08:00:00+05:00", ends_at=f"{until}T08:00:00+05:00")
        with engine.begin() as conn:
            conn.execute(text("""INSERT INTO employee_shift_rules
                (shift_rule_id,site_id,user_id,label,calendar_pattern,valid_from,starts_local,ends_local)
                VALUES (:rule,:site,:person,'TEST ONLY full shift',CAST(:pattern AS jsonb),:day,:start,:end)"""),
                dict(rule=uuid4(), site=ids["site"], person=person, day=day, start=time(8), end=time(8),
                     pattern=json.dumps(dict(frequency="dates", anchor_date=str(day), dates=[str(day)]))))
            conn.execute(text("""INSERT INTO users(user_id,full_name,email,password_hash)
                SELECT :person,'TEST ONLY read-only director',:email,password_hash FROM users WHERE user_id=:actor"""),
                dict(person=director, email=director_email, actor=ids["user"]))
            conn.execute(text("INSERT INTO site_memberships(site_id,user_id,role) VALUES (:site,:person,'director')"),
                         dict(site=ids["site"], person=director))
        policy = dict(format_version=2, capacity_status="confirmed", capacity_confirmed=True,
                      capacity_ref="TEST ONLY explicit 22h fund; no universal default",
                      shift_budget=dict(format_version=1, accounted_minutes=1320, planned_minutes=880,
                                        booking_charge_rule="all_known_intervals"),
                      access_status="confirmed", access_mode="unrestricted", access_ref="TEST ONLY unrestricted access")
        request = dict(kind="portfolio", requirements=dict(
            starts_on=str(day), ends_on=str(until), include_regulations=True, binding_ids=[rule.json()["binding_id"]]),
            policy=policy)
        def create(data, title):
            preview = chief.post("/api/v1/maintenance/portfolio-plans/preview", json=data)
            preview.raise_for_status()
            assert preview.json()["can_save"] and preview.json()["total_occurrences"] == 1
            result = chief.post("/api/v1/maintenance/portfolio-plans", json=dict(
                input=data, preview_sha256=preview.json()["input_sha256"], idempotency_key=str(uuid4()),
                title=title, reason="TEST ONLY read/preservation fixture"))
            result.raise_for_status()
            return result.json(), preview.json()["items"][0]["occurrence_id"]
        record, root = create(request, "TEST ONLY whole-shift version")
        segments = chief.get(f"/api/v1/maintenance/draft-plans/{record['draft_id']}/occurrences/{root}/segments")
        segments.raise_for_status()
        placement = chief.post(f"/api/v1/maintenance/draft-plans/{record['draft_id']}/placements", json=dict(
            expected_revision=1, segment_id=segments.json()["items"][0]["segment_id"],
            start_local=f"{day}T08:00", end_local=f"{day}T22:00", worker_ids=[person], locked=True,
            reason="TEST ONLY 840 minutes reserved"))
        placement.raise_for_status()
        assert placement.json()["revision"] == 2
        unknown, _ = create(request | dict(policy=policy | dict(capacity_status="provisional", capacity_confirmed=False)),
                            "TEST ONLY unconfirmed whole-shift version")
        load = chief.post(f"/api/v1/maintenance/draft-plans/{record['draft_id']}/load-preview")
        load.raise_for_status()
        summary = load.json()["shift_budget_summary"]
        assert (summary["shift_count"], summary["available_budget_seconds"],
                summary["assigned_seconds"], summary["remaining_budget_seconds"], summary["excess_seconds"]) == (
                    1, "52800", "50400", "2400", "0")
    fixture = dict(siteId=str(ids["site"]), chiefEmail=chief_email, directorEmail=director_email,
                   draftId=record["draft_id"], unknownDraftId=unknown["draft_id"],
                   year=year, firstDay=str(day), secondDay=str(until))
    fixture["baseline"] = snapshot_shift_budget(engine, fixture["siteId"])
    assert len(fixture["baseline"]["planning_draft_versions"]) == 3
    assert not fixture["baseline"]["work_orders"] and not fixture["baseline"]["schedule_entries"]
    return fixture


def check_shift_budget(engine, fixture):
    after = snapshot_shift_budget(engine, fixture["siteId"])
    same = after == fixture["baseline"]
    if not same:
        changed = [table for table in TABLES if after[table] != fixture["baseline"][table]]
        raise AssertionError("Read-only shift scenario changed tables: " + ", ".join(changed))
    return dict(unchanged=True, tables=len(TABLES), versions=3, calendar_entries=0, work_orders=0,
                before=fixture["baseline"], after=after)
