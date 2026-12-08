"""C1: explicit XLSX row links do not publish or guess a maintenance norm."""

from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from hashlib import sha256
from io import BytesIO
from uuid import uuid4
from zipfile import ZipFile

from openpyxl import Workbook
from sqlalchemy import text

from app.assistant.tools import available
from app.integration.workbook_preparation_source import inspect_source_links
from app.schemas.workbook_preparation import PreparationManualMapping
from tests.backend.test_management import config, equipment, managed
from tests.backend.test_assistant import confirm, proposal, thread
from tests.backend.test_runtime_integration import login, runtime
from tests.backend.test_workbook_preparation import open_schedule, save
from tests.backend.test_workbooks import MIME, PREFIX, workbook_site


def _source(extra=0):
    book = Workbook()
    january = book.active
    january.title = "Январь"
    february = book.create_sheet("Февраль")
    for sheet in (january, february):
        sheet.append(["Код", "Операция", "Вид ТО", "Периодичность", "Норма", "Январь"])
        sheet.append([None, None, None, None, None, 1, 2, 3])
        sheet.append(["1", "Проверка", "ТО2", "1/мес", None, "?"])
        sheet.append(["2", "Измерение", "ТО2", "1/мес", 0])
        sheet["E5"].number_format = "0.00"
        sheet["B5"], sheet["C5"], sheet["D5"] = "Контроль", "ТО2", "1/мес"
    for row in range(extra):
        january.append([f"TEST-{row}", "Проверка", "ТО2", "1/мес", 0])
    stream = BytesIO()
    book.save(stream)
    return stream.getvalue()


def _choice(workbook_site, checked_on, **rule):
    engine, _, admin, _, ids = workbook_site
    asset = equipment(admin, ids)
    result = admin.chief.post(f"{PREFIX}/equipment/{asset['equipment_id']}/service-configurations",
                               json=config(checked_on, **rule))
    assert result.status_code == 201, result.text
    with engine.connect() as conn:
        row = conn.execute(text("""
            SELECT b.binding_id, b.revision AS binding_revision, b.equipment_id, b.maintenance_rule_id,
                   r.operation_template_id, r.regulation_edition_id
            FROM rule_equipment b JOIN maintenance_rules r USING (site_id,maintenance_rule_id)
            WHERE b.site_id=:site AND b.binding_id=:binding
        """), dict(site=ids["site"], binding=result.json()["binding_id"])).mappings().one()
    return {key: value if key == "binding_revision" else str(value) for key, value in row.items()}


def _ledger(engine, ids):
    with engine.connect() as conn:
        return [
            conn.scalars(text(f"SELECT to_jsonb(t) FROM {table} t WHERE site_id=:site ORDER BY {key}"), ids).all()
            for table, key in [
                ("maintenance_rules", "maintenance_rule_id"), ("schedule_plans", "schedule_plan_id"),
                ("schedule_entries", "schedule_entry_id"), ("work_orders", "work_order_id"),
                ("work_assignments", "work_assignment_id"),
            ]
        ]


def _command(source, checked_on, target, *, rows=(3, 4, 5), expected_revision=0):
    return dict(expected_revision=expected_revision, source_sha256=sha256(source).hexdigest(),
                sheet="Январь", checked_on=checked_on.isoformat(), reason="TEST: сверка учебных строк",
                manual=dict(axis="operations", header_row=1, title_column="B", columns={"norm": "E"}),
                rows=[dict(row=row, header_row=1, address=f"B{row}", target=target) for row in rows])


def test_source_links_distinguish_mixed_schedule_and_registry_and_merged_norm():
    book = Workbook()
    sheet = book.active
    sheet.title = "График"
    sheet.append(["Инвентарный номер","Оборудование","Операция","Вид ТО","Периодичность","Норма","Январь"])
    sheet.append([None,None,None,None,None,None,1,2,3])
    sheet.append(["TEST-1","Узел","Проверка","ТО2","1/мес","10","?"])
    sheet.append(["TEST-1","Узел","Сверка","ТО2","1/мес"])
    sheet.merge_cells("F3:F4")
    registry = book.create_sheet("Реестр")
    registry.append(["Инвентарный номер","Оборудование"])
    registry.append(["TEST-1","Узел"])
    stream = BytesIO()
    book.save(stream)
    for manual in (None, PreparationManualMapping(axis="operations", header_row=1, title_column="C",
                                                    columns={"equipment":"B","equipment_code":"A","norm":"F"})):
        links = inspect_source_links(stream.getvalue(), sheet="График", manual=manual)
        assert set(links) == {(1,3,"C3"),(1,4,"C4")}
        assert links[(1,4,"C4")]["norm_source"] == {
            "address":"F4", "state":"merged", "range":"F3:F4", "anchor":"F3",
        }
    registry_layout = PreparationManualMapping(axis="operations", header_row=1, title_column="B")
    assert inspect_source_links(stream.getvalue(), sheet="Реестр", manual=registry_layout) == {}


