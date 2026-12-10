"""Calendar life belongs to the physical instance from its first atomic write."""
from contextlib import closing
from datetime import date,timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import text

from tests.backend.test_runtime_integration import runtime,PREFIX
from tests.backend.test_management import managed,join
from tests.backend.test_registry import equipment,part,install,reading


def policy(**changes):
    return dict(format_version=1,unit='month',count=6,anchor_on=None,month_end_rule='clip') | changes


def test_schema_calendar_install_and_replacement_preserve_legacy_dump_boundary():
    from app.schemas.registry import ComponentCreate,ComponentReplacement
    legacy=ComponentCreate.model_validate(part())
    expected=part() | dict(installed_on=date.fromisoformat(part()['installed_on']),initial_usage=Decimal('100'),
        resource_limit=Decimal('1000'),part_number=None,serial_number=None)
    assert legacy.model_dump()==expected
    created=ComponentCreate.model_validate(part(resource_limit=None,calendar_resource=policy(),idempotency_key=str(uuid4())))
    assert created.calendar_resource.anchor_on is None
    assert 'calendar_resource' not in created.model_dump() and 'idempotency_key' not in created.model_dump()
    replacement=ComponentReplacement.model_validate(dict(expected_revision=1,removed_on=date.today().isoformat(),reason='TESTONLY',
        idempotency_key=str(uuid4()),replacement=part(installed_on=date.today().isoformat(),resource_limit=None,calendar_resource=policy())))
    assert replacement.replacement.calendar_resource.count==6
    assert replacement.model_dump()['replacement']==expected | dict(installed_on=date.today(),resource_limit=None)
    from pydantic import ValidationError
    with pytest.raises(ValidationError):ComponentCreate.model_validate(part(resource_basis=None))
    with pytest.raises(ValidationError):ComponentCreate.model_validate(part(resource_limit=None,calendar_resource=None))
    with pytest.raises(ValidationError):
        ComponentReplacement.model_validate(dict(expected_revision=1,removed_on=date.today().isoformat(),reason='TESTONLY',
            idempotency_key=str(uuid4()),replacement=part(installed_on=date.today().isoformat(),resource_limit=None,
                calendar_resource=policy(),idempotency_key=str(uuid4()))))


def test_install_calendar_policy_is_atomic_and_exact_retry_is_not_a_second_instance(managed):
    engine,_,admin,_,ids=managed
    eq=equipment(admin,ids)
    path=f"{PREFIX}/equipment/{eq['equipment_id']}/components"
    body=part(resource_limit=None,calendar_resource=policy(anchor_on='2027-08-31'),idempotency_key=str(uuid4()))
    first=admin.chief.post(path,json=body)
    assert first.status_code==201,first.text
    saved=first.json()
    assert saved['calendar_resource']==body['calendar_resource'] and saved['revision']==1
    assert saved['resource_limit'] is None and saved['current_usage']=='100.000'
    assert saved['normative_replacement']['due_on']=='2028-02-29'
    assert admin.chief.post(path,json=body).json()==saved
    assert admin.chief.post(path,json=body | dict(name='Changed')).status_code==409
    assert admin.chief.post(path,json=body | dict(idempotency_key=str(uuid4()))).status_code==409
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM equipment_components WHERE site_id=:site"),dict(site=ids['site']))==1
        assert conn.scalar(text("SELECT count(*) FROM audit_events WHERE site_id=:site AND action='install' AND entity_type='equipment_components'"),dict(site=ids['site']))==1


