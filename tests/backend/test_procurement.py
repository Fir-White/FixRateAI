"""Annual procurement equipment list: persistence, scope, roles and replay."""
from contextlib import closing
import json
import os
from uuid import uuid4

from sqlalchemy import text

from tests.backend.test_assistant import assistant_case
from tests.backend.test_management import equipment, join, managed
from tests.backend.test_runtime_integration import PREFIX, runtime

LIST = PREFIX + "/procurement"
ASSISTANT = "/api/v1/assistant"
MCP = ASSISTANT + "/mcp"


def payload(**overrides):
    values = dict(equipment_id=None, name="Насос", quantity="2.000", unit="шт", note=None,
                  idempotency_key=str(uuid4()))
    values.update(overrides)
    return values


def edit_payload(**overrides):
    values = dict(equipment_id=None, name="Насос", quantity="2.000", unit="шт", note=None, expected_revision=1)
    values.update(overrides)
    return values


def read(admin, year):
    response = admin.get(f"{LIST}/plans/{year}")
    assert response.status_code == 200, response.text
    return response.json()


def test_list_persists_by_site_and_year_and_reopens(managed):
    engine, app, admin, login, ids = managed
    eq = equipment(admin, ids)
    created = admin.post(f"{LIST}/plans/2027/items", json=payload(equipment_id=eq["equipment_id"], name="Насос", quantity="3.500"))
    assert created.status_code == 201, created.text
    item = created.json()
    assert item["quantity"] == 3.5 and item["unit"] == "шт" and item["revision"] == 1
    assert item["equipment_id"] == eq["equipment_id"] and item["equipment_asset_code"]

    reopened = read(admin, 2027)
    assert reopened["plan_id"] and reopened["total"] == 1
    assert reopened["items"][0]["item_id"] == item["item_id"]
    assert reopened["items"][0]["note"] is None

    assert read(admin, 2028) == {"site_id": str(ids["site"]), "year": 2028, "plan_id": None,
                                 "created_at": None, "updated_at": None, "items": [], "total": 0}


def test_edit_uses_revision_and_keeps_other_years(managed):
    engine, app, admin, login, ids = managed
    first = admin.post(f"{LIST}/plans/2030/items", json=payload(name="Фильтр", quantity="1")).json()
    admin.post(f"{LIST}/plans/2031/items", json=payload(name="Ремень", quantity="2"))
    update = edit_payload(equipment_id=None, name="Фильтр тонкой очистки", quantity="4.250", unit="комплект",
                          note="Проверить при поставке", expected_revision=first["revision"])
    saved = admin.patch(f"{LIST}/items/{first['item_id']}", json=update)
    assert saved.status_code == 200, saved.text
    assert saved.json()["revision"] == 2 and saved.json()["quantity"] == 4.25
    stale = admin.patch(f"{LIST}/items/{first['item_id']}", json={**update, "expected_revision": 1})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "REVISION_CONFLICT"
    assert [item["name"] for item in read(admin, 2030)["items"]] == ["Фильтр тонкой очистки"]
    assert [item["name"] for item in read(admin, 2031)["items"]] == ["Ремень"]


def test_create_is_replay_safe_and_rejects_a_reused_key(managed):
    engine, app, admin, login, ids = managed
    key = str(uuid4())
    body = payload(name="Клапан", idempotency_key=key)
    first = admin.post(f"{LIST}/plans/2029/items", json=body)
    again = admin.post(f"{LIST}/plans/2029/items", json=body)
    assert first.status_code == 201 and again.status_code == 200
    assert first.json()["item_id"] == again.json()["item_id"]
    assert read(admin, 2029)["total"] == 1
    changed = admin.post(f"{LIST}/plans/2029/items", json={**body, "name": "Другой клапан"})
    assert changed.status_code == 409 and changed.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"


def test_duplicate_equipment_and_cross_site_equipment_are_refused(managed):
    engine, app, admin, login, ids = managed
    eq = equipment(admin, ids)
    body = payload(equipment_id=eq["equipment_id"])
    assert admin.post(f"{LIST}/plans/2027/items", json=body).status_code == 201
    duplicate = admin.post(f"{LIST}/plans/2027/items", json=payload(equipment_id=eq["equipment_id"], name="Тот же насос"))
    assert duplicate.status_code == 409 and duplicate.json()["error"]["code"] == "ENTRY_ALREADY_EXISTS"

    foreign_site, foreign_system, foreign_equipment = uuid4(), uuid4(), uuid4()
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO sites(site_id,name) VALUES (:id,'Foreign site')"), dict(id=foreign_site))
        connection.execute(text("""INSERT INTO engineering_systems(system_id,site_id,code,name)
            VALUES (:system,:site,'FOREIGN','Foreign system')"""), dict(system=foreign_system, site=foreign_site))
        connection.execute(text("""INSERT INTO equipment(equipment_id,site_id,system_id,asset_code,name)
            VALUES (:equipment,:site,:system,'FOREIGN-1','Foreign pump')"""),
            dict(equipment=foreign_equipment, site=foreign_site, system=foreign_system))
    try:
        missing = admin.post(f"{LIST}/plans/2027/items", json=payload(equipment_id=str(foreign_equipment)))
        assert missing.status_code == 404
    finally:
        with engine.begin() as connection:
            connection.execute(text("DELETE FROM equipment WHERE site_id=:id"), dict(id=foreign_site))
            connection.execute(text("DELETE FROM engineering_systems WHERE site_id=:id"), dict(id=foreign_site))
            connection.execute(text("DELETE FROM sites WHERE site_id=:id"), dict(id=foreign_site))