def test_manual_source_link_cannot_claim_following_operation_block():
    book = Workbook()
    sheet = book.active
    header = ["Код", "Операция", "Вид ТО", "Периодичность"]
    for row in [header, ["1", "Проверка", "ТО2", "1/мес"], header, ["2", "Контроль", "ТО2", "1/мес"]]:
        sheet.append(row)
    stream = BytesIO()
    book.save(stream)
    manual = PreparationManualMapping(axis="operations", header_row=1, title_column="B")
    links = inspect_source_links(stream.getvalue(), sheet=sheet.title, manual=manual)
    assert set(links) == {(1,2,"B2")}

def test_batch_links_keep_exact_provenance_and_do_not_create_calendar_work(workbook_site):
    engine, app, admin, _, ids = workbook_site
    chief = admin.chief
    day, source = date(2030, 1, 3), _source()
    target = _choice(workbook_site, day)
    version = open_schedule(chief, source)
    path = version + "/preparation/row-links"
    before = _ledger(engine, ids)
    choices = chief.get(path, params={"checked_on": day.isoformat(), "q": "WEB-SERVICE"})
    assert choices.status_code == 200, choices.text
    assert len(choices.json()["items"]) == 1
    assert all(choices.json()["items"][0][key] == value for key, value in target.items())
    command = _command(source, day, target)
    preview = chief.post(path + "/preview", json=command)
    assert preview.status_code == 200, preview.text
    assert preview.json()["can_confirm"] is True and "confirmation_token" not in preview.json()
    assert [(item["row"], item["norm_source"]["address"], item["norm_source"]["state"]) for item in preview.json()["links"]] == [
        (3, "E3", "missing"), (4, "E4", "literal"), (5, "E5", "blank"),
    ]
    assert chief.get(path, params={"sheet": "Январь"}).json()["items"] == []

    transaction = dict(command, request_id=str(uuid4()))
    response = chief.post(path, json=transaction)
    assert response.status_code == 200, response.text
    assert response.json()["applied"] is False
    assert response.json()["confirmed_count"] == 3 and response.json()["revision"] == 1
    links = response.json()["links"]
    assert [item["address"] for item in links] == ["B3", "B4", "B5"]
    assert all(item["target"] == target and item["source_sha256"] == sha256(source).hexdigest()
               and item["author_id"] == str(ids["chief"]) for item in links)
    assert chief.post(path, json=transaction).json() == response.json()
    assert chief.post(path, json=dict(transaction, reason="Другой запрос")).status_code == 409
    assert chief.post(path, json=dict(transaction, request_id=str(uuid4()))).status_code == 409
    assert chief.get(path, params={"sheet": "Февраль"}).json()["items"] == []
    assert admin.get(path, params={"sheet": "Январь"}).status_code == 403
    with closing(login(app, "chief_engineer")) as other:
        assert other.post(path, json=transaction).status_code == 404
    assert chief.get(version + "/xlsx").content == source and _ledger(engine, ids) == before


