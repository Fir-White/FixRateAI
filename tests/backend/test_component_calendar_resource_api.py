"""Calendar resource, real CAS/replay, permissions and preserved meter history."""
from contextlib import closing
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import text
from fastapi.testclient import TestClient

from tests.backend.test_management import managed, join
from tests.backend.test_registry import equipment, install, reading, PREFIX
from tests.backend.test_runtime_integration import runtime


def command(item, **changes):
    return dict(expected_revision=item["revision"], name=item["name"], part_number=item["part_number"],
        serial_number=item["serial_number"], resource_limit=None, resource_basis="TEST ONLY manufacturer calendar life",
        calendar_resource=dict(format_version=1, unit="month", count=6, anchor_on="2026-01-15", month_end_rule="clip"),
        idempotency_key=str(uuid4())) | changes


def test_calendar_edit_replays_exact_receipt_before_cas_without_touching_meter_history(managed):
    engine, _, admin, _, ids = managed
    eq=equipment(admin, ids)
    item=install(admin.chief, eq, initial_usage="1600", resource_limit="2160")
    assert item["remaining_usage"] == "560.000" and item["normative_replacement"]["due_on"] is None
    item=reading(admin.chief, item, "1600").json()
    path=f"{PREFIX}/registry/components/{item['component_id']}"
    body=command(item)
    first=admin.chief.patch(path, json=body)
    assert first.status_code == 200, first.text
    saved=first.json()
    assert saved["revision"] == item["revision"]+1
    assert saved["calendar_resource"] == body["calendar_resource"]
    assert saved["resource_limit"] is None and saved["remaining_usage"] is None
    assert saved["current_usage"] == "1600.000" and saved["readings"] == item["readings"]
    assert saved["normative_replacement"]["due_on"] == "2026-07-15"
    assert saved["normative_replacement"]["method"] == "calendar_lifecycle"
    later=admin.chief.patch(path, json=command(saved, name="TEST ONLY later metadata"))
    assert later.status_code == 200, later.text
    replay=admin.chief.patch(path, json=body)
    assert replay.status_code == 200 and replay.json() == saved
    assert admin.chief.patch(path, json=body | dict(name="TESTONLY different same-key command")).status_code == 409
    stale=admin.chief.patch(path, json=body | dict(idempotency_key=str(uuid4())))
    assert stale.status_code == 409
    with engine.connect() as conn:
        args=dict(site=ids["site"], part=item["component_id"])
        assert conn.scalar(text("SELECT count(*) FROM component_resource_commands WHERE site_id=:site AND component_id=:part"), args) == 2
        assert conn.scalar(text("SELECT count(*) FROM audit_events WHERE site_id=:site AND entity_id=:part AND action='update_resource'"), args) == 2
        assert conn.scalar(text("SELECT count(*) FROM component_usage_readings WHERE site_id=:site AND component_id=:part"), args) == 1
        snapshots=list(conn.scalars(text("SELECT after_snapshot FROM audit_events WHERE site_id=:site AND entity_id=:part AND action='update_resource'"), args))
        assert any(row["before_resource"]["resource_limit"] == "2160.000" and row["after_resource"]["calendar_resource"] == body["calendar_resource"] for row in snapshots)


def test_missing_policy_preserves_it_and_explicit_null_clears_it(managed):
    engine, _, admin, _, ids = managed
    eq=equipment(admin, ids);item=install(admin, eq, resource_limit=None, resource_basis=None)
    path=f"{PREFIX}/registry/components/{item['component_id']}"
    saved=admin.patch(path, json=command(item)).json()
    legacy=dict(expected_revision=saved["revision"], name=item["name"], resource_limit=None, resource_basis="TEST ONLY revised source")
    unchanged=admin.patch(path, json=legacy)
    assert unchanged.status_code == 200, unchanged.text
    assert unchanged.json()["calendar_resource"] == saved["calendar_resource"]
    assert admin.patch(path, json=legacy | dict(expected_revision=unchanged.json()["revision"], resource_limit="1000")).status_code == 422
    cleared=admin.patch(path, json=command(unchanged.json(), calendar_resource=None, resource_limit="2160"))
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["calendar_resource"] is None
    assert cleared.json()["remaining_usage"] == "2060.000"
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT calendar_resource IS NULL FROM equipment_components WHERE component_id=:id"),
            dict(id=item["component_id"])) is True