def test_validation_and_roles_are_enforced(managed):
    engine, app, admin, login, ids = managed
    assert admin.post(f"{LIST}/plans/2027/items", json=payload(name="")).status_code == 422
    assert admin.post(f"{LIST}/plans/2027/items", json=payload(quantity="0")).status_code == 422
    assert admin.post(f"{LIST}/plans/1999/items", json=payload()).status_code == 422
    assert admin.post(f"{LIST}/plans/2027/items", json={k: v for k, v in payload().items() if k != "unit"}).status_code == 422
    before = admin.post(f"{LIST}/plans/2027/items", json=payload(name="Позиция")).json()
    bad_csrf = admin.patch(f"{LIST}/items/{before['item_id']}", json=edit_payload(expected_revision=1),
                           headers={"X-CSRF-Token": "wrong"})
    assert bad_csrf.status_code == 403

    worker_id, address = join(managed, "executor")
    with closing(login(address)) as worker:
        assert worker.get(f"{LIST}/plans/2027").status_code == 403
        assert worker.post(f"{LIST}/plans/2027/items", json=payload()).status_code == 403

    director = login_by_app(app, "director")
    try:
        assert director.get(f"{LIST}/plans/2027").status_code == 200
        assert director.post(f"{LIST}/plans/2027/items", json=payload()).status_code == 403
    finally:
        director.close()


def login_by_app(app, role):
    from fastapi.testclient import TestClient
    emails = {"director": "fixrate-demo-executive@example.test",
              "chief_engineer": "fixrate-demo-chief_engineer@example.test"}
    client = TestClient(app)
    response = client.post("/api/v1/auth/login", json={"email": emails[role], "password": os.environ["FIXRATE_TEST_PASSWORD"]})
    assert response.status_code == 200, response.text
    client.headers["X-CSRF-Token"] = response.json()["csrfToken"]
    return client


def test_changes_are_audited(managed):
    engine, app, admin, login, ids = managed
    created = admin.post(f"{LIST}/plans/2027/items", json=payload(name="Аудит")).json()
    admin.patch(f"{LIST}/items/{created['item_id']}", json=edit_payload(name="Аудит 2", expected_revision=1))
    with engine.connect() as connection:
        actions = connection.scalars(text("""SELECT action FROM audit_events
            WHERE site_id=:site AND entity_type='procurement_items' AND entity_id=:item ORDER BY occurred_at"""),
            dict(site=ids["site"], item=created["item_id"])).all()
        role = connection.scalar(text("""SELECT after_snapshot->>'actor_role' FROM audit_events
            WHERE site_id=:site AND entity_type='procurement_items' AND entity_id=:item ORDER BY occurred_at DESC LIMIT 1"""),
            dict(site=ids["site"], item=created["item_id"]))
    assert sorted(actions) == ["create", "update"] and role == "admin"


def test_assistant_proposal_requires_confirmation_and_replay_does_not_duplicate(assistant_case):
    engine, app, admin, login, ids = assistant_case
    conversation = admin.post(ASSISTANT + "/conversations", json={"agent": "assistant"})
    assert conversation.status_code == 201, conversation.text
    chat = conversation.json()["conversation_id"]
    arguments = dict(body=payload(name="Позиция через ассистента"), path=dict(year=2027),
                     conversation_id=chat)
    called = admin.post(MCP, json=dict(jsonrpc="2.0", id=1, method="tools/call",
                                      params=dict(name="procurement_item_create", arguments=arguments)),
                        headers={"MCP-Protocol-Version": "2025-06-18", "Accept": "application/json, text/event-stream"})
    assert called.status_code == 200, called.text
    result = called.json()["result"]
    assert not result["isError"], result
    action = json.loads(result["content"][0]["text"])
    assert action["status"] == "proposed"
    assert read(admin, 2027)["total"] == 0
    confirmed = admin.post(ASSISTANT + f"/actions/{action['action_id']}/confirm",
                           json=dict(payload_sha256=action["payload_sha256"], confirmed=True))
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["status"] == "succeeded"
    assert read(admin, 2027)["total"] == 1
    replay = admin.post(ASSISTANT + f"/actions/{action['action_id']}/confirm",
                        json=dict(payload_sha256=action["payload_sha256"], confirmed=True))
    assert replay.status_code == 200 and replay.json() == confirmed.json()
    assert read(admin, 2027)["total"] == 1
