from contextlib import closing
from datetime import date
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

import pytest
from sqlalchemy import text

from app.catalog_excel import MAX_FILE, column, read_workbook, write_workbook
from app.integration.registry_excel import PART, WORK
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
    assert view["matches"] == [dict(number=111, key="A", offset=100)]
    search = chief.get(versions + "/1/search", params={"q": "насос"})
    assert search.status_code == 200
    assert search.json() == {"matches": [
        dict(sheet="Январь", number=111, key="A", offset=100),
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
    )
    for content, name, status_code in cases:
        assert upload(chief, content, name).status_code == status_code
    assert chief.get(BASE).json()["total"] == 0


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
