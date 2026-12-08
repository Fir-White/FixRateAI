BEGIN;

ALTER TABLE source_workbooks
    ADD COLUMN schedule_checked_version INTEGER,
    ADD COLUMN schedule_applied_version INTEGER,
    ADD COLUMN schedule_result JSONB CHECK (jsonb_typeof(schedule_result) = 'object');

CREATE TABLE source_workbook_schedule_rows (
    site_id UUID NOT NULL,
    book_id UUID NOT NULL,
    row_key TEXT NOT NULL CHECK (length(row_key) BETWEEN 1 AND 80),
    work_order_id UUID NOT NULL,
    order_revision INTEGER NOT NULL,
    entry_revision INTEGER NOT NULL,
    PRIMARY KEY (site_id, book_id, row_key),
    UNIQUE (site_id, work_order_id),
    FOREIGN KEY (site_id, book_id) REFERENCES source_workbooks(site_id, book_id) ON DELETE CASCADE,
    FOREIGN KEY (site_id, work_order_id) REFERENCES work_orders(site_id, work_order_id)
);

COMMIT;
