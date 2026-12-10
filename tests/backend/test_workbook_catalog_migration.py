"""Rehearse additive lineage migration on a backed-up synthetic schema 046."""
import json
import os
from pathlib import Path
import shutil
import subprocess
from uuid import uuid4

from sqlalchemy import text

from app import manage
from app.db.session import make_engine
from tests.backend.test_runtime_integration import runtime
from tests.fixtures.catalog_source import catalog_book


def historical_rows(engine):
    tables = ("source_workbooks", "source_workbook_versions", "regulation_catalog_imports",
        "schedule_plans", "schedule_entries", "work_orders", "work_assignments",
        "work_reports", "acceptance_reviews", "audit_events")
    with engine.connect() as conn:
        return {table: conn.scalars(text(f"SELECT to_jsonb(t)::text FROM {table} t ORDER BY 1")).all()
                for table in tables}


def test_populated_046_backup_restores_before_additive_catalog_source_upgrade(runtime, tmp_path, monkeypatch):
    engine, _ = runtime
    url = engine.url
    # Never run database-creation or backup operations against an arbitrary URL.
    assert url.host == "127.0.0.1" and url.database == "fixrate_test_runtime" and url.password is None
    pg = Path(os.environ.get("FIXRATE_TEST_PG_BIN", "C:/Program Files/PostgreSQL/18/bin"))
    suffix = ".exe" if os.name == "nt" else ""
    assert (pg / ("pg_dump" + suffix)).is_file() and (pg / ("pg_restore" + suffix)).is_file()
    before_name, restored_name = ("fixrate_test_catalog_" + uuid4().hex for _ in range(2))
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        for name in (before_name, restored_name):
            conn.execute(text(f'CREATE DATABASE "{name}"'))
    before, restored = (make_engine(url.set(database=name)) for name in (before_name, restored_name))
    try:
        old_root = tmp_path / "schema046"
        old_migrations = old_root / "database" / "migrations"
        old_migrations.mkdir(parents=True)
        for file in (manage.ROOT / "database" / "migrations").glob("[0-9]*.sql"):
            if int(file.name[:3]) <= 46:
                shutil.copyfile(file, old_migrations / file.name)
        with monkeypatch.context() as patch:
            patch.setattr(manage, "ROOT", old_root)
            manage.migrate(before)
        manage.seed_demo(before, "TEST-ONLY-" + uuid4().hex)
        from app.catalog_import import inspect_catalog
        blob = catalog_book(2)
        parsed = inspect_catalog(blob)
        with before.begin() as conn:
            site = conn.scalar(text("SELECT site_id FROM sites ORDER BY site_id LIMIT 1"))
            actor = conn.scalar(text("SELECT user_id FROM users ORDER BY user_id LIMIT 1"))
            book = conn.scalar(text("""INSERT INTO source_workbooks(site_id,filename,original_sha256,document_type)
                VALUES (:site,'TEST ONLY historical catalog.xlsx',:sha,'maintenance_schedule') RETURNING book_id"""),
                dict(site=site, sha=parsed["source_sha256"]))
            scope = dict(site=site, actor=actor, book=book, sha=parsed["source_sha256"], content=blob)
            conn.execute(text("""INSERT INTO source_workbook_versions(site_id,book_id,version,sha256,content,created_by)
                VALUES (:site,:book,1,:sha,:content,:actor)"""), scope)
            conn.execute(text("""INSERT INTO regulation_catalog_imports
                (site_id,created_by,filename,source_sha256,parser_version,source_kind,source_file,summary,catalog_data)
                VALUES (:site,:actor,'TEST ONLY historical catalog.xlsx',:sha,:parser,:kind,:content,
                    CAST(:summary AS jsonb),CAST(:data AS jsonb))"""),
                scope | dict(parser=parsed["parser_version"], kind=parsed["source_kind"],
                    summary=json.dumps(parsed["summary"]), data=json.dumps(parsed)))
            assert conn.scalar(text("SELECT to_regclass('workbook_catalog_sources')")) is None
        snapshot = historical_rows(before)
        assert snapshot["source_workbooks"] and snapshot["source_workbook_versions"] and snapshot["regulation_catalog_imports"]
        backup = tmp_path / "catalog-schema046.dump"

        def pg_run(executable, target, *arguments):
            dsn = target.url.set(drivername="postgresql").render_as_string(hide_password=False)
            result = subprocess.run([str(pg / (executable + suffix)), "--dbname", dsn, *arguments],
                capture_output=True, text=True, timeout=90)
            assert result.returncode == 0, result.stderr

        pg_run("pg_dump", before, "--format=custom", "--file", str(backup))
        assert backup.stat().st_size > 0
        pg_run("pg_restore", restored, "--no-owner", str(backup))
        assert historical_rows(restored) == snapshot
        # Restore is proven before either legacy database receives migration 047.
        for target in (before, restored):
            manage.migrate(target)
            manage.migrate(target)
            assert historical_rows(target) == snapshot
            with target.connect() as conn:
                assert conn.scalar(text("SELECT to_regclass('workbook_catalog_sources')")) is not None
                assert conn.scalar(text("SELECT count(*) FROM workbook_catalog_sources")) == 0
    finally:
        before.dispose()
        restored.dispose()
