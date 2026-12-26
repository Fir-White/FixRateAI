from contextlib import closing
from datetime import date
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from random import Random
from uuid import uuid4
from xml.etree import ElementTree as ET
import zipfile
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from sqlalchemy import text

from app.catalog_excel import MAX_FILE, NS, column, read_workbook, write_workbook
from app.integration.registry_excel import PART, WORK
from app.security.sessions import COOKIE, digest
from app.workbook_cells import add_sheet, cell_is_protected, patch_sheet, read_sheet, sheet_parts
from tests.backend.test_management import equipment, managed
from tests.backend.test_runtime_integration import PREFIX, login, runtime
from tests.fixtures.catalog_source import catalog_book


BASE = PREFIX + "/workbooks"
CATALOG = PREFIX + "/catalog-imports"
MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@pytest.fixture
def workbook_site(managed):
    engine, _, _, _, ids = managed
    try:
        yield managed
    finally:
        with engine.begin() as conn:
            if conn.scalar(text("SELECT to_regclass('source_workbooks')")) is not None:
                conn.execute(text("DELETE FROM source_workbooks WHERE site_id=:site"), ids)


def upload(client, blob, filename="Регламент.xlsx"):
    return client.post(BASE, files={"file": (filename, blob, MIME)})


def test_workbook_save_still_rejects_a_version_that_exceeds_the_xlsx_limit(workbook_site):
    chief = workbook_site[2].chief
    original = write_workbook({"Лист": [["Значение"]]})
    padding = Random(113).randbytes(MAX_FILE)

    def with_padding(size):
        buffer = BytesIO()
        with ZipFile(BytesIO(original)) as source, ZipFile(buffer, "w") as target:
            for entry in source.infolist():
                data = source.read(entry)
                if entry.filename == "[Content_Types].xml":
                    data = data.replace(b"</Types>", b'<Default Extension="bin" ContentType="application/octet-stream"/></Types>')
                target.writestr(entry, data)
            target.writestr("docProps/padding.bin", padding[:size], compress_type=ZIP_DEFLATED)
        return buffer.getvalue()

    padding_size = MAX_FILE - 4096
    remaining = MAX_FILE - len(with_padding(padding_size))
    content = with_padding(padding_size + remaining - 512)
    assert MAX_FILE - 1024 < len(content) <= MAX_FILE
    uploaded = upload(chief, content, "Workbook near size limit.xlsx")
    assert uploaded.status_code == 201, uploaded.text
    versions = f"{BASE}/{uploaded.json()['book_id']}/versions"
    key = str(uuid4())
    value = "".join(Random(17).choices("0123456789abcdefghijklmnopqrstuvwxyz", k=4000))
    save = dict(sheet="Лист", request_id=key, edits=[dict(row=1, values={"A": value})])
    denied = chief.post(versions + "/1/cells", json=save)
    assert denied.status_code == 422, denied.text
    assert denied.json()["detail"] == "Размер Excel должен быть от 1 байта до 5 МиБ"
    assert [item["version"] for item in chief.get(versions).json()["items"]] == [1]
    assert chief.get(versions + "/1/xlsx").content == content
    retry = chief.post(versions + "/1/cells", json=save | {"edits": [dict(row=1, values={"A": "После"})]})
    assert retry.status_code == 200 and retry.json()["workbook"]["version"] == 2


def test_independent_save_of_identical_cells_keeps_the_existing_version(workbook_site, monkeypatch):
    chief = workbook_site[2].chief
    original = write_workbook({"Лист": [["До"]], "Второй лист": [["Контроль"]]})
    uploaded = upload(chief, original)
    assert uploaded.status_code == 201, uploaded.text
    versions = f"{BASE}/{uploaded.json()['book_id']}/versions"
    command = dict(sheet="Лист", edits=[dict(row=1, values={"A": "После"})])

    with monkeypatch.context() as patch:
        patch.setattr(zipfile.time, "localtime", lambda *_: (2030, 1, 1, 0, 0, 0, 1, 1, -1))
        first = chief.post(versions + "/1/cells", json=command | {"request_id": str(uuid4())})
        assert first.status_code == 200 and first.json()["workbook"]["version"] == 2
        patch.setattr(zipfile.time, "localtime", lambda *_: (2030, 1, 1, 0, 1, 0, 1, 1, -1))
        second = chief.post(versions + "/2/cells", json=command | {"request_id": str(uuid4())})
        assert second.status_code == 200 and second.json()["workbook"]["version"] == 2

    assert chief.get(versions + "/1/xlsx").content == original
    exported = chief.get(versions + "/2/xlsx").content
    with ZipFile(BytesIO(original)) as before, ZipFile(BytesIO(exported)) as after:
        untouched = sheet_parts(before)["Второй лист"]
        assert before.read(untouched) == after.read(untouched)
        assert {part.filename: part.date_time for part in before.infolist()} == {
            part.filename: part.date_time for part in after.infolist()
        }
    assert [item["version"] for item in chief.get(versions).json()["items"]] == [2, 1]