def test_batch_refuses_partial_write_and_legacy_settings_preserve_history(workbook_site):
    engine, _, admin, _, ids = workbook_site
    chief = admin.chief
    day, source = date(2030, 1, 3), _source()
    target = _choice(workbook_site, day)
    version = open_schedule(chief, source)
    prep = version + "/preparation"
    path = prep + "/row-links"
    params = {"sheet": "Январь"}
    before = _ledger(engine, ids)
    command = _command(source, day, target, rows=(3, 4))
    command["rows"][1]["target"] = dict(target, binding_id=str(uuid4()))
    assert chief.post(path, json=dict(command, request_id=str(uuid4()))).status_code == 409
    assert chief.get(path, params=params).json()["items"] == []
    assert chief.get(prep).json()["revision"] == 0

    command = _command(source, day, target, rows=(3,))
    first = chief.post(path, json=dict(command, request_id=str(uuid4())))
    assert first.status_code == 200, first.text
    legacy = save(chief, prep, dict(sheet="Январь", manual=command["manual"]), 1)
    assert legacy.status_code == 200 and not legacy.json()["applied"], legacy.text
    assert chief.get(path, params=params).json()["items"] == first.json()["links"]
    corrected = _command(source, day, target, rows=(3,), expected_revision=2)
    corrected["rows"][0]["supersedes_revision"] = 1
    second = chief.post(path, json=dict(corrected, request_id=str(uuid4())))
    assert second.status_code == 200, second.text
    assert chief.get(path, params=params).json()["items"] == second.json()["links"]
    assert {item["revision"] for item in chief.get(path, params={**params, "history": True}).json()["items"]} == {1, 3}
    # Repack the workbook under a new digest without changing row coordinates.
    payload = BytesIO(source)
    with ZipFile(payload, "a") as package:
        package.comment = b"New revision for isolation test"
    new_version = chief.post(version.rsplit("/", 1)[0] + "/from-file",
                             data={"expected_version": 1, "idempotency_key": str(uuid4())},
                             files={"file": ("Fixture.xlsx", payload.getvalue(), MIME)})
    assert new_version.status_code == 201, new_version.text
    assert chief.get(path.replace("/versions/1/", "/versions/2/"), params=params).json()["items"] == []
    assert chief.post(path, json=dict(corrected, expected_revision=3, request_id=str(uuid4()))).status_code == 409
    assert chief.get(version + "/xlsx").content == source and _ledger(engine, ids) == before


def test_concurrent_confirmation_and_assistant_card_use_the_same_gate(workbook_site, monkeypatch):
    engine, app, admin, _, ids = workbook_site
    chief = admin.chief
    day, source = date(2030, 1, 3), _source(extra=74)
    target = _choice(workbook_site, day)
    version = open_schedule(chief, source)
    book_id = version.split("/")[-3]
    path = version + "/preparation/row-links"
    before = _ledger(engine, ids)
    first = _command(source, day, target, rows=(3,))

    def submit(request_id):
        return chief.post(path, json=dict(first, request_id=str(request_id))).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(submit, [uuid4(), uuid4()])) == [200, 409]
    params = {"sheet": "Январь"}
    assert [row["row"] for row in chief.get(path, params=params).json()["items"]] == [3]
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE", "mvp")
    tools = {"workbook_row_links", "workbook_row_links_preview", "workbook_row_links_save"}
    assert tools <= available(app, "chief_engineer").keys()
    assert not tools.intersection(available(app, "engineer").keys())
    chat = thread(chief)
    try:
        next_command = dict(_command(source, day, target, rows=range(4, 80), expected_revision=1), request_id=str(uuid4()))
        action = proposal(chief, chat, "workbook_row_links_save",
                          dict(path={"book_id": book_id, "version": 1}, body=next_command))
        assert action["status"] == "proposed"
        assert [row["row"] for row in chief.get(path, params=params).json()["items"]] == [3]
        receipt = confirm(chief, action).json()
        assert receipt["status"] == "succeeded"
        assert receipt["result"]["verification"]["status"] == "confirmed"
        assert confirm(chief, action).json()["status"] == "succeeded"
        assert [row["row"] for row in chief.get(path, params={**params, "limit": 100}).json()["items"]] == list(range(3, 80))
        assert [row["row"] for row in chief.get(path, params={**params, "rows": [79]}).json()["items"]] == [79]
        with engine.connect() as conn:
            assert conn.scalar(text("""SELECT count(*) FROM audit_events WHERE site_id=:site
                AND entity_id=:book AND action='confirm_source_row_links'"""), dict(ids, book=book_id)) == 2
        assert _ledger(engine, ids) == before
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM assistant_actions WHERE conversation_id=:chat"), dict(chat=chat))
            conn.execute(text("DELETE FROM assistant_conversations WHERE conversation_id=:chat"), dict(chat=chat))
