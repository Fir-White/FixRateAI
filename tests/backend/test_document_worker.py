"""Local analysis leases, fencing and access checks in disposable PostgreSQL."""
from uuid import uuid4

import pytest
from sqlalchemy import text

from tests.backend.test_document_extraction import source
from tests.backend.test_document_registration import registration
from tests.backend.test_management import managed
from tests.backend.test_runtime_integration import runtime
from tests.backend.test_workbooks import workbook_site


def test_local_lane_never_claims_paid_job(registration):
    from app.integration.document_worker import claim
    register,engine,_,ids=registration
    register(uuid4(),[("queue.xlsx",source())])
    assert claim(engine,site_id=ids["site"],external=True) is None
    assert claim(engine,site_id=ids["site"],external=False)["external_consent"] is False


def test_finish_waiting_for_row_lock_rechecks_clock(registration):
    from concurrent.futures import ThreadPoolExecutor, wait
    from threading import Event
    from app.integration.document_worker import claim, _finish
    register, engine, _, ids = registration
    register(uuid4(), [("lease.xlsx", source())])
    job = claim(engine, site_id=ids["site"])
    started = Event()

    def finish():
        with engine.begin() as conn:
            started.set()
            return _finish(conn, job, manifest={"stale":True})

    with ThreadPoolExecutor(max_workers=1) as pool:
        with engine.begin() as conn:
            conn.execute(text("""UPDATE workbook_analysis_runs SET lease_until=clock_timestamp()+interval '1 second'
                WHERE site_id=:site"""), ids)
        with engine.begin() as conn:
            conn.execute(text("SELECT analysis_id FROM workbook_analysis_runs WHERE site_id=:site FOR SHARE"), ids)
            future = pool.submit(finish)
            assert started.wait(3)
            assert not wait([future], timeout=1.1).done
        assert not future.result(timeout=3)


def test_shutdown_drains_inflight_processing(monkeypatch):
    import asyncio
    from threading import Event
    from types import SimpleNamespace
    from app.integration import document_worker
    started, resume, finished = Event(), Event(), Event()
    monkeypatch.setattr(document_worker, "claim", lambda engine: {"test":True})
    def delayed(engine, job, models, shutdown):
        assert models is mappings
        started.set()
        assert resume.wait(5)
        assert shutdown.is_set()
        finished.set()
    monkeypatch.setattr(document_worker, "process", delayed)

    mappings=object()
    async def exercise():
        task = asyncio.create_task(document_worker.run(SimpleNamespace(state=SimpleNamespace(engine=None,models=mappings))))
        try:
            assert await asyncio.to_thread(started.wait, 3)
            task.cancel()
            assert not (await asyncio.wait([task], timeout=0.1))[0]
        finally:
            resume.set()
            await asyncio.gather(task, return_exceptions=True)
        assert finished.is_set() and task.cancelled()
    asyncio.run(exercise())


def test_shutdown_during_claim_requeues_without_consuming_attempt(registration, monkeypatch):
    import asyncio
    from threading import Event
    from types import SimpleNamespace
    from app.integration import document_worker
    register, engine, _, ids = registration
    register(uuid4(), [("test.xlsx", source())])
    claimed, resume = Event(), Event()
    original = document_worker.claim
    def delayed(db):
        job = original(db, site_id=ids["site"])
        claimed.set()
        assert resume.wait(5)
        return job
    monkeypatch.setattr(document_worker, "claim", delayed)
    async def exercise():
        task = asyncio.create_task(document_worker.run(SimpleNamespace(state=SimpleNamespace(engine=engine))))
        try:
            assert await asyncio.to_thread(claimed.wait, 3)
            task.cancel()
            await asyncio.sleep(0)
            task.cancel()
            await asyncio.sleep(0)
        finally:
            resume.set()
            await asyncio.gather(task, return_exceptions=True)
        assert task.cancelled()
    asyncio.run(exercise())
    with engine.connect() as conn:
        row = conn.execute(text("SELECT state,attempt,claim_token FROM workbook_analysis_runs WHERE site_id=:site"),ids).one()
        assert tuple(row) == ("queued",0,None)