def test_saving_original_value_does_not_create_first_revision(workbook_site):
    engine, _, admin, _, ids = workbook_site
    chief = admin.chief
    original = write_workbook({"Лист": [["Без изменений"]], "Контроль": [["Второй лист"]]})
    uploaded = upload(chief, original)
    assert uploaded.status_code == 201
    book = uploaded.json()["book_id"]
    versions = f"{BASE}/{book}/versions"
    for _ in range(2):
        response = chief.post(versions + "/1/cells", json=dict(
            sheet="Лист", request_id=str(uuid4()), edits=[dict(row=1, values={"A": "Без изменений"})]))
        assert response.status_code == 200, response.text
        assert response.json()["workbook"]["version"] == 1
        assert response.json()["workbook"]["sha256"] == sha256(original).hexdigest()

    assert chief.get(versions + "/1/xlsx").content == original
    with engine.connect() as conn:
        scope = dict(site=ids["site"], book=book)
        rows = conn.execute(text("""SELECT version,sha256,content FROM source_workbook_versions
            WHERE site_id=:site AND book_id=:book"""), scope).all()
        assert [(version, digest, bytes(content)) for version, digest, content in rows] == [
            (1, sha256(original).hexdigest(), original)]
        assert conn.scalar(text("""SELECT count(*) FROM audit_events WHERE site_id=:site
            AND entity_type='source_workbooks' AND entity_id=:book AND action='save_version'"""), scope) == 0


def test_mixed_patch_preserves_unmodified_rich_text_and_numeric_date():
    original = write_workbook({"Лист": [["Значение", "До", "Дата"]], "Контроль": [["Второй лист"]]})
    buffer = BytesIO()
    with ZipFile(BytesIO(original)) as source, ZipFile(buffer, "w") as target:
        member = sheet_parts(source)["Лист"]
        for entry in source.namelist():
            if entry == member:
                target.writestr(entry, f'''<worksheet xmlns="{NS}"><sheetData><row r="1">
                  <c r="A1" t="inlineStr"><is><r><rPr><b/></rPr><t>Тест</t></r><r><t> XLSX</t></r></is></c>
                  <c r="B1" t="inlineStr"><is><t>До</t></is></c><c r="C1" s="1"><v>46023.5</v></c>
                  </row></sheetData></worksheet>''')
            else:
                target.writestr(entry, source.read(entry))
        target.writestr("xl/styles.xml", f'''<styleSheet xmlns="{NS}">
            <cellXfs count="2"><xf numFmtId="0"/><xf numFmtId="14"/></cellXfs></styleSheet>''')
    content = buffer.getvalue()
    rows = read_workbook(content, provenance=True)["Лист"]
    assert rows[0][1]["C"]["value"] == "2026-01-01"
    result = patch_sheet(content, "Лист", rows, [], {1: {"A": "Тест XLSX", "B": "После", "C": "2026-01-01"}}, [])

    def cells(package):
        root = ET.fromstring(package.read(member))
        return {node.get("r"): node for node in root.findall(f".//{{{NS}}}c")}

    with ZipFile(BytesIO(content)) as before, ZipFile(BytesIO(result)) as after:
        old, new = cells(before), cells(after)
        for key in ("A1", "C1"):
            assert ET.tostring(new[key]) == ET.tostring(old[key])
        assert new["B1"].findtext(f"{{{NS}}}is/{{{NS}}}t") == "После"
        assert after.namelist() == before.namelist()
        assert all(before.read(name) == after.read(name) for name in before.namelist() if name != member)


@pytest.mark.parametrize(("cell", "value"), [("A", "15"), ("C", "")])
def test_unchanged_protected_cells_cannot_be_saved(cell, value):
    original = write_workbook({"Лист": [[15, "Группа", None, "До"]]})
    buffer = BytesIO()
    with ZipFile(BytesIO(original)) as source, ZipFile(buffer, "w") as target:
        member = sheet_parts(source)["Лист"]
        for entry in source.namelist():
            data = source.read(entry)
            if entry == member:
                root = ET.fromstring(data)
                formula = root.find(f'.//{{{NS}}}c[@r="A1"]')
                formula.clear()
                formula.set("r", "A1")
                ET.SubElement(formula, f"{{{NS}}}f").text = "10+5"
                ET.SubElement(formula, f"{{{NS}}}v").text = "15"
                merges = ET.SubElement(root, f"{{{NS}}}mergeCells", count="1")
                ET.SubElement(merges, f"{{{NS}}}mergeCell", ref="B1:C1")
                data = ET.tostring(root)
            target.writestr(entry, data)
    content = buffer.getvalue()
    rows, spans = read_sheet(content, read_workbook(content, provenance=True), "Лист")
    with pytest.raises(ValueError, match=rf"{cell}1: формула или защищённая ячейка"):
        patch_sheet(content, "Лист", rows, spans, {1: {cell: value, "D": "После"}}, [])


def test_literal_whitespace_change_is_not_a_noop():
    content = write_workbook({"Лист": [["  Тест  "]]})
    rows = read_workbook(content, provenance=True)["Лист"]
    assert patch_sheet(content, "Лист", rows, [], {1: {"A": "  Тест  "}}, []) == content
    result = patch_sheet(content, "Лист", rows, [], {1: {"A": "Тест"}}, [])
    with ZipFile(BytesIO(result)) as package:
        root = ET.fromstring(package.read("xl/worksheets/sheet1.xml"))
        assert root.findtext(f".//{{{NS}}}t") == "Тест"


