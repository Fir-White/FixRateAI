-- Runtime schema contract with catalog, assistant and material consumption.
-- Run only in a disposable database. Every fixture is rolled back.
\set ON_ERROR_STOP on
BEGIN;
DO $$
DECLARE missing text; amount integer;
BEGIN
    SELECT string_agg(name,', ') INTO missing FROM unnest(ARRAY[
        'fixrate_sessions','planning_runs','employee_shift_rules','site_join_codes','employment_applications','maintenance_notifications',
        'source_imports','source_revision_events','catalog_revisions','source_catalog_index',
        'assistant_conversations','assistant_turns','assistant_actions','assistant_attachments','assistant_model_preferences',
        'assistant_graph_threads','work_consumptions','source_workbooks','source_workbook_versions','source_workbook_editor_sessions',
        'technical_instruction_documents','technical_instruction_revisions','technical_instruction_operations',
        'technical_instruction_search','source_workbook_equipment','source_workbook_schedule_rows','source_workbook_preparations',
        'source_workbook_row_links','source_workbook_norm_reviews','workbook_catalog_sources','component_resource_commands',
        'procurement_sheets','procurement_line_versions','procurement_command_receipts',
        'procurement_reminder_settings','component_reminder_settings','reminder_command_receipts','component_lifecycle_commands',
        'planning_workspaces','planning_workspace_commands','workbook_analysis_runs','workbook_analysis_blocks','document_decisions',
        'document_batch_members','document_import_effects','document_region_results','training_plan_versions',
        'site_source_operations','site_source_calendars','training_site_workers','site_ai_settings',
        'document_clarifications','document_clarification_events','site_clarification_rules'
    ]) name WHERE NOT EXISTS (
        SELECT 1 FROM pg_constraint c WHERE c.conrelid=to_regclass('public.'||name) AND c.contype='p');
    IF missing IS NOT NULL THEN RAISE EXCEPTION 'Missing runtime table/primary key: %',missing; END IF;
    SELECT count(*) INTO amount FROM pg_constraint c JOIN pg_namespace n ON n.oid=c.connamespace
        WHERE n.nspname='public' AND c.contype='p' AND c.conrelid<>coalesce(to_regclass('public.fixrate_schema_migrations'),0::oid);
    IF amount<>101 THEN RAISE EXCEPTION 'Expected 101 application primary keys, found %',amount; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='document_batch_members'::regclass
        AND convalidated AND contype='f' AND pg_get_constraintdef(oid)=
        'FOREIGN KEY (site_id, analysis_id) REFERENCES workbook_analysis_runs(site_id, analysis_id) ON DELETE CASCADE')
        THEN RAISE EXCEPTION 'Batch must reference an analysis within its site'; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='workbook_analysis_runs'::regclass
        AND convalidated AND contype='f' AND pg_get_constraintdef(oid)=
        'FOREIGN KEY (site_id, book_id, version, source_sha256) REFERENCES source_workbook_versions(site_id, book_id, version, sha256)')
        THEN RAISE EXCEPTION 'Analysis must reference the exact source bytes'; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='planning_workspaces'::regclass
        AND convalidated AND contype='f' AND pg_get_constraintdef(oid)=
        'FOREIGN KEY (site_id, selected_draft_id, selected_revision) REFERENCES planning_draft_versions(site_id, draft_id, revision)')
        THEN RAISE EXCEPTION 'Workspace must select the exact plan version within its site'; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='planning_workspace_commands'::regclass
        AND contype='u' AND pg_get_constraintdef(oid)='UNIQUE (site_id, actor_user_id, operation, request_id)')
        THEN RAISE EXCEPTION 'Workspace receipts require site/actor/operation/request uniqueness'; END IF;
    SELECT string_agg(expected.rel||'.'||expected.col,', ') INTO missing FROM (VALUES
        ('schedule_entries','source_date'),('work_orders','overdue_since_at'),('work_reports','execution_context'),('work_readings','phase'),('evidence_files','verification_context'),('equipment','revision'),('work_orders','revision'),('work_orders','planned_end_at'),
        ('work_reports','checklist_snapshot'),('acceptance_reviews','decision_context'),
        ('evidence_files','checklist_item_id'),('evidence_files','view_key'),('evidence_files','equipment_id'),
        ('work_assignments','start_at'),('work_assignments','end_at'),('work_assignments','qualification_snapshot'),
        ('work_assignments','reason'),('work_assignments','released_at'),('schedule_entries','source_occurrence_id'),
        ('schedule_entries','execution_slot'),
        ('planning_workspaces','selected_scope_sha256'),('planning_workspaces','selected_for_revision'),
        ('planning_workspace_commands','response_snapshot'),('planning_workspace_commands','request_sha256'),
        ('site_memberships','revision'),('site_memberships','employed_from'),('site_memberships','employed_until'),
        ('crews','revision'),('availability_slots','revision'),('availability_slots','is_active'),('user_skills','revision'),
        ('source_imports','system_id'),('source_imports','effective_from'),('source_imports','source_workbook'),
        ('source_imports','catalog_revision'),('source_catalog_index','search_vector'),
        ('assistant_turns','worker_claimed_at'),('assistant_turns','execution_engine'),
        ('assistant_turns','agent_context'),('assistant_conversations','subject_task_id'),
        ('work_consumptions','idempotency_key'),('equipment_components','replacement_work_report_id'),
        ('source_workbooks','original_sha256'),('source_workbooks','schedule_applied_version'),('source_workbook_versions','content'),
        ('source_workbook_versions','size_bytes'),('source_workbook_versions','schedule_options'),
         ('source_workbook_preparations','revision'),('source_workbook_preparations','settings'),
         ('source_workbook_row_links','supersedes_revision'),('source_workbook_row_links','source_sha256'),
         ('source_workbook_row_links','provenance'),('source_workbook_row_links','regulation_edition_id'),
         ('source_workbook_norm_reviews','link_revision'),('source_workbook_norm_reviews','reviewed_candidate'),
         ('workbook_catalog_sources','source_sha256'),('workbook_catalog_sources','recorded_by'),
         ('equipment_components','calendar_resource'),('component_resource_commands','request_sha256'),
         ('component_resource_commands','response_snapshot'),('component_resource_commands','actor_user_id'),
         ('procurement_sheets','plan_revision'),('procurement_line_versions','source_key'),
          ('procurement_line_versions','source_snapshot'),('procurement_command_receipts','request_sha256'),
          ('procurement_reminder_settings','sheet_id'),('procurement_reminder_settings','recipient_user_id'),
          ('component_reminder_settings','reminder_day'),('reminder_command_receipts','response_snapshot'),
          ('component_lifecycle_commands','old_component_id'),('component_lifecycle_commands','request_sha256'),
          ('component_lifecycle_commands','response_snapshot'),('component_lifecycle_commands','response_status'),
        ('source_workbook_editor_sessions','snapshot_sha256'),
        ('technical_instruction_revisions','original_content'),('technical_instruction_revisions','approved_by'),
        ('technical_instruction_operations','operation_id'),('technical_instruction_search','search_vector')
    ) expected(rel,col) WHERE NOT EXISTS(SELECT 1 FROM information_schema.columns c
        WHERE c.table_schema='public' AND c.table_name=expected.rel AND c.column_name=expected.col);
    IF missing IS NOT NULL THEN RAISE EXCEPTION 'Missing runtime columns: %',missing; END IF;
    SELECT string_agg(name,', ') INTO missing FROM unnest(ARRAY[
        'planning_workspace_site_updated','users_email_casefold','work_assignments_current_worker','work_assignments_worker_interval',
        'schedule_entries_source_occurrence','schedule_entries_binding_source_slot','employee_shift_rules_worker',
        'source_catalog_index_vector','assistant_graph_threads_conversation_idx','work_consumptions_attempt',
        'source_workbooks_site_created','source_workbook_editor_sessions_book','technical_instructions_by_operation',
          'technical_instruction_search_words','source_workbook_row_links_root','workbook_catalog_sources_book_version',
          'configured_reminder_delivery_once','component_install_command_once','component_replace_command_once'
    ]) name WHERE to_regclass('public.'||name) IS NULL;
    IF missing IS NOT NULL THEN RAISE EXCEPTION 'Missing runtime indexes: %',missing; END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint c WHERE c.contype='f' AND c.confdeltype='r'
        AND cardinality(c.conkey)=2 AND c.conrelid=to_regclass('public.workbook_catalog_sources')
        AND c.confrelid=to_regclass('public.regulation_catalog_imports'))
        THEN RAISE EXCEPTION 'Catalog provenance requires a restrictive site-scoped import FK'; END IF;
    IF EXISTS (SELECT 1 FROM pg_constraint c WHERE c.contype='f'
        AND c.conrelid=to_regclass('public.workbook_catalog_sources')
        AND c.confrelid IN (to_regclass('public.source_workbooks'),to_regclass('public.source_workbook_versions')))
        THEN RAISE EXCEPTION 'Workbook deletion must retain historical catalog provenance'; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c WHERE c.contype='f' AND cardinality(c.conkey)=2
        AND c.conrelid=to_regclass('public.component_resource_commands')
        AND c.confrelid=to_regclass('public.equipment_components'))
        THEN RAISE EXCEPTION 'Resource replay must be tied to the same site/component'; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c WHERE c.contype='p' AND cardinality(c.conkey)=4
        AND c.conrelid=to_regclass('public.component_resource_commands'))
        THEN RAISE EXCEPTION 'Resource replay requires site/actor/component/key identity'; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c WHERE c.contype='c' AND c.convalidated
        AND c.conname='component_calendar_resource_valid'
        AND c.conrelid=to_regclass('public.equipment_components'))
        THEN RAISE EXCEPTION 'Calendar resource policy constraint must validate existing rows'; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c WHERE c.contype='f' AND cardinality(c.conkey)=3
        AND c.conrelid=to_regclass('public.procurement_sheets') AND c.confrelid=to_regclass('public.planning_draft_versions'))
        THEN RAISE EXCEPTION 'Demand must refer to one exact site/plan/version'; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c WHERE c.contype='u' AND cardinality(c.conkey)=4
        AND c.conrelid=to_regclass('public.procurement_line_versions'))
        THEN RAISE EXCEPTION 'Demand source history must be unique within the sheet'; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c WHERE c.contype='p' AND cardinality(c.conkey)=4
        AND c.conrelid=to_regclass('public.procurement_command_receipts'))
        THEN RAISE EXCEPTION 'Demand receipt must be scoped to site/actor/sheet/key'; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c WHERE c.contype='p' AND cardinality(c.conkey)=5
        AND c.conrelid=to_regclass('public.reminder_command_receipts'))
        THEN RAISE EXCEPTION 'Reminder receipt requires site/actor/kind/target/key'; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c WHERE c.contype='f' AND cardinality(c.conkey)=2
        AND c.conrelid=to_regclass('public.procurement_reminder_settings') AND c.confrelid=to_regclass('public.procurement_sheets'))
        THEN RAISE EXCEPTION 'Reminder selection must refer to this site sheet'; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_index WHERE indexrelid=to_regclass('public.configured_reminder_delivery_once')
        AND indisunique AND indpred IS NOT NULL)
        THEN RAISE EXCEPTION 'Reminder delivery needs a permanent partial unique audit key'; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c WHERE c.contype='f' AND cardinality(c.conkey)=2
        AND c.conrelid=to_regclass('public.component_lifecycle_commands') AND c.confrelid=to_regclass('public.equipment_components'))
        THEN RAISE EXCEPTION 'Replacement receipt must reference the same site old instance'; END IF;
    SELECT count(*) INTO amount FROM pg_index WHERE indisunique AND indpred IS NOT NULL
        AND indexrelid IN (to_regclass('public.component_install_command_once'),to_regclass('public.component_replace_command_once'));
    IF amount<>2 THEN RAISE EXCEPTION 'Lifecycle commands require two target-scoped partial unique keys'; END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint c WHERE c.contype='f' AND c.confdeltype='c'
        AND c.conrelid=to_regclass('public.technical_instruction_search')
        AND c.confrelid=to_regclass('public.technical_instruction_revisions'))
        THEN RAISE EXCEPTION 'Instruction search projection must be tied to its revision'; END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint c WHERE c.contype='f' AND c.confdeltype='c'
        AND c.conrelid=to_regclass('public.assistant_graph_threads')
        AND c.confrelid=to_regclass('public.assistant_conversations'))
        THEN RAISE EXCEPTION 'Graph thread must be deleted with its conversation'; END IF;
    SELECT string_agg(name,', ') INTO missing FROM unnest(ARRAY[
        'checkpoint_migrations','checkpoints','checkpoint_blobs','checkpoint_writes'
    ]) name WHERE NOT EXISTS (
        SELECT 1 FROM pg_constraint c WHERE c.conrelid=to_regclass('assistant_checkpoints.'||name) AND c.contype='p');
    IF missing IS NOT NULL THEN RAISE EXCEPTION 'Missing checkpoint table/primary key: %',missing; END IF;
    SELECT string_agg(name,', ') INTO missing FROM unnest(ARRAY[
        'checkpoints','checkpoint_blobs','checkpoint_writes'
    ]) name WHERE NOT EXISTS (SELECT 1 FROM pg_constraint c WHERE c.contype='f' AND c.confdeltype='c'
        AND c.conrelid=to_regclass('assistant_checkpoints.'||name)
        AND c.confrelid=to_regclass('public.assistant_graph_threads'));
    IF missing IS NOT NULL THEN RAISE EXCEPTION 'Checkpoint lifetime is not tied to graph thread: %',missing; END IF;
