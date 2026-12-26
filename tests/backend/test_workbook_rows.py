"""Middle-row insertion coverage: XML shifting and HTTP save orchestration."""

from datetime import date
from io import BytesIO
from pathlib import Path
from uuid import uuid4
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.workbook.defined_name import DefinedName
from sqlalchemy import text

from app.catalog_excel import NS, column, read_workbook, write_workbook
from app.integration.registry_excel import PART
from app.workbook_cells import read_sheet
from app.workbook_rows import apply_row_inserts, insert_worksheet_rows
from tests.backend.test_management import equipment, managed
from tests.backend.test_runtime_integration import PREFIX, runtime
from tests.backend.test_workbooks import BASE, MIME, upload, workbook_site

CUSTOMER = Path(__file__).resolve().parents[2] / "data" / "customer" / "intelligent_planning_2027.xlsx"


def _structure_book(*, merge: str | None = None, protected: bool = False) -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.title = "Январь"
    sheet.append(["Статья", "План", "Факт", "Формула"])
    sheet.append(["Материалы", 10, 7, "=B2-C2"])
    sheet.append(["Работы", 20, 15, "=B3-C3"])
    sheet.append(["Итого", "=SUM(B2:B3)", "=SUM(C2:C3)", "=B4-C4"])
    other = book.create_sheet("Сводка")
    other["A1"] = "=SUM(Январь!B2:B4)"
    other["A2"] = "=Январь!D4"
    sheet.auto_filter.ref = "A1:D4"
    book.defined_names.add(DefinedName("ПланФакт", attr_text="'Январь'!$B$2:$B$4"))
    if merge:
        sheet["A6"] = "Объединение"
        sheet.merge_cells(merge)
    if protected:
        sheet.protection.sheet = True
    raw = BytesIO()
    book.save(raw)
    return raw.getvalue()


def test_customer_workbook_insert_shifts_formulas_filters_names_and_cache():
    if not CUSTOMER.exists():
        import pytest
        pytest.skip("Книга заказчика недоступна")
    source = CUSTOMER.read_bytes()
    rows, _spans = read_sheet(source, read_workbook(source, provenance=True), "Лист2")
    shifted = insert_worksheet_rows(source, "Лист2", [(10, 2)])
    assert len(read_workbook(shifted)["Лист2"]) == len(rows) + 2
    with ZipFile(BytesIO(shifted)) as package:
        workbook = package.read("xl/workbook.xml").decode("utf-8")
        assert "Лист2!$A$6:$S$17" in workbook
        chain = package.read("xl/calcChain.xml").decode("utf-8")
        assert 'r="Y17"' in chain and 'r="R44"' in chain
        root = ET.fromstring(package.read("xl/worksheets/sheet1.xml"))
        formulas = {node.text for node in root.findall(f".//{{{NS}}}f") if node.text}
        assert "G6*F6" in formulas and "X17*W17*V17" in formulas
        assert "SUBTOTAL(9,H6:H17)" in formulas
        assert root.find(f".//{{{NS}}}autoFilter").get("ref") == "A6:S17"
    assert CUSTOMER.read_bytes() == source


def test_insert_shifts_supported_structures_and_rejects_unsafe_positions():
    source = _structure_book(merge="A6:B7")
    shifted = insert_worksheet_rows(source, "Январь", [(3, 1)])
    with ZipFile(BytesIO(shifted)) as package:
        root = ET.fromstring(package.read("xl/worksheets/sheet1.xml"))
        cells = {node.get("r"): node for node in root.findall(f".//{{{NS}}}c")}
        assert "D2" in cells and "C3" not in cells and "D4" in cells
        assert cells["D4"].find(f"{{{NS}}}f").text == "B4-C4"
        assert cells["B5"].find(f"{{{NS}}}f").text == "SUM(B2:B4)"
        assert cells["C5"].find(f"{{{NS}}}f").text == "SUM(C2:C4)"
        assert cells["D5"].find(f"{{{NS}}}f").text == "B5-C5"
        assert root.find(f".//{{{NS}}}mergeCell").get("ref") == "A7:B8"
        assert root.find(f".//{{{NS}}}autoFilter").get("ref") == "A1:D5"
        other = ET.fromstring(package.read("xl/worksheets/sheet2.xml"))
        assert other.find(f".//{{{NS}}}c[@r='A1']/{{{NS}}}f").text == "SUM(Январь!B2:B5)"
        assert other.find(f".//{{{NS}}}c[@r='A2']/{{{NS}}}f").text == "Январь!D5"
        workbook = package.read("xl/workbook.xml").decode("utf-8")
        assert "$B$2:$B$5" in workbook
    with_bytes = load_workbook(BytesIO(shifted), data_only=False)
    assert with_bytes["Январь"]["B5"].value == "=SUM(B2:B4)"
    assert [str(cell_range) for cell_range in with_bytes["Январь"].merged_cells.ranges] == ["A7:B8"]
    import pytest
    with pytest.raises(ValueError, match="объединённых"):
        insert_worksheet_rows(source, "Январь", [(7, 1)])
    with pytest.raises(ValueError, match="защищён"):
        insert_worksheet_rows(_structure_book(protected=True), "Январь", [(3, 1)])