def test_expired_workbook_session_cannot_write_and_same_scope_can_retry(workbook_site):
    engine, _, admin, sign_in, _ = workbook_site
    chief = admin.chief
    original = write_workbook({"Лист": [["Показатель", "До"]]})
    uploaded = upload(chief, original)
    assert uploaded.status_code == 201, uploaded.text
    book = uploaded.json()["book_id"]
    versions = f"{BASE}/{book}/versions"
    profile = chief.get("/api/v1/auth/session").json()["profile"]
    with engine.begin() as conn:
        expired = conn.execute(text("""UPDATE fixrate_sessions SET expires_at=now()-interval '1 second'
            WHERE token_hash=:token"""), dict(token=digest(chief.cookies[COOKIE])))
        assert expired.rowcount == 1
    command = dict(sheet="Лист", request_id=str(uuid4()), edits=[dict(row=1, values={"B": "После"})])
    denied = chief.post(versions + "/1/cells", json=command)
    assert denied.status_code == 401 and "Сессия истекла" in denied.json()["detail"]
    with closing(sign_in(profile["email"])) as recovered:
        fresh = recovered.get("/api/v1/auth/session").json()["profile"]
        assert (fresh["userId"], fresh["siteId"], fresh["role"]) == (profile["userId"], profile["siteId"], profile["role"])
        assert [item["version"] for item in recovered.get(versions).json()["items"]] == [1]
        saved = recovered.post(versions + "/1/cells", json=command)
        assert saved.status_code == 200 and saved.json()["workbook"]["version"] == 2
        assert recovered.get(versions + "/1/xlsx").content == original
        assert recovered.get(versions + "/2/cells").json()["rows"][0]["values"]["B"] == "После"


def test_workbook_cells_save_updates_registry_and_new_version_atomically(workbook_site):
    engine, app, admin, _, ids = workbook_site
    chief = admin.chief
    existing = equipment(admin, ids)
    original = write_workbook({"Оборудование": [
        ["Код системы", "Инвентарный номер", "Название", "Ревизия"],
        ["MANAGED", existing["asset_code"], "Старое имя из файла", "1"],
    ]})
    book = upload(chief, original).json()
    root = f"{BASE}/{book['book_id']}/versions"
    cells = chief.get(root + "/1/cells")
    assert cells.status_code == 200, cells.text
    row = cells.json()["rows"][0]
    assert cells.json()["registry"] and row["values"]["C"] == existing["name"]
    command = dict(sheet="Оборудование", request_id=str(uuid4()),
                   edits=[dict(row=2, values={"C": "Насос исправлен"}, registry_revision=row["registry_revision"])],
                   added=[{"A": "MANAGED", "B": "PUMP-2", "C": "Новый насос"}])
    with closing(login(app, "chief_engineer")) as unrelated:
        assert unrelated.get(root + "/1/cells").status_code == 404
    assert admin.post(root + "/1/cells", json=command).status_code == 403
    invalid = chief.post(root + "/1/cells", json={**command, "added": [{"A": "UNKNOWN", "B": "PUMP-2", "C": "Насос"}]})
    assert invalid.status_code == 422, invalid.text
    assert chief.get(root).json()["total"] == 1
    assert chief.get(root + "/1/cells").json()["rows"][0]["values"]["C"] == existing["name"]
    saved = chief.post(root + "/1/cells", json=command)
    assert saved.status_code == 200, saved.text
    assert saved.json()["workbook"]["version"] == 2 and saved.json()["registry_saved"] == 2
    assert chief.post(root + "/1/cells", json=command).json() == saved.json()
    assert chief.post(root + "/1/cells", json={**command, "request_id": str(uuid4())}).status_code == 409
    assert chief.get(root + "/1/xlsx").content == original
    updated = read_workbook(chief.get(root + "/2/xlsx").content)["Оборудование"]
    assert updated[1][1]["C"]["value"] == "Насос исправлен"
    assert updated[2][1]["C"]["value"] == "Новый насос"
    registry = chief.get(PREFIX + "/registry").json()["items"]
    assert {item["name"] for item in registry} == {"Насос исправлен", "Новый насос"}
    next_row = chief.get(root + "/2/cells").json()["rows"][0]
    with engine.begin() as conn:
        conn.execute(text("UPDATE equipment SET name='Новое имя из реестра',revision=revision+1 WHERE equipment_id=:id"),
                     dict(id=existing["equipment_id"]))
    stale = chief.post(root + "/2/cells", json=dict(sheet="Оборудование", request_id=str(uuid4()),
        edits=[dict(row=2, values={"C": "Устаревшая правка"}, registry_revision=next_row["registry_revision"])]))
    assert stale.status_code == 409, stale.text
    assert chief.get(root + "/2/cells").json()["rows"][0]["values"]["C"] == "Новое имя из реестра"


