"""Upgrade populated disposable databases and compare preexisting rows."""
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
import re
from types import SimpleNamespace
from uuid import uuid4
import json
import pytest

from sqlalchemy import text

from app.db.session import make_engine, make_session_factory
from app.integration.demo import demo_id
from app.manage import migrate, migration_checksum, seed_demo
from tests.backend.test_runtime_integration import runtime

ROOT = Path(__file__).resolve().parents[2]


@contextmanager
def _seeded_schema(runtime, version):
    runtime_engine, _ = runtime
    assert runtime_engine.url.database.startswith('fixrate_test_')
    name = 'fixrate_test_planning_upgrade_' + uuid4().hex
    with runtime_engine.connect().execution_options(isolation_level='AUTOCOMMIT') as conn:
        conn.exec_driver_sql('CREATE DATABASE ' + name)
    engine = make_engine(runtime_engine.url.set(database=name))
    try:
        old = sorted((ROOT/'database/migrations').glob('*.sql'))
        old = [path for path in old if int(path.name[:3]) <= version]
        with engine.begin() as conn:
            for path in old:
                sql = re.sub(r'(?m)^\s*(?:BEGIN|COMMIT);\s*$', '', path.read_text(encoding='utf-8-sig'))
                conn.connection.driver_connection.execute(sql)
            conn.exec_driver_sql('CREATE TABLE fixrate_schema_migrations (filename text PRIMARY KEY, sha256 char(64) NOT NULL, applied_at timestamptz NOT NULL DEFAULT now())')
            for path in old:
                conn.execute(text('INSERT INTO fixrate_schema_migrations(filename,sha256) VALUES (:name,:hash)'),
                             dict(name=path.name, hash=migration_checksum(path)))
        seed_demo(engine, 'Isolated-migration-test-password')
        yield engine
    finally:
        engine.dispose()
        with runtime_engine.connect().execution_options(isolation_level='AUTOCOMMIT') as conn:
            conn.exec_driver_sql('DROP DATABASE ' + name)


def _work_orders(conn, fields="*"):
    rows = conn.execute(text(f"SELECT work_order_id,to_jsonb(t)::text FROM (SELECT {fields} FROM work_orders) t"))
    return {key: json.loads(value, parse_float=Decimal) for key, value in rows}


def test_upgrade_038_refreshes_existing_guillemets_index_without_republishing(runtime):
    with _seeded_schema(runtime, 37) as engine:
        params = dict(site=demo_id("site"), doc=uuid4(), actor=demo_id("chief-engineer"),
                      approved=json.dumps([{"text": "Проверить стенд «Биркометр»."},
                                           {"text": "Заполнить журнал."}], ensure_ascii=False))

        def history(db):
            return (
                db.scalars(text("""
                    SELECT to_jsonb(r)::text FROM technical_instruction_revisions r
                    WHERE site_id=:site AND document_id=:doc ORDER BY revision
                """), params).all(),
                db.scalars(text("""
                    SELECT to_jsonb(e)::text FROM source_revision_events e
                    WHERE site_id=:site AND entity_id=:doc ORDER BY source_revision
                """), params).all(),
            )

        def projected(db):
            return db.execute(text("""
                SELECT revision,part_index,
                       search_vector @@ plainto_tsquery('russian','биркометр'),
                       search_vector::text,xmin::text
                FROM technical_instruction_search
                WHERE site_id=:site AND document_id=:doc ORDER BY revision,part_index
            """), params).all()

        with engine.begin() as db:
            db.execute(text("INSERT INTO technical_instruction_documents VALUES (:site,:doc)"), params)
            db.execute(text("""
                INSERT INTO technical_instruction_revisions
                    (site_id,document_id,revision,request_id,request_hash,title,document_type,status,effective_from,
                     parts,warnings,created_by,approved_by,approved_at,original_name,original_sha256,original_content)
                VALUES (:site,:doc,1,gen_random_uuid(),repeat('a',64),'Паспорт','manual','approved','2020-01-01',
                        CAST(:approved AS jsonb),'[]',:actor,:actor,now(),'fixture.txt',repeat('b',64),
                        convert_to('Проверить стенд «Биркометр».','UTF8')),
                       (:site,:doc,2,gen_random_uuid(),repeat('c',64),'Проект','manual','draft',NULL,
                        '[{"text":"Проект для стенда «Биркометр»."}]','[]',:actor,NULL,NULL,NULL,NULL,NULL)
            """), params)
            db.execute(text("""
                INSERT INTO source_revision_events
                    (site_id,scope,source_revision,entity_type,entity_id,change_type,status,published_at,payload)
                VALUES (:site,'instruction',1,'technical_instruction',:doc,'source_revision','published',now(),'{}')
            """), params)
            # Existing vectors as emitted by the 037 worker.
            db.execute(text("""
                INSERT INTO technical_instruction_search (site_id,document_id,revision,part_index,search_vector)
                SELECT r.site_id,r.document_id,r.revision,p.nr,
                       to_tsvector('russian',lower(concat_ws(' ',r.title,p.part->>'section',p.part->>'text')
                                                   COLLATE pg_catalog.pg_unicode_fast))
                FROM technical_instruction_revisions r
                CROSS JOIN LATERAL jsonb_array_elements(r.parts) WITH ORDINALITY AS p(part,nr)
                WHERE r.site_id=:site AND r.document_id=:doc AND r.revision=1
            """), params)
            before = history(db)
            unchanged = projected(db)[1]

        migrate(engine)
        with engine.connect() as db:
            rows = projected(db)
            assert [row[:3] for row in rows] == [(1, 1, True), (1, 2, False)]
            assert rows[1] == unchanged
            assert history(db) == before
        migrate(engine)
        with engine.connect() as db:
            assert projected(db) == rows
            assert history(db) == before