def test_replacement_freezes_old_instance_and_readings_and_replays_before_old_cas(managed):
    engine,_,admin,_,ids=managed
    eq=equipment(admin,ids)
    previous=install(admin.chief,eq)
    measured=reading(admin.chief,previous,'120')
    assert measured.status_code==201
    previous=measured.json()
    body=dict(expected_revision=previous['revision'],removed_on=date.today().isoformat(),reason='TESTONLY explicit calendar replacement',
        idempotency_key=str(uuid4()),replacement=part(installed_on=date.today().isoformat(),resource_limit=None,
            resource_basis='TESTONLY passport calendar',calendar_resource=policy()))
    path=f"{PREFIX}/registry/components/{previous['component_id']}/replace"
    first=admin.chief.post(path,json=body)
    assert first.status_code==200,first.text
    saved=first.json()
    assert saved['removed']['component_id']==previous['component_id']
    assert saved['removed']['readings']==previous['readings']
    assert saved['removed']['revision']==previous['revision']+1
    assert saved['installed']['calendar_resource']==policy()
    assert saved['installed']['normative_replacement']['due_on'] is None
    assert saved['installed']['replacement_source_component_id']==previous['component_id']
    assert saved['removed']['replaced_by_component_id']==saved['installed']['component_id']
    assert admin.chief.post(path,json=body).json()==saved
    assert admin.chief.post(path,json=body | dict(reason='Changed')).status_code==409
    assert admin.chief.post(path,json=body | dict(idempotency_key=str(uuid4()))).status_code==409
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM equipment_components WHERE site_id=:site"),dict(site=ids['site']))==2
        assert conn.scalar(text("SELECT count(*) FROM component_usage_readings WHERE site_id=:site"),dict(site=ids['site']))==1


@pytest.mark.parametrize('change',[
    dict(resource_basis=None),dict(resource_limit='1000'),dict(idempotency_key=None),
    dict(calendar_resource=policy(count=True)),dict(calendar_resource=policy(anchor_on='2027-02-30')),
    dict(calendar_resource=None,idempotency_key=None),
])
def test_install_rejects_ambiguous_calendar_command_without_partial_instance(managed,change):
    _,_,admin,_,ids=managed
    eq=equipment(admin,ids)
    path=f"{PREFIX}/equipment/{eq['equipment_id']}/components"
    body=part(resource_limit=None,calendar_resource=policy(),idempotency_key=str(uuid4())) | change
    assert admin.chief.post(path,json=body).status_code==422
    assert admin.chief.get(path).json()==[]


def test_failed_calendar_replacement_keeps_original_current_and_history(managed):
    engine,_,admin,_,ids=managed
    eq=equipment(admin,ids)
    previous=install(admin.chief,eq)
    body=dict(expected_revision=1,removed_on=date.today().isoformat(),reason='TESTONLY impossible replacement',
        idempotency_key=str(uuid4()),replacement=part(installed_on=(date.today()+timedelta(days=1)).isoformat(),
            resource_limit=None,calendar_resource=policy()))
    path=f"{PREFIX}/registry/components/{previous['component_id']}/replace"
    assert admin.chief.post(path,json=body).status_code==422
    current=admin.chief.get(f"{PREFIX}/equipment/{eq['equipment_id']}/components").json()
    assert len(current)==1 and current[0]['removed_on'] is None and current[0]['revision']==1


@pytest.mark.parametrize('profile',['legacy','mvp'])
def test_calendar_install_has_current_role_checks_even_on_replay(managed,monkeypatch,profile):
    engine,_,admin,login,ids=managed
    eq=equipment(admin,ids)
    director=join(managed,'director')
    monkeypatch.setenv('FIXRATE_PERMISSION_PROFILE',profile)
    path=f"{PREFIX}/equipment/{eq['equipment_id']}/components"
    body=part(resource_limit=None,calendar_resource=policy(),idempotency_key=str(uuid4()))
    first=admin.chief.post(path,json=body)
    assert first.status_code==201,first.text
    with closing(login(director[1])) as reader:
        assert reader.post(path,json=body).status_code==403
    with engine.begin() as conn:
        conn.execute(text("UPDATE site_memberships SET is_active=false WHERE site_id=:site AND user_id=:id"),dict(site=ids['site'],id=ids['chief']))
    assert admin.chief.post(path,json=body).status_code in (401,403)