def test_apply_row_inserts_remaps_edits_removals_and_values():
    original = write_workbook({"Лист": [["H1", "H2"], ["a", "b"], ["c", "d"], ["e", "f"]]})
    rows, spans = read_sheet(original, read_workbook(original, provenance=True), "Лист")
    outcome = apply_row_inserts(
        original, "Лист", rows, spans,
        [(3, [{"A": "новая"}, {}]), (3, [{"B": "вторая"}])],
        {2: {"B": "изменено"}, 4: {"A": "сдвинуто"}}, {3: None})
    assert outcome.blocks == [(3, 2), (3, 1)]
    assert outcome.edits == {2: {"B": "изменено"}, 7: {"A": "сдвинуто"}}
    assert outcome.removed == {6: None}
    assert outcome.inserted == {3: {"A": "новая"}, 5: {"B": "вторая"}}
    values = {number: {key: cell["value"] for key, cell in cells.items()}
              for number, cells in outcome.rows}
    assert values[3] == {} and values[5] == {}
    assert values[2] == {"A": "a", "B": "b"}
    assert values[6] == {"A": "c", "B": "d"}
    assert values[7] == {"A": "e", "B": "f"}


def test_api_insert_rows_maps_edits_removals_and_is_idempotent(workbook_site):
    admin = workbook_site[2]
    chief = admin.chief
    original = write_workbook({"Лист": [["H1", "H2"], ["r2a", "r2b"], ["r3a", "r3b"], ["r4a", "r4b"]]})
    book = upload(chief, original).json()
    versions = f"{BASE}/{book['book_id']}/versions"
    request_id = str(uuid4())
    command = dict(
        sheet="Лист", request_id=request_id, reason="Удалить строку",
        inserts=[dict(before_row=3, values=[dict(A="вставка 1", B="x"), {}])],
        edits=[dict(row=2, values=dict(B="r2 изменено")), dict(row=4, values=dict(A="r4 изменено"))],
        removed={"3": None})
    saved = chief.post(versions + "/1/cells", json=command)
    assert saved.status_code == 200, saved.text
    result = saved.json()
    assert result["workbook"]["version"] == 2 and result["last_row"] == 6
    assert chief.post(versions + "/1/cells", json=command).json() == result
    assert chief.post(versions + "/1/cells", json=command | {"request_id": str(uuid4())}).status_code == 409
    assert chief.get(versions + "/1/xlsx").content == original
    sheet = read_workbook(chief.get(versions + "/2/xlsx").content)["Лист"]
    values = {number: {key: cell["value"] for key, cell in cells.items()} for number, cells in sheet}
    assert values == {
        1: {"A": "H1", "B": "H2"},
        2: {"A": "r2a", "B": "r2 изменено"},
        3: {"A": "вставка 1", "B": "x"},
        4: {},
        6: {"A": "r4 изменено", "B": "r4b"},
    }
    with workbook_site[0].connect() as conn:
        snapshot = conn.scalar(text("""SELECT after_snapshot FROM audit_events
            WHERE site_id=:site AND entity_id=:book AND action='save_cells' LIMIT 1"""),
            dict(site=workbook_site[4]["site"], book=book["book_id"]))
    assert snapshot["inserted"] == 2 and snapshot["removed"] == 1 and snapshot["last_row"] == 6
    invalid = chief.post(versions + "/2/cells", json=dict(
        sheet="Лист", request_id=str(uuid4()), inserts=[dict(before_row=2, values=[])]))
    assert invalid.status_code == 422