def test_upgrade_037_queues_existing_approved_instructions_without_rewriting_them(runtime):
    from app.integration.source_revision_worker import process_pending_revisions

    with _seeded_schema(runtime, 36) as engine:
        params = dict(site=demo_id("site"), doc=uuid4(), actor=demo_id("chief-engineer"))

        def originals(db):
            return db.execute(text("""
                SELECT to_jsonb(r)::text FROM technical_instruction_revisions r
                WHERE site_id=:site AND document_id=:doc ORDER BY revision
            """), params).scalars().all()

        with engine.begin() as db:
            db.execute(text("INSERT INTO technical_instruction_documents VALUES (:site,:doc)"), params)
            db.execute(text("""
                INSERT INTO technical_instruction_revisions
                    (site_id,document_id,revision,request_id,request_hash,title,document_type,effective_from,
                     status,parts,warnings,created_by,approved_by,approved_at,original_name,original_sha256,original_content)
                SELECT :site,:doc,nr,gen_random_uuid(),repeat('a',64),'Лист осмотра','procedure','2020-01-01',
                       statuses.status,'[{"text":"Сапфирометр: учебная отметка."}]','[]',:actor,
                       CASE WHEN nr<4 THEN :actor END,CASE WHEN nr<4 THEN now() END,
                       'sample.txt',repeat('b',64),convert_to('test original','UTF8')
                FROM (VALUES (1,'approved'),(2,'archived'),(3,'approved'),(4,'draft')) AS statuses(nr,status)
            """), params)
            before = originals(db)
            orders = _work_orders(db)
        migrate(engine)
        migrate(engine)

        def events(db):
            return db.execute(text("""
                SELECT source_revision,status,published_at IS NOT NULL
                FROM source_revision_events WHERE site_id=:site AND entity_id=:doc ORDER BY source_revision
            """), params).all()

        with engine.connect() as db:
            assert events(db) == [(1, "pending", False), (3, "pending", False)]
        app = SimpleNamespace(state=SimpleNamespace(factory=make_session_factory(engine)))
        assert process_pending_revisions(app) == 2
        assert process_pending_revisions(app) == 0
        with engine.connect() as db:
            assert events(db) == [(1, "published", True), (3, "published", True)]
            assert db.execute(text("""
                SELECT revision,part_index FROM technical_instruction_search
                WHERE site_id=:site AND document_id=:doc ORDER BY revision
            """), params).all() == [(1, 1), (3, 1)]
            assert originals(db) == before
            assert _work_orders(db) == orders


