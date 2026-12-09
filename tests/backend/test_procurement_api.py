"""Demand is scoped to exact persisted versions, with atomic absolute updates."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
import asyncio
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import text

from tests.backend.test_draft_plans import prepare, save
from tests.backend.test_management import managed, join
from tests.backend.test_runtime_integration import runtime, login as runtime_login
from tests.backend.test_registry import install
from tests.backend.test_procurement_estimate import command

PREFIX="/api/v1/maintenance"


def setup_sheet(managed):
    admin,eq,_,_,_,request=prepare(managed)
    record,_,preview=save(admin,request)
    path=f"{PREFIX}/procurement/{record['draft_id']}/versions/1"
    source=dict(kind="occurrence",occurrence_id=preview["items"][0]["occurrence_id"],equipment_id=eq["equipment_id"])
    return admin,eq,record,path,source


def put(client,path,body):
    return client.put(path+"/lines",json=body)


def test_absent_sheet_is_explicit_then_two_sources_aggregate_and_replay_is_absolute(managed):
    engine,_,_,_,ids=managed
    admin,eq,record,path,source=setup_sheet(managed)
    before=admin.chief.get(path)
    assert before.status_code==404
    first=command(source=source)
    one=put(admin.chief,path,first)
    assert one.status_code==200,one.text
    saved=one.json()
    assert saved["sheet_revision"]==1 and saved["line"]["line_revision"]==1
    part=install(admin.chief,eq,installed_on=date.today().isoformat())
    second=command(expected_sheet_revision=1,source=dict(kind="component",component_id=part["component_id"]),
        quantity="3")
    two=put(admin.chief,path,second)
    assert two.status_code==200,two.text
    read=admin.chief.get(path+"?view=groups&limit=1")
    assert read.status_code==200,read.text
    result=read.json()
    assert result["horizon_totals"]["total_amount"]=="500.00"
    assert result["items"][0]["quantity"]=="5.000" and result["total"]==1
    replay=put(admin.chief,path,first)
    assert replay.status_code==200 and replay.json()==saved
    assert put(admin.chief,path,first | dict(quantity="4")).status_code==409
    assert put(admin.chief,path,first | dict(idempotency_key=str(uuid4()))).status_code==409
    again=put(admin.chief,path,first | dict(idempotency_key=str(uuid4()),expected_sheet_revision=2))
    assert again.status_code==200 and again.json()["line"]["line_revision"]==2
    assert admin.chief.get(path+"?view=groups").json()["items"][0]["quantity"]=="5.000"
    with engine.connect() as conn:
        args=dict(site=ids["site"],draft=record["draft_id"])
        assert conn.scalar(text("SELECT count(*) FROM procurement_sheets WHERE site_id=:site AND draft_id=:draft"),args)==1
        assert conn.scalar(text("SELECT count(*) FROM procurement_line_versions l JOIN procurement_sheets s USING(site_id,sheet_id) WHERE s.site_id=:site AND s.draft_id=:draft"),args)==3
        assert conn.scalar(text("SELECT count(*) FROM audit_events WHERE site_id=:site AND entity_type='procurement_sheets'"),args)==3


def test_unknown_prices_and_dates_survive_month_filter_pagination_and_history(managed):
    admin,_,_,path,source=setup_sheet(managed)
    first=put(admin.chief,path,command(source=source)).json()
    for revision,code,needed in [(1,"B","2027-05-12"),(2,"C",None)]:
        response=put(admin.chief,path,command(source=source,expected_sheet_revision=revision,item_code=code,
            needed_on=needed,unit_price=None,price_basis=None,price_on=None))
        assert response.status_code==200,response.text
    result=admin.chief.get(path+"?month=2027-04&limit=1").json()
    assert result["total"]==2 and len(result["items"])==1
    assert result["totals"]["known_subtotal"]=="200.00" and result["totals"]["total_amount"] is None
    assert result["horizon_totals"]["missing_price_count"]==2 and result["horizon_totals"]["line_count"]==3
    assert admin.chief.get(path+"?month=2028-04").json()["total"]==1
    assert admin.chief.get(path+"?month=2027-13").status_code==422
    key=first["line"]["source_key"]
    history=admin.chief.get(path+"/history?source_key="+key)
    assert history.status_code==200 and history.json()["total"]==1
    off=put(admin.chief,path,command(source=source,expected_sheet_revision=3,active=False))
    assert off.status_code==200,off.text
    assert admin.chief.get(path).json()["horizon_totals"]["line_count"]==2
    history=admin.chief.get(path+"/history?source_key="+key).json()
    assert [item["line_revision"] for item in history["items"]]==[2,1]
    assert [item["active"] for item in history["items"]]==[False,True]


def test_versions_never_merge_and_plan_orders_and_original_sources_are_unchanged(managed):
    engine,_,_,_,ids=managed
    admin,_,record,path,source=setup_sheet(managed)
    tables=("planning_draft_versions","work_orders","schedule_entries","work_assignments",
        "regulation_catalog_imports","catalog_operation_decisions")
    # Exact rows, not merely counts: procurement must not touch plan or normative data.
    with engine.connect() as conn:
        before={table:conn.scalar(text(f"SELECT coalesce(jsonb_agg(to_jsonb(t) ORDER BY to_jsonb(t)::text),'[]') FROM {table} t WHERE site_id=:site"),dict(site=ids["site"])) for table in tables}
    response=put(admin.chief,path,command(source=source))
    assert response.status_code==200,response.text
    with engine.connect() as conn:
        unchanged={table:conn.scalar(text(f"SELECT coalesce(jsonb_agg(to_jsonb(t) ORDER BY to_jsonb(t)::text),'[]') FROM {table} t WHERE site_id=:site"),dict(site=ids["site"])) for table in tables}
    assert unchanged==before
    # Another independently saved scenario has no inherited sheet.
    with engine.connect() as conn:
        request=conn.scalar(text("SELECT source_snapshot#>'{input}' FROM planning_draft_versions WHERE site_id=:site AND draft_id=:draft AND revision=1"),
            dict(site=ids["site"],draft=record["draft_id"]))
    alternative,_,_=save(admin,request)
    other=f"{PREFIX}/procurement/{alternative['draft_id']}/versions/1"
    assert admin.chief.get(other).status_code==404
    assert admin.chief.get(path.replace("/versions/1","/versions/2")).status_code==404
    with engine.connect() as conn:
        after={table:conn.scalar(text(f"SELECT coalesce(jsonb_agg(to_jsonb(t) ORDER BY to_jsonb(t)::text),'[]') FROM {table} t WHERE site_id=:site"),dict(site=ids["site"])) for table in tables}
    # Alternative creation legitimately adds data; compare the captured original records.
    for table,rows in before.items():
        assert all(row in after[table] for row in rows)
    assert before["work_orders"]==after["work_orders"] and before["schedule_entries"]==after["schedule_entries"]


@pytest.mark.parametrize("profile",["legacy","mvp"])
def test_exact_role_gates_foreign_sources_and_revoked_retry(managed,monkeypatch,profile):
    engine,app,_,_,ids=managed
    admin,eq,_,path,source=setup_sheet(managed)
    director=join(managed,"director")
    engineer=join(managed,"engineer")
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE",profile)
    body=command(source=source)
    assert put(admin.chief,path,body).status_code==200
    with closing(managed[3](director[1])) as reader:
        assert reader.get(path).status_code==200
        assert put(reader,path,body).status_code==403
    with closing(managed[3](engineer[1])) as reader:
        assert reader.get(path).status_code==403
        assert put(reader,path,body).status_code==403
    assert admin.get(path).status_code==403  # admin is not the confirming chief.
    assert put(admin,path,body).status_code==403
    false=dict(source,occurrence_id=str(uuid4()))
    assert put(admin.chief,path,command(source=false,expected_sheet_revision=1)).status_code==422
    false=dict(source,equipment_id=str(uuid4()))
    assert put(admin.chief,path,command(source=false,expected_sheet_revision=1)).status_code==422
    assert put(admin.chief,path,command(source=dict(kind="component",component_id=str(uuid4())),expected_sheet_revision=1)).status_code==404
    with engine.begin() as conn:
        conn.execute(text("UPDATE site_memberships SET is_active=false WHERE site_id=:site AND user_id=:actor"),
            dict(site=ids["site"],actor=ids["chief"]))
    assert put(admin.chief,path,body).status_code in (401,403)


def test_first_concurrent_same_key_update_is_one_atomic_line_and_one_receipt(managed):
    engine,app,_,_,ids=managed
    admin,_,_,path,source=setup_sheet(managed)
    body=command(source=source)
    headers=dict(admin.chief.headers)|{"cookie":"; ".join(f"{key}={value}" for key,value in admin.chief.cookies.items())}
    def send(_):
        with closing(TestClient(app)) as client:
            response=client.put(path+"/lines",json=body,headers=headers)
            return response.status_code,response.json()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(send,range(2)))
    assert [status for status,_ in results]==[200,200]
    assert results[0][1]==results[1][1] and results[0][1]["sheet_revision"]==1
    with engine.connect() as conn:
        for table in ("procurement_sheets","procurement_line_versions","procurement_command_receipts"):
            assert conn.scalar(text(f"SELECT count(*) FROM {table} WHERE site_id=:site"),dict(site=ids["site"]))==1


def test_audit_failure_rolls_back_sheet_line_revision_and_receipt(managed,monkeypatch):
    from app.integration import procurement
    engine,app,_,_,ids=managed
    admin,_,_,path,source=setup_sheet(managed)
    headers=dict(admin.chief.headers)|{"cookie":"; ".join(f"{key}={value}" for key,value in admin.chief.cookies.items())}
    def fail(*unused):raise RuntimeError("TESTONLY injected audit failure")
    monkeypatch.setattr(procurement,"_audit",fail)
    with closing(TestClient(app,raise_server_exceptions=False)) as client:
        assert client.put(path+"/lines",json=command(source=source),headers=headers).status_code==500
    assert admin.chief.get(path).status_code==404
    with engine.connect() as conn:
        for table in ("procurement_sheets","procurement_line_versions","procurement_command_receipts"):
            assert conn.scalar(text(f"SELECT count(*) FROM {table} WHERE site_id=:site"),dict(site=ids["site"]))==0


def test_component_optional_root_changes_link_not_unique_demand_and_lead_edit_keeps_history(managed):
    admin,eq,_,path,source=setup_sheet(managed)
    part=install(admin.chief,eq,installed_on=date.today().isoformat())
    component_source=dict(kind="component",component_id=part["component_id"],occurrence_id=None)
    first=put(admin.chief,path,command(source=component_source))
    assert first.status_code==200,first.text
    assert first.json()["line"]["purchase_on"]=="2027-03-01"
    second=put(admin.chief,path,command(source=component_source | dict(occurrence_id=source["occurrence_id"]),
        expected_sheet_revision=1,lead_time_months=2))
    assert second.status_code==200,second.text
    assert second.json()["line"]["source_key"]==first.json()["line"]["source_key"]
    assert second.json()["line"]["purchase_on"]=="2027-02-01"
    assert second.json()["line"]["line_revision"]==2
    result=admin.chief.get(path).json()
    assert result["total"]==1 and result["items"][0]["quantity"]=="2.000"
    snapshot=result["items"][0]["source_snapshot"]
    assert snapshot["component"]["revision"]==1 and snapshot["occurrence"]["occurrence_id"]==source["occurrence_id"]
    history=admin.chief.get(path+"/history?source_key="+first.json()["line"]["source_key"]).json()
    assert [r["purchase_on"] for r in history["items"]]==["2027-02-01","2027-03-01"]


def test_assistant_command_uses_real_transport_and_never_proves_a_stale_receipt(managed):
    from app.assistant.action_outcomes import verify_action
    from app.assistant.tools import EXPECTED_PRINCIPAL,TOOLS,available,invoke,validate_arguments
    engine,app,_,_,ids=managed
    admin,_,record,path,source=setup_sheet(managed)
    tool=next(t for t in TOOLS if t.name=="procurement_line_save")
    assert "procurement_line_save" in available(app,"chief_engineer")
    assert "procurement_read" in available(app,"director")
    assert "procurement_line_save" not in available(app,"director")
    args=validate_arguments(app,tool,dict(path=dict(draft_id=record["draft_id"],plan_revision=1),
        body=command(source=source)))
    headers=dict(admin.chief.headers)|{"cookie":"; ".join(f"{key}={value}" for key,value in admin.chief.cookies.items())}
    token=EXPECTED_PRINCIPAL.set((ids["chief"],ids["site"],"chief_engineer"))
    try:
        receipt=asyncio.run(invoke(app,tool,args,headers))
        assert receipt["sheet_revision"]==1
        outcome=asyncio.run(verify_action(app,tool,args,receipt,headers))
        assert outcome["status"]=="confirmed",outcome
        assert put(admin.chief,path,command(source=source,expected_sheet_revision=1,quantity="3")).status_code==200
        assert asyncio.run(verify_action(app,tool,args,receipt,headers))["status"]=="unverified"
        with engine.begin() as conn:
            conn.execute(text("UPDATE site_memberships SET is_active=false WHERE site_id=:site AND user_id=:actor"),
                dict(site=ids["site"],actor=ids["chief"]))
        assert asyncio.run(verify_action(app,tool,args,receipt,headers))["status"]=="unverified"
    finally:
        EXPECTED_PRINCIPAL.reset(token)


def test_populated_alternative_is_not_summed_and_foreign_object_cannot_read_or_replay(managed):
    engine,app,_,_,ids=managed
    admin,_,record,path,source=setup_sheet(managed)
    original=command(source=source)
    assert put(admin.chief,path,original).status_code==200
    with engine.connect() as conn:
        request=conn.scalar(text("SELECT source_snapshot#>'{input}' FROM planning_draft_versions WHERE site_id=:site AND draft_id=:draft AND revision=1"),
            dict(site=ids["site"],draft=record["draft_id"]))
    other_record,_,other_preview=save(admin,request)
    other_path=f"{PREFIX}/procurement/{other_record['draft_id']}/versions/1"
    other_source=dict(source,occurrence_id=other_preview["items"][0]["occurrence_id"])
    assert put(admin.chief,other_path,command(source=other_source,quantity="10")).status_code==200
    assert admin.chief.get(path).json()["horizon_totals"]["total_amount"]=="200.00"
    assert admin.chief.get(other_path).json()["horizon_totals"]["total_amount"]=="1000.00"
    with closing(runtime_login(app,"chief_engineer")) as foreign:
        assert foreign.get(path).status_code==404
        assert put(foreign,path,original).status_code==404
