"""Domain effects must be visible outside the analysis result."""
from io import BytesIO
from uuid import uuid4
import pytest

from openpyxl import Workbook
from sqlalchemy import text

from app.integration.document_worker import claim, process
from tests.backend.test_document_registration import registration
from tests.backend.test_document_analysis_api import BASE
from tests.backend.test_management import managed, join, PREFIX
from tests.backend.test_runtime_integration import runtime
from tests.backend.test_workbooks import workbook_site
from tests.backend.test_optimization_api import queued


def registry(site, serial=None, name="Pump", title="Registry"):
    book=Workbook()
    book.active.title=title
    book.active.append(["Код системы","Система","Инвентарный номер","Название","Серийный номер","ID здания"])
    book.active.append(["TEST-AUTO","Test heating","00017",name,serial,str(site)])
    stream=BytesIO()
    book.save(stream)
    return title+".xlsx",stream.getvalue()


def test_system_create_mvp_only_chief(managed,monkeypatch):
    from contextlib import closing
    _,_,admin,login,_=managed
    _,address=join(managed,"engineer")
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE","mvp")
    path=PREFIX+"/management/systems"
    body=dict(code="TEST-DI",name="Test system")
    with closing(login(address)) as engineer:
        assert engineer.post(path,json=body).status_code==403
    assert admin.chief.post(path,json=body).status_code==201


def test_create_then_fill_once_and_protect_manual_edit(registration,workbook_site):
    register,engine,admin,ids=registration
    models=workbook_site[1].state.models
    def submit(file):
        item,=register(uuid4(),[file])
        assert process(engine,claim(engine,site_id=ids["site"]),models)
        return admin.chief.get(BASE+"/"+item["analysis_id"]).json()
    def current():
        with engine.connect() as conn:
            return conn.execute(text("""SELECT e.* FROM equipment e JOIN engineering_systems s USING(site_id,system_id)
                WHERE e.site_id=:site AND e.asset_code='00017' AND s.code='TEST-AUTO'"""),ids).mappings().one()
    first=submit(registry(ids["site"]))
    assert first["manifest"]["created_equipment"]==1 and first["manifest"]["created_systems"]==1
    candidates=BASE+"/"+first["analysis_id"]+"/candidates"
    created,=admin.chief.get(candidates+"?view=applied").json()["items"]
    assert created["effect"]=="create"
    assert created["verified_row"]["fields"]["asset_code"]["address"]=="C2"
    assert admin.chief.get(candidates+"?view=review").json()["total"]==0
    assert current()["serial_number"] is None
    second=submit(registry(ids["site"],"SN-019"))
    assert second["manifest"]["updated_equipment"]==1
    row=current()
    assert row["serial_number"]=="SN-019" and row["revision"]==2
    submit(registry(ids["site"],"SN-019",title="Duplicate"))
    assert current()["revision"]==2
    edit=admin.chief.patch(PREFIX+"/equipment/"+str(row["equipment_id"]),
        json=dict(expected_revision=2,serial_number=None))
    assert edit.status_code==200
    submit(registry(ids["site"],"SN-019",title="After manual edit"))
    assert current()["serial_number"] is None and current()["revision"]==3


def test_disputed_package_and_foreign_rows_never_create(registration,workbook_site):
    register,engine,_,ids=registration
    files=[registry(ids["site"],"A"),registry(ids["site"],"B",title="Other"),registry(uuid4(),"A")]
    register(uuid4(),files)
    for _ in files:
        assert process(engine,claim(engine,site_id=ids["site"]),workbook_site[1].state.models)
        with engine.connect() as conn:
            assert not conn.scalar(text("SELECT count(*) FROM engineering_systems WHERE site_id=:site AND code='TEST-AUTO'"),ids)


def test_reordered_second_table_is_not_data(registration,workbook_site):
    register,engine,_,ids=registration
    book=Workbook()
    book.active.append(["Код системы","Система","Инвентарный номер","Название"])
    book.active.append(["Инвентарный номер","Название","Код системы","Система"])
    book.active.append(["00017","Pump","TEST-AUTO","Heating"])
    stream=BytesIO()
    book.save(stream)
    register(uuid4(),[("two.xlsx",stream.getvalue())])
    assert process(engine,claim(engine,site_id=ids["site"]),workbook_site[1].state.models)
    with engine.connect() as conn:
        assert not conn.scalar(text("SELECT count(*) FROM engineering_systems WHERE site_id=:site AND code='00017'"),ids)
        assert conn.scalar(text("SELECT count(*) FROM equipment WHERE site_id=:site AND asset_code='00017'"),ids)==1


