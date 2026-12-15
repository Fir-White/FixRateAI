BEGIN;
-- Only new, unclassified imports are isolated. Running analysis on a shared
-- version does not change the visibility of the existing workbook.
ALTER TABLE source_workbooks ADD COLUMN analysis_only boolean NOT NULL DEFAULT false;
CREATE VIEW shared_source_workbooks AS
    SELECT * FROM source_workbooks WHERE NOT analysis_only;
CREATE VIEW shared_source_workbook_versions AS
    SELECT w.* FROM source_workbook_versions w
    JOIN shared_source_workbooks b USING (site_id,book_id);
COMMIT;
