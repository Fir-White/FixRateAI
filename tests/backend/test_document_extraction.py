"""Independent OOXML fixtures; no network or database."""
from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile

import pytest
from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, PatternFill


def source():
    book = Workbook()
    sheet = book.active
    sheet.title = "Данные"
    sheet.merge_cells("B2:D2")
    sheet["B2"] = "Насос\nП-1"
    sheet.merge_cells("F2:G3")
    sheet["B2"].comment = Comment("Паспорт", "Synthetic")
    sheet["C4"] = "=1+1"
    sheet["D4"] = "2,50"
    sheet["E4"].fill = PatternFill("solid", fgColor="FF80C0FF")
    sheet["D4"].alignment = Alignment(indent=2)
    sheet.column_dimensions["D"].hidden = True
    sheet.row_dimensions[4].outlineLevel = 1
    sheet.row_dimensions[4].hidden = True
    data = BytesIO()
    book.save(data)
    return data.getvalue()


@pytest.mark.parametrize("override",[None,"application/vnd.ms-excel.sheet.macroEnabled.main+xml"])
def test_xml_default_workbook_type_respects_explicit_override(override):
    from xml.etree import ElementTree as ET
    from app.document_analysis.extract import extract
    output=BytesIO()
    with ZipFile(BytesIO(source())) as original, ZipFile(output,"w") as archive:
        for name in original.namelist():
            data=original.read(name)
            if name=="[Content_Types].xml":
                types=ET.fromstring(data)
                workbook=next(t for t in types if t.get("PartName")=="/xl/workbook.xml")
                default=next(t for t in types if t.get("Extension")=="xml")
                default.set("ContentType",workbook.get("ContentType"))
                if override:
                    workbook.set("ContentType",override)
                else:
                    types.remove(workbook)
                data=ET.tostring(types)
            archive.writestr(name,data)
    content=output.getvalue()
    if override:
        with pytest.raises(ValueError):
            extract(content,expected_sha256=sha256(content).hexdigest())
    else:
        assert extract(content,expected_sha256=sha256(content).hexdigest()).sheets


def test_array_cache_is_not_literal_and_package_must_be_valid():
    from app.document_analysis.extract import extract
    for incomplete in (False, True):
        output = BytesIO()
        with ZipFile(BytesIO(source())) as original, ZipFile(output, "w") as archive:
            for name in original.namelist():
                if incomplete and name == "[Content_Types].xml":
                    continue
                data = original.read(name)
                if name == "xl/worksheets/sheet1.xml":
                    data = data.replace(b"<f>1+1", b'<f t="array" ref="C4:D4">1+1')
                    assert b't="array"' in data
                archive.writestr(name, data)
        content = output.getvalue()
        if incomplete:
            with pytest.raises(ValueError):
                extract(content, expected_sha256=sha256(content).hexdigest())
        else:
            doc = extract(content, expected_sha256=sha256(content).hexdigest())
            with pytest.raises(ValueError):
                doc.evidence("Данные", "D4", "2,50", 0, 4)


@pytest.mark.parametrize("part", ["xl/_rels/workbook.xml.rels", "_rels/.rels"])
def test_relationship_ids_must_be_unique(part):
    from app.document_analysis.extract import extract
    from xml.etree import ElementTree as ET
    output = BytesIO()
    with ZipFile(BytesIO(source())) as original, ZipFile(output, "w") as archive:
        for name in original.namelist():
            data = original.read(name)
            if name == part:
                root = ET.fromstring(data)
                root.append(root[0])
                data = ET.tostring(root)
            archive.writestr(name, data)
    content = output.getvalue()
    with pytest.raises(ValueError):
        extract(content, expected_sha256=sha256(content).hexdigest())


def test_evidence_is_bound_to_the_exact_original_and_merge_anchor():
    from app.document_analysis.extract import extract
    data = source()
    sha = sha256(data).hexdigest()
    doc = extract(data, expected_sha256=sha)
    assert doc.sha256 == sha
    sheet = doc.sheets["Данные"]
    assert sheet.merges == {"B2:D2": "B2", "F2:G3": "F2"}
    assert sheet.cells["B2"].text == "Насос\nП-1"
    assert sheet.cells["B2"].comment == "Паспорт"
    assert sheet.cells["C4"].formula == "1+1"
    assert sheet.cells["C4"].cache is None
    assert sheet.cells["D4"].text == "2,50"
    assert sheet.cells["D4"].style["indent"] == 2
    assert sheet.cells["E4"].style["fill"] == "#80C0FF"
    assert sheet.rows[4] == {"hidden": True, "level": 1}
    assert sheet.columns == [(4, 4, True, 0)]
    assert doc.evidence("Данные", "B2", "Насос", 0, 5).sha256 == sha
    for addr, text in (("C2", "Насос"), ("B2", "Мотор"), ("C4", "2"), ("Z99", "Насос")):
        with pytest.raises(ValueError):
            doc.evidence("Данные", addr, text, 0, len(text))
    with pytest.raises(ValueError, match="SHA"):
        extract(data, expected_sha256="0"*64)


def test_no_formula_execution_and_no_expansion_of_large_ranges():
    from app.document_analysis.extract import extract
    data = source()
    for before, after in [(b"B2:D2", b"B2:XFD1048576"), (b"<worksheet ", b"<!DOCTYPE x><worksheet ")]:
        result = BytesIO()
        with ZipFile(BytesIO(data)) as original, ZipFile(result, "w") as archive:
            for name in original.namelist():
                content = original.read(name)
                if name == "xl/worksheets/sheet1.xml":
                    assert before in content
                    content = content.replace(before, after)
                archive.writestr(name, content)
        with pytest.raises(ValueError):
            extract(result.getvalue(), expected_sha256=sha256(result.getvalue()).hexdigest())
