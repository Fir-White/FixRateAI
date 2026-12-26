"""Authenticated document-analysis API; all data and databases are synthetic."""
from uuid import uuid4
import pytest

from tests.backend.test_document_extraction import source
from tests.backend.test_management import managed
from tests.backend.test_runtime_integration import runtime, PREFIX
from tests.backend.test_workbooks import workbook_site, upload
from tests.backend.test_assistant import assistant_case, thread, proposal, confirm, rpc
from tests.backend.test_assistant_capabilities import upload as attach

BASE = PREFIX + "/document-analyses"
MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def test_batch_lifecycle_and_site_authorization(workbook_site, monkeypatch):
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE", "mvp")
    engine, _, admin, login, ids = workbook_site
    from sqlalchemy import text
    try:
        data = source()
        key = str(uuid4())
        files = [("file",("a.xlsx",data,MIME)),("file",("b.xlsx",data+b"next",MIME))]
        first = admin.chief.post(BASE,data={"request_id":key},files=files)
        assert first.status_code == 202, first.text
        items = first.json()["items"]
        assert len(items)==2
        assert admin.chief.post(BASE,data={"request_id":key},files=files).json()["items"] == items
        assert admin.chief.get(BASE).json()["total"] == 2
        overview=admin.chief.get(BASE+"?overview=true").json()["overview"]
        assert overview["members"]>0 and overview["systems"]>=0
        analysis = items[0]["analysis_id"]
        path = f"{BASE}/{analysis}"
        record = admin.chief.get(path)
        assert record.status_code == 200 and record.json()["state"]=="queued"
        assert admin.get(path).status_code in (403,404)
        cancel = admin.chief.post(path+"/cancel",json={"expected_revision":record.json()["revision"],"request_id":str(uuid4())})
        assert cancel.status_code == 200 and cancel.json()["state"]=="cancelled"
        assert admin.chief.get(path).json()["state"]=="cancelled"
        assert admin.chief.post(path+"/cancel",json={"expected_revision":1,"request_id":str(uuid4())}).status_code == 409
        retry_key = str(uuid4())
        retry_body = {"expected_revision":cancel.json()["revision"],"request_id":retry_key}
        retry = admin.chief.post(path+"/retry",json=retry_body)
        assert retry.status_code == 202 and retry.json()["analysis_id"] != analysis
        assert admin.chief.post(path+"/retry",json=retry_body).json() == retry.json()
        assert admin.chief.get(BASE).json()["total"] == 3
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM workbook_analysis_runs WHERE site_id=:site"),ids)


def test_assistant_batch_uses_owned_attachments_and_confirmation(workbook_site, assistant_case, monkeypatch):
    from sqlalchemy import text
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE", "mvp")
    engine, _, admin, _, ids = workbook_site
    try:
        chat = thread(admin.chief)
        first = attach(admin.chief,chat,source())
        second = attach(admin.chief,chat,source()+b"2")
        action = proposal(admin.chief,chat,"document_analysis_create",
                          dict(body=dict(request_id=str(uuid4()),file=[first["attachment_id"],second["attachment_id"]])))
        assert admin.chief.get(BASE).json()["total"] == 0
        result = confirm(admin.chief,action).json()
        assert result["status"] == "succeeded" and result["result"]["verification"]["status"] == "confirmed"
        assert admin.chief.get(BASE).json()["total"] == 2
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM workbook_analysis_runs WHERE site_id=:site"),ids)


def test_explicit_existing_version_keeps_its_exact_sha(workbook_site,monkeypatch):
    from hashlib import sha256
    from sqlalchemy import text
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE", "mvp")
    engine, _, admin, _, ids = workbook_site
    content = source()
    try:
        book = upload(admin.chief,content).json()["book_id"]
        body = dict(request_id=str(uuid4()),book_id=book,version=1,source_sha256=sha256(content).hexdigest())
        reply = admin.chief.post(BASE+"/existing",json=body)
        assert reply.status_code == 202 and reply.json()["version"] == 1
        assert admin.chief.post(BASE+"/existing",json=body).json() == reply.json()
        assert admin.chief.post(BASE+"/existing",json=body|{"source_sha256":"0"*64}).status_code == 409
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM workbook_analysis_runs WHERE site_id=:site"),ids)


