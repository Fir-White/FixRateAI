"""Version comparison uses immutable workbook bytes, with no plan or version writes."""

from contextlib import closing
from hashlib import sha256
from io import BytesIO
from uuid import uuid4
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from openpyxl import Workbook
from sqlalchemy import text

from tests.backend.test_management import managed
from tests.backend.test_runtime_integration import login, runtime
from tests.backend.test_workbooks import BASE, MIME, workbook_site


_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def _source(changed=False):
    book = Workbook()
    sheet = book.active
    sheet.title = "Month"
    sheet["A1"] = "value" if changed else " value "
    sheet["B1"] = 0 if changed else None
    sheet["C1"] = "=1+2"
    sheet["D1"] = "=0" if changed else "=1"
    sheet["E1"] = 42
    sheet["E1"].number_format = "0.000" if changed else "0.00"
    sheet["F1"] = "x" * 300 + ("new" if changed else "old")
    sheet["G1"] = "retained" if not changed else None
    hidden = book.create_sheet("Other")
    hidden.sheet_state = "veryHidden" if changed else "hidden"
    if changed:
        book.create_sheet("Spare")
    uploaded = BytesIO()
    book.save(uploaded)
    target = BytesIO()
    with ZipFile(uploaded) as before, ZipFile(target, "w") as after:
        for member in before.infolist():
            contents = before.read(member)
            if member.filename == "xl/worksheets/sheet1.xml" and changed:
                root = ET.fromstring(contents)
                root.find(f'.//{_NS}c[@r="C1"]/{_NS}v').text = "3"
                contents = ET.tostring(root, encoding="utf-8")
            after.writestr(member, contents)
    return target.getvalue()


def _snapshot(engine, site, book_id):
    with engine.connect() as conn:
        params = dict(site=site, book=book_id)
        versions = conn.execute(text("""SELECT version,sha256,content FROM source_workbook_versions
            WHERE site_id=:site AND book_id=:book ORDER BY version"""), params).all()
        audit = conn.scalars(text("""SELECT to_jsonb(e) FROM audit_events e
            WHERE site_id=:site AND entity_id=:book ORDER BY audit_event_id"""), params).all()
        entries = conn.scalars(text("""SELECT to_jsonb(e) FROM schedule_entries e
            WHERE site_id=:site ORDER BY schedule_entry_id"""), params).all()
    return versions, audit, entries


def _shared_text_source(index):
    source = BytesIO(_source())
    target = BytesIO()
    with ZipFile(source) as before, ZipFile(target, "w") as after:
        for member in before.infolist():
            contents = before.read(member)
            if member.filename == "xl/worksheets/sheet1.xml":
                root = ET.fromstring(contents)
                cell = root.find(f'.//{_NS}c[@r="A1"]')
                cell.remove(cell.find(f'{_NS}is'))
                cell.set('t', 's')
                ET.SubElement(cell, f'{_NS}v').text = str(index)
                contents = ET.tostring(root, encoding="utf-8")
            elif member.filename == "[Content_Types].xml":
                root = ET.fromstring(contents)
                ET.SubElement(root, '{http://schemas.openxmlformats.org/package/2006/content-types}Override',
                              PartName='/xl/sharedStrings.xml',
                              ContentType='application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml')
                contents = ET.tostring(root, encoding="utf-8")
            elif member.filename == "xl/_rels/workbook.xml.rels":
                root = ET.fromstring(contents)
                ET.SubElement(root, '{http://schemas.openxmlformats.org/package/2006/relationships}Relationship',
                              Id='rIdText', Target='sharedStrings.xml',
                              Type='http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings')
                contents = ET.tostring(root, encoding="utf-8")
            after.writestr(member, contents)
        shared = ET.Element(f'{_NS}sst')
        for i in range(2):
            item = ET.SubElement(shared, f'{_NS}si')
            if i == index:
                # Indentation and phonetic text are not part of the rendered string.
                for part in (' value', ' '):
                    run = ET.SubElement(item, f'{_NS}r')
                    ET.SubElement(run, f'{_NS}t').text = part
                ET.SubElement(ET.SubElement(item, f'{_NS}rPh', sb='0', eb='1'), f'{_NS}t').text = 'ignored'
                ET.indent(item)
            else:
                ET.SubElement(item, f'{_NS}t').text = 'unused'
        after.writestr('xl/sharedStrings.xml', ET.tostring(shared, encoding="utf-8"))
    return target.getvalue()


