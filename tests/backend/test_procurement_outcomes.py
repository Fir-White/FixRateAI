"""A receipt alone is never proof of current demand after a confirmed write."""
from copy import deepcopy
from uuid import uuid4

import pytest
from app.assistant.action_outcomes import verify_postcondition
from tests.backend.test_procurement_estimate import command


def scenario():
    source=dict(kind="occurrence",occurrence_id="11111111-1111-4111-8111-111111111111",
        equipment_id="22222222-2222-4222-8222-222222222222")
    args=dict(path=dict(draft_id=str(uuid4()),plan_revision=1),body=command(source=source))
    sheet,version=str(uuid4()),str(uuid4())
    line=dict(args["body"],source_key="726a986214331ec057910e12427c4abc247c993be46ce7a3b1325cac3ffbe179",
        sheet_id=sheet,line_version_id=version,sheet_revision=1,line_revision=1,
        quantity="2.000",unit_price="100.00",purchase_on="2027-03-01",currency="RUB",source_snapshot=dict())
    del line["expected_sheet_revision"];del line["idempotency_key"]
    receipt=dict(sheet_id=sheet,draft_id=args["path"]["draft_id"],plan_revision=1,sheet_revision=1,line=line)
    after=dict(sheet=dict(sheet_id=sheet,draft_id=args["path"]["draft_id"],plan_revision=1,revision=1),
        source_key=line["source_key"],items=[deepcopy(line)],total=1,offset=0,limit=1)
    return args,receipt,after


def test_exact_current_demand_revision_and_all_manual_facts_are_confirmed():
    args,receipt,after=scenario()
    assert verify_postcondition("procurement_line_save",args,receipt,after=after)["status"]=="confirmed"


@pytest.mark.parametrize("mutation",["new_revision","other_draft","other_key","missing_price","changed_quantity","changed_basis","no_items"])
def test_stale_or_incomplete_demand_readback_is_not_confirmed(mutation):
    args,receipt,after=scenario()
    if mutation=="new_revision":after["sheet"]["revision"]=2
    elif mutation=="other_draft":after["sheet"]["draft_id"]=str(uuid4())
    elif mutation=="other_key":after["items"][0]["source_key"]="b"*64
    elif mutation=="missing_price":del after["items"][0]["unit_price"]
    elif mutation=="changed_quantity":after["items"][0]["quantity"]="3.000"
    elif mutation=="changed_basis":after["items"][0]["quantity_basis"]="TESTONLY different"
    else:after["items"]=[]
    assert verify_postcondition("procurement_line_save",args,receipt,after=after)["status"]!="confirmed"


def test_explicit_unknown_price_requires_present_null_on_fresh_readback():
    args,receipt,after=scenario()
    for row in (args["body"],receipt["line"],after["items"][0]):
        row.update(unit_price=None,price_basis=None,price_on=None)
    assert verify_postcondition("procurement_line_save",args,receipt,after=after)["status"]=="confirmed"
    del after["items"][0]["unit_price"]
    assert verify_postcondition("procurement_line_save",args,receipt,after=after)["status"]=="unverified"
