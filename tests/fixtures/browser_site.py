"""Create a site and authenticated fixture clients inside the disposable browser database."""
from contextlib import ExitStack, contextmanager
from uuid import uuid4

import httpx
from sqlalchemy import text


@contextmanager
def browser_site(engine, base_url: str, password: str, *, label: str):
    ids = dict(site=uuid4(), user=uuid4(), system=uuid4(), chief=uuid4(), marker=uuid4().hex)
    chief_email = f"chief-{ids['marker']}@example.test"
    admin_email = f"admin-{ids['marker']}@example.test"
    with engine.begin() as conn:
        ids["type"] = conn.scalar(text("SELECT equipment_type_id FROM equipment_types ORDER BY equipment_type_id LIMIT 1"))
        if not ids["type"]:
            raise RuntimeError("Seed the isolated demo database first.")
        conn.execute(text("INSERT INTO sites(site_id,name) VALUES (:site,:name)"), dict(ids, name=label))
        conn.execute(text("""
            INSERT INTO engineering_systems(system_id,site_id,code,name)
            VALUES (:system,:site,'BROWSER-QA','QA equipment system')
        """), ids)
        for who, email, role in ((ids["chief"], chief_email, "chief_engineer"), (ids["user"], admin_email, "admin")):
            params = dict(site=ids["site"], who=who, email=email, role=role, name=label)
            conn.execute(text("""
                INSERT INTO users(user_id,full_name,email,password_hash)
                SELECT :who,:name,:email,password_hash
                FROM users WHERE email='fixrate-demo-admin@example.test'
            """), params)
            conn.execute(text("INSERT INTO site_memberships(site_id,user_id,role) VALUES (:site,:who,:role)"), params)

    with ExitStack() as clients:
        def login(email):
            client = clients.enter_context(httpx.Client(base_url=base_url, timeout=30))
            response = client.post("/api/v1/auth/login", json=dict(email=email, password=password))
            response.raise_for_status()
            client.headers["X-CSRF-Token"] = response.json()["csrfToken"]
            return client

        admin = login(admin_email)
        admin.chief = login(chief_email)
        yield (engine, None, admin, login, ids), chief_email
