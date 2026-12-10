from app.security.permissions import public_permissions


def test_mvp_service_approval_is_an_explicit_chief_permission_not_a_general_exception(monkeypatch):
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE", "mvp")
    chief = public_permissions("chief_engineer")["permissions"]
    assert "approve_service" in chief
    assert "approve_exception" not in chief
    assert "site_access" not in chief
    for role in ("engineer", "director", "admin", "dispatcher", "executor"):
        assert "approve_service" not in public_permissions(role)["permissions"]
