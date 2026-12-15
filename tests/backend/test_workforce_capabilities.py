"""Workforce UI permissions project existing HTTP guards, never new grants."""
from contextlib import closing
from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy import text

from tests.backend.test_management import join, managed
from tests.backend.test_runtime_integration import PREFIX, runtime


def shift_body():
    day = date.today().isoformat()
    return dict(label="Synthetic operational shift", pattern=dict(
        frequency="dates", anchor_date=day, dates=[day]),
        valid_from=day, starts_local="08:00", ends_local="17:00",
        status="available", is_active=True)


def counts(engine, site):
    tables = ("employee_shift_rules", "availability_slots", "user_skills",
              "crews", "crew_members", "work_orders", "audit_events")
    with engine.connect() as conn:
        return {name: conn.scalar(text(f"SELECT count(*) FROM {name} WHERE site_id=:site"),
                                  dict(site=site)) for name in tables}


@pytest.mark.parametrize("profile", ["legacy", "mvp"])
@pytest.mark.parametrize("role", ["chief_engineer", "engineer", "dispatcher", "admin", "director", "executor"])
def test_workforce_capabilities_match_current_profile_without_read_side_effects(
        managed, monkeypatch, profile, role):
    engine, _, admin, login, ids = managed
    _, address = join(managed, role)
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE", profile)
    with closing(login(address)) as actor:
        before = counts(engine, ids["site"])
        response = actor.get(PREFIX + "/management/workforce")
        assert counts(engine, ids["site"]) == before
        if role == "executor":
            assert response.status_code == 403
            return
        assert response.status_code == 200, response.text
        assert response.json()["capabilities"] == dict(
            edit_workforce=role in ("chief_engineer", "engineer", "dispatcher", "admin"),
            manage_access=role == "admin" or (role == "chief_engineer" and profile == "legacy"))
        assert actor.get(PREFIX + "/management/enrollment").status_code == (
            200 if response.json()["capabilities"]["manage_access"] else 403)


@pytest.mark.parametrize("profile", ["legacy", "mvp"])
def test_chief_operational_capability_supports_shift_and_crew_without_access_grant(
        managed, monkeypatch, profile):
    engine, _, admin, _, ids = managed
    worker, _ = join(managed)
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE", profile)
    actor = admin.chief
    assert actor.get(PREFIX + "/management/workforce").json()["capabilities"]["edit_workforce"]
    response = actor.post(PREFIX + f"/management/staff/{worker}/shifts", json=shift_body())
    assert response.status_code == 201, response.text
    shift_id = response.json()["id"]
    changed = actor.put(PREFIX + f"/management/staff/{worker}/shifts/{shift_id}",
                        json=shift_body() | dict(expected_revision=1, label="Updated synthetic shift"))
    assert changed.status_code == 200, changed.text
    stale = actor.put(PREFIX + f"/management/staff/{worker}/shifts/{shift_id}",
                      json=shift_body() | dict(expected_revision=1))
    assert stale.status_code == 409, stale.text
    crew = actor.post(PREFIX + "/management/crews", json=dict(
        name="Synthetic operational crew", members=[dict(user_id=worker, valid_from=date.today().isoformat())]))
    assert crew.status_code == 201, crew.text
    if profile == "mvp":
        denied = actor.put(PREFIX + f"/management/staff/{worker}", json=dict(
            expected_revision=1, role="admin", is_active=True))
        assert denied.status_code == 403, denied.text
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT revision FROM employee_shift_rules WHERE shift_rule_id=:id"),
                           dict(id=shift_id)) == 2
        assert conn.scalar(text("SELECT count(*) FROM crew_members WHERE site_id=:site AND user_id=:worker"),
                           dict(site=ids["site"], worker=worker)) == 1
        assert conn.scalar(text("SELECT role FROM site_memberships WHERE site_id=:site AND user_id=:worker"),
                           dict(site=ids["site"], worker=worker)) == "executor"
        assert conn.scalar(text("SELECT count(*) FROM work_orders WHERE site_id=:site"), ids) == 0


@pytest.mark.parametrize("profile", ["legacy", "mvp"])
@pytest.mark.parametrize("role", ["director", "executor"])
def test_read_only_roles_cannot_write_workforce_through_direct_api(managed, monkeypatch, profile, role):
    engine, _, _, login, ids = managed
    worker, _ = join(managed)
    _, address = join(managed, role)
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE", profile)
    with closing(login(address)) as actor:
        before = counts(engine, ids["site"])
        shift = actor.post(PREFIX + f"/management/staff/{worker}/shifts", json=shift_body())
        assert shift.status_code == 403, shift.text
        crew = actor.post(PREFIX + "/management/crews", json=dict(name="Must not exist", members=[]))
        assert crew.status_code == 403, crew.text
        assert counts(engine, ids["site"]) == before


def test_capability_is_not_a_write_token_after_membership_revocation(managed, monkeypatch):
    engine, _, admin, _, ids = managed
    worker, _ = join(managed)
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE", "mvp")
    assert admin.chief.get(PREFIX + "/management/workforce").json()["capabilities"]["edit_workforce"]
    with engine.begin() as conn:
        conn.execute(text("UPDATE site_memberships SET is_active=false WHERE site_id=:site AND user_id=:chief"), ids)
    before = counts(engine, ids["site"])
    denied = admin.chief.post(PREFIX + f"/management/staff/{worker}/shifts", json=shift_body())
    assert denied.status_code == 401, denied.text
    assert denied.json()["error"]["code"] == "UNAUTHENTICATED"
    assert counts(engine, ids["site"]) == before


def test_capability_does_not_allow_a_missing_employee(managed, monkeypatch):
    engine, _, admin, _, ids = managed
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE", "mvp")
    before = counts(engine, ids["site"])
    response = admin.chief.post(PREFIX + f"/management/staff/{uuid4()}/shifts", json=shift_body())
    assert response.status_code == 404, response.text
    assert counts(engine, ids["site"]) == before
