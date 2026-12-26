"""Publish a synthetic order over HTTP in the disposable fixrate-xlsx-check project."""
import json
import os
from sqlalchemy import text
from sqlalchemy.engine import make_url

from app.db.session import make_engine
from tests.backend.test_publication import PATH, approve, prepared, publishing
from tests.fixtures.browser_site import browser_site


def main():
    # Resolve the named QA containers rather than accepting destinations from the caller.
    url = make_url(os.environ["DATABASE_URL"])
    if url.host != "db" or url.database != "fixrate":
        raise SystemExit("Run only in the fixrate-xlsx-check Compose project.")
    password = os.environ["FIXRATE_TEST_PASSWORD"]
    engine = make_engine(url.set(host="fixrate-xlsx-check-db-1").render_as_string(hide_password=False))
    try:
        print(json.dumps(prepare_order(engine, "http://fixrate-xlsx-check-app-1:8000", password)))
    finally:
        engine.dispose()


def prepare_order(engine, base_url: str, password: str):
    with browser_site(engine, base_url, password, label="QA XLSX browser") as (managed, chief_email):
        _, _, admin, _, ids = managed
        _, _, proposal, _, _ = prepared(managed)
        approved = approve(admin, proposal)
        response = admin.chief.post(PATH + approved["proposal_id"] + "/publish", json=publishing(approved))
        response.raise_for_status()
        assert response.json()["state"] == "published"

    with engine.connect() as conn:
        task = conn.execute(text("""
            SELECT work_order_id FROM published_catalog_tasks WHERE site_id=:site
        """), ids).scalar_one()
    return dict(chiefEmail=chief_email, taskId=str(task))


if __name__ == "__main__":
    main()