def test_workbook_grid_preserves_unmodified_parts_of_original_customer_workbooks():
    books = list((Path(__file__).resolve().parents[2] / "data" / "customer").glob("*.xlsx"))
    if len(books) < 2:
        pytest.skip("Локальные книги заказчика недоступны")
    for book in books:
        data = book.read_bytes()
        sheets = read_workbook(data, provenance=True)
        title = next(iter(sheets))
        rows, spans = read_sheet(data, sheets, title)
        number, column = next((number, key) for number, cells in rows for key, cell in cells.items()
                              if cell["value"] and not cell["formula"] and not cell_is_protected(key, number, spans))
        patched = patch_sheet(data, title, rows, spans, {number: {column: "Проверка правки"}}, [{"A": "Проверка строки"}])
        with ZipFile(BytesIO(data)) as old, ZipFile(BytesIO(patched)) as new:
            member = sheet_parts(old)[title]
            assert old.namelist() == new.namelist()
            assert all(old.read(entry) == new.read(entry) for entry in old.namelist() if entry != member)
        result = dict(read_workbook(patched)[title])
        assert result[number][column]["value"] == "Проверка правки"
        assert result[max(result)]["A"]["value"] == "Проверка строки"
        assert book.read_bytes() == data


def test_new_workbook_sheet_saved_for_existing_order_change_workflow(workbook_site):
    chief = workbook_site[2].chief
    original = write_workbook({"Данные": [["Начальная запись"]]})
    assert list(read_workbook(add_sheet(original, "Новый"))) == ["Данные", "Новый"]
    book = upload(chief, original).json()
    root = f"{BASE}/{book['book_id']}/versions"
    response = chief.post(root + "/1/cells", json=dict(
        sheet="Изменения нарядов", request_id=str(uuid4()), new_sheet=True,
        added=[{"A": "A"}, {"A": "B"}]))
    assert response.status_code == 200, response.text
    assert chief.get(root+"/2/cells", params={"sheet": "Изменения нарядов"}).json()["rows"][1]["values"]["A"] == "B"
    assert chief.get(root+"/1/xlsx").content == original


def test_workbook_search_and_safe_sheet_changes_preserve_versions(workbook_site):
    chief = workbook_site[2].chief
    original = write_workbook({"Январь": [["Контроль"]] * 110 + [["Найти насос"]], "Февраль": [["Инвертор насоса"]]})
    identity = upload(chief, original).json()["book_id"]
    versions = f"{BASE}/{identity}/versions"
    endpoint = versions + "/1/cells"
    view = chief.get(endpoint, params={"find": "НАЙТИ НАСОС"}).json()
    assert len(view["rows"]) == 111
    assert view["matches"] == [dict(number=111, key="A", offset=0)]
    located = chief.get(endpoint, params={"row": 111}).json()
    assert located["offset"] == 0 and len(located["rows"]) == 111 and any(row["number"] == 111 for row in located["rows"])
    search = chief.get(versions + "/1/search", params={"q": "насос"})
    assert search.status_code == 200
    assert search.json() == {"matches": [
        dict(sheet="Январь", number=111, key="A", offset=0),
        dict(sheet="Февраль", number=1, key="A", offset=0),
    ], "truncated": False}
    assert view["appearance"]["can_rename"] and view["appearance"]["can_delete"]
    rename = dict(sheet="Январь", request_id=str(uuid4()), rename_sheet="Март")
    assert chief.post(endpoint, json={**rename, "rename_sheet": "Работы"}).status_code == 422
    first = chief.post(endpoint, json=rename)
    assert first.status_code == 200, first.text
    assert chief.post(endpoint, json=rename).json() == first.json()
    assert chief.get(versions + "/2/cells").json()["sheets"] == ["Март", "Февраль"]
    assert chief.post(endpoint, json={**rename, "request_id": str(uuid4())}).status_code == 409
    second = chief.post(versions + "/2/cells", json=dict(sheet="Февраль", request_id=str(uuid4()), delete_sheet=True))
    assert second.status_code == 200, second.text
    assert chief.get(versions + "/1/xlsx").content == original
    opened = read_workbook(chief.get(versions + "/3/xlsx").content)
    assert list(opened) == ["Март"] and opened["Март"][-1][1]["A"]["value"] == "Найти насос"
    assert not chief.get(versions + "/3/cells").json()["appearance"]["can_delete"]
    reject = chief.post(versions + "/3/cells", json=dict(sheet="Март", request_id=str(uuid4()), delete_sheet=True))
    assert reject.status_code == 422


def test_workbook_formula_blocks_sheet_structure_edits():
    from app.catalog_excel import NS
    from app.workbook_cells import change_sheet_structure

    original = write_workbook({"Лист1": [[1]], "Лист2": [[5]]})
    updated = BytesIO()
    with ZipFile(BytesIO(original)) as source, ZipFile(updated, "w") as target:
        for entry in source.namelist():
            content = source.read(entry)
            if entry == "xl/worksheets/sheet1.xml":
                from xml.etree import ElementTree as ET
                root = ET.fromstring(content)
                cell = root.find(f".//{{{NS}}}c")
                cell.insert(0, ET.Element(f"{{{NS}}}f"))
                cell[0].text = "Лист2!A1"
                content = ET.tostring(root)
            target.writestr(entry, content)
    with pytest.raises(ValueError, match="Структуру этого листа"):
        change_sheet_structure(updated.getvalue(), "Лист2", "Лист3")


