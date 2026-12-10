"""Stored synthetic revisions for the browser-only annual reconciliation flow."""
from datetime import date, datetime, time, timedelta
from hashlib import sha256
from zoneinfo import ZoneInfo

from sqlalchemy import text

from tests.backend.test_catalog_decisions import decision, write
from tests.backend.test_draft_plans import BASE, prepare, save, worker
from tests.backend.test_management import config, equipment as create_equipment
from tests.backend.test_portfolio_plans import request_for, save_portfolio
from tests.backend.test_runtime_integration import PREFIX
from tests.fixtures.browser_site import browser_site


def snapshot_monthly_check(engine, site, *, without_assembly=False):
    tables = ("schedule_plans", "schedule_entries", "work_orders", "work_assignments",
              "draft_publications", "draft_publication_proposals", "planning_draft_versions",
              "draft_optimization_runs", "audit_events")
    with engine.connect() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        result = {}
        for table in tables:
            extra = ""
            if without_assembly and table == "planning_draft_versions":
                extra = " AND NOT (source_snapshot ? 'monthly_assembly')"
            if without_assembly and table == "audit_events":
                extra = " AND action <> 'monthly_assembly'"
            rows = conn.scalars(text(f"SELECT to_jsonb(t)::text FROM {table} t WHERE site_id=:site{extra} ORDER BY 1"),
                                dict(site=site)).all()
            result[table] = dict(count=len(rows), sha256=sha256("\n".join(rows).encode()).hexdigest())
    return result


def check_browser_assemblies(engine, fixture):
    with engine.connect() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        rows = conn.execute(text("""
            SELECT d.title,d.revision,d.parent_revision,d.occurrences,
                   d.source_snapshot->'monthly_assembly' AS manifest,
                   d.segments,d.validation_snapshot->>'status' AS status,
                   (SELECT count(*) FROM audit_events a WHERE a.site_id=d.site_id
                       AND a.entity_id=d.version_id AND a.action='monthly_assembly') AS audit_count
            FROM planning_draft_versions d WHERE d.site_id=:site AND d.source_snapshot ? 'monthly_assembly'
            ORDER BY d.title
        """), dict(site=fixture["siteId"])).mappings().all()
        originals = conn.execute(text("""
            SELECT draft_id,occurrences,segments FROM planning_draft_versions WHERE site_id=:site AND
                ((draft_id=:annual AND revision=1) OR (draft_id IN (:january,:february) AND revision=3))
        """), {**fixture, "site": fixture["siteId"]}).mappings().all()
        audit_total = conn.scalar(text("SELECT count(*) FROM audit_events WHERE site_id=:site AND action='monthly_assembly'"),
                                  dict(site=fixture["siteId"]))
    expected_roots = next(row["occurrences"] for row in originals if str(row["draft_id"]) == fixture["annual"])
    expected_segments = {s["segment_id"]: s for row in originals if str(row["draft_id"]) != fixture["annual"]
                         for s in row["segments"]}
    assert len(expected_roots) == len(expected_segments) == 3
    assert [row["title"] for row in rows] == ["TEST ONLY browser assembly 1440", "TEST ONLY browser assembly 390"]
    assert audit_total == len(rows)
    for row in rows:
        assert (row["revision"], row["parent_revision"], row["status"], row["audit_count"]) == (1, None, "valid", 1)
        assert row["occurrences"] == expected_roots
        assert {s["segment_id"]: s for s in row["segments"]} == expected_segments
        assert [(m["draft_id"], m["revision"]) for m in row["manifest"]["months"]] == [
            (fixture["january"], 3), (fixture["february"], 3)]
    return dict(assemblies=len(rows), occurrences_per_assembly=len(expected_roots), audits=audit_total)