def test_expired_attempt_cannot_replace_new_manifest(registration):
    from app.integration.document_worker import claim, process
    register, engine, _, ids = registration
    item, = register(uuid4(), [("test.xlsx", source())])
    job = claim(engine, site_id=ids["site"])
    assert str(job["analysis_id"]) == item["analysis_id"]
    assert claim(engine, site_id=ids["site"]) is None
    with engine.begin() as conn:
        conn.execute(text("""UPDATE workbook_analysis_runs SET lease_until=now()-interval '1 minute'
            WHERE site_id=:site"""), ids)
    retry = claim(engine, site_id=ids["site"])
    assert retry["attempt"] == 2 and retry["claim_token"] != job["claim_token"]
    assert not process(engine, job)
    assert process(engine, retry)
    assert not process(engine, retry)
    with engine.connect() as conn:
        row = conn.execute(text("SELECT * FROM workbook_analysis_runs WHERE site_id=:site"), ids).mappings().one()
        assert row["state"] == "partial" and row["claim_token"] is None and row["lease_until"] is None
        assert row["manifest"]["source_sha256"] == item["source_sha256"]
        assert row["manifest"]["sheets"][0]["name"] == "Данные"
        assert row["manifest"]["sheets"][0]["formulas"] == 1
        assert row["manifest"]["sheets"][0]["merges"] == 2
        assert "Паспорт" not in str(row["manifest"])
        assert row["manifest"]["blocks_finished"] == row["manifest"]["blocks_total"] == 1
        nodes = conn.execute(text("""SELECT node FROM workbook_analysis_blocks
            WHERE site_id=:site AND analysis_id=:id"""),dict(ids,id=job["analysis_id"])).scalars().all()
        assert any(node["kind"]=="equipment" and node["value"]=="Насос" and
                   node["evidence"]["address"]=="B2" and node["status"]=="review" for node in nodes)
        assert not conn.scalar(text("SELECT count(*) FROM planning_workspaces WHERE site_id=:site"), ids)


def test_role_revoked_during_extraction_discards_result(registration, monkeypatch):
    from app.integration import document_worker
    register, engine, _, ids = registration
    register(uuid4(), [("test.xlsx", source())])
    job = document_worker.claim(engine, site_id=ids["site"])
    original = document_worker.extract
    def revoke(*args, **kwargs):
        result = original(*args, **kwargs)
        with engine.begin() as conn:
            conn.execute(text("""UPDATE site_memberships SET role='engineer'
                WHERE site_id=:site AND user_id=:chief"""), ids)
        return result
    monkeypatch.setattr(document_worker, "extract", revoke)
    document_worker.process(engine, job)
    with engine.connect() as conn:
        row = conn.execute(text("SELECT * FROM workbook_analysis_runs WHERE site_id=:site"), ids).mappings().one()
        assert row["state"] == "failed" and row["error_code"] == "ACCESS_REVOKED"
        assert row["manifest"] == {}
        assert not conn.scalar(text("SELECT count(*) FROM workbook_analysis_blocks WHERE site_id=:site"),ids)


def test_pilot_director_membership_is_authorized_for_analysis_but_not_in_mvp(registration, monkeypatch):
    from io import BytesIO
    from openpyxl import Workbook
    from app.integration.document_worker import claim, process

    register, engine, _, ids = registration

    def distinct_source(label):
        book = Workbook()
        sheet = book.active
        sheet.title = "Данные"
        sheet["A1"] = f"TEST ONLY {label}"
        stream = BytesIO()
        book.save(stream)
        return stream.getvalue()

    denied, allowed = (register(uuid4(), [("denied.xlsx" if index == 1 else "allowed.xlsx",
                                           distinct_source(f"pilot-{index}"))])
                       for index in (1, 2))
    with engine.begin() as conn:
        conn.execute(text("""UPDATE site_memberships SET role='director'
            WHERE site_id=:site AND user_id=:chief"""), ids)

    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE", "mvp")
    first = claim(engine, site_id=ids["site"])
    assert str(first["analysis_id"]) in {denied[0]["analysis_id"], allowed[0]["analysis_id"]}
    process(engine, first)
    with engine.connect() as conn:
        assert conn.execute(text("""SELECT state,error_code FROM workbook_analysis_runs
            WHERE analysis_id=:id"""), {"id": first["analysis_id"]}).one() == ("failed", "ACCESS_REVOKED")

    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE", "pilot")
    second = claim(engine, site_id=ids["site"])
    assert str(second["analysis_id"]) != str(first["analysis_id"])
    assert process(engine, second)
    with engine.connect() as conn:
        assert conn.execute(text("""SELECT state,error_code FROM workbook_analysis_runs
            WHERE analysis_id=:id"""), {"id": second["analysis_id"]}).one() == ("partial", None)