def test_typed_workbook_adds_and_removes_parts_and_draft_maintenance(workbook_site):
    _, _, admin, _, ids = workbook_site
    chief = admin.chief
    pump = equipment(admin, ids)
    asset = pump["asset_code"]
    today = date.today().isoformat()
    content = write_workbook({"Работы": [WORK], "Детали": [PART]})
    saved = chief.post(BASE, files={"file": ("pilot.xlsx", content, MIME)}, data={"document_type": "parts"})
    assert saved.status_code == 201, saved.text
    assert saved.json()["document_type"] == "parts"
    base = f"{BASE}/{saved.json()['book_id']}/versions"

    def cells(version, sheet):
        return chief.get(f"{base}/{version}/cells", params={"sheet": sheet}).json()

    def save(version, sheet, **data):
        return chief.post(f"{base}/{version}/cells", json=dict(sheet=sheet, request_id=str(uuid4()), **data))

    def row_values(headers, values):
        return {column(headers.index(label)+1): value for label, value in values.items()}

    def registry():
        return next(item for item in chief.get(PREFIX+"/registry").json()["items"] if item["asset_code"] == asset)

    assert chief.get(base+"/1/cells").json()["sheet"] == "Детали"
    part = save(1, "Детали", added=[row_values(PART, {
        "Инвентарный номер": asset, "Позиция": "seal", "Деталь": "Уплотнение",
        "Дата установки": today, "Единица наработки": "hour", "Начальная наработка": "0",
    })])
    assert part.status_code == 200, part.text
    assert registry()["components"][0]["name"] == "Уплотнение"
    row = cells(2, "Детали")["rows"][0]
    assert row["removable"] and row["registry_revision"]
    removal = {str(row["number"]): row["registry_revision"]}
    assert save(2, "Детали", removed=removal, reason="Снято при осмотре").status_code == 200
    assert not cells(3, "Детали")["rows"]
    assert registry()["components"][0]["removed_on"] == today
    assert registry()["components"][0]["removal_reason"] == "Снято при осмотре"

    added = save(3, "Работы", added=[row_values(WORK, {
        "Инвентарный номер": asset, "Код работы": "XLS-MAINT", "Работа": "Проверка насоса",
        "Вид ТО": "ТО2", "Периодичность": "месяц", "Интервал": "1", "Опорная дата": today,
        "Начало действия": today, "Часы": "1", "Единица часов": "person_hour", "Бригада": "1",
        "Длительность, мин": "60", "Инструкция": "Сверить показания",
        "Пункты регламента": "Зафиксировать давление\nПроверить протечки",
    })])
    assert added.status_code == 200, added.text
    assert registry()["services"][0]["enabled"] is False
    assert len(registry()["services"][0]["checklist"]) == 2
    work = cells(4, "Работы")["rows"][0]
    updated = save(4, "Работы", edits=[dict(row=work["number"],registry_revision=work["registry_revision"],
        values=row_values(WORK, {"Пункты регламента": "Проверить протечки\nЗаписать результат"}))])
    assert updated.status_code == 200, updated.text
    assert [entry["text"] for entry in registry()["services"][0]["checklist"]] == ["Проверить протечки","Записать результат"]
    work = cells(5, "Работы")["rows"][0]
    archived = save(5, "Работы", removed={str(work["number"]): work["registry_revision"]}, reason="Дублирующий черновик")
    assert archived.status_code == 200, archived.text
    assert registry()["services"] == []
    assert not cells(6, "Работы")["rows"]
    assert chief.get(base+"/1/xlsx").content == content


def test_original_is_immutable_and_scoped(workbook_site):
    _, app, admin, _, _ = workbook_site
    chief = admin.chief
    content = write_workbook({"Январь": [["Операция", 12]], "Сводка": [["Всего", 12]]})
    original = upload(chief, content)
    assert original.status_code == 201, original.text
    saved = original.json()
    identity = saved["book_id"]
    assert saved["version"] == 1 and saved["sha256"] == sha256(content).hexdigest()
    duplicate = upload(chief, content)
    assert duplicate.status_code == 200 and duplicate.json() == saved

    listing = chief.get(BASE)
    assert listing.headers["cache-control"] == "private, no-store"
    assert listing.json() == {"items": [saved], "total": 1}
    assert chief.get(f"{BASE}/{identity}/versions").json() == {"items": [saved], "total": 1}
    download = chief.get(f"{BASE}/{identity}/versions/1/xlsx")
    assert download.status_code == 200 and download.content == content
    assert download.headers["content-type"] == MIME
    assert chief.get(f"{BASE}/{identity}/versions/2/xlsx").status_code == 404
    assert upload(admin, content).status_code == 403
    with closing(login(app, "chief_engineer")) as other:
        assert other.get(f"{BASE}/{identity}/versions").status_code == 404
        assert other.get(f"{BASE}/{identity}/versions/1/xlsx").status_code == 404
    with closing(login(app, "executor")) as worker:
        assert worker.get(BASE).status_code == 403
        assert upload(worker, content).status_code == 403


