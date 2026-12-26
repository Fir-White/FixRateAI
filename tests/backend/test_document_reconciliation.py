"""Exact-code suggestions never mutate the equipment registry."""
from hashlib import sha256
from io import BytesIO
import json
from uuid import uuid4

from openpyxl import Workbook
from sqlalchemy import text

from app.document_analysis.extract import extract
from app.document_analysis.gigachat import Claim
from app.document_analysis.ir import build_ir
from tests.backend.test_document_registration import registration
from tests.backend.test_management import managed
from tests.backend.test_runtime_integration import runtime, PREFIX
from tests.backend.test_workbooks import workbook_site
from tests.backend.test_assistant import assistant_case, thread, proposal, confirm


def test_month_scope_uses_only_approved_bindings_for_verified_rows(registration,workbook_site):
    from datetime import date
    from tests.backend.test_workbook_source_links import _choice
    from app.integration.document_worker import claim,process
    register,engine,admin,ids=registration
    target=_choice(workbook_site,date(2030,1,15))
    outsider=_choice((*workbook_site[:4],dict(ids,marker=uuid4().hex)),date(2030,1,16),code="OTHER")
    with engine.connect() as conn:
        row=conn.execute(text("""SELECT s.code,e.asset_code,e.name FROM equipment e
            JOIN engineering_systems s USING(site_id,system_id) WHERE equipment_id=:equipment_id"""),target).one()
    book=Workbook()
    book.active.append(["Код системы","Инвентарный номер","Название"])
    book.active.append(list(row))
    data=BytesIO()
    book.save(data)
    item,=register(uuid4(),[("test.xlsx",data.getvalue())])
    path=PREFIX+"/document-analyses/"+item["analysis_id"]+"?month=2030-01"
    assert admin.chief.get(path).status_code==409
    assert process(engine,claim(engine,site_id=ids["site"]))
    body=admin.chief.get(path).json()["approved_scope"]
    assert body["binding_ids"]==[target["binding_id"]] and outsider["binding_id"] not in body["binding_ids"]
    assert body["starts_on"]=="2030-01-01" and body["ends_on"]=="2030-01-31"
    result=admin.chief.post(PREFIX+"/planning-requirements/preview",json=body)
    assert result.status_code==200 and result.json()["summary"]["total"]==1
    assert admin.chief.post(PREFIX+"/planning-requirements/preview",json=dict(body,binding_ids=[])).status_code==409
    with engine.begin() as conn:
        conn.execute(text("UPDATE equipment SET revision=revision+1 WHERE equipment_id=:equipment_id"),target)
    assert admin.chief.get(path).status_code==409
    with engine.begin() as conn:
        conn.execute(text("UPDATE equipment SET revision=revision-1 WHERE equipment_id=:equipment_id"),target)
    assert admin.chief.get(path).status_code==200
    book.active["A2"]="OTHER-SYSTEM"
    other=BytesIO()
    book.save(other)
    register(uuid4(),[("conflict.xlsx",other.getvalue())])
    assert process(engine,claim(engine,site_id=ids["site"]))
    assert admin.chief.get(path).status_code==409
    candidates=path.split("?")[0]+"/candidates"
    code,=[n for n in admin.chief.get(candidates).json()["items"] if n["value"]==row.asset_code]
    assert admin.chief.get(candidates+"/"+code["id"]+"/matches").json()["state"]=="conflict"
    assert admin.chief.post(PREFIX+"/planning-requirements/preview",json=body).status_code==409