def test_api_registry_insert_shifts_rows_links_and_creates_records(workbook_site):
    engine, _, admin, _, ids = workbook_site
    chief = admin.chief
    existing = equipment(admin, ids)
    suffix = uuid4().hex[:6]
    original = write_workbook({"Оборудование": [
        ["Код системы", "Инвентарный номер", "Название", "Ревизия"],
        ["MANAGED", existing["asset_code"], "Старое имя из файла", "1"],
    ]})
    book = upload(chief, original).json()
    versions = f"{BASE}/{book['book_id']}/versions"
    first = chief.get(versions + "/1/cells").json()
    row = first["rows"][0]
    command = dict(
        sheet="Оборудование", request_id=str(uuid4()),
        inserts=[dict(before_row=2, values=[dict(A="MANAGED", B=f"INS-{suffix}", C="Вставленный насос")])],
        edits=[dict(row=2, values=dict(C="Имя после сдвига"), registry_revision=row["registry_revision"])],
        added=[dict(A="MANAGED", B=f"END-{suffix}", C="Добавленный насос")])
    saved = chief.post(versions + "/1/cells", json=command)
    assert saved.status_code == 200, saved.text
    assert saved.json()["workbook"]["version"] == 2
    view = chief.get(versions + "/2/cells").json()
    assert [r["number"] for r in view["rows"]] == [2, 3, 4]
    assert view["rows"][0]["values"]["C"] == "Вставленный насос"
    assert view["rows"][1]["values"]["C"] == "Имя после сдвига"
    assert view["rows"][2]["values"]["C"] == "Добавленный насос"
    assert chief.post(versions + "/2/cells", json=dict(
        sheet="Оборудование", request_id=str(uuid4()),
        inserts=[dict(before_row=1, values=[{}])])).status_code == 422
    blank = chief.post(versions + "/2/cells", json=dict(
        sheet="Оборудование", request_id=str(uuid4()),
        inserts=[dict(before_row=3, values=[{}])]))
    assert blank.status_code == 200, blank.text
    with engine.connect() as conn:
        rows = conn.execute(text("""SELECT row_number,equipment_id FROM source_workbook_equipment
            WHERE site_id=:site AND book_id=:book AND version=3 AND sheet_name='Оборудование'
            ORDER BY row_number"""), dict(site=ids["site"], book=book["book_id"])).all()
        names = dict(conn.execute(text("""SELECT row_number,equipment_id FROM source_workbook_equipment l
            JOIN equipment e USING(site_id,equipment_id)
            WHERE l.site_id=:site AND l.book_id=:book AND l.version=2 AND l.sheet_name='Оборудование'"""),
            dict(site=ids["site"], book=book["book_id"])).all())
    by_asset = {e["asset_code"]: str(e["equipment_id"]) for e in chief.get(PREFIX + "/registry").json()["items"]}
    assert {number: str(equipment_id) for number, equipment_id in rows} == {
        2: by_asset[f"INS-{suffix}"],
        4: str(existing["equipment_id"]),
        5: by_asset[f"END-{suffix}"],
    }
    assert str(names[2]) == by_asset[f"INS-{suffix}"] and str(names[3]) == str(existing["equipment_id"])
    assert chief.get(versions + "/1/xlsx").content == original


def test_api_related_sheet_insert_creates_and_shifts_part_rows(workbook_site):
    _, _, admin, _, ids = workbook_site
    chief = admin.chief
    pump = equipment(admin, ids)
    suffix = uuid4().hex[:6]
    content = write_workbook({"Детали": [PART]})
    uploaded = chief.post(BASE, files={"file": ("parts-insert.xlsx", content, MIME)}, data={"document_type": "parts"})
    assert uploaded.status_code == 201, uploaded.text
    versions = f"{BASE}/{uploaded.json()['book_id']}/versions"

    def values(**labels):
        return {column(PART.index(label) + 1): value for label, value in labels.items()}

    part = values(**{
        "Инвентарный номер": pump["asset_code"], "Позиция": f"pos-{suffix}", "Деталь": "Фильтр",
        "Дата установки": date.today().isoformat(), "Единица наработки": "hour", "Начальная наработка": "0",
    })
    inserted = chief.post(versions + "/1/cells", json=dict(
        sheet="Детали", request_id=str(uuid4()), inserts=[dict(before_row=2, values=[part])]))
    assert inserted.status_code == 200, inserted.text
    row = chief.get(versions + "/2/cells").json()["rows"][0]
    assert row["values"]["C"] == "Фильтр"
    shifted = chief.post(versions + "/2/cells", json=dict(
        sheet="Детали", request_id=str(uuid4()), inserts=[dict(before_row=2, values=[{}])]))
    assert shifted.status_code == 200, shifted.text
    view = chief.get(versions + "/3/cells").json()
    assert [(item["number"], item["values"].get("C") or "") for item in view["rows"]] == [(2, ""), (3, "Фильтр")]
    part_row = next(item for item in view["rows"] if item["number"] == 3)
    removed = chief.post(versions + "/3/cells", json=dict(
        sheet="Детали", request_id=str(uuid4()),
        removed={str(part_row["number"]): part_row["registry_revision"]}, reason="Снято при осмотре"))
    assert removed.status_code == 200, removed.text
    components = next(item for item in chief.get(PREFIX + "/registry").json()["items"]
                      if item["equipment_id"] == pump["equipment_id"])["components"]
    assert any(component["position_code"] == f"pos-{suffix}" and component["removal_reason"] == "Снято при осмотре"
               for component in components)
    assert chief.get(versions + "/1/xlsx").content == content