END $$;

CREATE FUNCTION pg_temp.expect_sqlstate(label text, statement text, expected text) RETURNS void LANGUAGE plpgsql AS $$
DECLARE actual text;
BEGIN
    BEGIN
        EXECUTE statement;
    EXCEPTION WHEN OTHERS THEN
        GET STACKED DIAGNOSTICS actual=RETURNED_SQLSTATE;
        IF actual<>expected THEN RAISE EXCEPTION '%: expected SQLSTATE %, got % (%)',label,expected,actual,SQLERRM; END IF;
        RAISE NOTICE 'Rejected % with SQLSTATE %',label,actual;
        RETURN;
    END;
    RAISE EXCEPTION '%: invalid input was accepted',label;
END $$;

DO $$
DECLARE s uuid; other_site uuid; u uuid; outsider uuid; sys uuid; mt uuid; doc uuid; ed uuid;
    op uuid; rule uuid; plan uuid; entry uuid; eq uuid; wo uuid; report uuid; assignment uuid;
    crew uuid; key uuid := gen_random_uuid(); run uuid; shift uuid; scenario record;
BEGIN
    INSERT INTO sites(name) VALUES ('Runtime schema contract') RETURNING site_id INTO s;
    INSERT INTO sites(name) VALUES ('Other runtime site') RETURNING site_id INTO other_site;
    INSERT INTO users(full_name,email) VALUES ('Runtime QA',gen_random_uuid()::text||'@example.test') RETURNING user_id INTO u;
    INSERT INTO users(full_name,email) VALUES ('Other runtime QA',gen_random_uuid()::text||'@example.test') RETURNING user_id INTO outsider;
    INSERT INTO site_memberships(site_id,user_id,role) VALUES (s,u,'dispatcher'),(other_site,outsider,'executor');
    INSERT INTO engineering_systems(site_id,code,name) VALUES (s,'runtime','Runtime') RETURNING system_id INTO sys;
    INSERT INTO equipment(site_id,system_id,asset_code,name) VALUES (s,sys,'runtime','Runtime equipment') RETURNING equipment_id INTO eq;
    INSERT INTO crews(site_id,name) VALUES (s,'Runtime crew') RETURNING crew_id INTO crew;
    INSERT INTO maintenance_types(code,name) VALUES (gen_random_uuid()::text,'Runtime type') RETURNING maintenance_type_id INTO mt;
    INSERT INTO regulation_documents(site_id,title) VALUES (s,'Runtime regulation') RETURNING regulation_document_id INTO doc;
    INSERT INTO regulation_editions(site_id,regulation_document_id,edition_code,effective_from) VALUES (s,doc,'runtime','2026-01-01') RETURNING regulation_edition_id INTO ed;
    INSERT INTO operation_templates(site_id,system_id,code,title,maintenance_type_id) VALUES (s,sys,'runtime','Runtime operation',mt) RETURNING operation_template_id INTO op;
    INSERT INTO maintenance_rules(site_id,system_id,operation_template_id,regulation_edition_id,period_unit,scheduling_mode,required_people,norm_hours,active_from,source_text,source_ref)
        VALUES (s,sys,op,ed,'day','fixed_interval',1,1,'2026-01-01','daily','runtime contract') RETURNING maintenance_rule_id INTO rule;
    INSERT INTO schedule_plans(site_id,period_year,period_month,created_by) VALUES (s,2026,11,u) RETURNING schedule_plan_id INTO plan;
    INSERT INTO schedule_entries(site_id,system_id,schedule_plan_id,maintenance_rule_id,planned_date,regulatory_deadline_on,regulatory_deadline_at)
        VALUES (s,sys,plan,rule,'2026-11-01','2026-11-01','2026-11-01 23:59+05') RETURNING schedule_entry_id INTO entry;
    INSERT INTO work_orders(site_id,system_id,maintenance_rule_id,schedule_entry_id,required_people_snapshot,norm_hours_snapshot,planned_start_at,planned_end_at)
        VALUES (s,sys,rule,entry,1,1,'2026-11-01 08:00+05','2026-11-01 09:00+05') RETURNING work_order_id INTO wo;
    INSERT INTO work_reports(site_id,work_order_id,submitted_by) VALUES (s,wo,u) RETURNING work_report_id INTO report;
    INSERT INTO work_assignments(site_id,work_order_id,user_id,assigned_by,start_at,end_at,qualification_snapshot)
        VALUES (s,wo,u,u,'2026-11-01 08:00+05','2026-11-01 09:00+05','[]') RETURNING work_assignment_id INTO assignment;
    INSERT INTO planning_runs(site_id,idempotency_key,request_sha256,period_year,period_month,created_by,response_snapshot)
        VALUES (s,key,repeat('a',64),2026,11,u,'{}') RETURNING planning_run_id INTO run;
    INSERT INTO employee_shift_rules(site_id,user_id,label,calendar_pattern,valid_from,starts_local,ends_local)
        VALUES (s,u,'Day shift','{}','2026-01-01','08:00','16:00') RETURNING shift_rule_id INTO shift;
    INSERT INTO site_join_codes(site_id,code) VALUES (s,key::text);
    INSERT INTO employment_applications(site_id,user_id) VALUES (s,u);

    FOR scenario IN SELECT * FROM (VALUES
        ('zero equipment revision',format('UPDATE equipment SET revision=0 WHERE equipment_id=%L',eq),'23514'),
        ('zero order revision',format('UPDATE work_orders SET revision=0 WHERE work_order_id=%L',wo),'23514'),
        ('reversed order interval',format('UPDATE work_orders SET planned_end_at=planned_start_at WHERE work_order_id=%L',wo),'23514'),
        ('non-array checklist snapshot',format('UPDATE work_reports SET checklist_snapshot=%L WHERE work_report_id=%L','{}',report),'23514'),
        ('partial assignment interval',format('UPDATE work_assignments SET end_at=NULL WHERE work_assignment_id=%L',assignment),'23514'),
        ('reversed assignment interval',format('UPDATE work_assignments SET end_at=start_at WHERE work_assignment_id=%L',assignment),'23514'),
        ('non-array qualification snapshot',format('UPDATE work_assignments SET qualification_snapshot=%L WHERE work_assignment_id=%L','{}',assignment),'23514'),
        ('duplicate active worker',format('INSERT INTO work_assignments(site_id,work_order_id,user_id,assigned_by) VALUES (%L,%L,%L,%L)',s,wo,u,u),'23505'),
        ('duplicate planning key',format('INSERT INTO planning_runs(site_id,idempotency_key,request_sha256,period_year,period_month,created_by,response_snapshot) SELECT site_id,idempotency_key,request_sha256,period_year,period_month,created_by,response_snapshot FROM planning_runs WHERE planning_run_id=%L',run),'23505'),
        ('invalid planning year',format('UPDATE planning_runs SET period_year=1999 WHERE planning_run_id=%L',run),'23514'),
        ('invalid planning month',format('UPDATE planning_runs SET period_month=13 WHERE planning_run_id=%L',run),'23514'),
        ('non-object planning response',format('UPDATE planning_runs SET response_snapshot=%L WHERE planning_run_id=%L','[]',run),'23514'),
        ('cross-site plan creator',format('UPDATE planning_runs SET created_by=%L WHERE planning_run_id=%L',outsider,run),'23503'),
        ('reversed employment dates',format('UPDATE site_memberships SET employed_from=%L,employed_until=%L WHERE site_id=%L AND user_id=%L','2026-12-01','2026-01-01',s,u),'23514'),
        ('zero membership revision',format('UPDATE site_memberships SET revision=0 WHERE site_id=%L AND user_id=%L',s,u),'23514'),
        ('zero crew revision',format('UPDATE crews SET revision=0 WHERE crew_id=%L',crew),'23514'),
        ('empty shift label',format('UPDATE employee_shift_rules SET label=%L WHERE shift_rule_id=%L',' ',shift),'23514'),
        ('non-object shift calendar',format('UPDATE employee_shift_rules SET calendar_pattern=%L WHERE shift_rule_id=%L','[]',shift),'23514'),
        ('reversed shift validity',format('UPDATE employee_shift_rules SET valid_until=%L WHERE shift_rule_id=%L','2025-12-31',shift),'23514'),
        ('unsupported 24:00 clock',format('UPDATE employee_shift_rules SET ends_local=%L WHERE shift_rule_id=%L','24:00',shift),'23514'),
        ('invalid shift status',format('UPDATE employee_shift_rules SET status=%L WHERE shift_rule_id=%L','broken',shift),'23514'),
        ('cross-site shift worker',format('UPDATE employee_shift_rules SET user_id=%L WHERE shift_rule_id=%L',outsider,shift),'23503'),
        ('duplicate join code',format('INSERT INTO site_join_codes(site_id,code) VALUES (%L,%L)',other_site,key::text),'23505'),
        ('invalid application status',format('UPDATE employment_applications SET status=%L WHERE site_id=%L','broken',s),'23514'),
        ('cross-site application reviewer',format('UPDATE employment_applications SET decided_by=%L WHERE site_id=%L',outsider,s),'23503'),
        ('session for missing user',format('INSERT INTO fixrate_sessions(token_hash,csrf_hash,user_id,site_id,expires_at) VALUES (%L,%L,%L,%L,now())',repeat('a',64),repeat('b',64),gen_random_uuid(),s),'23503')
    ) cases(label,statement,expected) LOOP
        PERFORM pg_temp.expect_sqlstate(scenario.label,scenario.statement,scenario.expected);
    END LOOP;
    UPDATE employee_shift_rules SET ends_local=starts_local WHERE shift_rule_id=shift;
    IF NOT (SELECT starts_local=ends_local FROM employee_shift_rules WHERE shift_rule_id=shift)
        THEN RAISE EXCEPTION 'Full-day shift was not preserved'; END IF;
    -- Reassignment creates a new row; it must never delete the previous assignment.
    UPDATE work_assignments SET status='cancelled',released_at=now() WHERE work_assignment_id=assignment;
    INSERT INTO work_assignments(site_id,work_order_id,user_id,assigned_by) VALUES (s,wo,u,u);
    IF (SELECT count(*) FROM work_assignments WHERE work_order_id=wo)<>2 THEN RAISE EXCEPTION 'Assignment history was lost'; END IF;
    IF (SELECT revision FROM work_orders WHERE work_order_id=wo)<>1 THEN RAISE EXCEPTION 'Failed negative updates changed the order'; END IF;
END $$;
ROLLBACK;
\echo 'ALL RUNTIME SCHEMA CHECKS PASSED'