def test_pilot_director_registers_analysis_with_chief_digest_and_worker_authorizes(registration, monkeypatch):
    from hashlib import sha256
    from app.document_analysis.gigachat import analysis_digest
    from app.integration.document_analyses import register_batch
    from app.integration.document_worker import claim, process
    from app.integration.projections import Views
    from app.security.sessions import Principal

    _, engine, admin, ids = registration
    app = admin.app
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE", "pilot")
    with engine.begin() as conn:
        conn.execute(text("""UPDATE site_memberships SET role='director'
            WHERE site_id=:site AND user_id=:chief"""), ids)
    principal = Principal(ids["chief"], ids["site"], "director", "Test", "test@example.test", "Test", "UTC")
    content = source()
    with app.state.factory() as session:
        item, = register_batch(Views(session, app.state.models, principal), uuid4(), [("director.xlsx", content)])
    with app.state.factory() as session:
        replay, = register_batch(Views(session, app.state.models, principal), uuid4(), [("repeat.xlsx", content)])
    assert replay["analysis_id"] == item["analysis_id"]
    with engine.connect() as conn:
        digest = conn.scalar(text("SELECT input_digest FROM workbook_analysis_runs WHERE analysis_id=:id"),
                             dict(id=item["analysis_id"]))
    assert item["source_sha256"] == sha256(content).hexdigest()
    assert digest == analysis_digest(ids["site"], item["source_sha256"], "chief_engineer", False)
    job = claim(engine, site_id=ids["site"])
    assert str(job["analysis_id"]) == item["analysis_id"]
    assert process(engine, job)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT state,error_code FROM workbook_analysis_runs WHERE analysis_id=:id"),
                            dict(id=item["analysis_id"])).one() == ("partial", None)


def test_cancellation_fences_late_parser_and_prevents_reclaim(registration, monkeypatch):
    from app.integration import document_worker
    register, engine, _, ids = registration
    register(uuid4(), [("test.xlsx", source())])
    job = document_worker.claim(engine, site_id=ids["site"])
    original = document_worker.extract
    def cancel(*args, **kwargs):
        with engine.begin() as conn:
            conn.execute(text("""UPDATE workbook_analysis_runs SET state='cancelled',
                claim_token=NULL,lease_until=NULL,revision=revision+1 WHERE site_id=:site"""), ids)
        return original(*args, **kwargs)
    monkeypatch.setattr(document_worker, "extract", cancel)
    assert not document_worker.process(engine, job)
    assert document_worker.claim(engine, site_id=ids["site"]) is None
    with engine.connect() as conn:
        row = conn.execute(text("SELECT * FROM workbook_analysis_runs WHERE site_id=:site"), ids).mappings().one()
        assert row["state"] == "cancelled" and row["manifest"] == {}
        assert not conn.scalar(text("SELECT count(*) FROM workbook_analysis_blocks WHERE site_id=:site"),ids)


