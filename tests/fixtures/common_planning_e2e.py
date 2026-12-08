"""Prepare the two-source planning scenario through the isolated service API."""
from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import text

from tests.backend.test_draft_plans import prepare, worker
from tests.backend.test_management import config, equipment
from tests.backend.test_runtime_integration import PREFIX
from tests.fixtures.browser_site import browser_site


def prepare_common_planning(engine, base_url: str, password: str):
    year = datetime.now(ZoneInfo("Asia/Yekaterinburg")).year + 1
    rule_day = date(year, 2, 15)
    with browser_site(engine, base_url, password, label="QA common planning") as (managed, chief_email):
        admin, _, catalog, _, _, _ = prepare(managed, calendar_year=year)
        ids = managed[4]
        asset = equipment(admin, dict(ids, marker=ids["marker"] + "-rules"))
        rule = config(rule_day, code="TEST-REG-01", title="TEST approved pump inspection",
                      methodology_ref="TEST-REG-PUMP")
        response = admin.chief.post(f"{PREFIX}/equipment/{asset['equipment_id']}/service-configurations", json=rule)
        response.raise_for_status()
        worker_ids = [
            worker(managed, f"TEST ONLY common planning worker {number}",
                   starts_at=f"{year}-01-01T00:00:00+05:00", ends_at=f"{year}-01-11T00:00:00+05:00")
            for number in (1, 2)
        ]
        with engine.begin() as conn:
            source_ref = conn.execute(text("""
                SELECT r.source_ref
                FROM rule_equipment b JOIN maintenance_rules r USING (site_id,maintenance_rule_id)
                WHERE b.site_id=:site AND b.binding_id=:binding
            """), dict(site=ids["site"], binding=response.json()["binding_id"])).scalar_one()
            conn.execute(text("""
                INSERT INTO availability_slots(site_id,user_id,starts_at,ends_at,status)
                VALUES (:site,:worker,:start,:end,'available')
            """), [dict(site=ids["site"], worker=identity,
                        start=f"{rule_day}T08:00:00+05:00", end=f"{rule_day}T17:00:00+05:00")
                   for identity in worker_ids])

    return dict(baseUrl=base_url, chiefEmail=chief_email, siteId=str(ids["site"]), catalog=catalog, filename="anonymous.xlsx",
                year=year, ruleDay=rule_day.isoformat(), sourceRef=source_ref)


def read_common_planning_outcome(engine, site_id: str):
    with engine.connect() as conn:
        outcome = dict(conn.execute(text("""
            SELECT
              (SELECT count(DISTINCT draft_id) FROM planning_draft_versions WHERE site_id=:site) AS drafts,
              (SELECT count(*) FROM planning_draft_versions WHERE site_id=:site) AS versions,
              (SELECT count(*) FROM schedule_plans WHERE site_id=:site) AS schedules,
              (SELECT count(*) FROM schedule_entries WHERE site_id=:site) AS calendar_entries,
              (SELECT count(*) FROM work_orders WHERE site_id=:site) AS work_orders,
              (SELECT count(*) FROM work_assignments WHERE site_id=:site) AS assignments,
              (SELECT count(*) FROM draft_publication_proposals WHERE site_id=:site) AS publication_proposals
        """), dict(site=site_id)).mappings().one())
    if any(outcome[key] for key in ("schedules", "calendar_entries", "work_orders", "assignments", "publication_proposals")):
        raise RuntimeError(f"Common planning review wrote to the live-schedule tables: {outcome}")
    return outcome