def test_empty_replacement_is_rejected_without_recording_a_new_version(workbook_site):
    engine, _, admin, _, ids = workbook_site
    chief = admin.chief
    source = write_workbook({"Январь": [["Реестр работ"]], "Сводка": [[1]]})
    empty = write_workbook({"Январь": [[None, "  "]], "Сводка": [[]]})
    book = upload(chief, source).json()["book_id"]
    versions = f"{BASE}/{book}/versions"
    fields = dict(expected_version=1, idempotency_key=str(uuid4()))
    first_upload = upload(chief, empty)
    rejected = chief.post(versions + "/from-file", data=fields, files={"file": ("Замена.xlsx", empty, MIME)})
    assert first_upload.status_code == rejected.status_code == 422
    assert rejected.json()["detail"] == first_upload.json()["detail"]
    assert rejected.json()["error"]["code"] == first_upload.json()["error"]["code"] == "VALIDATION_ERROR"
    assert chief.get(versions + "/1/xlsx").content == source
    with engine.connect() as conn:
        scope = dict(site=ids["site"], book=book)
        assert conn.scalars(text("""SELECT version FROM source_workbook_versions
            WHERE site_id=:site AND book_id=:book"""), scope).all() == [1]
        assert conn.scalar(text("""SELECT count(*) FROM audit_events WHERE site_id=:site AND entity_id=:book
            AND action IN ('save_from_file','save_version')"""), scope) == 0

    replacement = write_workbook({"Сводка": [["Следующая версия"]]})
    files = {"file": ("Замена.xlsx", replacement, MIME)}
    saved = chief.post(versions + "/from-file", data=fields, files=files)
    assert saved.status_code == 201 and saved.json()["version"] == 2, saved.text
    repeated = chief.post(versions + "/from-file", data=fields, files=files)
    assert repeated.status_code == 200 and repeated.json() == saved.json()
    stale = chief.post(versions + "/from-file", data=fields | {"idempotency_key": str(uuid4())},
                      files={"file": ("Замена.xlsx", empty, MIME)})
    assert stale.status_code == 409
    assert [item["version"] for item in chief.get(versions).json()["items"]] == [2, 1]


def test_delete_workbook_removes_all_versions_and_keeps_prepared_catalog(workbook_site):
    engine, app, admin, _, ids = workbook_site
    chief = admin.chief
    original = catalog_book(2)
    book = upload(chief, original, "Проверка удаления.xlsx").json()["book_id"]
    path = f"{BASE}/{book}"
    saved = chief.post(path + "/versions/1/catalog")
    assert saved.status_code == 201, saved.text
    catalog_id = saved.json()["import_id"]
    uploaded = chief.post(path + "/versions/from-file", files={"file": ("Версия.xlsx", write_workbook({"Лист": [["Изменение"]]}), MIME)},
                          data={"expected_version": 1, "idempotency_key": str(uuid4())})
    assert uploaded.status_code == 201, uploaded.text
    assert chief.delete(path, params={"expected_version": 1}).status_code == 409
    assert chief.delete(path).status_code == 422
    assert admin.delete(path, params={"expected_version": 2}).status_code == 403
    with closing(login(app, "chief_engineer")) as other:
        assert other.delete(path, params={"expected_version": 2}).status_code == 404
    with closing(login(app, "engineer")) as reader:
        assert reader.delete(path, params={"expected_version": 2}).status_code == 403
    for _ in range(2):
        removed = chief.delete(path, params={"expected_version": 2})
        assert removed.status_code == 204 and not removed.content, removed.text
    assert chief.get(path + "/versions").status_code == 404
    for version in (1, 2):
        assert chief.get(f"{path}/versions/{version}/xlsx").status_code == 404
    assert chief.get(BASE + "/schedules", params={"q": "Проверка удаления"}).json()["items"] == []
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM source_workbook_versions WHERE book_id=:book"), {"book": book}) == 0
        assert conn.scalar(text("SELECT count(*) FROM regulation_catalog_imports WHERE import_id=:id"), {"id": catalog_id}) == 1
        assert conn.scalar(text("""SELECT count(*) FROM audit_events WHERE site_id=:site AND entity_id=:book
                                    AND entity_type='source_workbooks' AND action='delete'"""), dict(ids, book=book)) == 1
    new_upload = upload(chief, original)
    assert new_upload.status_code == 201 and new_upload.json()["book_id"] != book


