BEGIN;

ALTER TABLE source_workbook_versions ADD COLUMN sheet_count INTEGER CHECK (sheet_count > 0);

COMMIT;
