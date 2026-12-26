"""Synthetic semantic claims cannot become facts without exact cell evidence."""
from hashlib import sha256

import pytest

from tests.backend.test_document_extraction import source
from app.document_analysis.extract import extract
from app.document_analysis.gigachat import Claim


@pytest.mark.parametrize("kind,literal,expected",[
    ("labor","1,25 чел.-ч",{"amount":"75","unit":"person_minute"}),
    ("duration","1.5 ч",{"amount":"90","unit":"minute"}),
    ("duration","30 мин",{"amount":"30","unit":"minute"}),
    ("periodicity","3 мес.",{"amount":"3","unit":"month"}),
    ("periodicity","1/мес",None),
    ("periodicity","1.5 мес.",None),
    ("labor","2 ч",None),("duration","2 чел.-ч",None),
    ("duration","0 мин",None),("labor","1,500.00 чел.-ч",None),("duration","90",None),
])
def test_measurement_requires_explicit_compatible_unit(kind,literal,expected):
    from io import BytesIO
    from openpyxl import Workbook
    from app.document_analysis.ir import build_ir
    book=Workbook()
    book.active["A1"]=literal
    output=BytesIO()
    book.save(output)
    data=output.getvalue()
    doc=extract(data,expected_sha256=sha256(data).hexdigest())
    node,=build_ir(doc,{"a":("Sheet","A1")},[Claim(anchor="a",quote=literal,kind=kind)])
    assert node["measurement"]==expected
    assert node["status"]=="review" and node["evidence"]["text"]==literal


def test_ir_uses_verified_original_coordinates_and_stable_ids():
    from app.document_analysis.ir import build_ir
    content = source()
    doc = extract(content,expected_sha256=sha256(content).hexdigest())
    claims = [Claim(anchor="a",quote="Насос",kind="equipment")]
    anchors = {"a":("Данные","B2")}
    result = build_ir(doc,anchors,claims)
    assert result == build_ir(doc,anchors,claims)
    assert result[0]["kind"] == "equipment" and result[0]["status"] == "review"
    assert result[0]["evidence"]["sha256"] == doc.sha256
    assert result[0]["evidence"]["sheet"] == "Данные"
    assert result[0]["evidence"]["address"] == "B2"
    assert result[0]["evidence"]["start"] == 0 and result[0]["evidence"]["end"] == 5
    assert not result[0].get("automatic_effect")


@pytest.mark.parametrize("anchor,quote",[
    (("Данные","C4"),"1+1"),
    (("Данные","C2"),"Насос"),
    (("Данные","B2"),"Мотор"),
])
def test_invalid_or_formula_evidence_is_never_an_ir_node(anchor,quote):
    from app.document_analysis.ir import build_ir
    data = source()
    doc = extract(data,expected_sha256=sha256(data).hexdigest())
    with pytest.raises(ValueError):
        build_ir(doc,{"a":anchor},[Claim(anchor="a",quote=quote,kind="equipment")])


def test_excel_date_serial_does_not_become_literal_iso_quote():
    from datetime import datetime
    from io import BytesIO
    from openpyxl import Workbook
    from app.document_analysis.ir import build_ir
    workbook = Workbook()
    workbook.active["A1"] = datetime(2026,12,14)
    output = BytesIO()
    workbook.save(output)
    data = output.getvalue()
    doc = extract(data,expected_sha256=sha256(data).hexdigest())
    with pytest.raises(ValueError):
        build_ir(doc,{"a":("Sheet","A1")},[Claim(anchor="a",quote="2026-12-14",kind="mark")])