def test_explicit_catalog_import_uses_only_selected_version(workbook_site):
    engine, _, admin, _, ids = workbook_site
    chief = admin.chief
    book = upload(chief, catalog_book(2)).json()
    unsupported = upload(chief, write_workbook({"График": [["Смена", "Время"]]})).json()
    assert chief.get(CATALOG).json()["total"] == 0
    endpoint = f"{BASE}/{book['book_id']}/versions/1/catalog"
    check = chief.get(endpoint + "/preview")
    assert check.status_code == 200, check.text
    assert check.json()["summary"]["operation_count"] == 2 and len(check.json()["operations"]) == 2
    assert chief.get(CATALOG).json()["total"] == 0
    assert chief.get(f"{BASE}/{unsupported['book_id']}/versions/1/catalog/preview").status_code == 422
    first = chief.post(endpoint)
    assert first.status_code == 201, first.text
    assert first.json()["status"] == "draft" and first.json()["summary"]["operation_count"] == 2
    again = chief.post(endpoint)
    assert again.status_code == 200 and again.json()["import_id"] == first.json()["import_id"]
    assert chief.get(CATALOG).json()["total"] == 1
    imported = chief.post(f"{BASE}/from-catalog/{first.json()['import_id']}")
    assert imported.status_code == 200 and imported.json()["book_id"] == book["book_id"]
    assert chief.post(f"{BASE}/{unsupported['book_id']}/versions/1/catalog").status_code == 422
    assert chief.get(f"{BASE}/{unsupported['book_id']}/versions/1/xlsx").status_code == 200
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM work_orders WHERE site_id=:site"), ids) == 0


def test_unsupported_xlsx_is_rejected(workbook_site):
    _, _, admin, _, _ = workbook_site
    chief = admin.chief
    original = write_workbook({"Лист 1": [["Значение"]]})
    stream = BytesIO()
    with ZipFile(BytesIO(original)) as source, ZipFile(stream, "w") as output:
        for name in source.namelist():
            output.writestr(name, source.read(name))
        output.writestr("xl/externalLinks/externalLink1.xml", "<externalLink/>")
    cases = (
        (original, "Workbook.xlsm", 422),
        (b"not a workbook", "Workbook.xlsx", 422),
        (stream.getvalue(), "Workbook.xlsx", 422),
        (b"0" * (MAX_FILE + 1), "Workbook.xlsx", 413),
        (b"", "Empty.xlsx", 422),
        (write_workbook({"Лист 1": [[None]]}), "Blank.xlsx", 422),
    )
    for content, name, status_code in cases:
        assert upload(chief, content, name).status_code == status_code
    assert "нет заполненных ячеек" in upload(chief, cases[-1][0], "Blank.xlsx").json()["detail"]
    assert chief.get(BASE).json()["total"] == 0


def test_workbook_review_options_pin_the_version_and_exclude_hidden_sheets(workbook_site):
    engine, _, admin, _, ids = workbook_site
    chief = admin.chief
    source = BytesIO(write_workbook({
        "Закупки": [["Наименование", "Количество", "Поставщик"], ["Фильтр", 3, "Компания"]],
        "Скрытый": [["Код работы", "Инвентарный номер", "Код операции", "Начало", "Крайний срок"],
                    ["hidden", "unknown", "unknown", "2027-01-10 09:00", "2027-01-10"]],
        "График": [["Операция", "Вид ТО", "Периодичность", "Часы", "Январь"],
                   [None, None, None, None, *range(1, 32)],
                   ["Очистка", "ТО1", "1/мес", "", "ТО1"]],
    }))
    package = BytesIO()
    with ZipFile(source) as original, ZipFile(package, "w") as target:
        for member in original.namelist():
            data = original.read(member)
            if member == "xl/workbook.xml":
                data = data.replace(b'sheetId="2"', b'sheetId="2" state="hidden"')
            target.writestr(member, data)
    content = package.getvalue()
    response = chief.post(BASE, files={"file": ("График.xlsx", content, MIME)},
                          data={"document_type": "maintenance_schedule"})
    assert response.status_code == 201, response.text
    versions = f"{BASE}/{response.json()['book_id']}/versions"
    graph = chief.get(BASE + "/schedules", params={"q": "График.xlsx"}).json()["items"][0]
    assert graph["sheet_count"] == 3 and graph["systems"] == []
    check = chief.get(versions + "/1/schedule-check").json()
    assert check["recognized"] == 0
    assert [sheet["included"] for sheet in check["sheets"]] == [True, False, True]
    assert {issue.get("code") for issue in check["issues"]} >= {"missing_year", "purpose_mismatch"}
    command = dict(sheet="График", request_id=str(uuid4()), sync_schedule=True, publish_schedule=False,
                   schedule_options=dict(year=2027, sheets={"Закупки": {"included": False},
                                                           "График": {"system_id": str(ids["system"])}}))
    saved = chief.post(versions + "/1/cells", json=command)
    assert saved.status_code == 200, saved.text
    assert saved.json()["workbook"]["version"] == 2
    assert chief.post(versions + "/1/cells", json=command).json() == saved.json()
    assert chief.post(versions + "/1/cells", json=command | {"request_id": str(uuid4())}).status_code == 409
    reviewed = chief.get(versions + "/2/schedule-check").json()
    assert [sheet["included"] for sheet in reviewed["sheets"]] == [False, False, True]
    assert reviewed["sources"][0]["year"] == 2027 and not any(issue.get("code") for issue in reviewed["issues"])
    graph = chief.get(BASE + "/schedules", params={"q": "График.xlsx"}).json()["items"][0]
    assert graph["version"] == 2 and graph["sheet_count"] == 3 and graph["systems"] == ["Managed system"]
    assert chief.get(versions + "/1/schedule-check").json()["options"] == {}
    assert chief.get(versions + "/2/xlsx").content == content
    duplicate = upload(chief, content, "Копия.xlsx")
    assert duplicate.status_code == 200 and duplicate.headers["X-FixRate-Workbook-Duplicate"] == "1"
    assert duplicate.json() == saved.json()["workbook"]
    invalid = command | {"request_id": str(uuid4()), "schedule_options": {"sheets": {"График": {"system_id": str(uuid4())}}}}
    assert chief.post(versions + "/2/cells", json=invalid).status_code == 422
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM source_workbook_schedule_rows WHERE site_id=:site"), ids) == 0