def test_assistant_never_sees_source_sheet_names(workbook_site,assistant_case,monkeypatch):
    from sqlalchemy import text
    from app.integration.document_worker import claim,process
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE","mvp")
    engine, _, admin, _, ids = workbook_site
    try:
        response = admin.chief.post(BASE,data={"request_id":str(uuid4())},
            files={"file":("source.xlsx",source(),MIME)})
        item, = response.json()["items"]
        assert process(engine,claim(engine,site_id=ids["site"]))
        assert "Данные" in admin.chief.get(BASE+"/"+item["analysis_id"]).text
        candidates = admin.chief.get(BASE+"/"+item["analysis_id"]+"/candidates")
        assert candidates.status_code == 200
        assert candidates.json()["total"] >= 1
        assert any(row["evidence"]["address"]=="B2" and row["status"]=="review"
                   for row in candidates.json()["items"])
        assert admin.get(BASE+"/"+item["analysis_id"]+"/candidates").status_code in (403,404)
        for name,args in (("document_analysis_list",{}),
                          ("document_analysis_read",dict(path=dict(analysis_id=item["analysis_id"]))),
                          ("document_analysis_candidates",dict(path=dict(analysis_id=item["analysis_id"])))):
            result = rpc(admin.chief,"tools/call",dict(name=name,arguments=args)).json()
            assert "Данные" not in str(result)
            assert "Насос" not in str(result)
            assert result["result"]["isError"] is False
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM workbook_analysis_runs WHERE site_id=:site"),ids)


def test_assistant_recovers_cancel_after_lost_response(workbook_site,assistant_case,monkeypatch):
    from sqlalchemy import text
    from app.assistant import service
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE","mvp")
    engine, _, admin, _, ids = workbook_site
    try:
        created = admin.chief.post(BASE,data={"request_id":str(uuid4())},
            files={"file":("source.xlsx",source(),MIME)}).json()["items"][0]
        chat = thread(admin.chief)
        action = proposal(admin.chief,chat,"document_analysis_cancel",
            dict(path=dict(analysis_id=created["analysis_id"]),
                 body=dict(request_id=str(uuid4()),expected_revision=1)))
        invoke = service.invoke
        async def lose(app,tool,*args,**kwargs):
            value = await invoke(app,tool,*args,**kwargs)
            if tool.name == "document_analysis_cancel":
                raise RuntimeError("synthetic lost response")
            return value
        monkeypatch.setattr(service,"invoke",lose)
        assert confirm(admin.chief,action).json()["status"] == "uncertain"
        assert admin.chief.get(BASE+"/"+created["analysis_id"]).json()["state"] == "cancelled"
        monkeypatch.setattr(service,"invoke",invoke)
        recovered = confirm(admin.chief,action).json()
        assert recovered["status"] == "succeeded"
        assert recovered["result"]["verification"]["status"] == "confirmed"
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM workbook_analysis_runs WHERE site_id=:site"),ids)


def test_late_error_does_not_overwrite_reconciled_action(workbook_site,assistant_case,monkeypatch):
    from sqlalchemy import text
    from app.assistant import service
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE","mvp")
    engine, _, admin, _, ids = workbook_site
    try:
        created=admin.chief.post(BASE,data={"request_id":str(uuid4())},
            files={"file":("source.xlsx",source(),MIME)}).json()["items"][0]
        chat=thread(admin.chief)
        action=proposal(admin.chief,chat,"document_analysis_cancel",
            dict(path=dict(analysis_id=created["analysis_id"]),body=dict(request_id=str(uuid4()),expected_revision=1)))
        invoke=service.invoke
        async def delayed(app,tool,*args,**kwargs):
            value=await invoke(app,tool,*args,**kwargs)
            if tool.name=="document_analysis_cancel":
                with engine.begin() as conn:
                    conn.execute(text("""UPDATE assistant_actions SET status='succeeded',
                        result='{"verification":{"status":"confirmed"}}'::jsonb WHERE action_id=:id"""),
                        dict(id=action["action_id"]))
                raise RuntimeError("late synthetic transport failure")
            return value
        monkeypatch.setattr(service,"invoke",delayed)
        assert confirm(admin.chief,action).json()["status"]=="succeeded"
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM workbook_analysis_runs WHERE site_id=:site"),ids)


def test_assistant_recovers_batch_after_response_loss(workbook_site,assistant_case,monkeypatch):
    from sqlalchemy import text
    from app.assistant import service
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE","mvp")
    engine, _, admin, _, ids = workbook_site
    try:
        chat=thread(admin.chief)
        attachment=attach(admin.chief,chat,source(),name='TEST "quoted".xlsx')
        with engine.begin() as conn:
            conn.execute(text("UPDATE assistant_attachments SET original_name=:name WHERE attachment_id=:id"),
                         dict(name='TEST "quoted".xlsx',id=attachment["attachment_id"]))
        action=proposal(admin.chief,chat,"document_analysis_create",
            dict(body=dict(request_id=str(uuid4()),file=[attachment["attachment_id"]])))
        invoke=service.invoke
        async def lose(app,tool,*args,**kwargs):
            value=await invoke(app,tool,*args,**kwargs)
            if tool.name=="document_analysis_create":
                raise RuntimeError("synthetic lost response")
            return value
        monkeypatch.setattr(service,"invoke",lose)
        assert confirm(admin.chief,action).json()["status"]=="uncertain"
        monkeypatch.setattr(service,"invoke",invoke)
        assert confirm(admin.chief,action).json()["status"]=="succeeded"
        assert admin.chief.get(BASE).json()["total"]==1
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM workbook_analysis_runs WHERE site_id=:site"),ids)


