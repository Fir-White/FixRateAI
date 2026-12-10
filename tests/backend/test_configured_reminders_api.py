"""Opt-in reminders reuse stored version facts, never legacy fixed-month defaults."""
from contextlib import closing
from datetime import datetime, timezone, date
from uuid import uuid4

import pytest
from sqlalchemy import text

from tests.backend.test_management import managed,join
from tests.backend.test_runtime_integration import runtime
from tests.backend.test_procurement_api import setup_sheet,put
from tests.backend.test_procurement_estimate import command
from tests.backend.test_registry import install
from tests.backend.test_component_calendar_resource_api import command as calendar_command

PREFIX="/api/v1/maintenance"
PROC=PREFIX+"/procurement/reminder-settings"


def setting(**changes):
    return dict(expected_revision=0,idempotency_key=str(uuid4()),enabled=True,sheet_id=None,recipient_user_id=None) | changes


def prepared(managed):
    engine,app,_,_,ids=managed
    admin,eq,record,path,source=setup_sheet(managed)
    response=put(admin.chief,path,command(source=source))
    assert response.status_code==200,response.text
    return engine,app,admin,ids,eq,record,path,response.json()


def send(app,when="2027-03-01T08:00:00+00:00"):
    from app.integration.configured_reminders import send_configured_reminders
    return send_configured_reminders(app,now=datetime.fromisoformat(when))


def test_procurement_setting_has_no_enabled_default_and_replays_after_cas(managed):
    engine,app,admin,ids,_,_,_,receipt=prepared(managed)
    empty=admin.chief.get(PROC)
    assert empty.status_code==200,empty.text
    assert empty.json()["settings"]["revision"]==0 and empty.json()["settings"]["enabled"] is False
    body=setting(sheet_id=receipt["sheet_id"],recipient_user_id=str(ids["chief"]))
    response=admin.chief.put(PROC,json=body)
    assert response.status_code==200,response.text
    saved=response.json()
    assert saved["settings"]["revision"]==1 and saved["settings"]["enabled"] is True
    assert saved["context"]["draft_id"]==receipt["draft_id"] and saved["context"]["plan_revision"]==1
    disable=body | dict(expected_revision=1,idempotency_key=str(uuid4()),enabled=False)
    assert admin.chief.put(PROC,json=disable).status_code==200
    replay=admin.chief.put(PROC,json=body)
    assert replay.status_code==200 and replay.json()==saved
    assert admin.chief.put(PROC,json=body | dict(enabled=False)).status_code==409
    assert admin.chief.put(PROC,json=body | dict(idempotency_key=str(uuid4()))).status_code==409
    assert admin.chief.get(PROC).json()["settings"]["revision"]==2


def test_delivery_survives_clear_and_reenable_without_resurrecting_old_notifications(managed):
    engine,app,admin,ids,_,record,path,receipt=prepared(managed)
    body=setting(sheet_id=receipt["sheet_id"],recipient_user_id=str(ids["chief"]))
    assert admin.chief.put(PROC,json=body).status_code==200
    assert send(app,"2027-02-28T08:00:00+00:00")==0
    assert send(app)==1 and send(app)==0
    notices=admin.chief.get(PREFIX+"/notifications").json()
    notice=next(n for n in notices if n.get("navigateTo","").startswith("/procurement?"))
    assert record["draft_id"] in notice["navigateTo"] and "plan_revision=1" in notice["navigateTo"]
    from urllib.parse import urlparse,parse_qs
    assert parse_qs(urlparse(notice["navigateTo"]).query)==dict(section=["demand"],draft=[record["draft_id"]],plan_revision=["1"])
    assert admin.chief.post(PREFIX+"/notifications/clear").status_code==200
    assert send(app)==0
    assert admin.chief.get(PREFIX+"/notifications").json()==[]
    assert admin.chief.put(PROC,json=body | dict(expected_revision=1,idempotency_key=str(uuid4()),enabled=False)).status_code==200
    assert admin.chief.put(PROC,json=body | dict(expected_revision=2,idempotency_key=str(uuid4()))).status_code==200
    assert send(app)==0
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM audit_events WHERE site_id=:site AND action='configured_reminder_sent'"),dict(site=ids["site"]))==1
        assert conn.scalar(text("SELECT count(*) FROM maintenance_notifications WHERE site_id=:site AND event_key LIKE 'configured-reminder:%'"),dict(site=ids["site"]))==0


def test_explicit_lead_change_creates_new_fact_but_inactive_latest_source_does_not(managed):
    _,app,admin,ids,_,_,path,receipt=prepared(managed)
    body=setting(sheet_id=receipt["sheet_id"],recipient_user_id=str(ids["chief"]))
    assert admin.chief.put(PROC,json=body).status_code==200
    assert send(app,"2027-02-01T08:00:00+00:00")==0
    source=receipt["line"]["source"]
    second=put(admin.chief,path,command(source=source,expected_sheet_revision=1,lead_time_months=2))
    assert second.status_code==200
    assert second.json()["line"]["purchase_on"]=="2027-02-01"
    assert send(app,"2027-02-01T08:00:00+00:00")==1
    assert send(app,"2027-02-02T08:00:00+00:00")==0
    assert put(admin.chief,path,command(source=source,expected_sheet_revision=2,lead_time_months=2,active=False)).status_code==200
    assert send(app,"2027-02-03T08:00:00+00:00")==0
    assert admin.chief.get(PREFIX+"/notifications").json()==[]