def test_registry_regions_keep_header_and_stop_at_table_boundaries():
    from hashlib import sha256
    from app.document_analysis.extract import extract
    from app.integration.document_effects import verified_rows
    book=Workbook()
    sheet=book.active
    sheet.append(["Реестр"])
    sheet.merge_cells("A1:C1")
    header=["Код системы","Инвентарный номер","Название"]
    sheet.append(header)
    sheet.append(["S","001","Pump"])
    sheet.append([])
    sheet.append(["S","002","Not registry"])
    sheet.append(header[::-1])
    sheet.append(["Fan","003","S"])
    sheet.append(["Other","004","S"])
    sheet.merge_cells("A8:B8")
    sheet.append(["Other","005","S"])
    sheet.append(header)
    sheet.row_dimensions[10].hidden=True
    sheet.append(["S","006","Pump"])
    stream=BytesIO()
    book.save(stream)
    data=stream.getvalue()
    doc=extract(data,expected_sha256=sha256(data).hexdigest())
    rows=list(verified_rows(doc,sheet.title,doc.sheets[sheet.title],uuid4()))
    assert [(n["value"],n["verified_row"]["fields"]["name"]["header"]) for n in rows]==[
        ("001","C2"),("003","A6")]


@pytest.mark.parametrize("order",["123","132","213","231","312","321"])
def test_import_permutations(registration,workbook_site,order):
    register,engine,admin,ids=registration
    paths=[]
    for part in order:
        book=Workbook()
        book.active.append(["Код системы","Система","Инвентарный номер","Название","Серийный номер"])
        book.active.append({"1":["TEST-S","Heating","TEST-Z","Station",None],
                            "2":["TEST-S",None,"TEST-A","Pump",None],
                            "3":["TEST-S",None,"TEST-A","Pump","0019"]}[part])
        stream=BytesIO()
        book.save(stream)
        item,=register(uuid4(),[(part+".xlsx",stream.getvalue())])
        paths.append(BASE+"/"+item["analysis_id"])
        assert process(engine,claim(engine,site_id=ids["site"]),workbook_site[1].state.models)
    with engine.connect() as conn:
        assert conn.execute(text("""SELECT e.asset_code,e.serial_number FROM equipment e
            JOIN engineering_systems s USING(site_id,system_id) WHERE e.site_id=:site AND s.code='TEST-S'
            ORDER BY e.asset_code"""),ids).all()==[("TEST-A","0019"),("TEST-Z",None)]
        assert conn.scalar(text("SELECT count(*) FROM document_import_effects WHERE site_id=:site"),ids)==3
    assert not any(admin.chief.get(path).json()["manifest"].get("registry_waiting") for path in paths)


@pytest.mark.parametrize("order",["SA","AS"])
def test_system_catalog_and_assets_join_across_files(registration,workbook_site,order):
    register,engine,admin,ids=registration
    paths={}
    for key in order:
        book=Workbook()
        if key=="S":
            book.active.append(["Код системы","Наименование системы"])
            book.active.append(["TEST-SYS","Test air"])
            book.active.append(["TEST-UNUSED","Unreferenced"])
        else:
            book.active.append(["Код системы","Инвентарный номер","Название","Расположение"])
            book.active.append(["TEST-SYS","DRV-05","Drive","Level 2"])
        stream=BytesIO()
        book.save(stream)
        item,=register(uuid4(),[(key+".xlsx",stream.getvalue())])
        paths[key]=BASE+"/"+item["analysis_id"]
        assert process(engine,claim(engine,site_id=ids["site"]),workbook_site[1].state.models)
    with engine.connect() as db:
        assert db.execute(text("""SELECT s.code,e.location FROM equipment e JOIN engineering_systems s
            USING(site_id,system_id) WHERE e.site_id=:site AND e.asset_code='DRV-05'"""),ids).all()==[("TEST-SYS","Level 2")]
        assert db.scalar(text("SELECT count(*) FROM source_workbook_equipment WHERE site_id=:site"),ids)==1
    run=admin.chief.get(paths["S"]).json()
    assert run["manifest"]["created_systems"]==2
    assert admin.chief.get(paths["S"]+"/candidates?view=applied").json()["total"]==2
    undo=admin.chief.post(paths["S"]+"/undo",json=dict(request_id=str(uuid4()),expected_revision=run["revision"]))
    assert undo.status_code==200 and undo.json()["manifest"]["retired_systems"]==1
    with engine.connect() as db:
        assert db.execute(text("""SELECT code,is_active FROM engineering_systems WHERE site_id=:site
            AND code IN ('TEST-SYS','TEST-UNUSED') ORDER BY code"""),ids).all()==[("TEST-SYS",True),("TEST-UNUSED",False)]


