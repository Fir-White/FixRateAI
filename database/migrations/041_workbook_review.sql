BEGIN;

ALTER TABLE source_workbooks DROP CONSTRAINT source_workbooks_document_type_check;
ALTER TABLE source_workbooks ADD CONSTRAINT source_workbooks_document_type_check
    CHECK (document_type IN ('other','registry','maintenance_schedule','parts','procurement_plan'));

ALTER TABLE source_workbook_versions ADD COLUMN schedule_options JSONB NOT NULL DEFAULT '{}'::jsonb
    CHECK (jsonb_typeof(schedule_options) = 'object');

COMMIT;