def test_repacked_shared_text_is_not_a_value_change(workbook_site):
    _, _, admin, _, _ = workbook_site
    chief = admin.chief
    versions = f"{BASE}/{chief.post(BASE, files={'file': ('Fixture.xlsx', _source(), MIME)}).json()['book_id']}/versions"
    for version, index in [(1, 0), (2, 1)]:
        appended = chief.post(versions + "/from-file", data=dict(expected_version=version, idempotency_key=str(uuid4())),
                              files={"file": ("Fixture.xlsx", _shared_text_source(index), MIME)})
        assert appended.status_code == 201
    for version in (1, 2):
        diff = chief.get(versions + '/3/diff', params={'base_version': version}).json()
        assert diff["same_bytes"] is False
        assert diff["total"] == 0 and diff["items"] == []


def _data_table_source(ref, address='A1'):
    revised = BytesIO()
    with ZipFile(BytesIO(_source())) as before, ZipFile(revised, "w") as after:
        for member in before.infolist():
            contents = before.read(member)
            if member.filename == "xl/worksheets/sheet2.xml":
                root = ET.fromstring(contents)
                data = root.find(f"{_NS}sheetData")
                cell = ET.SubElement(ET.SubElement(data, f"{_NS}row", r="1"), f"{_NS}c", r=address)
                ET.SubElement(cell, f"{_NS}f", t="dataTable", ref="A1:A4", r1=ref)
                ET.SubElement(cell, f"{_NS}v").text = "0"
                contents = ET.tostring(root, encoding="utf-8")
            after.writestr(member, contents)
    return revised.getvalue()


def _inherited_format_source(number_format):
    revised = BytesIO()
    with ZipFile(BytesIO(_source())) as before, ZipFile(revised, "w") as after:
        for member in before.infolist():
            contents = before.read(member)
            if member.filename == "xl/styles.xml":
                root = ET.fromstring(contents)
                root.find(f"{_NS}cellXfs/{_NS}xf").set("applyNumberFormat", "0")
                root.find(f"{_NS}cellStyleXfs/{_NS}xf").set("numFmtId", str(number_format))
                contents = ET.tostring(root, encoding="utf-8")
            after.writestr(member, contents)
    return revised.getvalue()


def test_preview_compares_effective_number_format_when_style_inherits(workbook_site):
    _, _, admin, _, _ = workbook_site
    chief = admin.chief
    book = chief.post(BASE, files={"file": ("Fixture.xlsx", _inherited_format_source(0), MIME)})
    assert book.status_code == 201
    url = f"{BASE}/{book.json()['book_id']}/versions/from-file/preview"
    preview = chief.post(url, data={"expected_version": 1},
                         files={"file": ("Candidate.xlsx", _inherited_format_source(2), MIME)})
    assert preview.status_code == 200 and preview.json()["total"] == 5
    assert {item["column"] for item in preview.json()["items"]} == set("ACDFG")
    assert all(item["fields"] == ["number_format"] for item in preview.json()["items"])


def test_preview_preserves_formula_attributes_and_hidden_sheet_context(workbook_site):
    _, _, admin, _, _ = workbook_site
    chief = admin.chief
    book = chief.post(BASE, files={"file": ("Fixture.xlsx", _data_table_source("B1"), MIME)})
    assert book.status_code == 201
    url = f"{BASE}/{book.json()['book_id']}/versions/from-file/preview"
    preview = chief.post(url, data={"expected_version": 1},
                         files={"file": ("Candidate.xlsx", _data_table_source("C1"), MIME)})
    assert preview.status_code == 200 and preview.json()["total"] == 1
    item, = preview.json()["items"]
    assert item["fields"] == ["formula"] and item["sheet"] == "Other"
    assert item["sheet_state_before"] == item["sheet_state_after"] == "hidden"
    assert item["before"]["formula"]["attributes"]["r1"] == "B1"
    assert item["after"]["formula"]["attributes"]["r1"] == "C1"
    invalid = chief.post(url, data={"expected_version": 1},
                         files={"file": ("Candidate.xlsx", _data_table_source("C1", "XFE1"), MIME)})
    assert invalid.status_code == 422


