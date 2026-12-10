"""Use real API and solver for a disposable regulation-only annual assembly."""
from calendar import isleap, monthrange
from datetime import date, datetime, time, timedelta
from hashlib import sha256
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import text

from tests.backend.test_draft_plans import BASE, worker
from tests.backend.test_management import config
from tests.backend.test_monthly_optimization import _apply, _live_snapshot, _run_month
from tests.backend.test_portfolio_plans import PATH, POLICY, request_for, save_portfolio
from tests.backend.test_runtime_integration import PREFIX
from tests.fixtures.browser_site import browser_site


def draft_fingerprint(engine, site):
    with engine.connect() as conn:
        rows=conn.scalars(text("""SELECT to_jsonb(d)::text FROM planning_draft_versions d
            WHERE site_id=:site ORDER BY version_id"""),dict(site=site)).all()
    return sha256("\n".join(rows).encode()).hexdigest()


def prepare_annual_release(engine, url, password):
    tz = ZoneInfo("Asia/Yekaterinburg")
    year = datetime.now(tz).year+1
    if isleap(year):
        year += 1
    first, last = date(year,1,1), date(year,12,31)
    with browser_site(engine,url,password,label="QA annual regulation release") as (managed,email):
        _,_,admin,_,ids=managed
        site,chief=ids["site"],admin.chief
        asset=admin.post(PREFIX+"/equipment",json=dict(system_id=str(ids["system"]),
            equipment_type_id=str(ids["type"]),asset_code="QA-ANNUAL",name="QA annual pump",
            data_origin="synthetic_demo")).raise_for_status().json()["equipment_id"]
        binding=chief.post(f"{PREFIX}/equipment/{asset}/service-configurations",json=config(first,
            code="QA-ANNUAL-730",title="Годовая проверка насоса",crew_size=1,norm_value="1.000",
            executions_per_day=2,pattern=dict(frequency="day",anchor_date=str(first),interval=1,weekend_policy="none")
            )).raise_for_status().json()["binding_id"]
        def shift(day):
            return dict(site=site,start=datetime.combine(day,time(8),tz),end=datetime.combine(day,time(10),tz))
        initial=shift(first)
        person=worker(managed,"QA annual technician",starts_at=initial["start"].isoformat(),ends_at=initial["end"].isoformat())
        with engine.begin() as conn:
            conn.execute(text("""INSERT INTO availability_slots(site_id,user_id,starts_at,ends_at,status)
                VALUES (:site,:worker,:start,:end,'available')"""),
                [dict(shift(first+timedelta(days=i)),worker=person) for i in range(1,365)])
        policy=POLICY | dict(capacity_hours_per_24h="24",capacity_confirmed=True,capacity_status="confirmed",
            capacity_ref="TEST ONLY approved synthetic capacity",access_status="confirmed",
            access_mode="unrestricted",access_ref="TEST ONLY approved synthetic access")
        def save(start,end):
            return save_portfolio(chief,request_for(dict(starts_on=str(start),ends_on=str(end),binding_ids=[binding]),policy))[0]
        annual=save(first,last)
        refs=[]
        for month in range(1,13):
            draft=save(date(year,month,1),date(year,month,monthrange(year,month)[1]))
            _,run=_run_month(chief,draft["draft_id"])
            _apply(chief,run)
            refs.append(dict(draft_id=draft["draft_id"],revision=2))
        assembly=chief.post(f"{PATH}/{annual['draft_id']}/monthly-assembly",json=dict(
            annual_revision=1,months=refs,idempotency_key=str(uuid4()),title="Учебный годовой черновик",
            reason="TEST ONLY exact synthetic monthly revisions")).raise_for_status().json()
        assert assembly["occurrence_count"]==assembly["segment_count"]==730
        refused=chief.post(f"{BASE}/{assembly['draft_id']}/publication-proposals",json=dict(
            kind="portfolio",expected_revision=1,idempotency_key=str(uuid4()),reason="TEST ONLY no grant",
            scope_note="TEST ONLY negative control",regulations=[dict(binding_id=binding,safety_notes="TEST ONLY")]))
        assert refused.status_code==409 and "MONTHLY_ASSEMBLY_DRAFT_ONLY" in refused.text
        assert all(not rows for rows in _live_snapshot(engine,site).values())
        return dict(siteId=str(site),assembly=assembly["draft_id"],year=year,chiefEmail=email,
            drafts_sha256=draft_fingerprint(engine,site))


def check_browser_release(engine, fixture):
    site,assembly=fixture["siteId"],fixture["assembly"]
    with engine.connect() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        row=conn.execute(text("""SELECT p.publication_id,p.revision,q.state,q.summary
            FROM draft_publications p JOIN draft_publication_proposals q USING(site_id,proposal_id)
            WHERE p.site_id=:site AND p.draft_id=:assembly"""),dict(site=site,assembly=assembly)).mappings().one()
        tasks=conn.execute(text("""SELECT s.source_occurrence_id,s.source_date,s.execution_slot,
                   w.planned_start_at,w.planned_end_at,x.segment_ids
            FROM published_catalog_tasks x JOIN work_orders w USING(site_id,work_order_id)
            JOIN schedule_entries s USING(site_id,schedule_entry_id)
            WHERE x.site_id=:site AND x.publication_id=:pub"""),dict(site=site,pub=row["publication_id"])
        ).mappings().all()
        segments=conn.scalar(text("""SELECT segments FROM planning_draft_versions
            WHERE site_id=:site AND draft_id=:assembly AND revision=1"""),dict(site=site,assembly=assembly))
        assert conn.scalar(text("""SELECT count(*) FROM audit_events WHERE site_id=:site AND action='publish'"""),
            dict(site=site))==1
        assignments=conn.execute(text("""SELECT x.occurrence_id,a.user_id,a.start_at,a.end_at
            FROM published_catalog_tasks x JOIN work_assignments a USING(site_id,work_order_id)
            WHERE x.site_id=:site AND x.publication_id=:pub"""),dict(site=site,pub=row["publication_id"])).mappings().all()
        for table in ("schedule_entries","work_orders","work_assignments","work_order_equipment",
                      "published_catalog_tasks","published_catalog_obligations","maintenance_notifications"):
            assert conn.scalar(text(f"SELECT count(*) FROM {table} WHERE site_id=:site"),dict(site=site))==730,table
        assert conn.scalar(text("SELECT count(*) FROM schedule_plans WHERE site_id=:site"),dict(site=site))==12
    assert row["revision"]==1 and row["state"]=="published" and row["summary"]["added_tasks"]==730
    assert len(tasks)==730 and len({(task["source_date"],task["execution_slot"]) for task in tasks})==730
    assert {str(task["source_occurrence_id"]): (task["segment_ids"],task["planned_start_at"],task["planned_end_at"]) for task in tasks}=={
        s["occurrence_id"]:([s["segment_id"]],datetime.fromisoformat(s["start_at"]),datetime.fromisoformat(s["end_at"])) for s in segments}
    assert {str(a["occurrence_id"]):(str(a["user_id"]),a["start_at"],a["end_at"]) for a in assignments}=={
        s["occurrence_id"]:(s["worker_ids"][0],datetime.fromisoformat(s["start_at"]),datetime.fromisoformat(s["end_at"])) for s in segments}
    assert draft_fingerprint(engine,site)==fixture["drafts_sha256"]
    return dict(tasks=len(tasks),publication_id=str(row["publication_id"]),publish_audits=1)