def test_procurement_workbook_reports_only_valid_priced_rows(workbook_site):
    _, _, admin, _, _ = workbook_site
    chief = admin.chief
    content = write_workbook({"Материалы": [
        ["Ед. изм.", "Цена, ₽", "Наименование", "Количество", "Дата закупки"],
        ["шт.", "10,25", "Фильтр", 4, "2027-03-21"],
        ["шт.", "10,25", "Фильтр", 4, "2027-03-21"],
        ["шт.", "-1", "Клапан", 2, "2027-04-21"],
        ["шт.", "0", "Крепление", 2, "2027-04-21"],
    ]})
    receipt = chief.post(BASE, files={"file": ("План.xlsx", content, MIME)}, data={"document_type": "procurement_plan"})
    assert receipt.status_code == 201, receipt.text
    version = f"{BASE}/{receipt.json()['book_id']}/versions/1"
    check = chief.get(version + "/schedule-check").json()
    assert check["state"] == "source_only" and check["issue_count"] == 2
    assert check["procurement"] == [
        {"month": "2027-03", "items": 1, "rubles": "41.00"},
        {"month": "2027-04", "items": 1, "rubles": "0.00"},
    ]
    wrong = chief.get(version + "/schedule-check", params={"document_type": "maintenance_schedule"}).json()
    assert wrong["state"] == "needs_data" and wrong["issues"][0]["code"] == "purpose_mismatch"
    assert {field: wrong["issues"][0][field] for field in ("sheet", "row", "column", "offset")} == {
        "sheet": "Материалы", "row": 1, "column": "C", "offset": 0,
    }
    saved = chief.post(version + "/cells", json=dict(sheet="Материалы", request_id=str(uuid4()), sync_schedule=True))
    assert saved.status_code == 200, saved.text
    assert saved.json()["schedule"]["procurement"] == check["procurement"]


def test_catalog_open_returns_latest_without_changing_original(workbook_site):
    engine, _, admin, _, ids = workbook_site
    chief = admin.chief
    original = catalog_book(2)
    book = upload(chief, original).json()
    catalog = chief.post(f"{BASE}/{book['book_id']}/versions/1/catalog").json()
    revised = write_workbook({"Сводка": [["Контроль", 12]]})
    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO source_workbook_versions(site_id,book_id,version,sha256,content,created_by)
            VALUES (:site,:book,2,:sha,:content,:author)
        """), dict(site=ids["site"],book=book["book_id"],sha=sha256(revised).hexdigest(),
                   content=revised,author=book["created_by"]))

    path = f"{BASE}/from-catalog/{catalog['import_id']}"
    latest = chief.post(path)
    assert latest.status_code == 200 and latest.json()["version"] == 2
    assert latest.json()["book_id"] == book["book_id"]
    assert chief.get(f"{BASE}/{book['book_id']}/versions/1/xlsx").content == original


def test_workbook_editor_detaches_connections_without_editing_original(workbook_site):
    from app.workbooks import editor_workbook

    _, _, admin, _, _ = workbook_site
    chief = admin.chief
    original = write_workbook({"Лист 1": [["Значение", 1]]})
    stream = BytesIO()
    with ZipFile(BytesIO(original)) as source, ZipFile(stream, "w") as output:
        for name in source.namelist():
            data = source.read(name)
            if name == "xl/_rels/workbook.xml.rels":
                data = data.replace(b"</Relationships>",
                    b'<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/connections" Target="connections.xml" /></Relationships>')
            if name == "[Content_Types].xml":
                data = data.replace(b"</Types>",
                    b'<Override PartName="/xl/connections.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.connections+xml" /></Types>')
            output.writestr(name, data)
        output.writestr("xl/connections.xml", "<connections><connection><dbPr connection='SYNTHETIC'/></connection></connections>")
    book = stream.getvalue()
    response = upload(chief, book)
    assert response.status_code == 201, response.text
    path = f"{BASE}/{response.json()['book_id']}/versions/1/xlsx"
    assert chief.get(path).content == book
    copy = editor_workbook(book)
    with ZipFile(BytesIO(copy)) as package:
        assert "xl/connections.xml" not in package.namelist()
        assert b"connections.xml" not in package.read("[Content_Types].xml")
        assert b"connections.xml" not in package.read("xl/_rels/workbook.xml.rels")
    assert chief.get(path).content == book
