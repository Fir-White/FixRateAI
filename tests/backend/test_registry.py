"""Registry behavior on real PostgreSQL, including history, access and rollback."""
from datetime import date, datetime, time, timedelta, timezone
from contextlib import closing
import io
import json
import os
from uuid import uuid4
from zoneinfo import ZoneInfo
from PIL import Image
import pytest
from sqlalchemy import text
from fastapi.testclient import TestClient
from tests.backend.test_management import managed, equipment as create_equipment, join
from tests.backend.test_runtime_integration import runtime, PREFIX


def equipment(admin, ids):
    row = create_equipment(admin, ids)
    response = admin.patch(f"{PREFIX}/equipment/{row['equipment_id']}", json=dict(expected_revision=1, commissioned_on=(date.today()-timedelta(days=30)).isoformat()))
    assert response.status_code == 200, response.text
    return response.json()


def part(**overrides):
    return dict(position_code='bearing-1', name='Подшипник', installed_on=(date.today()-timedelta(days=3)).isoformat(),
        usage_unit='hour', initial_usage='100', resource_limit='1000', resource_basis='Паспорт детали, раздел 4') | overrides


def install(admin, eq, **overrides):
    response = admin.post(f"{PREFIX}/equipment/{eq['equipment_id']}/components", json=part(**overrides))
    assert response.status_code == 201, response.text
    return response.json()


def reading(admin, item, value='120', **overrides):
    payload = dict(expected_revision=item['revision'], measured_at=(datetime.now(timezone.utc)-timedelta(hours=1)).isoformat(), usage_value=value, note='Проверено по журналу') | overrides
    return admin.post(f"{PREFIX}/registry/components/{item['component_id']}/readings", data={'payload': json.dumps(payload)})


def test_registry_groups_do_not_guess_or_lose_existing_systems(managed):
    _, _, admin, _, ids = managed
    eq = equipment(admin, ids)
    result = admin.get(PREFIX+'/registry')
    assert result.status_code == 200, result.text
    assert result.headers['cache-control'] == 'private, no-store'
    assert result.json()['systems'][0]['system_group'] is None
    assert result.json()['items'][0]['equipment_id'] == eq['equipment_id']
    path = f"{PREFIX}/registry/systems/{ids['system']}"
    response = admin.chief.patch(path, json=dict(expected_revision=1, system_group='water'))
    assert response.status_code == 200, response.text
    assert admin.chief.patch(path, json=dict(expected_revision=1, system_group='air')).status_code == 409
    assert admin.get(PREFIX+'/registry').json()['systems'][0]['system_group'] == 'water'
    assert admin.patch(path, json=dict(expected_revision=2, system_group='wrong')).status_code == 422


def test_parts_require_resource_basis_and_unique_active_position(managed):
    _, _, admin, _, ids = managed
    eq = equipment(admin, ids)
    assert admin.post(f"{PREFIX}/equipment/{eq['equipment_id']}/components", json=part(resource_basis=None)).status_code == 422
    item = install(admin, eq)
    assert item['current_usage'] == '100.000' and item['remaining_usage'] == '900.000'
    assert admin.post(f"{PREFIX}/equipment/{eq['equipment_id']}/components", json=part()).status_code == 409
    unknown = install(admin, eq, position_code='unknown', resource_limit=None, resource_basis=None)
    assert unknown['remaining_usage'] is None and unknown['resource_state'] == 'unknown'


def test_usage_is_append_only_revision_checked_and_resource_units_preserved(managed):
    _, _, admin, _, ids = managed
    item = install(admin, equipment(admin, ids), usage_unit='cycle')
    result = reading(admin, item, '1100')
    assert result.status_code == 201, result.text
    updated = result.json()
    assert updated['remaining_usage'] == '0.000' and updated['resource_state'] == 'exhausted'
    assert updated['normative_replacement']['status'] == 'exhausted'
    assert updated['normative_replacement']['due_on'] is None
    assert updated['usage_unit'] == 'cycle' and len(updated['readings']) == 1
    assert reading(admin, item).status_code == 409
    assert reading(admin, updated, '1099', measured_at=datetime.now(timezone.utc).isoformat()).status_code == 422
    assert reading(admin, updated, '1101', measured_at=(datetime.now(timezone.utc)+timedelta(hours=2)).isoformat()).status_code == 422
    assert reading(admin, updated, '1101', measured_at=(datetime.now(timezone.utc)-timedelta(hours=2)).isoformat()).status_code == 422