def test_upgrade_036_only_pins_current_instructions_for_unstarted_assigned_orders(runtime):
    with _seeded_schema(runtime, 35) as engine:
        document = uuid4()
        title = "TEST persisted procedure"
        equipment = demo_id("equipment-2")
        site, runtime_task = demo_id("site"), demo_id("runtime-order")
        actor = demo_id("chief-engineer")
        args = dict(site=site, document=document, title=title, equipment=equipment, actor=actor,
                    operation=demo_id("runtime-operation"), task=runtime_task)
        with engine.begin() as conn:
            conn.execute(text("""INSERT INTO technical_instruction_documents (site_id,document_id)
                VALUES (:site,:document)"""), args)
            conn.execute(text("""INSERT INTO technical_instruction_revisions
                (site_id,document_id,revision,request_id,request_hash,title,document_type,equipment_id,
                 edition_label,effective_from,status,parts,warnings,created_by,approved_by,approved_at)
                VALUES (:site,:document,1,gen_random_uuid(),repeat('a',64),:title,'procedure',:equipment,
                    'R1','2020-01-01','approved','[{"text":"TEST issued procedure"}]','[]',:actor,:actor,now()),
                       (:site,:document,2,gen_random_uuid(),repeat('b',64),:title,'procedure',:equipment,
                    'R2','2100-01-01','approved','[{"text":"TEST future procedure"}]','[]',:actor,:actor,now())"""), args)
            conn.execute(text("""INSERT INTO technical_instruction_operations (site_id,document_id,revision,operation_id)
                VALUES (:site,:document,1,:operation),(:site,:document,2,:operation)"""), args)
            for case, prior in (
                ("start-timestamp", {}),
                ("existing-attempt", {}),
                ("pinned", {"instruction_revisions": [{"document_id": str(document), "revision": 2}]}),
                ("pinned-empty", {"instruction_revisions": []}),
                ("other-equipment", {}),
            ):
                order = uuid4()
                conn.execute(text("""INSERT INTO work_orders
                    (work_order_id,site_id,system_id,maintenance_rule_id,origin,status,operation_snapshot,
                     required_people_snapshot,norm_hours_snapshot,planned_start_at,regulatory_deadline_at,started_at)
                    SELECT :order,site_id,system_id,maintenance_rule_id,'manual','assigned',
                        operation_snapshot || CAST(:prior AS jsonb),required_people_snapshot,norm_hours_snapshot,
                        planned_start_at,regulatory_deadline_at,CASE WHEN :started THEN now() END
                    FROM work_orders WHERE work_order_id=:task"""),
                    args | dict(order=order, prior=json.dumps(prior), started=case == "start-timestamp"))
                conn.execute(text("""INSERT INTO work_order_equipment (site_id,system_id,work_order_id,equipment_id)
                    SELECT site_id,system_id,work_order_id,:link FROM work_orders WHERE work_order_id=:order"""),
                    dict(order=order, link=demo_id("assignment-equipment") if case == "other-equipment" else equipment))
                if case == "existing-attempt":
                    conn.execute(text("""INSERT INTO work_reports
                        (site_id,work_order_id,submitted_by,status,comment,checklist_snapshot)
                        VALUES (:site,:order,:worker,'draft','TEST keep draft','[{"text":"TEST keep checklist"}]')"""),
                        args | dict(order=order, worker=demo_id("user-1")))
                if case == "other-equipment":
                    other_equipment_task = order

        def snapshots():
            with engine.connect() as conn:
                orders = _work_orders(conn)
                history = {table: conn.scalar(text(f"SELECT jsonb_agg(to_jsonb(t) ORDER BY to_jsonb(t)::text)::text FROM {table} t"))
                           for table in ("work_order_equipment", "work_assignments", "work_reports", "checklist_results",
                                         "acceptance_reviews", "evidence_files", "technical_instruction_revisions",
                                         "technical_instruction_operations")}
            return orders, history

        expected, history_before = snapshots()
        expected[runtime_task]["operation_snapshot"]["instruction_revisions"] = [
            dict(document_id=str(document), revision=1, title=title, edition_label="R1",
                 effective_from="2020-01-01", equipment_id=str(equipment))
        ]
        for task in (demo_id("assignment-busy-order"), other_equipment_task):
            expected[task]["operation_snapshot"]["instruction_revisions"] = []
        migrate(engine)
        assert snapshots() == (expected, history_before)
        migrate(engine)
        with engine.begin() as conn:
            conn.execute(text("SELECT pin_issued_instruction_snapshots(NULL,NULL)"))
        assert snapshots() == (expected, history_before)


