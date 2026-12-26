"""Fresh component readback, not an HTTP receipt, proves a resource edit."""
from copy import deepcopy
from uuid import uuid4
import asyncio
from types import SimpleNamespace

from app.assistant.action_outcomes import verify_postcondition


def scenario():
    identity, equipment, key=map(str, (uuid4(), uuid4(), uuid4()))
    policy=dict(format_version=1, unit="month", count=6, anchor_on=None, month_end_rule="clip")
    body=dict(expected_revision=3, name="TESTONLY filter", part_number=None, serial_number=None,
        resource_limit=None, resource_basis="TESTONLY passport", calendar_resource=policy, idempotency_key=key)
    receipt=dict(component_id=identity, equipment_id=equipment, revision=4, name=body["name"],
        part_number=None, serial_number=None, resource_limit=None, resource_basis=body["resource_basis"],
        calendar_resource=policy, usage_unit="hour", initial_usage="1600.000", current_usage="1600.000", readings=[])
    return dict(path=dict(component_id=identity), body=body), receipt


def test_resource_edit_requires_fresh_exact_policy_and_source():
    args, receipt=scenario()
    assert verify_postcondition("component_edit",args,receipt,after=deepcopy(receipt))["status"] == "confirmed"
    for changes in (dict(calendar_resource=receipt["calendar_resource"] | dict(count=7)),
                    dict(resource_basis="TESTONLY different source"), dict(resource_limit="2160")):
        assert verify_postcondition("component_edit",args,receipt,after=receipt | changes)["status"] == "failed"


def test_resource_edit_does_not_turn_stale_receipt_or_another_part_into_success():
    args, receipt=scenario()
    for changes in (dict(revision=5), dict(component_id=str(uuid4())), dict(equipment_id=str(uuid4()))):
        assert verify_postcondition("component_edit",args,receipt,after=receipt | changes)["status"] == "unverified"
    assert verify_postcondition("component_edit",args,receipt,after=None)["status"] == "unverified"


def test_resource_policy_clear_is_not_proven_by_an_omitted_readback_field():
    args, receipt=scenario()
    args["body"]["calendar_resource"]=None
    receipt["calendar_resource"]=None
    after=deepcopy(receipt)
    del after["calendar_resource"]
    assert verify_postcondition("component_edit",args,receipt,after=after)["status"] == "unverified"


def test_resource_edit_preserves_known_meter_facts():
    args, receipt=scenario()
    before=receipt | dict(revision=3, calendar_resource=None, resource_limit="2160")
    assert verify_postcondition("component_edit",args,receipt,before=before,after=receipt)["status"] == "confirmed"
    after=receipt | dict(current_usage="0.000")
    assert verify_postcondition("component_edit",args,after,before=before,after=after)["status"] == "failed"


def test_resource_workflow_reports_the_known_calendar_policy_without_calling_it_missing(monkeypatch):
    from app.assistant import production_workflow as specialist
    from app.assistant.tools import TOOLS
    args, part=scenario()
    part.update(name="TESTONLY filter", current_usage="1600.000", remaining_usage=None,
        normative_replacement=dict(status="exhausted",method="calendar_lifecycle",due_on="2026-07-15",
            remaining_days=0,as_of="2026-12-09",reason=None))
    part["calendar_resource"]=part["calendar_resource"] | dict(anchor_on="2026-01-15")
    permitted={tool.name:tool for tool in TOOLS if tool.name in ("equipment_find","components_read")}
    monkeypatch.setattr(specialist,"available",lambda *unused:permitted)
    async def read(app,tool,arguments,headers,trace):
        return arguments,dict(items=[dict(equipment_id=part["equipment_id"],name="TESTONLY pump")],total=1) if tool.name=="equipment_find" else [part]
    async def no_write(*unused):raise AssertionError("Resource report must not prepare a write")
    monkeypatch.setattr(specialist,"read",read)
    result=asyncio.run(specialist.run(SimpleNamespace(),SimpleNamespace(role="chief_engineer"),
        "TESTONLY resources",[],[],{},[],lambda:None,no_write,kind="materials"))
    assert "6 календ. мес." in result.answer
    assert "2026-07-15" in result.answer
    assert "Не хватает норматива" not in result.answer
    assert "пока не моделируется" not in result.answer