@pytest.mark.parametrize("changes", [
    dict(idempotency_key=None), dict(resource_limit="2160"), dict(resource_basis=None),
    dict(calendar_resource=dict(format_version=1, unit="month", count=6, month_end_rule="clip")),
])
def test_invalid_calendar_edit_is_rejected_without_revision(managed, changes):
    _, _, admin, _, ids=managed
    eq=equipment(admin, ids);item=install(admin, eq)
    response=admin.patch(f"{PREFIX}/registry/components/{item['component_id']}", json=command(item, **changes))
    assert response.status_code == 422, response.text
    assert admin.get(f"{PREFIX}/equipment/{eq['equipment_id']}/components").json()[0] == item


def test_calendar_replay_rechecks_role_and_object_scope(managed):
    engine, _, admin, login, ids=managed
    eq=equipment(admin, ids);item=install(admin.chief, eq)
    path=f"{PREFIX}/registry/components/{item['component_id']}";body=command(item)
    assert admin.chief.patch(path, json=body).status_code == 200
    _, email=join(managed, "director")
    with closing(login(email)) as director:
        assert director.patch(path, json=body).status_code == 403
        assert director.get(f"{PREFIX}/equipment/{eq['equipment_id']}/components").json()[0]["calendar_resource"] == body["calendar_resource"]
    assert admin.chief.patch(f"{PREFIX}/registry/components/{uuid4()}", json=body).status_code == 404
    with engine.begin() as conn:
        conn.execute(text("UPDATE site_memberships SET is_active=false WHERE site_id=:site AND user_id=:actor"),
            dict(site=ids["site"], actor=ids["chief"]))
    assert admin.chief.patch(path, json=body).status_code == 401


def test_calendar_fields_survive_assistant_validation_and_legacy_dump_stays_safe(managed):
    from app.assistant.tools import TOOLS, validate_arguments
    from app.schemas.registry import ComponentMetadata

    _, app, admin, _, ids=managed
    item=install(admin.chief, equipment(admin, ids))
    body=command(item)
    parsed=ComponentMetadata.model_validate(body)
    assert "calendar_resource" not in parsed.model_dump()
    assert "idempotency_key" not in parsed.model_dump()
    tool=next(tool for tool in TOOLS if tool.name == "component_edit")
    validated=validate_arguments(app, tool, dict(path=dict(component_id=item["component_id"]), body=body))
    assert validated["body"]["calendar_resource"] == body["calendar_resource"]
    assert validated["body"]["idempotency_key"] == body["idempotency_key"]


def test_assistant_checks_fresh_calendar_resource_over_real_authorized_transport(managed):
    from app.assistant.action_outcomes import verify_action
    from app.assistant.production_workflow import run
    from app.assistant.tools import EXPECTED_PRINCIPAL, TOOLS, validate_arguments

    engine, app, admin, _, ids=managed
    item=install(admin.chief, equipment(admin, ids), initial_usage="1600", resource_limit="2160")
    body=command(item)
    response=admin.chief.patch(f"{PREFIX}/registry/components/{item['component_id']}", json=body)
    assert response.status_code == 200, response.text
    receipt=response.json()
    tool=next(tool for tool in TOOLS if tool.name=="component_edit")
    checked=validate_arguments(app,tool,dict(path=dict(component_id=item["component_id"]),body=body))
    headers={"cookie":"; ".join(f"{key}={value}" for key,value in admin.chief.cookies.items())}
    principal=SimpleNamespace(role="chief_engineer",site_id=ids["site"],user_id=ids["chief"])
    token=EXPECTED_PRINCIPAL.set((ids["chief"],ids["site"],"chief_engineer"))
    async def no_write(*unused):raise AssertionError("Resource report must not propose a write")
    try:
        outcome=asyncio.run(verify_action(app,tool,checked,receipt,headers,before=item))
        assert outcome["status"]=="confirmed",outcome
        report=asyncio.run(run(app,principal,"TESTONLY resource",[],[],headers,[],lambda:None,no_write,kind="materials"))
        assert "6 календ. мес." in report.answer and "2026-07-15" in report.answer
        assert "Не хватает норматива" not in report.answer
        with engine.begin() as conn:
            conn.execute(text("UPDATE site_memberships SET is_active=false WHERE site_id=:site AND user_id=:actor"),
                dict(site=ids["site"],actor=ids["chief"]))
        assert asyncio.run(verify_action(app,tool,checked,receipt,headers,before=item))["status"]=="unverified"
    finally:
        EXPECTED_PRINCIPAL.reset(token)


