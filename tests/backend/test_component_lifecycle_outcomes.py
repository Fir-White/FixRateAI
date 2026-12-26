"""Lifecycle transport preserves policy presence; success needs fresh instances."""
from copy import deepcopy
from uuid import uuid4

import pytest

from app.assistant.action_outcomes import verify_postcondition
from tests.backend.test_component_calendar_create import policy
from tests.backend.test_registry import part


@pytest.mark.parametrize('tool_name',['component_install','component_replace'])
@pytest.mark.parametrize('calendar',[None,policy()])
def test_transport_keeps_outer_key_and_explicit_calendar_including_null(tool_name,calendar):
    from app.main import create_app
    from app.assistant.tools import TOOLS,validate_arguments
    app=create_app()
    key=str(uuid4())
    definition=part(resource_limit=None,calendar_resource=calendar)
    path=dict(equipment_id=str(uuid4())) if tool_name=='component_install' else dict(component_id=str(uuid4()))
    body=definition | dict(idempotency_key=key) if tool_name=='component_install' else dict(expected_revision=1,
        removed_on=definition['installed_on'],reason='TESTONLY',replacement=definition,idempotency_key=key)
    tool=next(t for t in TOOLS if t.name==tool_name)
    checked=validate_arguments(app,tool,dict(path=path,body=body))
    assert checked['body']['idempotency_key']==key
    facts=checked['body'] if tool_name=='component_install' else checked['body']['replacement']
    assert 'calendar_resource' in facts and facts['calendar_resource']==calendar
    if tool_name=='component_replace':assert 'idempotency_key' not in facts


def example(replace=False):
    equipment,new_id,old_id=(str(uuid4()) for _ in range(3))
    definition=part(resource_limit=None,calendar_resource=policy())
    installed=definition | dict(component_id=new_id,equipment_id=equipment,revision=1,initial_usage='100.000',
        current_usage='100.000',part_number=None,serial_number=None,readings=[],removed_on=None,replacement_source_component_id=old_id if replace else None)
    args=dict(path=dict(equipment_id=equipment),body=definition | dict(idempotency_key=str(uuid4())))
    if not replace:return 'component_install',args,installed,dict(items=[deepcopy(installed)])
    removed=deepcopy(installed) | dict(component_id=old_id,revision=2,removed_on=definition['installed_on'],
        removal_reason='TESTONLY',replaced_by_component_id=new_id,replacement_source_component_id=None)
    args=dict(path=dict(component_id=old_id),body=dict(expected_revision=1,removed_on=definition['installed_on'],
        reason='TESTONLY',replacement=definition,idempotency_key=str(uuid4())))
    return 'component_replace',args,dict(removed=removed,installed=installed),dict(items=[deepcopy(removed),deepcopy(installed)])


@pytest.mark.parametrize('replace',[False,True])
def test_lifecycle_success_requires_current_policy_instance_revision_and_links(replace):
    tool,args,receipt,after=example(replace)
    assert verify_postcondition(tool,args,receipt,after=after)['status']=='confirmed'
    assert verify_postcondition(tool,args,receipt)['status']=='unverified'
    altered=deepcopy(after);altered['items'][-1]['revision']=2
    assert verify_postcondition(tool,args,receipt,after=altered)['status']!='confirmed'
    altered=deepcopy(after);altered['items'][-1].pop('calendar_resource')
    assert verify_postcondition(tool,args,receipt,after=altered)['status']!='confirmed'
    if replace:
        altered=deepcopy(after);altered['items'][0]['replaced_by_component_id']=str(uuid4())
        assert verify_postcondition(tool,args,receipt,after=altered)['status']!='confirmed'


@pytest.mark.parametrize('replace',[False,True])
def test_site_local_day_change_only_recomputes_estimate_not_the_saved_lifecycle(replace):
    tool,args,receipt,after=example(replace)
    definition=args['body']['replacement'] if replace else args['body']
    definition['calendar_resource']=policy(anchor_on='2027-08-31')
    installed=receipt['installed'] if replace else receipt
    installed['calendar_resource']=deepcopy(definition['calendar_resource'])
    after['items'][-1]['calendar_resource']=deepcopy(definition['calendar_resource'])
    installed.update(resource_state='available',normative_replacement=dict(status='estimated',method='calendar_lifecycle',
        due_on='2028-02-29',as_of='2028-02-28',remaining_days=1,reason=None))
    after['items'][-1].update(resource_state='exhausted',normative_replacement=dict(status='exhausted',method='calendar_lifecycle',
        due_on='2028-02-29',as_of='2028-02-29',remaining_days=0,reason=None))
    if replace:
        receipt['removed']['normative_replacement']=dict(status='removed',as_of='2028-02-28',remaining_days=None)
        after['items'][0]['normative_replacement']=dict(status='removed',as_of='2028-02-29',remaining_days=None)
    before=deepcopy(receipt),deepcopy(after)
    assert verify_postcondition(tool,args,receipt,after=after)['status']=='confirmed'
    assert (receipt,after)==before
