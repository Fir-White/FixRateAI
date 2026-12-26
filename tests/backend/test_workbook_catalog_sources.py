"""Exact catalog lineage is an explicit server-recorded action, not a SHA inference."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.backend.test_management import managed
from tests.backend.test_runtime_integration import login, runtime
from tests.backend.test_workbooks import BASE, CATALOG, upload, workbook_site
from tests.fixtures.catalog_source import catalog_book


def sources(engine, site):
    with engine.connect() as conn:
        # Return the missing feature as an empty oracle result on the pre-migration RED.
        if conn.scalar(text("SELECT to_regclass('workbook_catalog_sources')")) is None:
            return []
        return [dict(row) for row in conn.execute(text("""SELECT import_id::text,book_id::text,version,
            source_sha256,recorded_by::text,recorded_at FROM workbook_catalog_sources
            WHERE site_id=:site ORDER BY import_id,book_id,version"""), dict(site=site)).mappings()]


def test_catalog_records_exact_version_once_and_keeps_provenance_after_book_delete(workbook_site):
    engine, _, admin, _, ids = workbook_site
    chief = admin.chief
    blob = catalog_book(2)
    original = upload(chief, blob).raise_for_status().json()
    endpoint = f"{BASE}/{original['book_id']}/versions/1/catalog"
    assert chief.get(endpoint + "/preview").status_code == 200
    assert sources(engine, ids["site"]) == []
    saved = chief.post(endpoint)
    assert saved.status_code == 201, saved.text
    recorded = sources(engine, ids["site"])
    assert len(recorded) == 1, "The explicit catalog POST must retain one exact book/version provenance"
    relation, = recorded
    assert relation["import_id"] == saved.json()["import_id"]
    assert relation["book_id"] == original["book_id"] and relation["version"] == 1
    assert relation["source_sha256"] == sha256(blob).hexdigest()
    assert relation["recorded_by"] == str(ids["chief"])
    repeated = chief.post(endpoint)
    assert repeated.status_code == 200 and repeated.json()["import_id"] == saved.json()["import_id"]
    assert sources(engine, ids["site"]) == recorded
    with engine.connect() as conn:
        audits = conn.scalar(text("""SELECT count(*) FROM audit_events WHERE site_id=:site
            AND action='link_workbook_source'"""), dict(site=ids["site"]))
        assert audits == 1
    assert chief.delete(f"{BASE}/{original['book_id']}", params={"expected_version": 1}).status_code == 204
    assert sources(engine, ids["site"]) == recorded
    with engine.connect() as conn:
        retained = conn.scalar(text("""SELECT source_file FROM regulation_catalog_imports
            WHERE site_id=:site AND import_id=:catalog"""),
            dict(site=ids["site"], catalog=saved.json()["import_id"]))
        assert bytes(retained) == blob
    assert chief.get(CATALOG).json()["total"] == 1


def test_identical_bytes_in_different_book_versions_share_import_not_source_identity(workbook_site):
    engine, _, admin, _, ids = workbook_site
    chief = admin.chief
    blob = catalog_book(2)
    a = upload(chief, blob).raise_for_status().json()
    versions = f"{BASE}/{a['book_id']}/versions"
    edited = chief.post(versions + "/1/cells", json=dict(sheet="Лист1", request_id=str(uuid4()),
        edits=[dict(row=1, values={"A": "SYNTHETIC CATALOG changed"})]))
    assert edited.status_code == 200 and edited.json()["workbook"]["version"] == 2, edited.text
    b_bytes = chief.get(versions + "/2/xlsx").content
    assert sha256(b_bytes).digest() != sha256(blob).digest()
    b = upload(chief, b_bytes, "TEST ONLY second identity.xlsx").raise_for_status().json()
    assert b["book_id"] != a["book_id"] and b["version"] == 1
    first = chief.post(versions + "/2/catalog")
    second = chief.post(f"{BASE}/{b['book_id']}/versions/1/catalog")
    assert first.status_code == 201 and second.status_code == 200, (first.text, second.text)
    assert first.json()["import_id"] == second.json()["import_id"]
    recorded = sources(engine, ids["site"])
    assert {(row["book_id"], row["version"]) for row in recorded} == {(a["book_id"], 2), (b["book_id"], 1)}
    assert {row["source_sha256"] for row in recorded} == {sha256(b_bytes).hexdigest()}
    assert chief.post(versions + "/2/catalog").status_code == 200
    assert sources(engine, ids["site"]) == recorded
    # Selecting archived V1 must not silently register the latest V2 again.
    archived = chief.post(versions + "/1/catalog")
    assert archived.status_code == 201 and archived.json()["import_id"] != first.json()["import_id"], archived.text
    assert len(sources(engine, ids["site"])) == 3
    assert chief.get(versions + "/1/xlsx").content == blob


def test_direct_import_and_opening_catalog_do_not_infer_workbook_provenance(workbook_site):
    engine, _, admin, _, ids = workbook_site
    chief = admin.chief
    blob = catalog_book(2)
    book = upload(chief, blob).raise_for_status().json()
    mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    files = {"file": ("TEST ONLY direct catalog.xlsx", blob, mime)}
    preview = chief.post(CATALOG + "/preview", files=files).raise_for_status().json()
    direct = chief.post(CATALOG, data=dict(preview_token=preview["preview_token"]), files=files)
    assert direct.status_code == 201, direct.text
    assert sources(engine, ids["site"]) == []
    assert chief.post(BASE + "/from-catalog/" + direct.json()["import_id"]).status_code == 200
    assert sources(engine, ids["site"]) == []
    selected = chief.post(f"{BASE}/{book['book_id']}/versions/1/catalog")
    assert selected.status_code == 200 and selected.json()["import_id"] == direct.json()["import_id"], selected.text
    assert len(sources(engine, ids["site"])) == 1


def test_error_after_catalog_source_audit_rolls_back_import_and_relation(workbook_site, monkeypatch):
    from app.integration import workbooks

    engine, _, admin, _, ids = workbook_site
    chief = admin.chief
    book = upload(chief, catalog_book(2)).raise_for_status().json()
    audit = workbooks._audit
    with engine.connect() as conn:
        before = conn.scalar(text("SELECT count(*) FROM audit_events WHERE site_id=:site"), dict(site=ids["site"]))

    def fail_after_audit(v, table, identity, action, after):
        audit(v, table, identity, action, after)
        if action == "link_workbook_source":
            raise RuntimeError("TEST ONLY failure after catalog lineage audit")

    monkeypatch.setattr(workbooks, "_audit", fail_after_audit)
    response = chief.post(f"{BASE}/{book['book_id']}/versions/1/catalog")
    assert response.status_code == 500, response.text
    assert sources(engine, ids["site"]) == []
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM regulation_catalog_imports WHERE site_id=:site"), dict(site=ids["site"])) == 0
        assert conn.scalar(text("SELECT count(*) FROM audit_events WHERE site_id=:site"), dict(site=ids["site"])) == before


def test_concurrent_explicit_posts_register_one_relation_and_audit(workbook_site):
    engine, _, admin, _, ids = workbook_site
    chief = admin.chief
    book = upload(chief, catalog_book(2)).raise_for_status().json()
    endpoint = f"{BASE}/{book['book_id']}/versions/1/catalog"
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: chief.post(endpoint), range(2)))
    assert sorted(response.status_code for response in responses) == [200, 201], [r.text for r in responses]
    assert len({r.json()["import_id"] for r in responses}) == 1
    assert len(sources(engine, ids["site"])) == 1
    with engine.connect() as conn:
        assert conn.scalar(text("""SELECT count(*) FROM audit_events WHERE site_id=:site
            AND action='link_workbook_source'"""), dict(site=ids["site"])) == 1


def test_catalog_source_is_private_scoped_and_parent_import_cannot_be_deleted(workbook_site):
    engine, app, admin, _, ids = workbook_site
    chief = admin.chief
    book = upload(chief, catalog_book(2)).raise_for_status().json()
    endpoint = f"{BASE}/{book['book_id']}/versions/1/catalog"
    assert admin.post(endpoint).status_code == 403
    with closing(login(app, "engineer")) as reader, closing(login(app, "chief_engineer")) as other:
        assert reader.post(endpoint).status_code == 403
        assert other.post(endpoint).status_code == 404
    assert sources(engine, ids["site"]) == []
    saved = chief.post(endpoint)
    assert saved.status_code == 201, saved.text
    recorded = sources(engine, ids["site"])
    assert not {"book_id", "version", "recorded_by", "recorded_at"} & saved.json().keys()
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(text("""DELETE FROM regulation_catalog_imports WHERE site_id=:site AND import_id=:catalog"""),
                dict(site=ids["site"], catalog=saved.json()["import_id"]))
    assert sources(engine, ids["site"]) == recorded


@pytest.mark.parametrize("change", ["book_sha", "catalog_bytes", "catalog_data", "relation_sha"])
def test_conflicting_retained_provenance_never_gets_silently_repaired(workbook_site, change):
    engine, _, admin, _, ids = workbook_site
    chief = admin.chief
    book = upload(chief, catalog_book(2)).raise_for_status().json()
    endpoint = f"{BASE}/{book['book_id']}/versions/1/catalog"
    saved = chief.post(endpoint).raise_for_status().json()
    scope = dict(site=ids["site"], book=book["book_id"], catalog=saved["import_id"])
    with engine.begin() as conn:
        if change == "book_sha":
            conn.execute(text("""UPDATE source_workbook_versions SET sha256=repeat('f',64)
                WHERE site_id=:site AND book_id=:book AND version=1"""), scope)
        elif change == "catalog_bytes":
            conn.execute(text("""UPDATE regulation_catalog_imports SET source_file=source_file||decode('00','hex')
                WHERE site_id=:site AND import_id=:catalog"""), scope)
        elif change == "catalog_data":
            conn.execute(text("""UPDATE regulation_catalog_imports SET catalog_data=jsonb_set(catalog_data,
                '{operations,0,title}','"TEST ONLY changed"'::jsonb) WHERE site_id=:site AND import_id=:catalog"""), scope)
        else:
            conn.execute(text("""UPDATE workbook_catalog_sources SET source_sha256=repeat('f',64)
                WHERE site_id=:site AND import_id=:catalog AND book_id=:book AND version=1"""), scope)
        before = {table: conn.scalars(text(f"SELECT to_jsonb(t)::text FROM {table} t WHERE site_id=:site ORDER BY 1"),
            scope).all() for table in ("source_workbook_versions", "regulation_catalog_imports", "workbook_catalog_sources", "audit_events")}
    response = chief.post(endpoint)
    assert response.status_code == 409, response.text
    with engine.connect() as conn:
        after = {table: conn.scalars(text(f"SELECT to_jsonb(t)::text FROM {table} t WHERE site_id=:site ORDER BY 1"),
            scope).all() for table in before}
    assert after == before


def test_database_rejects_invalid_source_coordinates_sha_actor_and_cross_site_import(workbook_site):
    engine, _, admin, _, ids = workbook_site
    chief = admin.chief
    book = upload(chief, catalog_book(2)).raise_for_status().json()
    saved = chief.post(f"{BASE}/{book['book_id']}/versions/1/catalog").raise_for_status().json()
    recorded = sources(engine, ids["site"])
    row, = recorded
    valid = dict(site=ids["site"], catalog=saved["import_id"], book=book["book_id"],
        version=2, sha=row["source_sha256"], actor=ids["chief"])
    for changed in (dict(version=0), dict(sha="F" * 64), dict(site=uuid4()), dict(actor=uuid4())):
        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                conn.execute(text("""INSERT INTO workbook_catalog_sources
                    (site_id,import_id,book_id,version,source_sha256,recorded_by)
                    VALUES (:site,:catalog,:book,:version,:sha,:actor)"""), valid | changed)
        assert sources(engine, ids["site"]) == recorded