def test_site_switch_before_locked_confirmation_blocks_write(registration,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from contextlib import closing
    from fastapi.testclient import TestClient
    from app.integration import document_analyses
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE","mvp")
    register,engine,admin,ids=registration
    workbook=Workbook()
    workbook.active["A1"]="TEST-SWITCH"
    output=BytesIO()
    workbook.save(output)
    data=output.getvalue()
    doc=extract(data,expected_sha256=sha256(data).hexdigest())
    node,=build_ir(doc,{"a":("Sheet","A1")},[Claim(anchor="a",quote="TEST-SWITCH",kind="equipment")])
    item,=register(uuid4(),[("test.xlsx",data)])
    equipment=uuid4()
    with engine.begin() as conn:
        conn.execute(text("""INSERT INTO equipment(equipment_id,site_id,system_id,asset_code,name)
            VALUES (:id,:site,:system,'TEST-SWITCH','TEST ONLY')"""),dict(ids,id=equipment))
        conn.execute(text("""INSERT INTO workbook_analysis_blocks(site_id,analysis_id,block_id,node)
            VALUES (:site,:analysis,:id,CAST(:node AS jsonb))"""),
            dict(ids,analysis=item["analysis_id"],id=node["id"],node=json.dumps(node)))
    path=PREFIX+f"/document-analyses/{item['analysis_id']}/candidates/{node['id']}/matches"
    preview=admin.chief.get(path).json()
    body=dict(request_id=str(uuid4()),equipment_id=str(equipment),equipment_revision=1,
              preview_sha256=preview["preview_sha256"],reason="TEST ONLY")
    other_site=uuid4()
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO sites(site_id,name) VALUES (:id,'TEST ONLY other')"),{"id":other_site})
        conn.execute(text("INSERT INTO site_memberships(site_id,user_id,role) VALUES (:site,:chief,'chief_engineer')"),
                     dict(ids,site=other_site))
    ready,resume=Event(),Event()
    original=document_analyses._edit
    from contextlib import contextmanager
    @contextmanager
    def pause_before_lock(*args,**kwargs):
        ready.set()
        assert resume.wait(10)
        with original(*args,**kwargs):
            yield
    monkeypatch.setattr(document_analyses,"_edit",pause_before_lock)
    try:
        # Share the running application without entering its lifespan a second time.
        with closing(TestClient(admin.chief.app)) as old, ThreadPoolExecutor(max_workers=1) as pool:
            old.cookies.update(admin.chief.cookies)
            old.headers.update(admin.chief.headers)
            future=pool.submit(old.post,path+"/confirm",json=body)
            try:
                assert ready.wait(5)
                switched=admin.chief.post("/api/v1/auth/site",json={"site_id":str(other_site)})
                assert switched.status_code==200,switched.text
            finally:resume.set()
            assert future.result(timeout=10).status_code in (401,403)
        with engine.connect() as conn:
            assert not conn.scalar(text("SELECT count(*) FROM document_decisions WHERE site_id=:site"),ids)
    finally:
        resume.set()
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM fixrate_sessions WHERE site_id=:site"),{"site":other_site})
            conn.execute(text("DELETE FROM site_memberships WHERE site_id=:site"),{"site":other_site})
            conn.execute(text("DELETE FROM engineering_systems WHERE site_id=:site"),{"site":other_site})
            conn.execute(text("DELETE FROM sites WHERE site_id=:site"),{"site":other_site})


def test_exact_code_matches_only_current_site_and_original_evidence(registration,assistant_case,monkeypatch):
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE","mvp")
    register, engine, admin, ids=registration
    book=Workbook()
    book.active["A1"]="TEST-PUMP-22"
    output=BytesIO()
    book.save(output)
    content=output.getvalue()
    doc=extract(content,expected_sha256=sha256(content).hexdigest())
    node,=build_ir(doc,{"a":("Sheet","A1")},[Claim(anchor="a",quote="TEST-PUMP-22",kind="equipment")])
    item,=register(uuid4(),[("test.xlsx",content)])
    equipment=uuid4()
    with engine.begin() as conn:
        conn.execute(text("""INSERT INTO equipment(equipment_id,site_id,system_id,asset_code,name)
            VALUES (:id,:site,:system,'TEST-PUMP-22','TEST ONLY')"""),dict(ids,id=equipment))
        conn.execute(text("""INSERT INTO workbook_analysis_blocks(site_id,analysis_id,block_id,node)
            VALUES (:site,:analysis,:id,CAST(:node AS jsonb))"""),
            dict(ids,analysis=item["analysis_id"],id=node["id"],node=json.dumps(node)))
    path=PREFIX+f"/document-analyses/{item['analysis_id']}/candidates/{node['id']}/matches"
    result=admin.chief.get(path)
    assert result.status_code==200 and result.json()["state"]=="exact"
    assert result.json()["matches"][0]["equipment_id"]==str(equipment)
    assert admin.get(path).status_code in (403,404)
    partial,=build_ir(doc,{"a":("Sheet","A1")},[Claim(anchor="a",quote="TEST-PUMP",kind="equipment")])
    with engine.begin() as conn:
        conn.execute(text("""INSERT INTO equipment(equipment_id,site_id,system_id,asset_code,name)
            VALUES (:id,:site,:system,'TEST-PUMP','TEST ONLY fragment')"""),dict(ids,id=uuid4()))
        conn.execute(text("""INSERT INTO workbook_analysis_blocks(site_id,analysis_id,block_id,node)
            VALUES (:site,:analysis,:id,CAST(:node AS jsonb))"""),
            dict(ids,analysis=item["analysis_id"],id=partial["id"],node=json.dumps(partial)))
    partial_path=PREFIX+f"/document-analyses/{item['analysis_id']}/candidates/{partial['id']}/matches"
    assert admin.chief.get(partial_path).json()["state"]=="unknown"
    preview=result.json()
    request_id=str(uuid4())
    command=dict(request_id=request_id,equipment_id=str(equipment),equipment_revision=1,
                 preview_sha256=preview["preview_sha256"],reason="TEST ONLY подтверждение источника")
    accepted=admin.chief.post(path+"/confirm",json=command)
    assert accepted.status_code==200, accepted.text
    confirmed=admin.chief.get(path).json()
    assert confirmed["state"]=="confirmed" and confirmed["decision_id"]==accepted.json()["decision_id"]
    assert "preview_sha256" not in confirmed
    assert admin.chief.post(path+"/confirm",json=command).json()==accepted.json()
    assert admin.chief.post(path+"/confirm",json=command|{"request_id":str(uuid4())}).json()["decision_id"]==accepted.json()["decision_id"]
    with engine.connect() as conn:
        saved=conn.scalar(text("SELECT decision_id FROM document_decisions WHERE site_id=:site"),ids)
        assert str(saved)==accepted.json()["decision_id"]
    chat=thread(admin.chief)
    action=proposal(admin.chief,chat,"document_candidate_confirm",dict(
        path=dict(analysis_id=item["analysis_id"],block_id=node["id"]),
        body=command|{"request_id":str(uuid4())}))
    assert confirm(admin.chief,action).json()["status"]=="succeeded"
    from app.assistant import service
    uncertain=proposal(admin.chief,chat,"document_candidate_confirm",dict(
        path=dict(analysis_id=item["analysis_id"],block_id=node["id"]),
        body=command|{"request_id":str(uuid4())}))
    invoke=service.invoke
    async def lose(app,tool,*args,**kwargs):
        value=await invoke(app,tool,*args,**kwargs)
        if tool.name=="document_candidate_confirm":raise RuntimeError("synthetic lost response")
        return value
    monkeypatch.setattr(service,"invoke",lose)
    assert confirm(admin.chief,uncertain).json()["status"]=="uncertain"
    monkeypatch.setattr(service,"invoke",invoke)
    assert confirm(admin.chief,uncertain).json()["status"]=="succeeded"
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM document_decisions WHERE site_id=:site"),ids)==1
        assert conn.scalar(text("SELECT revision FROM equipment WHERE equipment_id=:id"),{"id":equipment})==1
    with engine.begin() as conn:
        conn.execute(text("UPDATE equipment SET revision=revision+1 WHERE equipment_id=:id"),{"id":equipment})
    stale=admin.chief.post(path+"/confirm",json=command|{"request_id":str(uuid4())})
    assert stale.status_code==409
    alternate=uuid4()
    with engine.begin() as conn:
        conn.execute(text("UPDATE equipment SET asset_code='TEST-OLD',revision=revision+1 WHERE equipment_id=:id"),{"id":equipment})
        conn.execute(text("""INSERT INTO equipment(equipment_id,site_id,system_id,asset_code,name)
            VALUES (:id,:site,:system,'TEST-PUMP-22','TEST ONLY other')"""),dict(ids,id=alternate))
    newer=admin.chief.get(path).json()
    assert newer["state"]=="conflict" and "preview_sha256" not in newer
    rejected=admin.chief.post(path+"/confirm",json=command|dict(request_id=str(uuid4()),
        equipment_id=str(alternate),equipment_revision=1))
    assert rejected.status_code==409
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM document_decisions WHERE site_id=:site"),ids)==1
    with engine.begin() as conn:
        bad=node|{"evidence":node["evidence"]|{"text":"FAKE"}}
        conn.execute(text("""UPDATE workbook_analysis_blocks SET node=CAST(:node AS jsonb)
            WHERE site_id=:site AND analysis_id=:analysis AND block_id=:id"""),
            dict(ids,analysis=item["analysis_id"],id=node["id"],node=json.dumps(bad)))
    assert admin.chief.get(path).status_code==200 and admin.chief.get(path).json()["state"]=="unknown"
    with engine.begin() as conn:
        conn.execute(text("""UPDATE workbook_analysis_blocks SET node=CAST(:node AS jsonb)
            WHERE site_id=:site AND analysis_id=:analysis AND block_id=:id"""),
            dict(ids,analysis=item["analysis_id"],id=node["id"],node=json.dumps(node)))
        conn.execute(text("""INSERT INTO source_workbook_versions
            (site_id,book_id,version,sha256,content,created_by,sheet_count)
            VALUES (:site,:book,2,:sha,:data,:chief,1)"""),
            dict(ids,book=item["book_id"],sha=sha256(content+b"later").hexdigest(),data=content+b"later"))
    assert admin.chief.get(path).json()=={"state":"historical","matches":[]}
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM equipment WHERE site_id=:site"),ids)==3
