"""Exact lifecycle commands remain atomic after lost replies and later changes."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from tests.backend.test_runtime_integration import runtime,PREFIX
from tests.backend.test_management import managed
from tests.backend.test_registry import equipment,part,install
from tests.backend.test_component_calendar_create import policy


def test_concurrent_install_and_replacement_each_make_one_instance(managed):
    engine,app,admin,_,ids=managed
    eq=equipment(admin,ids)
    headers=dict(admin.chief.headers)|{'cookie':'; '.join(f'{k}={v}' for k,v in admin.chief.cookies.items())}
    body=part(resource_limit=None,calendar_resource=policy(),idempotency_key=str(uuid4()))
    path=f"{PREFIX}/equipment/{eq['equipment_id']}/components"
    def post(data,path):
        with closing(TestClient(app)) as client:return client.post(path,headers=headers,json=data)
    with ThreadPoolExecutor(max_workers=2) as pool:
        installed=list(pool.map(lambda _:post(body,path),range(2)))
    assert [r.status_code for r in installed]==[201,201]
    assert installed[0].json()==installed[1].json()
    old=installed[0].json()
    replacement=dict(expected_revision=1,removed_on=date.today().isoformat(),reason='TESTONLY atomic replace',
        idempotency_key=str(uuid4()),replacement=part(installed_on=date.today().isoformat(),resource_limit=None,calendar_resource=policy()))
    target=f"{PREFIX}/registry/components/{old['component_id']}/replace"
    with ThreadPoolExecutor(max_workers=2) as pool:
        changed=list(pool.map(lambda _:post(replacement,target),range(2)))
    assert [r.status_code for r in changed]==[200,200]
    assert changed[0].json()==changed[1].json()
    with engine.connect() as conn:
        args=dict(site=ids['site'])
        assert conn.scalar(text("SELECT count(*) FROM equipment_components WHERE site_id=:site"),args)==2
        assert conn.scalar(text("SELECT count(*) FROM component_lifecycle_commands WHERE site_id=:site"),args)==2
        assert conn.scalar(text("SELECT count(*) FROM audit_events WHERE site_id=:site AND entity_type='equipment_components' AND action='replace'"),args)==1


def test_receipt_failure_rolls_back_old_removal_new_install_and_both_audits(managed):
    engine,_,admin,_,ids=managed
    eq=equipment(admin,ids)
    old=install(admin.chief,eq)
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE component_lifecycle_commands ADD CONSTRAINT testonly_lifecycle_reject CHECK (false)"))
    try:
        body=dict(expected_revision=1,removed_on=date.today().isoformat(),reason='TESTONLY rejected receipt',
            idempotency_key=str(uuid4()),replacement=part(installed_on=date.today().isoformat(),resource_limit=None,calendar_resource=policy()))
        response=admin.chief.post(f"{PREFIX}/registry/components/{old['component_id']}/replace",json=body)
        assert response.status_code==409
        current=admin.chief.get(f"{PREFIX}/equipment/{eq['equipment_id']}/components").json()
        assert len(current)==1 and current[0]['removed_on'] is None and current[0]['revision']==1
        with engine.connect() as conn:
            assert conn.scalar(text("SELECT count(*) FROM audit_events WHERE site_id=:site AND entity_type='equipment_components'"),dict(site=ids['site']))==1
    finally:
        with engine.begin() as conn:conn.execute(text("ALTER TABLE component_lifecycle_commands DROP CONSTRAINT testonly_lifecycle_reject"))


def test_presence_is_in_digest_and_old_install_receipt_survives_replacement(managed):
    _,_,admin,_,ids=managed
    eq=equipment(admin,ids)
    path=f"{PREFIX}/equipment/{eq['equipment_id']}/components"
    body=part(idempotency_key=str(uuid4()))
    first=admin.chief.post(path,json=body)
    assert first.status_code==201,first.text
    old=first.json()
    assert admin.chief.post(path,json=body | dict(calendar_resource=None)).status_code==409
    replacement=dict(expected_revision=1,removed_on=date.today().isoformat(),reason='TESTONLY later replacement',
        idempotency_key=str(uuid4()),replacement=part(installed_on=date.today().isoformat(),resource_limit=None,calendar_resource=policy()))
    changed=admin.chief.post(f"{PREFIX}/registry/components/{old['component_id']}/replace",json=replacement)
    assert changed.status_code==200,changed.text
    replay=admin.chief.post(path,json=body)
    assert replay.status_code==201 and replay.json()==old


def test_assistant_lifecycle_uses_full_transport_and_fresh_authorized_readback(managed):
    import asyncio
    from app.assistant.tools import TOOLS,EXPECTED_PRINCIPAL,invoke,validate_arguments
    from app.assistant.action_outcomes import verify_action
    _,app,admin,_,ids=managed
    eq=equipment(admin,ids)
    headers=dict(admin.chief.headers)|{'cookie':'; '.join(f'{k}={v}' for k,v in admin.chief.cookies.items())}
    create=next(tool for tool in TOOLS if tool.name=='component_install')
    replace=next(tool for tool in TOOLS if tool.name=='component_replace')
    args=validate_arguments(app,create,dict(path=dict(equipment_id=eq['equipment_id']),
        body=part(resource_limit=None,calendar_resource=policy(),idempotency_key=str(uuid4()))))
    token=EXPECTED_PRINCIPAL.set((ids['chief'],ids['site'],'chief_engineer'))
    try:
        receipt=asyncio.run(invoke(app,create,args,headers))
        assert receipt['calendar_resource']==policy()
        outcome=asyncio.run(verify_action(app,create,args,receipt,headers))
        assert outcome['status']=='confirmed',outcome
        edited=admin.chief.patch(f"{PREFIX}/registry/components/{receipt['component_id']}",json=dict(
            expected_revision=1,name='TESTONLY later edit',resource_limit=None,resource_basis='TESTONLY retained calendar'))
        assert edited.status_code==200
        assert asyncio.run(verify_action(app,create,args,receipt,headers))['status']=='unverified'
        replace_args=validate_arguments(app,replace,dict(path=dict(component_id=receipt['component_id']),body=dict(
            expected_revision=2,removed_on=date.today().isoformat(),reason='TESTONLY assistant replacement',
            idempotency_key=str(uuid4()),replacement=part(installed_on=date.today().isoformat(),resource_limit=None,calendar_resource=policy()))))
        changed=asyncio.run(invoke(app,replace,replace_args,headers))
        assert changed['installed']['calendar_resource']==policy()
        outcome=asyncio.run(verify_action(app,replace,replace_args,changed,headers))
        assert outcome['status']=='confirmed',outcome
        engine=managed[0]
        with engine.begin() as conn:
            conn.execute(text("UPDATE site_memberships SET is_active=false WHERE site_id=:site AND user_id=:actor"),dict(site=ids['site'],actor=ids['chief']))
        assert asyncio.run(verify_action(app,replace,replace_args,changed,headers))['status']=='unverified'
    finally:EXPECTED_PRINCIPAL.reset(token)
