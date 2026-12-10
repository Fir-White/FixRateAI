"""Strict opt-in configuration; examples are explicit fixture choices only."""
from uuid import uuid4

import pytest
from pydantic import ValidationError


@pytest.mark.parametrize("change",[
    dict(expected_revision=True),dict(enabled=True,sheet_id=None),dict(enabled=True,recipient_user_id=None),
])
def test_procurement_reminders_cannot_be_implicitly_enabled(change):
    from app.schemas.reminders import ProcurementReminderCommand
    body=dict(expected_revision=0,idempotency_key=str(uuid4()),enabled=True,sheet_id=str(uuid4()),recipient_user_id=str(uuid4())) | change
    with pytest.raises(ValidationError):ProcurementReminderCommand.model_validate(body)


@pytest.mark.parametrize("change",[
    dict(lead_time_months=None),dict(lead_time_months=1.0),dict(lead_time_months=-1),
    dict(reminder_day=None),dict(reminder_day=dict(day=0,month_end_rule="clip")),dict(recipient_user_id=None),
])
def test_component_reminders_require_explicit_recipient_lead_and_day(change):
    from app.schemas.reminders import ComponentReminderCommand
    body=dict(expected_revision=0,idempotency_key=str(uuid4()),enabled=True,recipient_user_id=str(uuid4()),
        lead_time_months=1,reminder_day=dict(day=1,month_end_rule="clip")) | change
    with pytest.raises(ValidationError):ComponentReminderCommand.model_validate(body)


def test_disabled_settings_do_not_invent_a_recipient_or_day():
    from app.schemas.reminders import ComponentReminderCommand,ProcurementReminderCommand
    base=dict(expected_revision=0,idempotency_key=str(uuid4()),enabled=False,recipient_user_id=None)
    assert ProcurementReminderCommand.model_validate(base | dict(sheet_id=None)).recipient_user_id is None
    value=ComponentReminderCommand.model_validate(base | dict(lead_time_months=None,reminder_day=None))
    assert value.lead_time_months is None and value.reminder_day is None