def test_saved_versions_diff_is_authorized_paged_and_read_only(workbook_site):
    engine, app, admin, _, ids = workbook_site
    chief = admin.chief
    base, target = _source(), _source(changed=True)
    upload = chief.post(BASE, files={"file": ("Fixture.xlsx", base, MIME)})
    assert upload.status_code == 201
    book_id = upload.json()["book_id"]
    versions = f"{BASE}/{book_id}/versions"
    appended = chief.post(versions + "/from-file", data=dict(expected_version=1, idempotency_key=str(uuid4())),
                          files={"file": ("Fixture.xlsx", target, MIME)})
    assert appended.status_code == 201
    before = _snapshot(engine, ids["site"], book_id)
    url = versions + "/2/diff"
    first = chief.get(url, params={"base_version": 1, "limit": 4})
    assert first.status_code == 200, first.text
    assert first.headers["cache-control"] == "private, no-store"
    result = first.json()
    assert result["base"] == {"version": 1, "sha256": sha256(base).hexdigest()}
    assert result["target"] == {"version": 2, "sha256": sha256(target).hexdigest()}
    assert result["same_bytes"] is False
    assert result["total"] == 9
    assert result["next_offset"] == 4
    second = chief.get(url, params={"base_version": 1, "offset": 4}).json()
    assert second["next_offset"] is None
    changes = result["items"] + second["items"]
    assert [(item["kind"], item["sheet"], item.get("column")) for item in changes] == [
        *[("cell", "Month", key) for key in "ABCDEFG"],
        ("sheet", "Other", None), ("sheet", "Spare", None),
    ]
    assert changes[0]["before"]["text"] == {"text": " value ", "truncated": False}
    assert changes[1]["before"] is None
    assert changes[1]["after"]["raw"]["text"] == "0"
    assert changes[2]["fields"] == ["cache"] and changes[2]["after"]["cache"]["raw"]["text"] == "3"
    assert changes[3]["fields"] == ["formula"] and changes[3]["after"]["formula"]["text"]["text"] == "0"
    assert changes[4]["fields"] == ["number_format"]
    assert changes[5]["fields"] == ["value"] and changes[5]["after"]["text"]["truncated"]
    assert changes[6]["change"] == "removed"
    assert changes[7]["before"]["state"] == "hidden" and changes[7]["after"]["state"] == "veryHidden"
    assert changes[8]["before"] is None
    same = chief.get(url, params={"base_version": 2}).json()
    assert same["same_bytes"] and same["total"] == 0
    metadata = chief.get(url, params={"base_version": 1, "summary_only": True}).json()
    assert metadata["total"] == 9 and metadata["items"] == []
    assert chief.get(url, params={"base_version": 3}).status_code == 404
    assert chief.get(url).status_code == 422
    assert chief.get(url, params={"base_version": 1, "limit": 101}).status_code == 422
    with closing(login(app, "chief_engineer")) as other:
        assert other.get(url, params={"base_version": 1}).status_code == 404
    assert admin.get(url, params={"base_version": 1}).status_code == 403
    assert _snapshot(engine, ids["site"], book_id) == before


def test_replacement_preview_does_not_save_or_override_stale_base(workbook_site):
    engine, app, admin, _, ids = workbook_site
    chief = admin.chief
    base, target = _source(), _source(changed=True)
    upload = chief.post(BASE, files={"file": ("Fixture.xlsx", base, MIME)})
    assert upload.status_code == 201
    book_id = upload.json()["book_id"]
    versions = f"{BASE}/{book_id}/versions"
    before = _snapshot(engine, ids["site"], book_id)
    file = {"file": ("Replacement.xlsx", target, MIME)}
    preview = chief.post(versions + "/from-file/preview", data={"expected_version": 1}, files=file)
    assert preview.status_code == 200, preview.text
    assert preview.headers["cache-control"] == "private, no-store"
    assert preview.json()["target"] == {"version": None, "sha256": sha256(target).hexdigest()}
    assert preview.json()["total"] == 9
    assert _snapshot(engine, ids["site"], book_id) == before
    with closing(login(app, "chief_engineer")) as other:
        assert other.post(versions + "/from-file/preview", data={"expected_version": 1}, files=file).status_code == 404
    assert admin.post(versions + "/from-file/preview", data={"expected_version": 1}, files=file).status_code == 403
    receipt = chief.post(versions + "/from-file", data=dict(expected_version=1, idempotency_key=str(uuid4())), files=file)
    assert receipt.status_code == 201
    after_confirm = _snapshot(engine, ids["site"], book_id)
    assert after_confirm[0][0] == before[0][0] and after_confirm[0][1].content == target
    assert after_confirm[2] == before[2]
    stale = chief.post(versions + "/from-file/preview", data={"expected_version": 1}, files=file)
    assert stale.status_code == 409
    assert _snapshot(engine, ids["site"], book_id) == after_confirm
