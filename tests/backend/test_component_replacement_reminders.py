"""Automatic in-app reminders use the registry estimate and actual PostgreSQL."""
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, date, datetime, timedelta

import pytest
from app.integration.component_replacement_reminders import (
    send_component_replacement_reminders,
)
from fastapi.testclient import TestClient
from sqlalchemy import text

from tests.backend import test_management, test_runtime_integration
from tests.backend.test_management import join
from tests.backend.test_registry import equipment, install, reading
from tests.backend.test_runtime_integration import PREFIX, login

INBOX = PREFIX + "/notifications"
managed = test_management.managed
runtime = test_runtime_integration.runtime


def send(app, now):
    return send_component_replacement_reminders(app, now=now)


def measured(chief, part, previous, latest, values=("100", "110")):
    for timestamp, value in zip((previous, latest), values, strict=True):
        response = reading(chief, part, value, measured_at=timestamp)
        assert response.status_code == 201, response.text
        part = response.json()
    return part


def historical_part(managed, **overrides):
    engine, _, admin, _, ids = managed
    eq = equipment(admin, ids)
    with engine.begin() as conn:
        conn.execute(text("UPDATE sites SET timezone='Asia/Yekaterinburg' WHERE site_id=:site"), {"site": ids["site"]})
        conn.execute(text("UPDATE equipment SET commissioned_on='2026-01-01' WHERE equipment_id=:id"), {"id": eq["equipment_id"]})
    item = install(admin.chief, eq, **({"installed_on": "2026-01-01", "resource_limit": "168"} | overrides))
    return eq, item


def test_reminder_starts_one_calendar_month_before_due_on_at_site_midnight(managed):
    _, app, admin, _, _ = managed
    eq, item = historical_part(managed)
    item = measured(admin.chief, item, "2026-01-22T12:00:00+00:00", "2026-02-01T12:00:00+00:00")
    assert item["normative_replacement"]["due_on"] == "2026-03-31"
    before = datetime(2026, 2, 27, 18, 59, tzinfo=UTC)
    send(app, before)
    assert admin.chief.get(INBOX).json() == []

    send(app, before + timedelta(minutes=1))
    notice, = admin.chief.get(INBOX).json()
    assert notice["taskId"] is None
    assert notice["readAt"] is None
    assert all(value in notice["message"] for value in (item["name"], eq["asset_code"], "31.03.2026"))


def test_concurrent_passes_notify_only_the_objects_active_chief_and_never_resend_after_delete(managed):
    engine, app, admin, login_user, ids = managed
    _, engineer_email = join(managed, "engineer")
    inactive_id, _ = join(managed, "chief_engineer")
    with engine.begin() as conn:
        conn.execute(text("UPDATE site_memberships SET is_active=false WHERE site_id=:site AND user_id=:id"),
                     {"site": ids["site"], "id": inactive_id})
    _, item = historical_part(managed)
    item = measured(admin.chief, item, "2026-01-22T12:00:00+00:00", "2026-02-01T12:00:00+00:00")
    now = datetime(2026, 3, 1, tzinfo=UTC)
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(send, app, now) for _ in range(2)]
        for job in jobs:
            job.result(timeout=15)
    notice, = admin.chief.get(INBOX).json()
    assert admin.get(INBOX).json() == []
    with closing(login_user(engineer_email)) as engineer, closing(login(app, "chief_engineer")) as other_chief:
        assert engineer.get(INBOX).json() == []
        assert all(notice["message"] != other["message"] for other in other_chief.get(INBOX).json())
    with engine.connect() as conn:
        assert conn.scalars(text("SELECT user_id FROM maintenance_notifications WHERE site_id=:site"),
                            {"site": ids["site"]}).all() == [ids["chief"]]
    assert admin.chief.post(f"{INBOX}/{notice['id']}/delete").status_code == 200
    send(app, now + timedelta(days=1))
    assert admin.chief.get(INBOX).json() == []
    with engine.connect() as conn:
        assert conn.scalar(text("""SELECT count(*) FROM audit_events
            WHERE site_id=:site AND entity_id=:part AND action='component_replacement_reminder_sent'"""),
            {"site": ids["site"], "part": item["component_id"]}) == 1


