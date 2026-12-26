"""A settings receipt alone is never proof of current authorized state."""
from uuid import uuid4
import copy

import pytest

from app.assistant.action_outcomes import verify_postcondition


def example(kind='procurement'):
    site,component,sheet,recipient=(str(uuid4()) for _ in range(4))
    body=dict(expected_revision=0,idempotency_key=str(uuid4()),enabled=True,recipient_user_id=recipient)
    path={}
    settings=dict(site_id=site,recipient_user_id=recipient,enabled=True,revision=1)
    if kind=='procurement':
        body['sheet_id']=sheet;settings['sheet_id']=sheet
    else:
        path['component_id']=component
        body.update(lead_time_months=1,reminder_day=dict(day=31,month_end_rule='clip'))
        settings.update(component_id=component,lead_time_months=1,reminder_day=body['reminder_day'])
    return kind+'_reminder_save',dict(body=body,path=path),dict(settings=settings)


@pytest.mark.parametrize('kind',['procurement','component'])
def test_current_authorized_settings_required_for_reminder_success(kind):
    tool,args,receipt=example(kind)
    assert verify_postcondition(tool,args,receipt,after=receipt)['status']=='confirmed'
    assert verify_postcondition(tool,args,receipt)['status']=='unverified'
    after=copy.deepcopy(receipt);after['settings']['revision']=2
    assert verify_postcondition(tool,args,receipt,after=after)['status']!='confirmed'
    after=copy.deepcopy(receipt);after['settings'].pop('recipient_user_id')
    assert verify_postcondition(tool,args,receipt,after=after)['status']!='confirmed'


@pytest.mark.parametrize('kind',['procurement','component'])
def test_different_recipient_context_or_setting_is_not_a_matching_readback(kind):
    tool,args,receipt=example(kind)
    for field in ('recipient_user_id','site_id','sheet_id' if kind=='procurement' else 'component_id'):
        after=copy.deepcopy(receipt);after['settings'][field]=str(uuid4())
        assert verify_postcondition(tool,args,receipt,after=after)['status']!='confirmed'
    after=copy.deepcopy(receipt);after['settings']['enabled']=False
    assert verify_postcondition(tool,args,receipt,after=after)['status']!='confirmed'