def test_concurrent_calendar_retry_creates_one_revision_and_receipt(managed):
    engine, app, admin, _, ids=managed
    item=install(admin.chief,equipment(admin,ids));body=command(item)
    path=f"{PREFIX}/registry/components/{item['component_id']}"
    headers=dict(admin.chief.headers) | {"cookie":"; ".join(f"{key}={value}" for key,value in admin.chief.cookies.items())}
    def send():
        with closing(TestClient(app)) as client:
            result=client.patch(path,json=body,headers=headers)
            return result.status_code,result.json()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:send(),range(2)))
    assert [status for status,_ in results]==[200,200]
    assert results[0][1]==results[1][1] and results[0][1]["revision"]==2
    with engine.connect() as conn:
        args=dict(site=ids["site"],part=item["component_id"])
        assert conn.scalar(text("SELECT count(*) FROM component_resource_commands WHERE site_id=:site AND component_id=:part"),args)==1
        assert conn.scalar(text("SELECT count(*) FROM audit_events WHERE site_id=:site AND entity_id=:part AND action='update_resource'"),args)==1


def test_calendar_update_rolls_back_when_audit_fails_after_flushed_change(managed,monkeypatch):
    from app.integration import registry
    engine, app, admin, _, ids=managed
    eq=equipment(admin,ids);item=install(admin.chief,eq)
    headers=dict(admin.chief.headers) | {"cookie":"; ".join(f"{key}={value}" for key,value in admin.chief.cookies.items())}
    def failed_audit(*unused):raise RuntimeError("TESTONLY injected audit failure")
    with monkeypatch.context() as patcher:
        patcher.setattr(registry,"_audit",failed_audit)
        with closing(TestClient(app,raise_server_exceptions=False)) as client:
            response=client.patch(f"{PREFIX}/registry/components/{item['component_id']}",json=command(item),headers=headers)
            assert response.status_code==500
    assert admin.chief.get(f"{PREFIX}/equipment/{eq['equipment_id']}/components").json()[0]==item
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM component_resource_commands WHERE site_id=:site AND component_id=:part"),
            dict(site=ids["site"],part=item["component_id"]))==0


def test_legacy_registry_xlsx_roundtrip_preserves_calendar_policy_and_meter_facts(managed):
    from tests.backend.test_registry_excel import upload
    _, _, admin, _, ids=managed
    eq=equipment(admin,ids);item=install(admin.chief,eq,initial_usage="1600",resource_limit="2160")
    configured=admin.chief.patch(f"{PREFIX}/registry/components/{item['component_id']}",json=command(item))
    assert configured.status_code==200,configured.text
    before=configured.json()
    exported=admin.chief.get(PREFIX+"/registry/excel")
    assert exported.status_code==200
    preview=upload(admin.chief,exported.content)
    assert preview.status_code==200 and preview.json()["can_import"],preview.text
    imported=upload(admin.chief,exported.content,"/import",preview.json()["preview_token"])
    assert imported.status_code==200,imported.text
    after=admin.chief.get(f"{PREFIX}/equipment/{eq['equipment_id']}/components").json()[0]
    for key in ("component_id","calendar_resource","current_usage","initial_usage","readings","resource_basis"):
        assert after[key]==before[key]