def test_revoke_serial_fill_preserves_original_asset(registration,workbook_site):
    register,engine,admin,ids=registration
    paths=[]
    for serial in (None,"SN-2"):
        item,=register(uuid4(),[registry(ids["site"],serial)])
        assert process(engine,claim(engine,site_id=ids["site"]),workbook_site[1].state.models)
        paths.append(BASE+"/"+item["analysis_id"])
    latest=admin.chief.get(paths[-1]).json()
    undone=admin.chief.post(paths[-1]+"/undo",json=dict(request_id=str(uuid4()),expected_revision=latest["revision"]))
    assert undone.status_code==200 and undone.json()["manifest"]["restored_equipment"]==1
    with engine.connect() as conn:
        assert conn.execute(text("""SELECT serial_number,status FROM equipment
            WHERE site_id=:site AND asset_code='00017'"""),ids).one()==(None,"active")


def test_later_conflict_then_retraction(registration,workbook_site):
    register,engine,admin,ids=registration
    for serial in ("SN-A","SN-B"):
        item,=register(uuid4(),[registry(ids["site"],serial)])
        assert process(engine,claim(engine,site_id=ids["site"]),workbook_site[1].state.models)
    path=BASE+"/"+item["analysis_id"]
    def conflict():
        with engine.connect() as conn:
            return conn.scalar(text("""SELECT count(*) FROM document_registry_conflicts
                WHERE site_id=:site AND asset_code='00017'"""),ids)
    assert conflict()==1
    disputed,=admin.chief.get(path+"/candidates?view=review").json()["items"]
    assert disputed["effect"]=="conflict"
    result=admin.chief.post(path+"/undo",json=dict(request_id=str(uuid4()),expected_revision=admin.chief.get(path).json()["revision"]))
    assert result.status_code==200 and conflict()==0


@pytest.mark.parametrize("protect",["none","manual","other"])
def test_undo_preserves_manual_edits_and_other_sources(registration,workbook_site,protect):
    register,engine,admin,ids=registration
    def submit(title):
        item,=register(uuid4(),[registry(ids["site"],"SN-1",title=title)])
        assert process(engine,claim(engine,site_id=ids["site"]),workbook_site[1].state.models)
        return BASE+"/"+item["analysis_id"]
    path=submit("First")
    if protect=="other":
        other=submit("Second")
    if protect=="manual":
        with engine.begin() as conn:
            conn.execute(text("""UPDATE equipment SET revision=revision+1,name='Edited'
                WHERE site_id=:site AND asset_code='00017'"""),ids)
    run=admin.chief.get(path).json()
    body=dict(request_id=str(uuid4()),expected_revision=run["revision"])
    result=admin.chief.post(path+"/undo",json=body)
    assert result.status_code==200
    assert result.json()["manifest"]["undone"] is True
    assert admin.chief.post(path+"/undo",json=body).json()==result.json()
    assert admin.chief.post(path+"/undo",json=dict(body,request_id=str(uuid4()))).status_code==409
    assert admin.chief.get(path+"?month=2030-01").status_code==409
    with engine.connect() as conn:
        row=conn.execute(text("""SELECT e.name,e.status,s.is_active FROM equipment e
            JOIN engineering_systems s USING(site_id,system_id) WHERE e.site_id=:site AND asset_code='00017'"""),ids).one()
        assert row.status==("retired" if protect=="none" else "active")
        assert row.is_active==(protect!="none")
        if protect=="manual":
            assert row.name=="Edited"
    if protect=="other":
        rev=admin.chief.get(other).json()["revision"]
        final=admin.chief.post(other+"/undo",json=dict(request_id=str(uuid4()),expected_revision=rev))
        assert final.json()["manifest"]["retired_equipment"]==1
        assert final.json()["manifest"]["retired_systems"]==1