def test_late_definitive_rejection_replaces_uncertain_not_succeeded(workbook_site,assistant_case,monkeypatch):
    from sqlalchemy import text
    from fastapi import HTTPException
    from app.assistant import service
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE","mvp")
    engine, _, admin, _, ids = workbook_site
    try:
        created=admin.chief.post(BASE,data={"request_id":str(uuid4())},
            files={"file":("source.xlsx",source(),MIME)}).json()["items"][0]
        chat=thread(admin.chief)
        action=proposal(admin.chief,chat,"document_analysis_cancel",
            dict(path=dict(analysis_id=created["analysis_id"]),body=dict(request_id=str(uuid4()),expected_revision=1)))
        invoke=service.invoke
        async def delayed(app,tool,*args,**kwargs):
            if tool.name=="document_analysis_cancel":
                with engine.begin() as conn:
                    conn.execute(text("UPDATE assistant_actions SET status='uncertain' WHERE action_id=:id"),
                                 dict(id=action["action_id"]))
                raise HTTPException(409,"TEST revision conflict")
            return await invoke(app,tool,*args,**kwargs)
        monkeypatch.setattr(service,"invoke",delayed)
        assert confirm(admin.chief,action).json()["status"]=="failed"
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM workbook_analysis_runs WHERE site_id=:site"),ids)


@pytest.mark.parametrize("operation",["document_analysis_existing","document_analysis_retry"])
def test_assistant_document_recovery_rechecks_revoked_role(workbook_site,assistant_case,monkeypatch,operation):
    from hashlib import sha256
    from sqlalchemy import text
    from app.assistant import service
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE","mvp")
    engine, _, admin, _, ids = workbook_site
    try:
        data=source()
        book=upload(admin.chief,data).json()["book_id"]
        chat=thread(admin.chief)
        args=dict(body=dict(request_id=str(uuid4()),book_id=book,version=1,source_sha256=sha256(data).hexdigest()))
        if operation=="document_analysis_retry":
            run=admin.chief.post(BASE+"/existing",json=args["body"]).json()
            cancelled=admin.chief.post(BASE+"/"+run["analysis_id"]+"/cancel",
                json=dict(request_id=str(uuid4()),expected_revision=run["revision"])).json()
            args=dict(path=dict(analysis_id=run["analysis_id"]),
                      body=dict(request_id=str(uuid4()),expected_revision=cancelled["revision"]))
        action=proposal(admin.chief,chat,operation,args)
        invoke=service.invoke
        async def lose(app,tool,*args,**kwargs):
            value=await invoke(app,tool,*args,**kwargs)
            if tool.name==operation:raise RuntimeError("synthetic lost response")
            return value
        monkeypatch.setattr(service,"invoke",lose)
        assert confirm(admin.chief,action).json()["status"]=="uncertain"
        monkeypatch.setattr(service,"invoke",invoke)
        with engine.begin() as conn:
            conn.execute(text("UPDATE site_memberships SET role='engineer' WHERE site_id=:site AND user_id=:chief"),ids)
        denied=confirm(admin.chief,action)
        assert denied.status_code in (401,403,404,409)
        with engine.begin() as conn:
            conn.execute(text("UPDATE site_memberships SET role='chief_engineer' WHERE site_id=:site AND user_id=:chief"),ids)
        assert confirm(admin.chief,action).json()["status"]=="succeeded"
        with engine.connect() as conn:
            assert conn.scalar(text("SELECT count(*) FROM workbook_analysis_runs WHERE site_id=:site"),ids)==(
                2 if operation=="document_analysis_retry" else 1)
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM workbook_analysis_runs WHERE site_id=:site"),ids)


def test_external_processing_requires_visible_per_request_consent(workbook_site,assistant_case,monkeypatch):
    from sqlalchemy import text
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE","mvp")
    engine, _, admin, _, ids = workbook_site
    try:
        chat=thread(admin.chief)
        first=attach(admin.chief,chat,source())
        action=proposal(admin.chief,chat,"document_analysis_create",dict(body=dict(
            request_id=str(uuid4()),file=[first["attachment_id"]],external_consent=True)))
        assert "GigaChat" in action["explanation"] and "передан" in action["explanation"]
        assert admin.chief.get(BASE).json()["total"]==0
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM workbook_analysis_runs WHERE site_id=:site"),ids)


def test_repeating_external_attempt_requires_new_explicit_consent(workbook_site,monkeypatch):
    from sqlalchemy import text
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE","mvp")
    engine, _, admin, _, ids = workbook_site
    try:
        data=dict(request_id=str(uuid4()),external_consent="true")
        reply=admin.chief.post(BASE,data=data,files={"file":("source.xlsx",source(),MIME)})
        assert reply.status_code==409
        assert admin.chief.get(BASE).json()["total"]==0
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM workbook_analysis_runs WHERE site_id=:site"),ids)
