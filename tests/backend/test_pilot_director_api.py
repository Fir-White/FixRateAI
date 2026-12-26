"""Pilot profile gives the stored director chief-engineer rights, not legacy/mvp silently."""
from contextlib import closing
from datetime import date
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import text
import pytest

from app.catalog_excel import write_workbook
from tests.backend.test_installation_bootstrap import installation
from tests.backend.test_management import join, managed
from tests.backend.test_order_table import API, BASE, TASK, apply_data, lab, local, preview, sign_in
from tests.backend.test_runtime_integration import runtime


@pytest.fixture
def pilot(monkeypatch):
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE", "pilot")


def test_pilot_director_administers_accounts_while_mvp_stays_read_only(pilot, lab, monkeypatch):
    _, app, chief, _, _ = lab
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE", "mvp")
    with closing(TestClient(app)) as director:
        sign_in(director, "director")
        denied = dict(full_name="No pilot account", email=f"denied-{uuid4().hex}@example.test",
                      password="Pilot-password-1234", role="executor", is_active=True)
        assert director.get(API + "/users").status_code == 403
        assert director.post(API + "/management/staff", json=denied).status_code == 403

        monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE", "pilot")
        profile = director.get("/api/v1/auth/session").json()["profile"]
        chief_profile = chief.get("/api/v1/auth/session").json()["profile"]
        assert profile["role"] == "director" and profile["permissionProfile"] == "pilot"
        assert profile["permissions"] == chief_profile["permissions"]
        assert "site_access" in profile["permissions"]
        assert director.get(API + "/users").status_code == 200
        assert director.get(API + "/management/enrollment").status_code == 200

        password = "Pilot-password-1234"
        email = f"pilot-{uuid4().hex}@example.test"
        created = director.post(API + "/management/staff", json=dict(
            full_name="Pilot worker", email=email, password=password, role="executor",
            is_active=True, employed_from=date.today().isoformat()))
        assert created.status_code == 201, created.text
        with closing(TestClient(app)) as worker:
            login_response = worker.post("/api/v1/auth/login", json=dict(email=email, password=password))
            assert login_response.status_code == 200, login_response.text
            assert worker.get("/api/v1/auth/session").json()["profile"]["role"] == "executor"

        csrf = director.headers.pop("X-CSRF-Token")
        try:
            no_csrf = director.post(API + "/management/staff", json=dict(
                full_name="No CSRF", email=f"csrf-{uuid4().hex}@example.test", password=password,
                role="executor", is_active=True))
            assert no_csrf.status_code == 403
        finally:
            director.headers["X-CSRF-Token"] = csrf


def test_pilot_director_edits_workbook_and_order_table(pilot, lab):
    _, app, _, day, _ = lab
    with closing(TestClient(app)) as director:
        sign_in(director, "director")
        uploaded = director.post(API + "/workbooks", files={
            "file": ("Pilot.xlsx", write_workbook({"Лист": [["До"], ["Строка"]]})),
        })
        assert uploaded.status_code == 201, uploaded.text
        book = uploaded.json()["book_id"]
        saved = director.post(f"{API}/workbooks/{book}/versions/1/cells", json=dict(
            sheet="Лист", request_id=str(uuid4()), edits=[dict(row=1, values={"A": "После"})]))
        assert saved.status_code == 200, saved.text
        assert saved.json()["workbook"]["version"] == 2
        assert director.get(f"{API}/workbooks/{book}/versions/2/xlsx").status_code == 200

        task = director.get(f"{API}/ui/tasks/{TASK}").json()["task"]
        request, plan = preview(director, dict(
            kind="existing", task_id=TASK, expected_revision=task["revision"],
            planned_start=local(day), note="PILOT: план"))
        assert plan["can_apply"], plan
        applied = director.post(BASE + "/apply", json=apply_data(request, plan))
        assert applied.status_code == 200, applied.text
        current = director.get(f"{API}/ui/tasks/{TASK}").json()["task"]
        assert current["scheduledStart"][:16] == local(day)
        assert current["planningNote"] == "PILOT: план"


def test_pilot_director_is_protected_as_last_access_manager(pilot, managed):
    engine, _, admin, login_user, ids = managed
    director_id, address = join(managed, "director")
    with closing(login_user(address)) as director:
        own = next(row for row in director.get(API + "/management/workforce").json()["staff"]
                   if row["user_id"] == director_id)
        with engine.begin() as conn:
            conn.execute(text("""UPDATE site_memberships SET is_active=false
                WHERE site_id=:site AND role IN ('admin','chief_engineer')"""), ids)
        demote = director.put(f"{API}/management/staff/{director_id}", json=dict(
            expected_revision=own["revision"], role="engineer", is_active=True))
        assert demote.status_code == 409, demote.text
        self_off = director.put(f"{API}/management/staff/{director_id}/account", json=dict(
            expected_revision=own["account_revision"], full_name=own["full_name"],
            email=own["email"], is_active=False))
        assert self_off.status_code == 409, self_off.text
    assert admin.chief.get(API + "/users").status_code == 401
