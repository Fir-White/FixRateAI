"""Only synthetic prerequisites are seeded; every workbook/plan is created by UI."""
from calendar import isleap
from collections import Counter
from datetime import date,datetime,time,timedelta
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from uuid import UUID,uuid5
from zoneinfo import ZoneInfo

from sqlalchemy import text

from tests.backend.test_draft_plans import worker
from tests.backend.test_management import config,equipment
from tests.backend.test_runtime_integration import PREFIX
from tests.fixtures.browser_site import browser_site
from tests.fixtures.mixed_year_sources import monthly_source


WORKING=("schedule_plans","schedule_entries","work_orders","work_assignments","work_order_equipment",
    "draft_publications","draft_publication_proposals","published_catalog_tasks","published_catalog_obligations",
    "maintenance_notifications","work_reports","acceptance_reviews")
SOURCES=("source_workbooks","source_workbook_versions","source_workbook_preparations","source_workbook_row_links",
    "source_workbook_norm_reviews","source_workbook_equipment","source_workbook_schedule_rows",
    "source_workbook_editor_sessions","regulation_catalog_imports","catalog_operation_decisions","workbook_catalog_sources")
NORMS=("regulation_documents","regulation_editions","maintenance_rules","rule_equipment","operation_templates",
    "checklist_templates")


def snapshot(engine,site):
    with engine.connect() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        return {table:[sha256(row.encode()).hexdigest() for row in conn.scalars(text(
            f"SELECT to_jsonb(t)::text FROM {table} t WHERE site_id=:site ORDER BY 1"),dict(site=site))]
            for table in (*WORKING,*SOURCES,*NORMS,"planning_draft_versions","draft_optimization_runs","audit_events")}


def prepare_mixed_year(engine,url,password,directory):
    directory.mkdir()
    year=date.today().year+1
    if isleap(year):year+=1
    first=date(year,1,1)
    tz=ZoneInfo("Asia/Yekaterinburg")
    with browser_site(engine,url,password,label="TEST ONLY mixed year UI") as (managed,email):
        admin,ids=managed[2],managed[4]
        asset=equipment(admin,ids)["equipment_id"]
        catalog_equipment=equipment(admin,ids | dict(marker=ids["marker"]+"-catalog"))
        catalog_asset=catalog_equipment["equipment_id"]
        binding=admin.chief.post(f"{PREFIX}/equipment/{asset}/service-configurations",json=config(first,
            code="TEST-MIXED-DAILY",title="TEST ONLY daily maintenance",crew_size=1,norm_value="1.000",
            executions_per_day=2,pattern=dict(frequency="day",anchor_date=str(first),interval=1,weekend_policy="none")
        )).raise_for_status().json()["binding_id"]
        person=worker(managed,"TEST ONLY mixed technician",
            starts_at=f"{first}T08:00:00+05:00",ends_at=f"{first}T12:00:00+05:00")
        with engine.begin() as conn:
            conn.execute(text("""INSERT INTO availability_slots(site_id,user_id,starts_at,ends_at,status)
                VALUES (:site,:worker,:start,:end,'available')"""),
                [dict(site=ids["site"],worker=person,start=datetime.combine(first+timedelta(days=i),time(8),tz),
                    end=datetime.combine(first+timedelta(days=i),time(12),tz)) for i in range(1,365)])
            rule,edition=map(str,conn.execute(text("""SELECT b.maintenance_rule_id,r.regulation_edition_id
                FROM rule_equipment b JOIN maintenance_rules r USING(site_id,maintenance_rule_id)
                WHERE b.site_id=:site AND b.binding_id=:binding"""),dict(site=ids["site"],binding=binding)).one())
    sources=[]
    for month in range(1,13):
        blob,sheet,_=monthly_source(year,month)
        path=directory/f"TEST ONLY mixed {month:02}.xlsx"
        path.write_bytes(blob)
        sources.append(dict(name=path.name,path=str(path),sheet=sheet,sha256=sha256(blob).hexdigest(),month=month))
    baseline=snapshot(engine,ids["site"])
    assert all(not baseline[table] for table in (*WORKING,*SOURCES,"planning_draft_versions","draft_optimization_runs"))
    fixture=dict(baseUrl=url,chiefEmail=email,siteId=str(ids["site"]),year=year,bindingId=binding,
        ruleId=rule,regulationId=edition,assetId=asset,catalogAssetId=catalog_asset,catalogAssetCode=catalog_equipment["asset_code"],
        catalogAssetName=catalog_equipment["name"],chiefId=str(ids["chief"]),workerId=person,sources=sources,
        baseline=baseline,beforeAssembly=str(directory/"before-assembly.json"))
    path=directory/"fixture.json"
    path.write_text(json.dumps(fixture),encoding="utf-8")
    return fixture,path