def test_calendar_component_uses_explicit_policy_and_unknown_anchor_never_sends(managed):
    engine,app,admin,ids,eq,_,_,_=prepared(managed)
    part=install(admin.chief,eq,installed_on=date.today().isoformat())
    component_path=f"{PREFIX}/registry/components/{part['component_id']}"
    configured=admin.chief.patch(component_path,json=calendar_command(part,calendar_resource=dict(
        format_version=1,unit="month",count=6,anchor_on="2027-08-31",month_end_rule="clip")))
    assert configured.status_code==200,configured.text
    endpoint=component_path+"/reminder-settings"
    body=dict(expected_revision=0,idempotency_key=str(uuid4()),enabled=True,recipient_user_id=str(ids["chief"]),
        lead_time_months=1,reminder_day=dict(day=31,month_end_rule="clip"))
    response=admin.chief.put(endpoint,json=body)
    assert response.status_code==200,response.text
    assert response.json()["estimate"]==dict(target_on="2028-02-29",reminder_on="2028-01-31",reason=None)
    assert send(app,"2028-01-30T08:00:00+00:00")==0
    assert send(app,"2028-01-31T08:00:00+00:00")==1
    current=configured.json()
    assert admin.chief.patch(component_path,json=calendar_command(current,calendar_resource=dict(
        format_version=1,unit="month",count=6,anchor_on=None,month_end_rule="clip"))).status_code==200
    read=admin.chief.get(endpoint).json()
    assert read["estimate"]["target_on"] is None and read["estimate"]["reminder_on"] is None
    assert send(app,"2028-02-01T08:00:00+00:00")==0
    assert admin.chief.get(PREFIX+"/notifications").json()==[]


@pytest.mark.parametrize("profile",["legacy","mvp"])
def test_settings_roles_foreign_recipient_and_revoked_retry(managed,monkeypatch,profile):
    engine,app,admin,ids,_,_,_,receipt=prepared(managed)
    director=join(managed,"director")
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE",profile)
    body=setting(sheet_id=receipt["sheet_id"],recipient_user_id=str(ids["chief"]))
    assert admin.chief.put(PROC,json=body).status_code==200
    with closing(managed[3](director[1])) as reader:
        assert reader.get(PROC).status_code==200
        assert reader.put(PROC,json=body).status_code==403
    assert admin.put(PROC,json=body).status_code==403
    assert admin.chief.put(PROC,json=body | dict(expected_revision=1,idempotency_key=str(uuid4()),recipient_user_id=str(uuid4()))).status_code in (404,422)
    with engine.begin() as conn:
        conn.execute(text("UPDATE site_memberships SET is_active=false WHERE site_id=:site AND user_id=:actor"),dict(site=ids["site"],actor=ids["chief"]))
    assert admin.chief.put(PROC,json=body).status_code in (401,403)
    assert send(app)==0


def test_concurrent_delivery_is_atomic_and_does_not_resend_after_price_only_edit(managed):
    from concurrent.futures import ThreadPoolExecutor
    engine,app,admin,ids,_,_,path,receipt=prepared(managed)
    assert admin.chief.put(PROC,json=setting(sheet_id=receipt["sheet_id"],recipient_user_id=str(ids["chief"]))).status_code==200
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _:send(app),range(2)))==[0,1]
    updated=put(admin.chief,path,command(source=receipt["line"]["source"],expected_sheet_revision=1,unit_price="200.00"))
    assert updated.status_code==200
    assert send(app)==0
    # Old exact-source snapshot is no longer advertised in the inbox.
    assert admin.chief.get(PREFIX+"/notifications").json()==[]
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM audit_events WHERE site_id=:site AND action='configured_reminder_sent'"),dict(site=ids["site"]))==1
        assert conn.scalar(text("SELECT count(*) FROM maintenance_notifications WHERE site_id=:site AND event_key LIKE 'configured-reminder:%'"),dict(site=ids["site"]))==1


