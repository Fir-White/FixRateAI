"""Independent demand literals: units, incomplete prices and explicit purchase dates."""
from datetime import date
from uuid import uuid4

import pytest
from pydantic import ValidationError


def command(**changes):
    return dict(expected_sheet_revision=0, idempotency_key=str(uuid4()),
        source=dict(kind="occurrence", occurrence_id=str(uuid4()), equipment_id=str(uuid4())),
        item_code="TEST-A", modification="", unit="шт", name="TESTONLY filter", quantity="2",
        quantity_basis="TESTONLY engineer confirmed two filters", needed_on="2027-04-15",
        unit_price="100", price_basis="TESTONLY manual estimate", price_on="2026-12-09",
        lead_time_months=1, purchase_day=dict(day=1, month_end_rule="clip"), active=True) | changes


def line(**changes):
    return dict(item_code="A", modification="", unit="шт", name="TESTONLY A", quantity="2.000",
        needed_on="2027-04-15", unit_price="100.00", active=True) | changes


def test_two_distinct_sources_sum_quantity_and_money_without_counting_segments():
    from app.integration.procurement_estimate import summarize
    result=summarize([line(), line(quantity="3.000")])
    assert result["totals"] == dict(line_count=2, missing_price_count=0, undated_count=0,
        known_subtotal="500.00", total_amount="500.00", currency="RUB")
    assert result["groups"] == [dict(month="2027-04", item_code="A", modification="", unit="шт",
        names=["TESTONLY A"], quantity="5.000", line_count=2, missing_price_count=0,
        known_subtotal="500.00", total_amount="500.00", currency="RUB")]


def test_missing_price_and_unknown_date_remain_visible_with_an_incomplete_budget():
    from app.integration.procurement_estimate import summarize
    result=summarize([line(), line(item_code="B", unit_price=None), line(item_code="C", needed_on=None, unit_price=None)])
    assert result["totals"] == dict(line_count=3, missing_price_count=2, undated_count=1,
        known_subtotal="200.00", total_amount=None, currency="RUB")
    assert len(result["groups"])==3
    assert next(g for g in result["groups"] if g["item_code"]=="C")["month"] is None
    assert next(g for g in result["groups"] if g["item_code"]=="B")["total_amount"] is None


def test_different_modifications_units_years_and_inactive_lines_are_not_combined():
    from app.integration.procurement_estimate import summarize
    result=summarize([line(),line(modification="M2"),line(unit="л"),line(needed_on="2028-04-15"),
        line(active=False,quantity="999")])
    assert len(result["groups"])==4 and result["totals"]["line_count"]==4
    assert result["totals"]["known_subtotal"]=="800.00"


def test_known_zero_is_not_a_missing_price_and_money_rounds_per_line():
    from app.integration.procurement_estimate import summarize
    result=summarize([line(unit_price="0"),line(quantity="0.005",unit_price="1"),
        line(quantity="0.005",unit_price="1")])
    assert result["totals"]["missing_price_count"]==0
    assert result["totals"]["total_amount"]=="0.02"


@pytest.mark.parametrize("needed,months,day,rule,want",[
    ("2027-04-15",1,1,"clip","2027-03-01"),("2027-04-15",2,1,"clip","2027-02-01"),
    ("2028-03-15",1,31,"clip","2028-02-29"),("2028-03-15",1,31,"same_day",None),
    ("2027-01-15",1,1,"clip","2026-12-01"),("2027-04-15",0,15,"same_day","2027-04-15"),
    (None,1,1,"clip",None),("2027-04-15",None,1,"clip",None),
])
def test_purchase_date_uses_only_explicit_lead_and_day_policy(needed,months,day,rule,want):
    from app.integration.procurement_estimate import purchase_on
    from app.schemas.procurement import PurchaseDay
    result=purchase_on(date.fromisoformat(needed) if needed else None,months,PurchaseDay(day=day,month_end_rule=rule))
    assert (result.isoformat() if result else None)==want
    assert purchase_on(date(2027,4,15),months,None) is None


def test_component_source_key_ignores_optional_root_name_price_date_and_request_uuid():
    from app.schemas.procurement import ProcurementLineCommand
    from app.integration.procurement_estimate import source_key
    source=dict(kind="component", component_id=str(uuid4()), occurrence_id=None)
    one=ProcurementLineCommand.model_validate(command(source=source))
    two=ProcurementLineCommand.model_validate(command(source=source | dict(occurrence_id=str(uuid4())),
        name="TESTONLY renamed", unit_price="200", needed_on="2027-05-01"))
    assert source_key(one)==source_key(two)
    assert source_key(one)!=source_key(two.model_copy(update=dict(modification="OTHER")))
    other=ProcurementLineCommand.model_validate(command(source=source | dict(component_id=str(uuid4()))))
    assert source_key(one)!=source_key(other)


@pytest.mark.parametrize("change",[
    dict(quantity="0"),dict(quantity="-1"),dict(quantity="NaN"),dict(quantity="0.0001"),
    dict(unit_price="-1"),dict(unit_price="100.001"),dict(price_basis=None),dict(price_on=None),
    dict(expected_sheet_revision=True),dict(lead_time_months=1.0),dict(lead_time_months=-1),
    dict(item_code=" "),dict(quantity_basis=" "),dict(purchase_day=dict(day=0,month_end_rule="clip")),
    dict(source=dict(kind="occurrence",occurrence_id=str(uuid4()))),
])
def test_invalid_manual_facts_are_rejected_instead_of_coerced_to_a_known_budget(change):
    from app.schemas.procurement import ProcurementLineCommand
    with pytest.raises(ValidationError):
        ProcurementLineCommand.model_validate(command(**change))


def test_nullable_price_accepts_unknown_without_hidden_currency_or_lead_defaults():
    from app.schemas.procurement import ProcurementLineCommand
    result=ProcurementLineCommand.model_validate(command(unit_price=None,price_basis=None,price_on=None,
        lead_time_months=None,purchase_day=None,needed_on=None))
    assert result.unit_price is None and result.needed_on is None
    assert result.lead_time_months is None and result.purchase_day is None