def test_previous_chief_cannot_read_the_reminder_after_losing_the_role(managed):
    engine, app, admin, _, ids = managed
    _, part = historical_part(managed)
    measured(admin.chief, part, "2026-01-22T12:00:00+00:00", "2026-02-01T12:00:00+00:00")
    send(app, datetime(2026, 3, 1, tzinfo=UTC))
    notice, = admin.chief.get(INBOX).json()
    with engine.begin() as conn:
        conn.execute(text("UPDATE site_memberships SET role='executor' WHERE site_id=:site AND user_id=:id"),
                     {"site": ids["site"], "id": ids["chief"]})
    response = admin.chief.get(INBOX)
    assert response.status_code == 200
    assert response.json() == []
    assert admin.chief.post(f"{INBOX}/{notice['id']}/read").status_code == 404
    assert admin.chief.post(f"{INBOX}/{notice['id']}/delete").status_code == 404
    assert admin.chief.post(f"{INBOX}/read-all").json()["count"] == 0
    assert admin.chief.post(f"{INBOX}/clear").status_code == 200
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM maintenance_notifications WHERE site_id=:site"),
                           {"site": ids["site"]}) == 1


@pytest.mark.parametrize("action, status", [("list", 200), ("read", 404), ("delete", 404)])
def test_reminder_operation_checks_role_at_statement_after_session_authentication(managed, monkeypatch, action, status):
    from app.integration import analyst

    engine, app, admin, _, ids = managed
    _, part = historical_part(managed)
    measured(admin.chief, part, "2026-01-22T12:00:00+00:00", "2026-02-01T12:00:00+00:00")
    send(app, datetime(2026, 3, 1, tzinfo=UTC))
    notice, = admin.chief.get(INBOX).json()
    original = analyst.notification_scope

    def revoke_after_auth(view):
        assert view.principal.role == "chief_engineer"
        with engine.begin() as conn:
            conn.execute(text("UPDATE site_memberships SET role='executor' WHERE site_id=:site AND user_id=:id"),
                         {"site": ids["site"], "id": ids["chief"]})
        return original(view)

    monkeypatch.setattr(analyst, "notification_scope", revoke_after_auth)
    response = (admin.chief.get(INBOX) if action == "list" else admin.chief.post(f"{INBOX}/{notice['id']}/{action}"))
    assert response.status_code == status
    if action == "list":
        assert response.json() == []


def test_delivery_does_not_deadlock_with_user_then_membership_edit(managed):
    engine, app, admin, _, ids = managed
    _, part = historical_part(managed)
    measured(admin.chief, part, "2026-01-22T12:00:00+00:00", "2026-02-01T12:00:00+00:00")
    with ThreadPoolExecutor(max_workers=1) as pool:
        with engine.begin() as writer, engine.connect() as observer:
            writer.execute(text("SET LOCAL statement_timeout='4s'"))
            writer.execute(text("SELECT user_id FROM users WHERE user_id=:id FOR UPDATE"), {"id": ids["chief"]})
            pid = writer.scalar(text("SELECT pg_backend_pid()"))
            delivery = pool.submit(send, app, datetime(2026, 3, 1, tzinfo=UTC))
            deadline = time.monotonic() + 5
            while True:
                waits = observer.scalar(text("SELECT EXISTS (SELECT 1 FROM pg_stat_activity "
                                             "WHERE :pid=ANY(pg_blocking_pids(pid)))"), {"pid": pid})
                observer.rollback()
                if waits:
                    break
                assert time.monotonic() < deadline, "Delivery did not wait for the user lock"
                time.sleep(.02)
            writer.execute(text("UPDATE site_memberships SET role='executor' WHERE site_id=:site AND user_id=:id"),
                           {"site": ids["site"], "id": ids["chief"]})
        delivery.result(timeout=10)
    assert admin.chief.get(INBOX).json() == []
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM maintenance_notifications WHERE site_id=:site"),
                           {"site": ids["site"]}) == 0


