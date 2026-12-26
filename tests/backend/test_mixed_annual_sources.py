"""Independent 732-root / 12-book oracle. No permission to release mixed work."""
from calendar import isleap,monthrange
from collections import Counter,defaultdict
import json
from datetime import date,datetime,time,timedelta
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
from types import SimpleNamespace
from uuid import UUID,uuid4,uuid5
from xml.etree import ElementTree as ET
from zipfile import ZipFile
from zoneinfo import ZoneInfo

from sqlalchemy import text
from fastapi import HTTPException
import pytest

from tests.backend.test_catalog_decisions import decision,write
from tests.backend.test_draft_plans import BASE,worker
from tests.backend.test_management import config,equipment,managed
from tests.backend.test_monthly_draft_check import _db_state
from tests.backend.test_monthly_optimization import _apply,_live_snapshot,_run_month,_snapshot,monthly_solver
from tests.backend.test_portfolio_plans import PATH,POLICY,request_for,save_portfolio
from tests.backend.test_runtime_integration import PREFIX,runtime
from tests.backend.test_workbook_preparation import open_schedule
from tests.backend.test_workbooks import workbook_site
from tests.fixtures.mixed_year_sources import monthly_source


@pytest.mark.parametrize(("root_slot","fact_slot","valid"),[
    (None,None,True),(1,1,True),(2,2,True),(None,1,False),(1,None,False),(2,1,False),(2,None,False),
])
def test_frozen_evidence_slot_matches_exact_root_including_legacy(root_slot,fact_slot,valid):
    from app.integration.monthly_draft_assembly import _evidence

    identity=uuid4()
    claim=dict(book_id=str(uuid4()),version=1,source_sha256="0"*64,sheet="TEST ONLY",address="F3",
        link_revision=1,requirement_id=str(identity),reason="TEST ONLY exact slot")
    fact=claim | dict(book_name="TEST ONLY.xlsx",anchor_address="B3",confirmed_by=str(uuid4()),
        normative_title="TEST ONLY",normative_source_date="2027-01-10",normative_due_date="2027-01-10",
        normative_execution_slot=fact_slot,raw="ТО2",cell_type="inlineStr",element="calendar_mark",
        observed_on="2027-01-09",period_address="F2",deadline_on=None,placement=None)
    root=SimpleNamespace(occurrence_id=identity,source_kind="regulation",source_date=date(2027,1,10),
        execution_slot=root_slot)
    if valid:
        assert list(_evidence([claim],[fact],[root]).values())==[fact]
    else:
        with pytest.raises(HTTPException) as refused:
            _evidence([claim],[fact],[root])
        assert refused.value.status_code==422


@pytest.mark.parametrize("surface",["catalog_root","catalog_input","catalog_facts","evidence_claims","evidence_facts"])
def test_synthetic_origin_does_not_authorize_mixed_source_guard(surface):
    from app.integration.synthetic_annual_release import verify_annual_release

    identity,asset=uuid4(),uuid4()
    root=SimpleNamespace(occurrence_id=identity,source_kind="regulation",import_id=None,
        source_row=None,decision_revision=None,source_cells=[],included_rows=[])
    segment=SimpleNamespace(occurrence_id=identity)
    snapshot=dict(input=dict(requirements=dict(catalog=None)),
        source=dict(equipment={str(asset):dict(properties=dict(data_origin="synthetic_demo"))},
            facts=dict(bindings=[dict(rule=dict(data_origin="synthetic_demo"))])))
    if surface=="catalog_root":root.source_kind="catalog"
    elif surface=="catalog_input":snapshot["input"]["requirements"]["catalog"]={"import_id":str(uuid4())}
    elif surface=="catalog_facts":snapshot["source"]["facts"]["catalog"]={}
    elif surface=="evidence_claims":snapshot["input"]["workbook_evidence"]=[{"requirement_id":str(identity)}]
    else:snapshot["workbook_evidence"]=[{"requirement_id":str(identity)}]
    draft=dict(revision=1,import_id=None,starts_on=date(2027,1,1),ends_on=date(2027,12,31),
        source_snapshot=snapshot)
    # All origin tags are synthetic. Each surface must fail its own guard,
    # before any scoped source reader (v=None) or common provenance check.
    with pytest.raises(HTTPException) as refused:
        verify_annual_release(None,draft,[root],[segment],2027)
    assert refused.value.status_code==409 and "MONTHLY_ASSEMBLY_DRAFT_ONLY" in refused.value.detail