@pytest.mark.parametrize("limited",[False,True])
def test_scoped_upload_runs_gigachat_and_persists_verified_edges(registration,monkeypatch,limited):
    import json
    import httpx
    from time import time
    from hashlib import sha256
    from io import BytesIO
    from openpyxl import Workbook
    from app.integration import document_worker as worker
    from app.document_analysis.gigachat import GigaChat
    from tests.backend.test_document_analysis_api import BASE,MIME
    _,engine,admin,ids=registration
    book=Workbook()
    sheet=book.active
    sheet.title="private-sheet"
    sheet.append(["TEST-PUMP","Фильтр","private-column","private@example.test","=1+1","private-other"])
    sheet.append(["private-row"])
    sheet.column_dimensions["C"].hidden=True
    sheet.row_dimensions[2].hidden=True
    output=BytesIO()
    book.save(output)
    data=output.getvalue()
    policy={str(ids["site"]):{sha256(data).hexdigest():{"technical":["1:A1","1:B1","1:C1","1:D1","1:E1","1:A2"]}}}
    monkeypatch.setenv("DOCUMENT_AI_RELEASES",json.dumps(policy))
    monkeypatch.setenv("GIGACHAT_CREDENTIALS","synthetic-only")
    monkeypatch.setenv("FIXRATE_LLM_LOCAL_ONLY","0")
    monkeypatch.setenv("DOCUMENT_AI_PROVIDER","gigachat")
    monkeypatch.setenv("GIGACHAT_MAX_RETRIES","0")
    calls=[]
    def respond(request):
        if request.url.path.endswith("/oauth"):
            return httpx.Response(200,json=dict(access_token="synthetic",expires_at=int(time()+3600)*1000))
        if request.url.path.endswith("/models"):
            if limited:
                return httpx.Response(429)
            return httpx.Response(200,json={"data":[{"id":"GigaChat-2-Max"}]})
        anchors=json.loads(json.loads(request.content)["messages"][1]["content"])
        calls.append(anchors)
        current=admin.chief.get(path).json()["manifest"]
        progress=current["progress"]
        assert progress["finished"]==0 and progress["total"]==1
        assert (progress["done"],progress["steps"],progress["cells"],progress["checked"])==(1,5,2,0)
        assert current["dispatch_pending"] and current["sent_at"]
        assert request.extensions["timeout"]["read"] is None
        assert request.extensions["timeout"]["connect"]>0
        assert anchors=={"1:A1":"TEST-PUMP","1:B1":"Фильтр"}
        content=dict(entities=[dict(id="p",anchor="1:A1",quote="TEST-PUMP",kind="equipment",fields=[]),
                               dict(id="f",anchor="1:B1",quote="Фильтр",kind="component",fields=[])],
                     relations=[dict(source="f",target="p",kind="part_of")],rules=[],ambiguities=[])
        return httpx.Response(200,json=dict(usage=dict(total_tokens=100),choices=[
            dict(finish_reason="stop",message=dict(content=json.dumps(content)))]))
    monkeypatch.setattr(worker,"GigaChat",lambda settings:GigaChat(settings,transport=httpx.MockTransport(respond)))
    response=admin.chief.post(BASE,data=dict(request_id=str(uuid4()),external_consent="true"),
                              files={"file":("source.xlsx",data,MIME)})
    assert response.status_code==202,response.text
    path=BASE+"/"+response.json()["items"][0]["analysis_id"]
    assert worker.process(engine,worker.claim(engine,site_id=ids["site"]))
    manifest=admin.chief.get(path).json()["manifest"]
    if limited:
        assert not calls and manifest["provider"]=="local"
        assert "EXTERNAL_QUOTA" in manifest["issues"] and not manifest.get("external_requests")
        return
    assert len(calls)==1 and manifest["provider"]=="gigachat" and manifest["relation_count"]==1
    assert manifest["progress"]["done"]==manifest["progress"]["steps"]==5
    assert manifest["progress"]["checked"]==2
    notices=admin.chief.get("/api/v1/maintenance/notifications").json()
    assert any(n.get("navigateTo")=="/planning?mode=documents&analysis="+path.split("/")[-1] for n in notices)
    nodes={n["kind"]:n for n in admin.chief.get(path+"/candidates").json()["items"]}
    edge,=nodes["component"]["relations"]
    assert edge["target_id"]==nodes["equipment"]["id"] and edge["kind"]=="part_of"
    retry=admin.chief.post(path+"/retry",json=dict(request_id=str(uuid4()),external_consent=True,
        expected_revision=admin.chief.get(path).json()["revision"]))
    assert retry.status_code==202
    library = admin.chief.get(BASE+"?group_books=true").json()
    assert library["total"] == 1
    latest, = library["items"]
    assert latest["analysis_id"] == retry.json()["analysis_id"]
    history = admin.chief.get(BASE,params={"book_id":latest["book_id"]}).json()
    assert history["total"] == 2
    assert {item["analysis_id"] for item in history["items"]} == {latest["analysis_id"], path.split("/")[-1]}
    assert worker.process(engine,worker.claim(engine,site_id=ids["site"]))
    replay=admin.chief.get(BASE+"/"+retry.json()["analysis_id"]).json()["manifest"]
    assert len(calls)==1 and replay["reused_blocks"]==1 and replay["relation_count"]==1
    assert not replay.get("external_requests") and "TEST-PUMP" not in str(replay)


def test_auto_release_allows_gigachat_without_manual_policy(registration,monkeypatch):
    import json
    import httpx
    from time import time
    from hashlib import sha256
    from io import BytesIO
    from openpyxl import Workbook
    from app.integration import document_worker as worker
    from app.document_analysis.gigachat import GigaChat
    from tests.backend.test_document_analysis_api import BASE,MIME
    _,engine,admin,ids=registration
    book=Workbook()
    sheet=book.active
    sheet.title="private-sheet"
    sheet.append(["TEST-PUMP","Фильтр","private-column","private@example.test","=1+1","private-other"])
    sheet.append(["private-row"])
    sheet.column_dimensions["C"].hidden=True
    sheet.row_dimensions[2].hidden=True
    output=BytesIO()
    book.save(output)
    data=output.getvalue()
    monkeypatch.delenv("DOCUMENT_AI_RELEASES",raising=False)
    monkeypatch.setenv("DOCUMENT_AI_AUTO_RELEASE","1")
    monkeypatch.setenv("GIGACHAT_CREDENTIALS","synthetic-only")
    monkeypatch.setenv("FIXRATE_LLM_LOCAL_ONLY","0")
    monkeypatch.setenv("DOCUMENT_AI_PROVIDER","gigachat")
    monkeypatch.setenv("GIGACHAT_MAX_RETRIES","0")
    meta=admin.chief.get(BASE).json()
    assert meta["external_available"] is True and meta["external_release_all"] is True
    calls=[]
    def respond(request):
        if request.url.path.endswith("/oauth"):
            return httpx.Response(200,json=dict(access_token="synthetic",expires_at=int(time()+3600)*1000))
        if request.url.path.endswith("/models"):
            return httpx.Response(200,json={"data":[{"id":"GigaChat-2-Max"}]})
        anchors=json.loads(json.loads(request.content)["messages"][1]["content"])
        calls.append(anchors)
        content=dict(entities=[dict(id="p",anchor="1:A1",quote="TEST-PUMP",kind="equipment",fields=[])],
                     relations=[],rules=[],ambiguities=[])
        return httpx.Response(200,json=dict(usage=dict(total_tokens=100),choices=[
            dict(finish_reason="stop",message=dict(content=json.dumps(content)))]))
    monkeypatch.setattr(worker,"GigaChat",lambda settings:GigaChat(settings,transport=httpx.MockTransport(respond)))
    response=admin.chief.post(BASE,data=dict(request_id=str(uuid4()),external_consent="true"),
                              files={"file":("source.xlsx",data,MIME)})
    assert response.status_code==202,response.text
    path=BASE+"/"+response.json()["items"][0]["analysis_id"]
    assert worker.process(engine,worker.claim(engine,site_id=ids["site"],external=True))
    manifest=admin.chief.get(path).json()["manifest"]
    assert manifest["provider"]=="gigachat" and calls==[{"1:A1":"TEST-PUMP","1:B1":"Фильтр","1:F1":"private-other"}]
    assert admin.chief.get(BASE+"?group_books=true").json()["external_release_all"] is True
    with engine.connect() as conn:
        assert conn.scalar(text("""SELECT count(*) FROM workbook_analysis_runs
            WHERE site_id=:site AND source_sha256=:sha AND external_consent"""),
            dict(ids,sha=sha256(data).hexdigest()))==1