def test_resource_can_be_confirmed_later_without_resetting_usage(managed):
    _,_,admin,_,ids=managed
    item=install(admin,equipment(admin,ids),resource_limit=None,resource_basis=None)
    item=reading(admin,item,'150').json()
    path=f"{PREFIX}/registry/components/{item['component_id']}"
    body=dict(expected_revision=item['revision'],name=item['name'],resource_limit='1000',resource_basis='Подтверждённый паспорт')
    assert admin.patch(path,json=body|dict(resource_basis=None)).status_code==422
    updated=admin.patch(path,json=body)
    assert updated.status_code==200,updated.text
    assert updated.json()['current_usage']=='150.000' and updated.json()['remaining_usage']=='850.000'
    assert len(updated.json()['readings'])==1


@pytest.mark.parametrize('limit,expected', [(None, 'unknown'), ('160', 'exhausted')],
                         ids=['unknown-limit', 'exhausted-without-assigned-engineer'])
def test_resource_tick_does_not_guess_a_norm_or_a_recipient(managed, limit, expected):
    from app.integration.scheduler import tick

    engine, app, admin, login_user, ids = managed
    _, engineer_email = join(managed, 'engineer')
    eq = equipment(admin, ids)
    item = install(admin.chief, eq, resource_limit=limit,
                   resource_basis='Учебный паспорт детали' if limit else None)
    saved = reading(admin.chief, item, '170')
    assert saved.status_code == 201, saved.text
    state = saved.json()['normative_replacement']
    assert state['status'] == expected and state['due_on'] is None
    if limit is None:
        assert state['reason'] == 'resource_limit_missing'

    # Both eligible engineering roles exist, but neither has a recorded responsibility for this equipment.
    with closing(login_user(engineer_email)) as engineer:
        for _ in range(2):
            tick(app)
            with engine.connect() as conn:
                assert conn.scalar(text('SELECT count(*) FROM maintenance_notifications WHERE site_id=:site'),
                                   {'site': ids['site']}) == 0
            for client in (engineer, admin.chief):
                response = client.get(PREFIX+'/notifications')
                assert response.status_code == 200, response.text
                assert response.json() == []


@pytest.mark.parametrize("samples,limit,remaining,due_days,reason", [
    ([(7, 12, "40"), (1, 12, "100")], "160", "60.000", 5, None),
    ([(1, 21, "40"), (1, 23, "100")], "160", "60.000", 0, None),
    ([(7, 12, "40"), (1, 12, "100")], None, None, None, "resource_limit_missing"),
    ([(1, 12, "100")], "160", "60.000", None, "insufficient_readings"),
    ([(10, 12, "40"), (7, 12, "100"), (1, 12, "100")], "160", "60.000", None, "non_positive_usage_rate"),
    ([(7, 12, "40"), (1, 12, "40.001")], "999999999999.999", "999999999959.998", None, "date_out_of_range"),
])
def test_normative_component_replacement_date_is_not_failure_prediction(managed, samples, limit, remaining, due_days, reason):
    engine, _, admin, _, ids = managed
    eq = equipment(admin, ids)
    tz = ZoneInfo(admin.get("/api/v1/auth/session").json()["profile"]["timezone"])
    today = datetime.now(tz).date()
    basis = "Учебный паспорт детали, раздел 4" if limit else None
    item = install(admin.chief, eq, installed_on=(today - timedelta(days=14)).isoformat(),
                   initial_usage="10", usage_unit="hour", resource_limit=limit, resource_basis=basis)
    for days, hour, value in samples:
        measured = datetime.combine(today - timedelta(days=days), time(hour), tz)
        saved = reading(admin.chief, item, value, measured_at=measured.isoformat())
        assert saved.status_code == 201, saved.text
        item = saved.json()

    def counts():
        with engine.connect() as conn:
            return (
                conn.scalar(text("SELECT count(*) FROM forecast_runs WHERE site_id=:site"), {"site": ids["site"]}),
                conn.scalar(text("SELECT count(*) FROM audit_events WHERE site_id=:site"), {"site": ids["site"]}),
            )

    written = counts()
    response = admin.chief.get(f"{PREFIX}/equipment/{eq['equipment_id']}/components")
    assert response.status_code == 200, response.text
    component, = response.json()
    assert component["component_id"] == item["component_id"] and component["revision"] == item["revision"]
    assert component["resource_basis"] == basis
    assert component["remaining_usage"] == remaining
    assert len(component["readings"]) == len(samples)
    result = component["normative_replacement"]
    registry = admin.chief.get(f"{PREFIX}/registry")
    assert registry.status_code == 200, registry.text
    equipment_row = next(row for row in registry.json()["items"] if row["equipment_id"] == eq["equipment_id"])
    assert equipment_row["components"][0]["normative_replacement"] == result
    assert counts() == written, "A registry read must not create a forecast run or change the audit"
    assert component.get("failure_risk") is None, "A normative resource estimate is not a failure risk"

    if due_days is not None:
        # The remaining 60 hours match the last observed gain: project one more
        # such interval (six days or two hours), in the site's local calendar.
        assert result == dict(status="estimated", method="measured_usage_rate",
                              due_on=(today + timedelta(days=due_days)).isoformat(), reason=None)
    else:
        assert result == dict(status="unknown", method=None, due_on=None, reason=reason)


