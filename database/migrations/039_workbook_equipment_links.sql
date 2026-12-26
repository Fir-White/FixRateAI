BEGIN;

ALTER TABLE source_workbooks ADD COLUMN document_type TEXT NOT NULL DEFAULT 'other'
    CHECK (document_type IN ('other','registry','maintenance_schedule','parts'));

CREATE TABLE source_workbook_equipment (
    site_id UUID NOT NULL,
    book_id UUID NOT NULL,
    version INTEGER NOT NULL,
    sheet_name TEXT NOT NULL,
    row_number INTEGER NOT NULL CHECK (row_number BETWEEN 1 AND 1048576),
    equipment_id UUID NOT NULL REFERENCES equipment(equipment_id),
    PRIMARY KEY (site_id, book_id, version, sheet_name, row_number),
    FOREIGN KEY (site_id, book_id, version)
        REFERENCES source_workbook_versions(site_id, book_id, version) ON DELETE CASCADE
);

COMMIT;