def check_mixed_year(engine,fixture):
    site,year=fixture["siteId"],fixture["year"]
    before=json.loads(Path(fixture["beforeAssembly"]).read_text(encoding="utf-8"))
    after=snapshot(engine,site)
    assert all(after[t]==fixture["baseline"][t] for t in (*WORKING,*NORMS))
    assert all(after[t]==before[t] for t in (*SOURCES,*NORMS,"draft_optimization_runs"))
    assert set(before["planning_draft_versions"])<=set(after["planning_draft_versions"])
    assert len(after["planning_draft_versions"])==len(before["planning_draft_versions"])+1
    assert set(before["audit_events"])<=set(after["audit_events"])
    assert len(after["audit_events"])==len(before["audit_events"])+1
    assert len(after["draft_optimization_runs"])==12
    with engine.connect() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        versions=conn.execute(text("""SELECT b.book_id,b.filename,v.version,v.sha256,v.content
            FROM source_workbooks b JOIN source_workbook_versions v USING(site_id,book_id)
            WHERE b.site_id=:site"""),dict(site=site)).mappings().all()
        assert len(versions)==12
        by_name={v["filename"]:v for v in versions}
        assert len(by_name)==12
        for source in fixture["sources"]:
            row=by_name[source["name"]]
            assert row["version"]==1 and row["sha256"]==source["sha256"]
            assert bytes(row["content"])==Path(source["path"]).read_bytes()
        catalog,=conn.execute(text("""SELECT import_id,source_file,source_sha256,parser_version,catalog_data
            FROM regulation_catalog_imports WHERE site_id=:site"""),dict(site=site)).mappings().all()
        assert bytes(catalog["source_file"])==Path(fixture["sources"][0]["path"]).read_bytes()
        assert catalog["source_sha256"]==fixture["sources"][0]["sha256"]
        provenance,=conn.execute(text("""SELECT import_id,book_id,version,source_sha256,recorded_by
            FROM workbook_catalog_sources WHERE site_id=:site"""),dict(site=site)).mappings().all()
        assert provenance["import_id"]==catalog["import_id"]
        assert provenance["book_id"]==by_name[fixture["sources"][0]["name"]]["book_id"] and provenance["version"]==1
        assert provenance["source_sha256"]==fixture["sources"][0]["sha256"]
        assert str(provenance["recorded_by"])==fixture["chiefId"]
        operation,=[o for o in catalog["catalog_data"]["operations"] if o["title"]=="SYNTHETIC OPERATION 0190"]
        row_number=operation["row"]
        decision_revision=conn.scalar(text("""SELECT revision FROM catalog_operation_decisions
            WHERE site_id=:site AND import_id=:catalog AND row_number=:row AND confirmed
            ORDER BY revision DESC LIMIT 1"""),dict(site=site,catalog=catalog["import_id"],row=row_number))
        draft_rows=conn.execute(text("""SELECT draft_id,revision,starts_on,ends_on,occurrences,segments,source_snapshot
            FROM planning_draft_versions WHERE site_id=:site"""),dict(site=site)).mappings().all()
        assemblies=[d for d in draft_rows if d["source_snapshot"].get("monthly_assembly")]
        assert len(draft_rows)==26
        assembled,=assemblies
        annual_ref=assembled["source_snapshot"]["monthly_assembly"]["annual"]
        annual,=[d for d in draft_rows if str(d["draft_id"])==annual_ref["draft_id"] and d["revision"]==1]
        runs=conn.execute(text("""SELECT state,base_revision,applied_revision,applied_kind,result,input_snapshot
            FROM draft_optimization_runs WHERE site_id=:site"""),dict(site=site)).mappings().all()
        assert len(runs)==12 and all(r["state"]=="succeeded" and r["base_revision"]==1 and
            r["applied_revision"]==2 and r["applied_kind"]=="optimized" and
            r["result"]["optimized"]["coverage_status"]=="FEASIBLE" for r in runs)
        assert all("workbook_evidence" not in r["input_snapshot"]["source_snapshot"] and
            "workbook_evidence" not in r["input_snapshot"]["source_snapshot"]["input"] for r in runs)
        assert conn.scalar(text("""SELECT count(*) FROM source_workbook_row_links WHERE site_id=:site"""),dict(site=site))==12
        assert conn.scalar(text("""SELECT count(*) FROM audit_events WHERE site_id=:site AND action='monthly_assembly'"""),
            dict(site=site))==1
    namespace=UUID("e12253b2-143e-5a55-a4c4-875fdb3a7a3f")
    norm_ids={(date(year,1,1)+timedelta(days=i),slot):str(uuid5(namespace,
        f"{fixture['bindingId']}:{fixture['ruleId']}:{date(year,1,1)+timedelta(days=i)}"+("" if slot==1 else ":slot:2")))
        for i in range(365) for slot in (1,2)}
    catalog_ids={str(uuid5(catalog["import_id"],
        f"{row_number}:{day}:whole_day:ALLOWED_WINDOW:{fixture['catalogAssetId']}")):day
        for day in (date(year,1,31),date(year,2,1))}
    expected=set(norm_ids.values()) | set(catalog_ids)
    assert Counter(root["occurrence_id"] for root in annual["occurrences"])==Counter(expected)
    root_index={root["occurrence_id"]:root for root in annual["occurrences"]}
    for (day,slot),identity in norm_ids.items():
        root=root_index[identity]
        assert (root["source_date"],root["execution_slot"],root["earliest_date"],root["latest_date"])==(
            str(day),slot,str(day),str(day))
        assert root["equipment_ids"]==[fixture["assetId"]] and root["crew_size"]==1
        assert (root["binding_id"],root["rule_id"],root["regulation_id"])==(
            fixture["bindingId"],fixture["ruleId"],fixture["regulationId"])
        assert Decimal(root["total_person_hours"])==1
        assert root["allowed_intervals"]==[dict(start_at=f"{day}T00:00:00+05:00",
            end_at=f"{day+timedelta(days=1)}T00:00:00+05:00")]
    for identity,day in catalog_ids.items():
        root=root_index[identity]
        assert root["source_date"]==str(day)
        assert (root["import_id"],root["source_row"],root["decision_revision"],root["source_sha256"],root["parser_version"])==(
            str(catalog["import_id"]),row_number,decision_revision,catalog["source_sha256"],catalog["parser_version"])
        assert root["equipment_ids"]==[fixture["catalogAssetId"]] and root["crew_size"]==1
        assert Decimal(root["total_person_hours"])==1
        assert (root["earliest_date"],root["latest_date"])==(str(day-timedelta(days=1)),str(day))
        assert root["allowed_intervals"]==[dict(start_at=f"{day-timedelta(days=1)}T00:00:00+05:00",
            end_at=f"{day+timedelta(days=1)}T00:00:00+05:00")]
    assert assembled["occurrences"]==annual["occurrences"]
    facts=annual["source_snapshot"]["workbook_evidence"]
    assert assembled["source_snapshot"]["workbook_evidence"]==facts and len(facts)==13
    expected_facts={}
    for source in fixture["sources"]:
        book=by_name[source["name"]]
        month=source["month"]
        for col,observed in ([("F",9),("G",11)] if month==1 else [("F",10)]):
            expected_facts[str(book["book_id"]),source["sheet"],f"{col}3"]=dict(
                source_sha256=source["sha256"],version=1,link_revision=1,raw=" ТО2 ",
                anchor_address="B3",period_address=f"{col}2",observed_on=f"{year}-{month:02}-{observed:02}",
                requirement_id=norm_ids[date(year,month,10),2],normative_execution_slot=2,
                normative_source_date=f"{year}-{month:02}-10",normative_due_date=f"{year}-{month:02}-10",
                confirmed_by=fixture["chiefId"],placement=None,deadline_on=None)
    assert {(f["book_id"],f["sheet"],f["address"]):{
        key:f[key] for key in expected_facts[f["book_id"],f["sheet"],f["address"]]} for f in facts}==expected_facts
    monthly=assembled["source_snapshot"]["monthly_assembly"]["months"]
    assert len(monthly)==12
    segments=[]
    counts=[]
    for ref in monthly:
        saved,=[d for d in draft_rows if str(d["draft_id"])==ref["draft_id"] and d["revision"]==ref["revision"]]
        assert saved["revision"]==2
        original,=[d for d in draft_rows if d["draft_id"]==saved["draft_id"] and d["revision"]==1]
        month_books={str(by_name[source["name"]]["book_id"]) for source in fixture["sources"]
            if source["month"]==saved["starts_on"].month}
        expected_month=[fact for fact in facts if fact["book_id"] in month_books]
        assert saved["source_snapshot"]["workbook_evidence"]==original["source_snapshot"]["workbook_evidence"]==expected_month
        assert saved["source_snapshot"]["input"]["workbook_evidence"]==original["source_snapshot"]["input"]["workbook_evidence"]
        ids={r["occurrence_id"] for r in annual["occurrences"]
            if str(saved["starts_on"])<=r["source_date"]<=str(saved["ends_on"])}
        assert {r["occurrence_id"]:r for r in saved["occurrences"]}=={identity:root_index[identity] for identity in ids}
        assert Counter(s["occurrence_id"] for s in saved["segments"])==Counter(ids)
        counts.append(len(ids));segments.extend(saved["segments"])
    assert counts==[63,57,62,60,62,60,62,62,60,62,60,62]
    assert segments==assembled["segments"] and len(segments)==732
    assert sum(Decimal(s["person_hours"]) for s in segments)==732
    assert all(s["worker_ids"]==[fixture["workerId"]] for s in segments)
    intervals=sorted((datetime.fromisoformat(s["start_at"]),datetime.fromisoformat(s["end_at"])) for s in segments)
    assert all(b-a==timedelta(hours=1) for a,b in intervals)
    assert all(a[1]<=b[0] for a,b in zip(intervals,intervals[1:]))
    norm_days={identity:day for (day,_),identity in norm_ids.items()}
    daily=Counter()
    tz=ZoneInfo("Asia/Yekaterinburg")
    for segment in segments:
        start,end=(datetime.fromisoformat(segment[key]).astimezone(tz) for key in ("start_at","end_at"))
        assert start.date()==end.date() and time(8)<=start.time()<end.time()<=time(12)
        root=root_index[segment["occurrence_id"]]
        assert segment["equipment_ids"]==root["equipment_ids"] and Decimal(segment["person_hours"])==1
        if segment["occurrence_id"] in norm_days:
            assert start.date()==norm_days[segment["occurrence_id"]]
        else:
            assert date.fromisoformat(root["earliest_date"])<=start.date()<=date.fromisoformat(root["latest_date"])
        daily[start.date()]+=1
    assert len(daily)==365 and all(count<=3 for count in daily.values())
    return dict(books=12,versions=12,catalogs=1,facts=13,roots=732,segments=732,solver_runs=12,
        assembly_audits=1,calendar_unchanged=True,originals_verified=True,old_revisions_unchanged=True)


if __name__=="__main__":
    import os
    import sys
    from sqlalchemy.engine import make_url
    from app.db.session import make_engine

    url=os.environ["FIXRATE_MIXED_YEAR_TEST_DB"]
    parsed=make_url(url)
    assert parsed.host=="127.0.0.1" and parsed.database=="fixrate_test_browser"
    data=json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    engine=make_engine(url)
    try:
        print(json.dumps(snapshot(engine,data["siteId"])))
    finally:
        engine.dispose()