def test_v4_reads_the_same_normative_replacement_with_equipment_permissions(managed, monkeypatch):
    from tests.backend.test_assistant import B, thread
    from tests.backend.test_assistant_tool_agent import send
    from tests.backend.test_v4_context_reads import call, v4

    _, app, admin, login, ids = managed
    eq = equipment(admin, ids)
    part_row = install(admin.chief, eq, resource_limit="160")
    expected = part_row["normative_replacement"]
    assert expected["due_on"] is None and expected["reason"] == "insufficient_readings"
    seen = []

    class Provider:
        def tool_chat(self, messages, tools, tokens):
            if messages[-1]["role"] == "user":
                return call("read_equipment_components", equipment_id=eq["equipment_id"])
            seen.append(json.loads(messages[-1]["content"]))
            return dict(content="Проверены доступные сведения о ресурсе.")

    v4(monkeypatch, app, Provider)
    def ask(client):
        chat = thread(client)
        try:
            return send(client, chat, "Когда менять эту деталь?")["turns"][-1]
        finally:
            assert client.delete(f"{B}/conversations/{chat}").status_code == 200

    result = ask(admin.chief)
    assert result["status"] == "completed"
    assert seen[0].get("items", [{}])[0].get("normative_replacement") == expected, seen[0]
    assert "readings" not in seen[0]["items"][0]

    _, email = join(managed)
    with closing(login(email)) as executor:
        assert executor.get(f"{PREFIX}/equipment/{eq['equipment_id']}/components").status_code == 404
        denied = ask(executor)
    assert any(event["tool"] == "read_equipment_components" and event["status"] == "denied" for event in denied["trace"])
    assert not seen[1]["ok"] and seen[1]["code"] == 404


def test_replacement_is_atomic_and_retains_old_part_readings(managed):
    _, _, admin, _, ids = managed
    eq = equipment(admin, ids)
    item = install(admin, eq)
    updated = reading(admin, item).json()
    # Calendar dates belong to the site, even while UTC is still the previous day.
    site_timezone = admin.get('/api/v1/auth/session').json()['profile']['timezone']
    today = datetime.now(ZoneInfo(site_timezone)).date()
    path = f"{PREFIX}/registry/components/{item['component_id']}/replace"
    command = dict(expected_revision=updated['revision'], removed_on=today.isoformat(), reason='Плановая замена',
        replacement=part(installed_on=today.isoformat(), initial_usage='0'))
    bad = admin.post(path, json=dict(command, replacement=part(installed_on=(today-timedelta(days=1)).isoformat())))
    assert bad.status_code == 422, bad.text
    unchanged = admin.get(f"{PREFIX}/equipment/{eq['equipment_id']}/components").json()[0]
    assert unchanged['removed_on'] is None and unchanged['revision'] == updated['revision']
    result = admin.post(path, json=command)
    assert result.status_code == 200, result.text
    old, new = result.json()['removed'], result.json()['installed']
    assert old['current_usage'] == '120.000' and len(old['readings']) == 1 and old['resource_state'] == 'removed'
    assert new['current_usage'] == '0.000' and new['component_id'] != old['component_id']
    assert old['normative_replacement']['status'] == 'removed' and old['normative_replacement']['due_on'] is None
    assert new['normative_replacement']['reason'] == 'insufficient_readings'
    assert reading(admin, old, '121').status_code == 409
    assert len(admin.get(f"{PREFIX}/equipment/{eq['equipment_id']}/components").json()) == 2