def test_verified_document_month_solver_and_revocation(registration,workbook_site,queued):
    from datetime import date
    from tests.backend.test_draft_plans import BASE as drafts,worker
    from tests.backend.test_portfolio_plans import request_for,save_portfolio,active_counts
    from tests.backend.test_optimization_api import finish,PATH as runs
    from tests.backend.test_workbook_source_links import _choice
    register,engine,admin,ids=registration
    target=_choice(workbook_site,date(2030,1,15),crew_size=1,duration_minutes=120)
    worker(queued,"Test crew",starts_at="2030-01-15T00:00:00+05:00",ends_at="2030-01-16T00:00:00+05:00")
    with engine.connect() as conn:
        row=conn.execute(text("""SELECT s.code,e.asset_code,e.name FROM equipment e
            JOIN engineering_systems s USING(site_id,system_id) WHERE equipment_id=:equipment_id"""),target).one()
    book=Workbook()
    book.active.append(["Код системы","Инвентарный номер","Название"])
    book.active.append(list(row))
    stream=BytesIO()
    book.save(stream)
    item,=register(uuid4(),[("scope.xlsx",stream.getvalue())])
    assert process(engine,claim(engine,site_id=ids["site"]),workbook_site[1].state.models)
    path=BASE+"/"+item["analysis_id"]
    summary=admin.chief.get(path+"?month=2030-01").json()
    policy=dict(format_version=2,capacity_status="confirmed",capacity_hours_per_24h="24",
                capacity_confirmed=True,capacity_ref="Test capacity",access_status="confirmed",
                access_mode="unrestricted",access_ref="Test access")
    before=active_counts(engine)
    record,_,_=save_portfolio(admin.chief,request_for(summary["approved_scope"],policy))
    start=drafts+"/"+record["draft_id"]+"/optimization-runs"
    result=admin.chief.post(start,json=dict(expected_revision=1,idempotency_key=str(uuid4()),
                                            options=dict(time_limit_seconds=10)))
    assert result.status_code==202,result.text
    run=result.json()["run_id"]
    solved=finish(engine,run)
    assert solved["result"]["optimized"]["validation"]["status"]=="valid"
    applied=admin.chief.post(runs+run+"/apply",json=dict(expected_revision=1,kind="optimized",reason="Test reviewed"))
    assert applied.status_code==200 and applied.json()["revision"]==2
    assert admin.chief.post(path+"/undo",json=dict(request_id=str(uuid4()),expected_revision=summary["revision"])).status_code==200
    assert admin.chief.post(start,json=dict(expected_revision=2,idempotency_key=str(uuid4()),
                                            options=dict(time_limit_seconds=10))).status_code==409
    assert active_counts(engine)==before


def test_schedule_provisional_equipment_exposes_provenance_and_date(registration,workbook_site):
    from datetime import datetime
    from pathlib import Path
    register,engine,admin,ids=registration
    content=Path("data/customer/techical_service_schedule.xlsx").read_bytes()
    item,=register(uuid4(),[("techical_service_schedule.xlsx",content)])
    assert process(engine,claim(engine,site_id=ids["site"]),workbook_site[1].state.models)
    registry=admin.chief.get(PREFIX+"/registry").json()
    cards=[row for row in registry["items"]
           if (row.get("properties") or {}).get("inventory_status")=="provisional_from_schedule"]
    assert len(cards)==1
    card=cards[0]
    props=card["properties"]
    assert props["source_sheet"]=="Лист1" and props["source_row"]==6
    assert props["analysis_id"]==item["analysis_id"]
    imported_at=props["imported_at"]
    datetime.fromisoformat(imported_at)
    assert card["created_at"]==imported_at
    detail=admin.chief.get(PREFIX+"/ui/equipment/"+card["equipment_id"]).json()["equipment"]
    assert detail["inventoryStatus"]=="provisional_from_schedule"
    assert detail["sourceSheet"]=="Лист1" and detail["sourceRow"]==6
    assert detail["sourceAnalysisId"]==item["analysis_id"]
    assert detail["importedAt"]==imported_at
    with engine.begin() as conn:
        conn.execute(text("""UPDATE equipment SET properties=properties-'imported_at'
            WHERE site_id=:site AND equipment_id=:equipment_id"""),
            dict(ids,equipment_id=card["equipment_id"]))
    legacy=admin.chief.get(PREFIX+"/registry").json()["items"][0]
    assert legacy["created_at"] is not None
    legacy_detail=admin.chief.get(PREFIX+"/ui/equipment/"+card["equipment_id"]).json()["equipment"]
    assert legacy_detail["importedAt"]==legacy["created_at"]


def test_synthetic_registry_cannot_support_customer_equipment(registration,workbook_site):
    from datetime import date
    from tests.backend.test_workbook_source_links import _choice
    register,engine,admin,ids=registration
    target=_choice(workbook_site,date(2030,1,15))
    with engine.connect() as conn:
        row=conn.execute(text("""SELECT s.code,e.asset_code,e.name FROM equipment e
            JOIN engineering_systems s USING(site_id,system_id) WHERE equipment_id=:equipment_id"""),target).one()
    book=Workbook()
    book.active.append(["Код системы","Инвентарный номер","Название","Происхождение"])
    book.active.append([*row,"synthetic_demo"])
    stream=BytesIO()
    book.save(stream)
    item,=register(uuid4(),[("origin.xlsx",stream.getvalue())])
    assert process(engine,claim(engine,site_id=ids["site"]),workbook_site[1].state.models)
    path=BASE+"/"+item["analysis_id"]
    assert admin.chief.get(path+"?month=2030-01").status_code==409
    assert admin.chief.get(path+"/candidates?view=applied").json()["total"]==0