def test_scoped_header_rules_rebuild_changed_rows_and_recheck_old_release(registration,monkeypatch):
    import json
    from hashlib import sha256
    from io import BytesIO
    from openpyxl import Workbook
    from app.integration import document_worker as worker
    from app.document_analysis.gigachat import GigaChat
    from app.document_analysis.engineering import EngineeringDocument
    from tests.backend.test_document_analysis_api import BASE,MIME
    _,engine,admin,ids=registration
    monkeypatch.setenv("GIGACHAT_CREDENTIALS","synthetic-only")
    monkeypatch.setenv("FIXRATE_LLM_LOCAL_ONLY","0")
    monkeypatch.setenv("DOCUMENT_AI_PROVIDER","gigachat")
    calls=[]
    def analyze(self,anchors,**kwargs):
        calls.append(anchors)
        assert anchors["1:A1"]=="Что проверить" and anchors["1:B1"]=="Как часто"
        return EngineeringDocument(entities=[],relations=[],ambiguities=[],rules=[
            dict(kind="operation",key="1:A1",last_row=41,fields=[dict(field="periodicity",anchor="1:B1")])
        ]),"a"*64
    monkeypatch.setattr(GigaChat,"interpret",analyze)
    policy={}
    for version in range(3):
        if version==2:
            policy.clear()
        book=Workbook()
        book.active.append(["Что проверить","Как часто"])
        for i in range(40):
            book.active.append([f"Inspect {i} v{version}","1/год"])
        out=BytesIO()
        book.save(out)
        data=out.getvalue()
        checksum=sha256(data).hexdigest()
        policy[checksum]={"technical":[f"1:{c}{i}" for c in "AB" for i in range(1,42)]}
        monkeypatch.setenv("DOCUMENT_AI_RELEASES",json.dumps({str(ids["site"]):policy}))
        response=admin.chief.post(BASE,data=dict(request_id=str(uuid4()),external_consent="true"),
                                  files={"file":("source.xlsx",data,MIME)})
        identity=response.json()["items"][0]["analysis_id"]
        assert worker.process(engine,worker.claim(engine,site_id=ids["site"],external=True))
        result=admin.chief.get(BASE+"/"+identity).json()["manifest"]
        assert result["mapped"]==80 and result["reused_blocks"]==int(version==1)
        with engine.connect() as conn:
            node=conn.scalar(text("""SELECT node FROM workbook_analysis_blocks WHERE analysis_id=:id
                AND node->'evidence'->>'address'='A32'"""),dict(id=identity))
            assert node["value"]==f"Inspect 30 v{version}" and node["evidence"]["sha256"]==checksum
    assert len(calls)==2