def test_delivery_and_setting_roll_back_if_notice_or_audit_fails(managed):
    from sqlalchemy.exc import IntegrityError
    engine,app,admin,ids,_,_,_,receipt=prepared(managed)
    body=setting(sheet_id=receipt["sheet_id"],recipient_user_id=str(ids["chief"]))
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE audit_events ADD CONSTRAINT testonly_reminder_audit CHECK (action<>'configure_reminder')"))
    try:
        assert admin.chief.put(PROC,json=body).status_code==409
        assert admin.chief.get(PROC).json()["settings"]["revision"]==0
        with engine.connect() as conn:
            assert conn.scalar(text("SELECT count(*) FROM reminder_command_receipts WHERE site_id=:site"),dict(site=ids["site"]))==0
    finally:
        with engine.begin() as conn:conn.execute(text("ALTER TABLE audit_events DROP CONSTRAINT testonly_reminder_audit"))
    assert admin.chief.put(PROC,json=body).status_code==200
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE maintenance_notifications ADD CONSTRAINT testonly_reminder_notice CHECK (event_key NOT LIKE 'configured-reminder:%')"))
    try:
        with pytest.raises(IntegrityError):send(app)
        with engine.connect() as conn:
            assert conn.scalar(text("SELECT count(*) FROM audit_events WHERE site_id=:site AND action='configured_reminder_sent'"),dict(site=ids["site"]))==0
    finally:
        with engine.begin() as conn:conn.execute(text("ALTER TABLE maintenance_notifications DROP CONSTRAINT testonly_reminder_notice"))
    assert send(app)==1 and send(app)==0


def test_assistant_reminder_save_uses_fresh_scoped_readback(managed):
    import asyncio
    from app.assistant.tools import TOOLS,invoke,validate_arguments,available
    from app.assistant.action_outcomes import verify_action
    engine,app,admin,ids,_,_,_,receipt=prepared(managed)
    headers=dict(admin.chief.headers)|{"cookie":"; ".join(f"{key}={value}" for key,value in admin.chief.cookies.items())}
    tool=next(t for t in TOOLS if t.name=="procurement_reminder_save")
    assert tool.name in available(app,"chief_engineer") and tool.name not in available(app,"director")
    assert "procurement_reminder_read" in available(app,"director")
    args=validate_arguments(app,tool,dict(body=setting(sheet_id=receipt["sheet_id"],recipient_user_id=str(ids["chief"]))))
    saved=asyncio.run(invoke(app,tool,args,headers))
    assert asyncio.run(verify_action(app,tool,args,saved,headers))["status"]=="confirmed"
    disable=setting(expected_revision=1,sheet_id=receipt["sheet_id"],recipient_user_id=str(ids["chief"]),enabled=False)
    assert admin.chief.put(PROC,json=disable).status_code==200
    assert asyncio.run(verify_action(app,tool,args,saved,headers))["status"]!="confirmed"
    with engine.begin() as conn:
        conn.execute(text("UPDATE site_memberships SET is_active=false WHERE site_id=:site AND user_id=:id"),dict(site=ids["site"],id=ids["chief"]))
    assert asyncio.run(verify_action(app,tool,args,saved,headers))["status"]=="unverified"


def test_recipient_switch_does_not_revive_or_duplicate_old_facts_and_future_date_waits(managed):
    engine,app,admin,ids,_,record,path,receipt=prepared(managed)
    body=setting(sheet_id=receipt["sheet_id"],recipient_user_id=str(ids["chief"]))
    assert admin.chief.put(PROC,json=body).status_code==200
    assert send(app)==1
    next_chief=join(managed,"chief_engineer")
    second=body | dict(expected_revision=1,idempotency_key=str(uuid4()),recipient_user_id=next_chief[0])
    assert admin.chief.put(PROC,json=second).status_code==200
    assert admin.chief.get(PREFIX+"/notifications").json()==[]
    assert send(app)==1
    with closing(managed[3](next_chief[1])) as reader:
        old_notice=reader.get(PREFIX+"/notifications").json()[0]["id"]
        assert reader.post(f"{PREFIX}/notifications/{old_notice}/delete").status_code==200
    assert send(app)==0
    assert admin.chief.put(PROC,json=body | dict(expected_revision=2,idempotency_key=str(uuid4()))).status_code==200
    assert send(app)==0
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM audit_events WHERE site_id=:site AND action='configured_reminder_sent'"),dict(site=ids["site"]))==2
    # Moving the same source fact to next year's due date must wait for its window.
    source=receipt["line"]["source"]
    changed=put(admin.chief,path,command(source=source,expected_sheet_revision=1,needed_on="2028-04-20"))
    assert changed.status_code==200
    assert send(app,"2027-03-02T08:00:00+00:00")==0


@pytest.mark.parametrize("invalid",[
    "recipient_user_id=NULL", "sheet_id=NULL", "revision=0", "sheet_id=gen_random_uuid()",
])
def test_sql_rejects_enabled_procurement_settings_without_explicit_scoped_facts(managed,invalid):
    from sqlalchemy.exc import IntegrityError
    engine,_,admin,ids,_,_,_,receipt=prepared(managed)
    assert admin.chief.put(PROC,json=setting(sheet_id=receipt["sheet_id"],recipient_user_id=str(ids["chief"]))).status_code==200
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(text("UPDATE procurement_reminder_settings SET "+invalid+" WHERE site_id=:site"),dict(site=ids["site"]))