def test_reading_photos_are_private_and_bad_upload_rolls_back(managed):
    _, app, admin, _, ids = managed
    item = install(admin, equipment(admin, ids))
    payload = json.dumps(dict(expected_revision=1, measured_at=(datetime.now(timezone.utc)-timedelta(minutes=1)).isoformat(), usage_value='120', note='Фото журнала'))
    path = f"{PREFIX}/registry/components/{item['component_id']}/readings"
    assert admin.post(path, data={'payload': payload}, files={'photo': ('bad.jpg', b'bad', 'image/jpeg')}).status_code == 422
    stream = io.BytesIO(); Image.new('RGB', (80, 80), 'white').save(stream, format='PNG')
    result = admin.post(path, data={'payload': payload}, files={'photo': ('reading.png', stream.getvalue(), 'image/png')})
    assert result.status_code == 201, result.text
    url = result.json()['readings'][0]['photo_url']
    assert admin.get(url).content == stream.getvalue()
    assert TestClient(app).get(url).status_code == 401


def test_executor_cannot_see_unassigned_parts_or_modify_structure(managed):
    _, _, admin, login, ids = managed
    eq = equipment(admin, ids); item = install(admin, eq)
    _, address = join(managed)
    with closing(login(address)) as worker:
        assert worker.get(PREFIX+'/registry').status_code == 403
        assert worker.get(f"{PREFIX}/equipment/{eq['equipment_id']}/components").status_code == 404
        assert reading(worker, item).status_code == 404
        assert worker.post(f"{PREFIX}/equipment/{eq['equipment_id']}/components", json=part()).status_code == 403


def test_building_switch_checks_membership_rotates_session_and_changes_scope(managed):
    engine, app, admin, _, ids = managed
    response = admin.post(PREFIX+'/registry/buildings', json=dict(name='Второй корпус', address='Тестовый адрес', timezone='UTC'))
    assert response.status_code == 201, response.text
    site = response.json()['site_id']
    try:
        assert len(admin.get('/api/v1/auth/sites').json()) == 2
        credentials=dict(email=admin.get('/api/v1/auth/session').json()['profile']['email'],password=os.environ['FIXRATE_TEST_PASSWORD'])
        anonymous=TestClient(app)
        assert anonymous.post('/api/v1/auth/sites',json=credentials|dict(password='wrong')).status_code==401
        choices=anonymous.post('/api/v1/auth/sites',json=credentials)
        assert choices.status_code==200 and len(choices.json())==2
        assert all(set(row)=={'site_id','name'} for row in choices.json())
        assert admin.post('/api/v1/auth/site', json=dict(site_id=str(uuid4()))).status_code == 403
        assert admin.post('/api/v1/auth/site', json=dict(site_id=site), headers={'X-CSRF-Token':'wrong'}).status_code == 403
        old = admin.cookies.get('fixrate_session')
        switched = admin.post('/api/v1/auth/site', json=dict(site_id=site))
        assert switched.status_code == 200, switched.text
        assert switched.json()['profile']['siteId'] == site
        assert switched.json()['profile']['timezone'] == 'UTC'
        admin.headers['X-CSRF-Token'] = switched.json()['csrfToken']
        assert admin.get(PREFIX+'/registry').json()['items'] == []
        with closing(TestClient(app)) as stale:
            stale.cookies.set('fixrate_session', old)
            assert stale.get('/api/v1/auth/session').status_code == 401
    finally:
        with engine.begin() as c:
            c.execute(text('DELETE FROM fixrate_sessions WHERE site_id=:s'), dict(s=site))
            c.execute(text('DELETE FROM site_memberships WHERE site_id=:s'), dict(s=site))
            c.execute(text('DELETE FROM audit_events WHERE site_id=:s'), dict(s=site))
            c.execute(text('DELETE FROM engineering_systems WHERE site_id=:s'), dict(s=site))
            c.execute(text('DELETE FROM sites WHERE site_id=:s'), dict(s=site))