@pytest.mark.parametrize("stop",["before","after",None])
def test_dispatch_fence_and_unknown_billing(registration,monkeypatch,stop):
    import json,time,httpx
    from hashlib import sha256
    from app.integration import document_worker as worker
    from app.document_analysis.gigachat import GigaChat
    from tests.backend.test_document_analysis_api import BASE,MIME
    _,engine,admin,ids=registration
    data=source()
    monkeypatch.setenv("GIGACHAT_CREDENTIALS","synthetic-only")
    monkeypatch.setenv("FIXRATE_LLM_LOCAL_ONLY","0")
    monkeypatch.setenv("DOCUMENT_AI_PROVIDER","gigachat")
    monkeypatch.setenv("DOCUMENT_AI_RELEASES",json.dumps({str(ids["site"]):{
        sha256(data).hexdigest():{"technical":["1:B2"]}}}))
    calls=[]
    def respond(request):
        if request.url.path.endswith("/oauth"):
            return httpx.Response(200,json=dict(access_token="synthetic",expires_at=int(time.time()+3600)*1000))
        if request.url.path.endswith("/models"):
            return httpx.Response(200,json={"data":[{"id":"GigaChat-2-Max"}]})
        calls.append(True)
        if stop=="after":
            assert admin.chief.post(path+"/cancel",json=body()).status_code==200
        raise httpx.ReadTimeout("synthetic")
    monkeypatch.setattr(worker,"GigaChat",lambda settings:GigaChat(settings,transport=httpx.MockTransport(respond)))
    response=admin.chief.post(BASE,data=dict(request_id=str(uuid4()),external_consent="true"),
                              files={"file":("source.xlsx",data,MIME)})
    path=BASE+"/"+response.json()["items"][0]["analysis_id"]
    def body():
        return dict(request_id=str(uuid4()),expected_revision=admin.chief.get(path).json()["revision"])
    reserve=worker._reserve
    def interrupt(*args):
        reserve(*args)
        if stop=="before":
            assert admin.chief.post(path+"/cancel",json=body()).status_code==200
    monkeypatch.setattr(worker,"_reserve",interrupt)
    worker.process(engine,worker.claim(engine,site_id=ids["site"]))
    if stop=="before":
        assert not calls and admin.chief.get(path).json()["state"]=="cancelled"
    else:
        assert len(calls)==1 and admin.chief.get(path).json()["error_code"]=="EXTERNAL_OUTCOME_UNKNOWN"
        assert admin.chief.post(path+"/retry",json=body()|dict(external_consent=True)).status_code==409
        assert admin.chief.post(BASE,data=dict(request_id=str(uuid4()),external_consent="true"),
                                files={"file":("renamed.xlsx",data,MIME)}).status_code==409
        failed=admin.chief.get(path).json()
        recovery=dict(request_id=str(uuid4()),book_id=failed["book_id"],version=failed["version"],
                      source_sha256=failed["source_sha256"],include_analysis=True,external_consent=False)
        local=admin.chief.post(BASE+"/existing",json=recovery)
        assert local.status_code==202 and admin.chief.post(BASE+"/existing",json=recovery).json()==local.json()
        assert worker.process(engine,worker.claim(engine,site_id=ids["site"]))
        assert admin.chief.get(BASE+"/"+local.json()["analysis_id"]).json()["manifest"]["provider"]=="local"
        assert len(calls)==1 and admin.chief.post(path+"/retry",json=body()|dict(external_consent=True)).status_code==409
        if stop is None:
            request=body()|dict(external_consent=True,accept_duplicate_charge=True)
            approved=admin.chief.post(path+"/retry",json=request)
            assert approved.status_code==202 and approved.json()==admin.chief.post(path+"/retry",json=request).json()
            assert worker.process(engine,worker.claim(engine,site_id=ids["site"]))
            assert len(calls)==2
            assert admin.chief.post(path+"/retry",json={**request,"request_id":str(uuid4())}).status_code==409


def test_site_model_is_used_for_external_document_analysis(registration, monkeypatch):
    import json
    import httpx
    from hashlib import sha256
    from io import BytesIO
    from time import time
    from openpyxl import Workbook
    from app.integration import document_worker as worker
    from app.document_analysis.gigachat import GigaChat
    from tests.backend.test_document_analysis_api import BASE, MIME
    _, engine, admin, ids = registration
    with engine.begin() as conn:
        conn.execute(text("""INSERT INTO site_ai_settings(site_id,model,updated_by)
            VALUES (:site,'GigaChat-2-Pro',:chief)"""), ids)
    book = Workbook()
    sheet = book.active
    sheet.title = "data"
    sheet.append(["TEST-SITE-MODEL-PUMP", "Фильтр"])
    output = BytesIO()
    book.save(output)
    data = output.getvalue()
    monkeypatch.setenv("DOCUMENT_AI_RELEASES", json.dumps({str(ids["site"]): {sha256(data).hexdigest(): {"technical": ["1:A1", "1:B1"]}}}))
    monkeypatch.setenv("GIGACHAT_CREDENTIALS", "synthetic-only")
    monkeypatch.setenv("FIXRATE_LLM_LOCAL_ONLY", "0")
    monkeypatch.setenv("DOCUMENT_AI_PROVIDER", "gigachat")
    monkeypatch.setenv("GIGACHAT_MAX_RETRIES", "0")
    captured = {}
    original = worker.GigaChat

    def respond(request):
        if request.url.path.endswith("/oauth"):
            return httpx.Response(200, json=dict(access_token="synthetic", expires_at=int(time() + 3600) * 1000))
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "GigaChat-2-Max"}, {"id": "GigaChat-2-Pro"}]})
        assert json.loads(request.content)["model"] == "GigaChat-2-Pro"
        content = dict(entities=[dict(id="p",anchor="1:A1", quote="TEST-SITE-MODEL-PUMP", kind="equipment",fields=[])],
                       relations=[],rules=[],ambiguities=[])
        return httpx.Response(200, json=dict(usage=dict(total_tokens=10), choices=[
            dict(finish_reason="stop", message=dict(content=json.dumps(content)))]))

    def factory(settings):
        captured["model"] = settings.model
        captured["column_model"] = settings.column_model
        return original(settings, transport=httpx.MockTransport(respond))

    monkeypatch.setattr(worker, "GigaChat", factory)
    response = admin.chief.post(BASE, data=dict(request_id=str(uuid4()), external_consent="true"),
                                files={"file": ("site-model.xlsx", data, MIME)})
    assert response.status_code == 202, response.text
    analysis = response.json()["items"][0]["analysis_id"]
    assert worker.process(engine, worker.claim(engine, site_id=ids["site"], external=True))
    assert captured == {"model": "GigaChat-2-Pro", "column_model": "GigaChat-2-Pro"}
    assert admin.chief.get(f"{BASE}/{analysis}").json()["manifest"]["provider"] == "gigachat"