def prepare_monthly_check(engine, base_url, password, *, source_months=False):
    tz = ZoneInfo("Asia/Yekaterinburg")
    year = datetime.now(tz).year + 1
    jan, feb = date(year, 1, 31), date(year, 2, 1)
    year_start, year_end = f"{year}-01-01", f"{year}-12-31"
    with browser_site(engine, base_url, password, label="QA monthly reconciliation") as (managed, email):
        admin, equipment, catalog, composition_row, _, request = prepare(managed)
        chief, asset = admin.chief, equipment["equipment_id"]
        binding = chief.post(f"{PREFIX}/equipment/{asset}/service-configurations", json=config(
            feb, code="TEST-MONTH-CHECK", crew_size=1, norm_value="1.000", duration_minutes=60,
        )).raise_for_status().json()["binding_id"]
        other = create_equipment(admin, dict(managed[4], marker=managed[4]["marker"]+"-sentinel"))
        sentinel_binding = chief.post(f"{PREFIX}/equipment/{other['equipment_id']}/service-configurations", json=config(
            feb, code="TEST-SENTINEL", crew_size=1, norm_value="1.000", duration_minutes=60,
        )).raise_for_status().json()["binding_id"]
        row = chief.get(f"{PREFIX}/catalog-imports/{catalog}/operations?q=0161").raise_for_status().json()["items"][0]["row"]
        rule = decision([asset], interpretation="FIXED_EXECUTION", frequency_kind="daily_events",
            frequency_interval=2, mark_slots="day_night", crew_size=1, norm_value="1.50",
            qualifications_confirmed=True, qualification_note="TEST ONLY single technician",
            calendar_pattern=dict(frequency="day", anchor_date=str(jan), weekend_policy="none",
                excluded_dates=[str(feb+timedelta(days=i)) for i in range((date(year, 12, 31)-feb).days+1)]))
        write(chief, catalog, row, rule, confirm=True).raise_for_status()
        if source_months:
            scope_rule=decision([asset],interpretation="ALLOWED_WINDOW",frequency_kind="dates",
                frequency_interval=None,allowed_lead_days=1,norm_value="1",crew_size=1,
                qualifications_confirmed=True,qualification_note="TEST ONLY synthetic scope",
                calendar_pattern=dict(frequency="dates",anchor_date=str(jan),dates=[str(jan),str(feb)],
                                      weekend_policy="none"))
            write(chief,catalog,composition_row,scope_rule,revision=1,confirm=True).raise_for_status()
        policy = dict(request["policy"], day_start_minute=480, night_start_minute=1200)
        catalog_input = dict(request, row_numbers=[row], starts_on=year_start, ends_on=year_end,
                             expansion="confirmed_rule", policy=policy)
        annual, _, preview = save_portfolio(chief, request_for(dict(
            starts_on=year_start, ends_on=year_end, binding_ids=[binding], catalog=catalog_input,
        ), policy))
        assert preview["total_occurrences"] == 3
        january, _, jp = save(chief, dict(catalog_input, ends_on=str(jan)))
        february, _, fp = save_portfolio(chief, request_for(dict(
            starts_on=str(feb), ends_on=f"{year}-02-15", binding_ids=[binding],
        ), policy))
        person = worker(managed, "TEST ONLY reconciliation technician",
            starts_at=datetime.combine(jan, time(8), tz).isoformat(),
            ends_at=datetime.combine(feb, time(4), tz).isoformat())

        def place(draft, root, revision, start, end):
            url = f"{BASE}/{draft['draft_id']}"
            segment, = chief.get(f"{url}/occurrences/{root}/segments", params={"revision": revision}
                                 ).raise_for_status().json()["items"]
            result = chief.post(url + "/placements", json=dict(expected_revision=revision, segment_id=segment["segment_id"],
                start_local=start, end_local=end, worker_ids=[person], reason="TEST ONLY stored reconciliation")
            ).raise_for_status().json()
            assert result["revision"] == revision+1

        slots = {root["source_slot"]:root["occurrence_id"] for root in jp["items"]}
        place(january, slots["day"], 1, f"{jan}T08:00", f"{jan}T09:30")
        place(january, slots["night"], 2, f"{jan}T23:30", f"{feb}T01:00")
        place(february, fp["items"][0]["occurrence_id"], 1, f"{feb}T00:00", f"{feb}T01:00")
        place(february, fp["items"][0]["occurrence_id"], 2, f"{feb}T01:00", f"{feb}T02:00")
        # A nonempty baseline distinguishes absence of changes from absence of records.
        with engine.begin() as conn:
            ids = dict(managed[4], year=year, day=feb, binding=sentinel_binding,
                       start=datetime.combine(feb, time(9), tz),
                       deadline=datetime.combine(feb, time(18), tz))
            plan = conn.scalar(text("""
                INSERT INTO schedule_plans(site_id,period_year,period_month,status,created_by,approved_by,approved_at)
                VALUES (:site,:year,2,'approved',:chief,:chief,now()) RETURNING schedule_plan_id
            """), ids)
            entry = conn.scalar(text("""
                INSERT INTO schedule_entries(site_id,system_id,schedule_plan_id,maintenance_rule_id,binding_id,
                    source_date,planned_date,planned_at,regulatory_deadline_on,regulatory_deadline_at)
                SELECT :site,:system,:plan,maintenance_rule_id,binding_id,:day,:day,:start,:day,:deadline
                FROM rule_equipment WHERE site_id=:site AND binding_id=:binding RETURNING schedule_entry_id
            """), dict(ids, plan=plan))
            sentinel_order = conn.scalar(text("""
                INSERT INTO work_orders(site_id,system_id,maintenance_rule_id,schedule_entry_id,origin,
                    required_people_snapshot,norm_hours_snapshot,planned_start_at,regulatory_deadline_at,created_by)
                SELECT :site,:system,maintenance_rule_id,schedule_entry_id,'scheduled',1,1,:start,:deadline,:chief
                FROM schedule_entries WHERE site_id=:site AND schedule_entry_id=:entry RETURNING work_order_id
            """), dict(ids, entry=entry))
        assert sentinel_order is not None
    site = str(managed[4]["site"])
    return dict(baseUrl=base_url, chiefEmail=email, siteId=site, year=year, annual=annual["draft_id"],
                january=january["draft_id"], february=february["draft_id"], catalog=catalog,
                sentinelOrder=str(sentinel_order), baseline=snapshot_monthly_check(engine, site))