@pytest.mark.parametrize('version',[10,13,14,15,16])
def test_upgrade_preserves_all_rows_and_supports_full_day_shifts(runtime,version):
    with _seeded_schema(runtime, version) as engine:
        if version >= 13:
            from app.catalog_import import inspect_catalog
            from tests.fixtures.catalog_source import catalog_book
            content=catalog_book(5);catalog=inspect_catalog(content)
            with engine.begin() as conn:
                conn.execute(text('''INSERT INTO regulation_catalog_imports
                    (import_id,site_id,created_by,filename,source_sha256,parser_version,source_kind,source_file,summary,catalog_data)
                    SELECT :id,site_id,user_id,'synthetic-upgrade.xlsx',:sha,:parser,:kind,:file,CAST(:summary AS jsonb),CAST(:data AS jsonb)
                    FROM site_memberships WHERE role='chief_engineer' LIMIT 1'''),dict(id=uuid4(),sha=catalog['source_sha256'],
                    parser=catalog['parser_version'],kind=catalog['source_kind'],file=content,
                    summary=json.dumps(catalog['summary']),data=json.dumps(catalog)))
                if version>=14:
                    from app.schemas.catalog_decisions import DecisionInput
                    conn.execute(text('''INSERT INTO catalog_operation_decisions
                        (decision_id,site_id,import_id,row_number,revision,created_by,reason,payload,binding_snapshot)
                        SELECT :id,site_id,import_id,:row,1,created_by,'TEST ONLY upgrade decision',CAST(:payload AS jsonb),'[]'
                        FROM regulation_catalog_imports LIMIT 1'''),dict(id=uuid4(),row=catalog['operations'][0]['row'],payload=DecisionInput().model_dump_json()))
                if version>=15:
                    conn.execute(text('''INSERT INTO planning_draft_versions
                        (version_id,draft_id,site_id,import_id,revision,created_by,title,reason,starts_on,ends_on,input_sha256,
                         source_snapshot,resource_snapshot,occurrences,segments,validation_snapshot,summary,month_summary)
                        SELECT :version,:draft,site_id,import_id,1,created_by,'TEST ONLY retained draft','TEST ONLY upgrade',
                          '2027-01-01','2027-01-31',:sha,'{"test":"source"}','{"test":"resources"}','[]','[]','{}','{}','[]'
                        FROM regulation_catalog_imports LIMIT 1'''),dict(version=uuid4(),draft=uuid4(),sha='a'*64))
                if version>=16:
                    conn.execute(text('''INSERT INTO draft_optimization_runs
                        (run_id,site_id,draft_id,base_revision,created_by,state,options,input_snapshot,input_sha256,request_sha256,idempotency_key)
                        SELECT :id,site_id,draft_id,revision,created_by,'cancelled','{}','{}',:sha,:sha,:key FROM planning_draft_versions LIMIT 1'''),
                        dict(id=uuid4(),sha='b'*64,key=uuid4()))
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO employee_shift_rules(site_id,user_id,label,calendar_pattern,valid_from,starts_local,ends_local) "
                "SELECT site_id,user_id,'TEST legacy night shift','{}','2026-01-01','22:00','06:00' "
                "FROM site_memberships WHERE role IN ('executor','technician') LIMIT 1"))

        # Compare all original columns/rows; later migrations may add columns and tables.
        with engine.connect() as conn:
            names = list(conn.scalars(text("SELECT table_name FROM information_schema.tables WHERE table_schema='public' AND table_type='BASE TABLE' AND table_name NOT IN ('fixrate_schema_migrations','maintenance_types')")))
            columns = {name: list(conn.scalars(text("SELECT column_name FROM information_schema.columns WHERE table_schema='public' AND table_name=:name ORDER BY ordinal_position"),dict(name=name))) for name in names}

        def snapshot():
            with engine.connect() as conn:
                hashes = {name: conn.scalar(text(f'SELECT md5(coalesce(jsonb_agg(to_jsonb(t) ORDER BY to_jsonb(t)::text)::text,\'[]\')) FROM (SELECT '+','.join('"'+c+'"' for c in columns[name])+f' FROM "{name}") t'))
                          for name in names if name != 'work_orders'}
                original_fields = ','.join(f'"{column}"' for column in columns['work_orders'])
                orders = _work_orders(conn, original_fields)
            return hashes, orders

        before_tables, expected_orders = snapshot()
        # Before 034 the seeded database has no technical documents. Only these two
        # assigned fixtures are eligible for 036, so their exact pinned set is empty.
        for key in ("runtime-order", "assignment-busy-order"):
            order = expected_orders[demo_id(key)]
            assert "instruction_revisions" not in order["operation_snapshot"]
            order["operation_snapshot"]["instruction_revisions"] = []
        migrate(engine)
        assert snapshot() == (before_tables, expected_orders)
        migrate(engine)
        assert snapshot() == (before_tables, expected_orders)
        with engine.begin() as conn:
            assert conn.scalar(text('SELECT count(*) FROM engineering_systems WHERE system_group IS NOT NULL OR revision<>1')) == 0
            assert conn.scalar(text('SELECT count(*) FROM equipment_components')) == 0
            assert conn.scalar(text('SELECT count(*) FROM regulation_catalog_imports')) == (1 if version>=13 else 0)
            assert conn.scalar(text('SELECT count(*) FROM catalog_operation_decisions')) == (1 if version>=14 else 0)
            assert conn.scalar(text('SELECT count(*) FROM planning_draft_versions')) == (1 if version>=15 else 0)
            assert conn.scalar(text('SELECT count(*) FROM draft_optimization_runs')) == (1 if version>=16 else 0)
            assert conn.scalar(text('SELECT count(*) FROM draft_publications')) == 0
            assert conn.scalar(text("SELECT count(*) FROM maintenance_types WHERE code='TO3' AND name='ТО3'")) == 1
            row = conn.execute(text('SELECT shift_rule_id,starts_local,ends_local FROM employee_shift_rules LIMIT 1')).one()
            conn.execute(text('UPDATE employee_shift_rules SET ends_local=starts_local WHERE shift_rule_id=:id'), dict(id=row.shift_rule_id))
            assert conn.scalar(text('SELECT starts_local=ends_local FROM employee_shift_rules WHERE shift_rule_id=:id'), dict(id=row.shift_rule_id))