def test_possibly_billed_claim_cannot_be_taken_over(registration):
    from app.integration.document_worker import claim
    register,engine,_,ids=registration
    register(uuid4(),[("book.xlsx",source())])
    job=claim(engine,site_id=ids["site"])
    with engine.begin() as conn:
        conn.execute(text("""UPDATE workbook_analysis_runs SET lease_until=now()-interval '1 second',
            manifest=jsonb_build_object('external_requests',1) WHERE analysis_id=:analysis_id"""),job)
    assert claim(engine,site_id=ids["site"]) is None
    with engine.connect() as conn:
        assert conn.execute(text("""SELECT state,error_code FROM workbook_analysis_runs
            WHERE analysis_id=:analysis_id"""),job).one()==("failed","EXTERNAL_OUTCOME_UNKNOWN")


def test_external_transport_stays_disabled_without_scoped_release_policy(registration, monkeypatch):
    from app.integration import document_worker, document_analyses
    from app.document_analysis.gigachat import Claim, Relation, Reply
    from app.integration.projections import Views
    from app.security.sessions import Principal
    from tests.backend.test_runtime_integration import runtime
    register, engine, admin, ids = registration
    app = admin.chief.app
    principal = Principal(ids["chief"],ids["site"],"chief_engineer","Test","test@example.test","Test","UTC")
    calls=[]
    class MockAI:
        def __init__(self,settings):pass
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def analyze(self,anchors,*,allowed,budget,cancel):
            assert allowed is True
            calls.append(anchors)
            claims=[Claim(anchor=key,quote="Насос",kind="equipment")
                    for key,value in anchors.items() if "Насос" in value]
            claims += [Claim(anchor=key,quote="2,50",kind="price")
                       for key,value in anchors.items() if value=="2,50"]
            relations = [Relation(source_anchor=claims[0].anchor,source_quote="Насос",
                                  target_anchor=claims[1].anchor,target_quote="2,50",kind="references")] if len(claims)==2 else []
            return Reply(claims=claims,relations=relations,total_tokens=20)
    monkeypatch.setattr(document_worker,"GigaChat",MockAI)
    monkeypatch.setenv("GIGACHAT_CREDENTIALS","synthetic-only")
    monkeypatch.setenv("FIXRATE_LLM_LOCAL_ONLY","0")
    with app.state.factory() as session:
        private,=document_analyses.register_batch(Views(session,app.state.models,principal),uuid4(),
                                                   [("source.xlsx",source())],external_consent=True)
    job=document_worker.claim(engine,site_id=ids["site"])
    assert document_worker.process(engine,job) and not calls
    with engine.connect() as conn:
        result=conn.execute(text("""SELECT manifest,state FROM workbook_analysis_runs
            WHERE site_id=:site AND analysis_id=:id"""),dict(ids,id=private["analysis_id"])).mappings().one()
        assert result["manifest"]["provider"]=="local"
        assert "EXTERNAL_SCOPE_POLICY_REQUIRED" in result["manifest"]["issues"]
        nodes=conn.scalars(text("SELECT node FROM workbook_analysis_blocks WHERE site_id=:site"),ids).all()
        assert any(n.get("value")=="Насос" and n["status"]=="review" for n in nodes)
    register(uuid4(),[("local.xlsx",source()+b"local")])
    calls.clear()
    assert document_worker.process(engine,document_worker.claim(engine,site_id=ids["site"]))
    assert calls==[]