def test_twelve_source_fixtures_have_literal_marks_and_independent_ooxml_controls():
    ns={"m":"http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    for month in range(1,13):
        blob,title,observed=monthly_source(2027,month)
        assert observed==([date(2027,1,9),date(2027,1,11)] if month==1 else [date(2027,month,10)])
        with ZipFile(BytesIO(blob)) as archive:
            workbook=ET.fromstring(archive.read("xl/workbook.xml"))
            names=[node.attrib["name"] for node in workbook.findall("m:sheets/m:sheet",ns)]
            assert names==(["Лист1","Лист2"] if month==1 else [])+[title,"Контроль"]
            marks=ET.fromstring(archive.read(f"xl/worksheets/sheet{names.index(title)+1}.xml"))
            cells={cell.attrib["r"]:cell for cell in marks.findall(".//m:c",ns)}
            for index,day in enumerate(observed):
                col=chr(70+index)
                assert "".join(cells[f"{col}2"].itertext())==day.isoformat()
                assert "".join(cells[f"{col}3"].itertext())==" ТО2 "
                assert cells[f"{col}3"].find("m:f",ns) is None
            control=ET.fromstring(archive.read(f"xl/worksheets/sheet{names.index('Контроль')+1}.xml"))
            formula=control.find(".//m:c[@r='A1']",ns)
            assert formula.attrib["s"]=="1"
            assert formula.find("m:f",ns).text=="1+1" and formula.find("m:v",ns).text=="2"
            assert control.find("m:mergeCells/m:mergeCell",ns).attrib["ref"]=="C3:D3"
            styles=ET.fromstring(archive.read("xl/styles.xml"))
            assert styles.find("m:fonts",ns).attrib["count"]=="2"
            assert styles.find("m:fonts",ns)[1].find("m:b",ns) is not None


def test_twelve_xlsx_and_solver_batches_assemble_732_exact_roots(workbook_site,monthly_solver,monkeypatch):
    engine,app,admin,_,ids=workbook_site
    chief,site=admin.chief,ids["site"]
    year=date.today().year+1
    if isleap(year):year+=1
    first,last=date(year,1,1),date(year,12,31)
    tz=ZoneInfo("Asia/Yekaterinburg")
    asset=equipment(admin,ids)["equipment_id"]
    catalog_asset=equipment(admin,ids | dict(marker=ids["marker"]+"-catalog"))["equipment_id"]
    binding=chief.post(f"{PREFIX}/equipment/{asset}/service-configurations",json=config(first,
        crew_size=1,norm_value="1.000",executions_per_day=2,
        pattern=dict(frequency="day",anchor_date=str(first),interval=1,weekend_policy="none"))).raise_for_status().json()["binding_id"]
    with engine.connect() as conn:
        target=dict(conn.execute(text("""SELECT b.binding_id::text,b.revision AS binding_revision,b.equipment_id::text,
            b.maintenance_rule_id::text,r.operation_template_id::text,r.regulation_edition_id::text
            FROM rule_equipment b JOIN maintenance_rules r USING(site_id,maintenance_rule_id)
            WHERE b.site_id=:site AND b.binding_id=:binding"""),dict(site=site,binding=binding)).mappings().one())
    namespace=UUID("e12253b2-143e-5a55-a4c4-875fdb3a7a3f")
    norm_ids={(first+timedelta(days=i),slot):str(uuid5(namespace,
        f"{binding}:{target['maintenance_rule_id']}:{first+timedelta(days=i)}"+("" if slot==1 else ":slot:2")))
        for i in range(365) for slot in (1,2)}
    initial_live=_live_snapshot(engine,site)
    assert all(not entries for entries in initial_live.values())
    books=[];claims=[];by_month={};expected_facts={}
    for month in range(1,13):
        blob,sheet,observed=monthly_source(year,month)
        url=open_schedule(chief,blob)
        book=url.split("/")[-3]
        digest=sha256(blob).hexdigest()
        linked=chief.post(url+"/preparation/row-links",json=dict(expected_revision=0,source_sha256=digest,
            sheet=sheet,checked_on=f"{year}-{month:02}-10",reason="TEST ONLY explicit source linkage",
            request_id=str(uuid4()),manual=dict(axis="days",header_row=1,title_column="B",columns={"norm":"E"},
                period_row=2,calendar_start_column="F",calendar_end_column="G"),
            rows=[dict(row=3,header_row=1,address="B3",target=target)]))
        assert linked.status_code==200,linked.text
        selected=[dict(book_id=book,version=1,source_sha256=digest,sheet=sheet,address=f"{chr(70+i)}3",
            link_revision=1,requirement_id=norm_ids[date(year,month,10),2],
            reason="TEST ONLY exact literal observation") for i in range(len(observed))]
        for i,claim in enumerate(selected):
            expected_facts[book,1,sheet,claim["address"]]=dict(
                requirement_id=norm_ids[date(year,month,10),2],source_sha256=digest,link_revision=1,
                raw=" ТО2 ",anchor_address="B3",period_address=f"{chr(70+i)}2",
                observed_on=str(date(year,month,(9 if i==0 else 11) if month==1 else 10)),
                normative_source_date=f"{year}-{month:02}-10",normative_due_date=f"{year}-{month:02}-10",
                normative_execution_slot=2,confirmed_by=str(ids["chief"]),placement=None,deadline_on=None)
        by_month[month]=selected;claims.extend(selected);books.append((url,blob,digest))
    assert len(claims)==13 and len({(c["book_id"],c["version"]) for c in claims})==12
    imported=chief.post(books[0][0]+"/catalog").raise_for_status().json()
    catalog=imported["import_id"]
    row=chief.get(f"{PREFIX}/catalog-imports/{catalog}/operations?q=0190").json()["items"][0]["row"]
    payload=decision([catalog_asset],interpretation="ALLOWED_WINDOW",frequency_kind="dates",frequency_interval=None,
        allowed_lead_days=1,norm_value="1",crew_size=1,qualifications_confirmed=True,qualification_note="TEST ONLY",
        calendar_pattern=dict(frequency="dates",anchor_date=f"{year}-01-31",
            dates=[f"{year}-01-31",f"{year}-02-01"],weekend_policy="none"))
    assert write(chief,catalog,row,payload,confirm=True).status_code==200
    catalog_ids={day:str(uuid5(UUID(catalog),f"{row}:{day}:whole_day:ALLOWED_WINDOW:{catalog_asset}"))
        for day in (date(year,1,31),date(year,2,1))}
    expected_ids=set(norm_ids.values()) | set(catalog_ids.values())
    policy=POLICY | dict(capacity_status="confirmed",capacity_hours_per_24h="24",capacity_confirmed=True,
        capacity_ref="TEST ONLY productive window",access_status="confirmed",access_mode="unrestricted",
        access_ref="TEST ONLY unrestricted synthetic fixture")
    def request(start,end,marks):
        raw=dict(starts_on=str(start),ends_on=str(end),binding_ids=[binding])
        if start.month<=2:
            raw["catalog"]=dict(import_id=catalog,starts_on=str(start),ends_on=str(end),row_numbers=[row],
                expansion="confirmed_rule",composition_axis="source",policy=policy)
        return request_for(raw,policy) | dict(workbook_evidence=marks)
    annual,_,preview=save_portfolio(chief,request(first,last,claims))
    unmarked,_,plain=save_portfolio(chief,{key:value for key,value in request(first,last,claims).items()
        if key!="workbook_evidence"})
    assert plain["items"]==preview["items"] and plain["total_occurrences"]==732
    assert plain["total_person_hours"]==preview["total_person_hours"]
    assert _live_snapshot(engine,site)==initial_live
    assert preview["total_occurrences"]==732 and Decimal(preview["total_person_hours"])==732
    frozen=preview["workbook_evidence"]
    assert len(frozen)==13 and all(f["placement"] is None and f["deadline_on"] is None for f in frozen)
    assert all(f["normative_execution_slot"]==2 for f in frozen)
    assert {(f["book_id"],f["version"],f["sheet"],f["address"]):{
        key:f[key] for key in expected_facts[f["book_id"],f["version"],f["sheet"],f["address"]]} for f in frozen}==expected_facts
    annual_roots,_=_snapshot(engine,site,annual["draft_id"],1)
    assert _snapshot(engine,site,unmarked["draft_id"],1)[0]==annual_roots
    assert {r["occurrence_id"] for r in annual_roots}==expected_ids
    root_index={r["occurrence_id"]:r for r in annual_roots}
    for (day,slot),identity in norm_ids.items():
        root=root_index[identity]
        assert (root["source_date"],root["execution_slot"],root["earliest_date"],root["latest_date"])==(
            str(day),slot,str(day),str(day))
        assert root["allowed_intervals"]==[dict(start_at=f"{day}T00:00:00+05:00",
            end_at=f"{day+timedelta(days=1)}T00:00:00+05:00")]
        assert root["equipment_ids"]==[asset] and root["crew_size"]==1 and Decimal(root["total_person_hours"])==1
    for day,identity in catalog_ids.items():
        root=root_index[identity]
        assert (root["earliest_date"],root["latest_date"])==(str(day-timedelta(days=1)),str(day))
        assert root["allowed_intervals"]==[dict(start_at=f"{day-timedelta(days=1)}T00:00:00+05:00",
            end_at=f"{day+timedelta(days=1)}T00:00:00+05:00")]
        assert root["source_date"]==str(day) and root["equipment_ids"]==[catalog_asset]
        assert root["crew_size"]==1 and Decimal(root["total_person_hours"])==1
    person=worker(workbook_site,"TEST ONLY mixed annual technician",
        starts_at=f"{first}T08:00:00+05:00",ends_at=f"{first}T12:00:00+05:00")
    with engine.begin() as conn:
        conn.execute(text("""INSERT INTO availability_slots(site_id,user_id,starts_at,ends_at,status)
            VALUES (:site,:person,:start,:end,'available')"""),
            [dict(site=site,person=person,start=datetime.combine(first+timedelta(days=i),time(8),tz),
                end=datetime.combine(first+timedelta(days=i),time(12),tz)) for i in range(1,365)])
    live_before=_live_snapshot(engine,site,include_issued_context=True)
    refs=[];all_segments=[];sizes=[]
    for month in range(1,13):
        start,end=date(year,month,1),date(year,month,monthrange(year,month)[1])
        draft,_,_=save_portfolio(chief,request(start,end,by_month[month]))
        run,url=_run_month(chief,draft["draft_id"])
        assert run["result"]["optimized"]["coverage_status"]=="FEASIBLE"
        compared={}
        for offset in range(0,draft["segment_count"],25):
            page=chief.get(url+f"/placements?kind=optimized&compare=true&offset={offset}").raise_for_status().json()
            compared.update(page["comparison"])
        marked=norm_ids[date(year,month,10),2]
        assert compared[marked]["workbook_evidence"]==[
            fact for fact in frozen if fact["requirement_id"]==marked]
        _apply(chief,url)
        roots,segments=_snapshot(engine,site,draft["draft_id"],2)
        expected={key:value for key,value in root_index.items() if str(start)<=value["source_date"]<=str(end)}
        assert {r["occurrence_id"]:r for r in roots}==expected
        assert Counter(s["occurrence_id"] for s in segments)==Counter(expected.keys())
        refs.append(dict(draft_id=draft["draft_id"],revision=2));sizes.append(len(roots));all_segments.extend(segments)
    assert sizes==[63,57,62,60,62,60,62,62,60,62,60,62]
    intervals=sorted((datetime.fromisoformat(s["start_at"]),datetime.fromisoformat(s["end_at"])) for s in all_segments)
    assert all(right-left==timedelta(hours=1) for left,right in intervals)
    assert all(a[1]<=b[0] for a,b in zip(intervals,intervals[1:]))
    assert all(s["worker_ids"]==[person] for s in all_segments)
    norm_days={identity:day for (day,_),identity in norm_ids.items()}
    catalog_days={identity:day for day,identity in catalog_ids.items()}
    daily=defaultdict(Decimal)
    for segment in all_segments:
        identity=segment["occurrence_id"]
        left,right=(datetime.fromisoformat(segment[key]).astimezone(tz) for key in ("start_at","end_at"))
        assert left.date()==right.date() and time(8)<=left.time()<right.time()<=time(12)
        assert Decimal(segment["person_hours"])==1
        if identity in norm_days:
            assert left.date()==norm_days[identity] and segment["equipment_ids"]==[asset]
        else:
            due=catalog_days[identity]
            assert due-timedelta(days=1)<=left.date()<=due and segment["equipment_ids"]==[catalog_asset]
            if due.month==2:assert left.date()==due
        daily[left.date()]+=Decimal(segment["person_hours"])
    assert len(daily)==365 and all(hours<=3 for hours in daily.values())
    assert _live_snapshot(engine,site,include_issued_context=True)==live_before
    source_tables=("source_workbooks","source_workbook_versions","source_workbook_preparations",
        "source_workbook_row_links","source_workbook_norm_reviews","source_workbook_equipment",
        "source_workbook_schedule_rows","source_workbook_editor_sessions","regulation_catalog_imports","catalog_operation_decisions",
        "workbook_catalog_sources")
    def sources():
        with engine.connect() as conn:
            return {table:conn.scalars(text(f"SELECT to_jsonb(t)::text FROM {table} t WHERE site_id=:site ORDER BY 1"),
                dict(site=site)).all() for table in source_tables}
    before_sources=sources();before=_db_state(engine,site)
    command=dict(annual_revision=1,months=refs,idempotency_key=str(uuid4()),
        title="TEST ONLY 12-book mixed assembly",reason="TEST ONLY exact monthly revisions")
    url=f"{PATH}/{annual['draft_id']}/monthly-assembly"
    checked=chief.get(f"{PATH}/{annual['draft_id']}/monthly-check",params=dict(annual_revision=1,
        months=[f"{ref['draft_id']}:{ref['revision']}" for ref in refs])).raise_for_status().json()
    assert checked["consistent"] and checked["accounted_once"]==732 and checked["issue_counts"]=={}
    assert _db_state(engine,site)==before and sources()==before_sources
    missing=chief.post(url,json=command | dict(months=refs[1:]))
    assert missing.status_code==422,missing.text
    assert _db_state(engine,site)==before and sources()==before_sources
    saved=chief.post(url,json=command).raise_for_status().json()
    assert saved["occurrence_count"]==saved["segment_count"]==732
    roots,segments=_snapshot(engine,site,saved["draft_id"],1)
    assert roots==annual_roots and segments==all_segments
    evidence=chief.get(f"{PATH}/{saved['draft_id']}/workbook-evidence?revision=1").json()
    assert evidence["items"]==frozen
    after=_db_state(engine,site)
    assert len(after["planning_draft_versions"])==len(before["planning_draft_versions"])+1
    assert len(after["audit_events"])==len(before["audit_events"])+1
    assert set(before["planning_draft_versions"])<=set(after["planning_draft_versions"])
    assert set(before["audit_events"])<=set(after["audit_events"])
    event,=set(after["audit_events"])-set(before["audit_events"])
    assert json.loads(event)["action"]=="monthly_assembly"
    assert [(ref["draft_id"],ref["revision"],ref["ends_on"]) for ref in saved["monthly_assembly"]["months"]]==[
        (ref["draft_id"],2,str(date(year,month,monthrange(year,month)[1]))) for month,ref in enumerate(refs,1)]
    assert sources()==before_sources and _live_snapshot(engine,site,include_issued_context=True)==live_before
    replay=chief.post(url,json=command | dict(months=list(reversed(refs))))
    assert replay.status_code==200 and replay.json()==saved
    assert chief.post(url,json=command | dict(title="TEST ONLY changed payload")).status_code==409
    assert _db_state(engine,site)==after
    monkeypatch.setitem(app.state._state,"synthetic_annual_release_grant",(site,UUID(saved["draft_id"]),year))
    refused=chief.post(f"{BASE}/{saved['draft_id']}/publication-proposals",json=dict(kind="portfolio",
        expected_revision=1,idempotency_key=str(uuid4()),reason="TEST ONLY",scope_note="TEST ONLY mixed stays closed"))
    assert refused.status_code==409 and "MONTHLY_ASSEMBLY_DRAFT_ONLY" in refused.text
    assert _db_state(engine,site)==after
    for url,blob,digest in books:
        downloaded=chief.get(url+"/xlsx").content
        assert downloaded==blob and sha256(downloaded).hexdigest()==digest
    assert sources()==before_sources
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM source_workbooks WHERE site_id=:site"),dict(site=site))==12
        assert conn.scalar(text("SELECT count(*) FROM source_workbook_versions WHERE site_id=:site"),dict(site=site))==12
        assert conn.scalar(text("SELECT count(*) FROM regulation_catalog_imports WHERE site_id=:site"),dict(site=site))==1
        raw,sha=conn.execute(text("SELECT source_file,source_sha256 FROM regulation_catalog_imports WHERE site_id=:site AND import_id=:id"),
            dict(site=site,id=catalog)).one()
        assert bytes(raw)==books[0][1] and sha==books[0][2]
        lineage,=conn.execute(text("""SELECT import_id::text,book_id::text,version,source_sha256,recorded_by::text
            FROM workbook_catalog_sources WHERE site_id=:site"""),dict(site=site)).mappings().all()
        assert lineage==dict(import_id=catalog,book_id=claims[0]["book_id"],version=1,
            source_sha256=books[0][2],recorded_by=str(ids["chief"]))
    from tests.fixtures.mixed_provenance_matrix import exercise_provenance_matrix
    exercise_provenance_matrix(engine,chief,site,annual,refs,command,books,claims,frozen,
        request(first,last,claims),target,norm_ids,year,sources,workbook_site[3])
    print("mixed year: 12 exact XLSX, 13 facts, 732 roots, 12 actual solver runs, calendar unchanged; mixed release refused")