def test_removed_estimate_is_not_sent_but_replacement_has_its_own_reminder(managed):
    _, app, admin, _, _ = managed
    _, old = historical_part(managed)
    old = measured(admin.chief, old, "2026-01-22T12:00:00+00:00", "2026-02-01T12:00:00+00:00")
    path = f"{PREFIX}/registry/components/{old['component_id']}/replace"
    changed = admin.chief.post(path, json={
        "expected_revision": old["revision"], "removed_on": "2026-02-02", "reason": "Плановая замена по журналу",
        "replacement": {"position_code": old["position_code"], "name": "Новая деталь", "initial_usage": "0",
                        "installed_on": "2026-02-02", "usage_unit": "hour", "resource_limit": "20",
                        "resource_basis": "Учебный паспорт"},
    })
    assert changed.status_code == 200, changed.text
    measured(admin.chief, changed.json()["installed"], "2026-02-03T12:00:00+00:00", "2026-02-04T12:00:00+00:00", ("0", "1"))
    send(app, datetime(2026, 3, 1, tzinfo=UTC))
    assert admin.chief.get(INBOX).json() == []
    send(app, datetime(2026, 2, 23, tzinfo=UTC))
    notice, = admin.chief.get(INBOX).json()
    assert "Новая деталь" in notice["message"]


def test_unknown_exhausted_and_retired_assets_do_not_generate_reminders(managed):
    _, app, admin, _, _ = managed
    eq, unknown = historical_part(managed, resource_limit=None, resource_basis=None)
    measured(admin.chief, unknown, "2026-01-22T12:00:00+00:00", "2026-02-01T12:00:00+00:00")
    exhausted = install(admin.chief, eq, installed_on="2026-01-01", position_code="exhausted", resource_limit="110")
    measured(admin.chief, exhausted, "2026-01-22T12:00:00+00:00", "2026-02-01T12:00:00+00:00")
    send(app, datetime(2026, 3, 1, tzinfo=UTC))
    assert admin.chief.get(INBOX).json() == []
    eligible = install(admin.chief, eq, installed_on="2026-01-01", position_code="eligible", resource_limit="168")
    measured(admin.chief, eligible, "2026-01-22T12:00:00+00:00", "2026-02-01T12:00:00+00:00")
    retired = admin.delete(f"{PREFIX}/equipment/{eq['equipment_id']}", params={"expected_revision": eq["revision"]})
    assert retired.status_code == 204, retired.text
    send(app, datetime(2026, 3, 1, tzinfo=UTC))
    assert admin.chief.get(INBOX).json() == []


def test_monolith_delivers_with_full_scheduler_off(managed, monkeypatch):
    from app.main import create_app

    engine, _, admin, _, ids = managed
    today = date.today()
    item = install(admin.chief, equipment(admin, ids), installed_on=(today - timedelta(days=8)).isoformat(),
                   resource_limit="120")
    anchor = datetime.now(UTC).replace(microsecond=0)
    measured(admin.chief, item, (anchor - timedelta(days=7)).isoformat(), (anchor - timedelta(days=1)).isoformat())
    monkeypatch.setenv("DATABASE_URL", engine.url.render_as_string(hide_password=False))
    monkeypatch.setenv("OPTIMIZATION_WORKER", "false")
    monkeypatch.setenv("MAINTENANCE_SCHEDULER", "false")
    monkeypatch.delenv("COMPONENT_REPLACEMENT_NOTIFICATIONS", raising=False)
    with TestClient(create_app()):
        assert admin.chief.get(INBOX).json() == []

    monkeypatch.setenv("COMPONENT_REPLACEMENT_NOTIFICATIONS", "true")
    with TestClient(create_app()):
        deadline = time.monotonic() + 5
        while not (notices := admin.chief.get(INBOX).json()) and time.monotonic() < deadline:
            time.sleep(.05)
        notice, = notices
        assert item["name"] in notice["message"]
