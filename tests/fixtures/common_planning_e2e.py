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
                      valid_from=date(year, 2, 10).isoformat(), allowed_lead_days=5,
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


def read_common_planning_outcome(engine, site_id: str, *, published: bool = False):
    with engine.connect() as conn:
        outcome = dict(conn.execute(text("""
            SELECT
              (SELECT count(DISTINCT draft_id) FROM planning_draft_versions WHERE site_id=:site) AS drafts,
              (SELECT count(*) FROM planning_draft_versions WHERE site_id=:site) AS versions,
              (SELECT count(*) FROM schedule_plans WHERE site_id=:site) AS schedules,
              (SELECT count(*) FROM schedule_entries WHERE site_id=:site) AS calendar_entries,
              (SELECT count(*) FROM work_orders WHERE site_id=:site) AS work_orders,
              (SELECT count(*) FROM work_assignments WHERE site_id=:site) AS assignments,
              (SELECT count(*) FROM draft_publication_proposals WHERE site_id=:site) AS publication_proposals,
              (SELECT count(*) FROM draft_publications WHERE site_id=:site) AS publication_receipts,
              (SELECT count(*) FROM published_catalog_obligations WHERE site_id=:site) AS published_obligations,
              (SELECT count(*) FROM published_catalog_tasks WHERE site_id=:site) AS published_tasks,
              (SELECT count(*) FROM audit_events WHERE site_id=:site AND entity_type='draft_publications' AND action='publish') AS publication_events
        """), dict(site=site_id)).mappings().one())
        if published:
            exact = conn.scalar(text("""
                SELECT count(*) FROM draft_publications p
                JOIN draft_publication_proposals q USING(site_id,proposal_id)
                JOIN planning_draft_versions d ON d.site_id=p.site_id AND d.draft_id=p.draft_id AND d.revision=p.revision
                JOIN published_catalog_tasks t ON t.site_id=p.site_id AND t.publication_id=p.publication_id
                JOIN work_orders w ON w.site_id=t.site_id AND w.work_order_id=t.work_order_id
                JOIN schedule_entries s ON s.site_id=w.site_id AND s.schedule_entry_id=w.schedule_entry_id
                WHERE p.site_id=:site AND q.state='published' AND q.publication_id=p.publication_id
                  AND p.revision=2 AND t.occurrence_id=s.source_occurrence_id
                  AND s.regulatory_deadline_on=s.source_date
                  AND w.regulatory_deadline_at=s.regulatory_deadline_at AND w.status='assigned'
                  AND jsonb_array_length(d.source_snapshot->'workbook_evidence')=2
                  AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements(d.source_snapshot->'workbook_evidence') e
                                  WHERE e->>'requirement_id' IS DISTINCT FROM t.occurrence_id::text)
            """), dict(site=site_id))
            outcome["matched_publication"] = exact
    expected = dict.fromkeys(outcome, 0)
    expected.update(drafts=outcome["drafts"], versions=outcome["versions"])
    if published:
        expected = dict.fromkeys(outcome, 1)
        expected.update(versions=2, assignments=2)
    if outcome != expected:
        raise RuntimeError(f"Unexpected common planning outcome: {outcome}; expected {expected}")
    return outcome
