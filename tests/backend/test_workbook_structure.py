"""Round-trip a synthetic workbook through the API, independent of the product reader."""

from datetime import datetime
from hashlib import sha256
from io import BytesIO
from uuid import uuid4
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.hyperlink import Hyperlink
from sqlalchemy import text

from tests.backend.test_management import managed
from tests.backend.test_runtime_integration import runtime
from tests.backend.test_workbooks import BASE, MIME, workbook_site


_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_SHEET = "xl/worksheets/sheet1.xml"


def _structure_source(*, external_link=False):
    book = Workbook()
    sheet = book.active
    sheet.title = "Январь"
    control = book.create_sheet("Контроль")
    control["A1"] = "Второй лист"
    sheet.append(["Статус", "Объём", "Дата", "Переход"])
    sheet.append(["До", 3, datetime(2028, 2, 29, 12, 30), "К контролю"])
    sheet["B3"] = "=B2+2"
    sheet["A4"] = "Заголовок"
    sheet.merge_cells("A4:C4")
    sheet["B2"].number_format = "0.00"
    sheet["C2"].number_format = "yyyy-mm-dd hh:mm"
    sheet["A2"].font = Font(bold=True, color="FF336699")
    sheet["A2"].fill = PatternFill("solid", fgColor="FFFFEEDD")
    sheet["A2"].border = Border(bottom=Side(style="thin", color="FF112233"))
    sheet["A2"].alignment = Alignment(horizontal="center", wrap_text=True)
    sheet["D2"].hyperlink = (
        "https://example.invalid/" if external_link else
        Hyperlink(ref="D2", location="'Контроль'!A1", display="К контролю")
    )
    sheet.freeze_panes = "B2"
    sheet.auto_filter.ref = "A1:D3"
    sheet.conditional_formatting.add("B2:B3", CellIsRule(
        operator="greaterThan", formula=["2"], fill=PatternFill("solid", fgColor="FFCCFFCC")))
    sheet.column_dimensions["B"].width = 28
    sheet.column_dimensions["C"].hidden = True
    sheet.row_dimensions[2].height = 42
    sheet.row_dimensions[3].hidden = True
    book.defined_names.add(DefinedName("Объём", attr_text="'Январь'!$B$2"))
    raw = BytesIO()
    book.save(raw)
    result = BytesIO()
    with ZipFile(raw) as before, ZipFile(result, "w") as after:
        for entry in before.infolist():
            contents = before.read(entry)
            if entry.filename == _SHEET:
                root = ET.fromstring(contents)
                root.find(f'.//{_NS}c[@r="B3"]/{_NS}v').text = "5"
                contents = ET.tostring(root, encoding="utf-8")
            after.writestr(entry, contents)
    return result.getvalue()


def test_point_edit_round_trips_supported_ooxml_parts(workbook_site):
    engine, _, admin, _, ids = workbook_site
    chief = admin.chief
    source = _structure_source()
    upload = chief.post(BASE, files={"file": ("Эталон.xlsx", source, MIME)}, data={"document_type": "other"})
    assert upload.status_code == 201, upload.text
    identity = upload.json()["book_id"]
    versions = f"{BASE}/{identity}/versions"
    command = dict(sheet="Январь", request_id=str(uuid4()), edits=[dict(row=2, values={"A": "После"})])
    saved = chief.post(versions + "/1/cells", json=command)
    assert saved.status_code == 200 and saved.json()["workbook"]["version"] == 2, saved.text
    assert chief.post(versions + "/1/cells", json=command).json() == saved.json()
    assert chief.get(versions + "/1/xlsx").content == source
    exported = chief.get(versions + "/2/xlsx")
    assert exported.status_code == 200
    result = exported.content

    with ZipFile(BytesIO(source)) as before, ZipFile(BytesIO(result)) as after:
        assert after.namelist() == before.namelist()
        assert all(before.read(name) == after.read(name) for name in before.namelist() if name != _SHEET)
        old, new = (ET.fromstring(package.read(_SHEET)) for package in (before, after))
        edited = f'.//{_NS}c[@r="A2"]'
        assert new.find(edited).get("s") == old.find(edited).get("s")
        for tag in ("sheetViews", "cols", "mergeCells", "autoFilter", "conditionalFormatting", "hyperlinks"):
            assert ET.tostring(new.find(f"{_NS}{tag}")) == ET.tostring(old.find(f"{_NS}{tag}")), tag
        for coordinate in ("B2", "C2", "D2", "B3"):
            selector = f'.//{_NS}c[@r="{coordinate}"]'
            assert ET.tostring(new.find(selector)) == ET.tostring(old.find(selector)), coordinate

    book = load_workbook(BytesIO(result))
    cached = load_workbook(BytesIO(result), data_only=True)
    assert book.sheetnames == ["Январь", "Контроль"]
    sheet = book["Январь"]
    assert sheet["A2"].value == "После"
    assert sheet["A2"].font.bold and sheet["A2"].fill.fgColor.rgb == "FFFFEEDD"
    assert sheet["A2"].border.bottom.style == "thin" and sheet["A2"].alignment.horizontal == "center"
    assert sheet["C2"].value == datetime(2028, 2, 29, 12, 30)
    assert sheet["B3"].value == "=B2+2" and cached["Январь"]["B3"].value == 5
    assert sheet.row_dimensions[2].height == 42 and sheet.row_dimensions[3].hidden
    assert sheet.column_dimensions["B"].width == 28 and sheet.column_dimensions["C"].hidden
    assert sheet["D2"].hyperlink.location == "'Контроль'!A1"
    assert book.defined_names["Объём"].attr_text == "'Январь'!$B$2"
    with engine.connect() as conn:
        versions_sql = conn.execute(text("""SELECT version,sha256,content FROM source_workbook_versions
            WHERE site_id=:site AND book_id=:book ORDER BY version"""), dict(site=ids["site"], book=identity)).all()
    assert [(version, digest, bytes(data)) for version, digest, data in versions_sql] == [
        (1, sha256(source).hexdigest(), source), (2, sha256(result).hexdigest(), result)]


def test_upload_rejects_external_hyperlink_without_adding_a_workbook(workbook_site):
    _, _, admin, _, _ = workbook_site
    chief = admin.chief
    before = chief.get(BASE).json()
    result = chief.post(BASE, files={"file": ("Эталон.xlsx", _structure_source(external_link=True), MIME)},
                        data={"document_type": "other"})
    assert result.status_code == 422
    assert "Внешние ссылки" in result.json()["detail"]
    assert chief.get(BASE).json() == before