def test_approved_external_analysis_without_key_uses_local_fallback(registration, monkeypatch):
    from app.integration import document_worker, document_analyses
    from app.integration.projections import Views
    from app.security.sessions import Principal
    register, engine, admin, ids = registration
    monkeypatch.delenv("GIGACHAT_CREDENTIALS",raising=False)
    monkeypatch.setenv("FIXRATE_LLM_LOCAL_ONLY","0")
    monkeypatch.setattr(document_worker,"GigaChat",lambda *_: pytest.fail("external provider initialized"))
    principal=Principal(ids["chief"],ids["site"],"chief_engineer","Test","test@example.test","Test","UTC")
    with admin.chief.app.state.factory() as session:
        document_analyses.register_batch(Views(session,admin.chief.app.state.models,principal),
                                          uuid4(),[("source.xlsx",source())],external_consent=True)
    assert document_worker.process(engine,document_worker.claim(engine,site_id=ids["site"]))
    with engine.connect() as conn:
        manifest=conn.scalar(text("SELECT manifest FROM workbook_analysis_runs WHERE site_id=:site"),ids)
        assert manifest["provider"]=="local" and "EXTERNAL_NOT_CONFIGURED" in manifest["issues"]


@pytest.mark.parametrize("retry",[False,True])
def test_batch_links_only_verified_registry_rows_after_last_file(registration,retry):
    from io import BytesIO
    from openpyxl import Workbook
    from app.integration.document_worker import claim,process
    register,engine,admin,ids=registration
    equipment=uuid4()
    with engine.begin() as conn:
        system=conn.scalar(text("SELECT code FROM engineering_systems WHERE site_id=:site AND system_id=:system"),ids)
        conn.execute(text("""INSERT INTO equipment(equipment_id,site_id,system_id,asset_code,name)
            VALUES (:id,:site,:system,'TEST-100','TEST ONLY')"""),dict(ids,id=equipment))
    files=[]
    for i in range(2):
        book=Workbook()
        book.active.title=f"Реестр {i}"
        book.active.append(["Код системы","Инвентарный номер","Название","ID здания"])
        book.active.append([system,"TEST-100","TEST ONLY",str(ids["site"])])
        book.active.append([system,"TEST-100","TEST ONLY",str(uuid4())])
        data=BytesIO()
        book.save(data)
        files.append((f"test{i}.xlsx",data.getvalue()))
    register(uuid4(),files)
    register(uuid4(),files[:1])
    register(uuid4(),files[1:])
    for expected in (0,2):
        if retry and expected:
            from tests.backend.test_document_analysis_api import BASE
            runs=admin.chief.get(BASE).json()["items"]
            waiting,=[r for r in runs if r["state"]=="queued"]
            path=BASE+"/"+waiting["analysis_id"]
            cancelled=admin.chief.post(path+"/cancel",json=dict(request_id=str(uuid4()),
                expected_revision=waiting["revision"])).json()
            body=dict(request_id=str(uuid4()),expected_revision=cancelled["revision"])
            again=admin.chief.post(path+"/retry",json=body)
            assert again.status_code==202 and admin.chief.post(path+"/retry",json=body).json()==again.json()
        assert process(engine,claim(engine,site_id=ids["site"]))
        with engine.connect() as conn:
            links=conn.execute(text("""SELECT row_number,equipment_id FROM source_workbook_equipment
                WHERE site_id=:site"""),ids).all()
            assert links==[(2,equipment)]*expected
            assert conn.scalar(text("""SELECT count(*) FROM audit_events WHERE site_id=:site
                AND action='link_document_evidence'"""),ids)==expected
            assert conn.scalar(text("SELECT revision FROM equipment WHERE equipment_id=:id"),{"id":equipment})==1


def test_local_stage_reconciles_exact_codes_as_review_only(registration):
    from io import BytesIO
    from openpyxl import Workbook
    from app.integration.document_worker import claim,process
    register,engine,_,ids=registration
    book=Workbook()
    book.active["A1"]="TEST-EXACT-101"
    output=BytesIO()
    book.save(output)
    with engine.begin() as conn:
        conn.execute(text("""INSERT INTO equipment(equipment_id,site_id,system_id,asset_code,name)
            VALUES (:id,:site,:system,'TEST-EXACT-101','TEST ONLY')"""),dict(ids,id=uuid4()))
    item,=register(uuid4(),[("input.xlsx",output.getvalue())])
    assert process(engine,claim(engine,site_id=ids["site"]))
    with engine.connect() as conn:
        nodes=conn.scalars(text("""SELECT node FROM workbook_analysis_blocks WHERE site_id=:site
            AND analysis_id=:id"""),dict(ids,id=item["analysis_id"])).all()
        assert any(n.get("value")=="TEST-EXACT-101" and n["kind"]=="equipment" and n["status"]=="review" for n in nodes)
        assert conn.scalar(text("SELECT count(*) FROM equipment WHERE site_id=:site"),ids)==1
