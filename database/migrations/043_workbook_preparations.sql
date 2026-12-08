BEGIN;

CREATE TABLE source_workbook_preparations (
    site_id UUID NOT NULL,
    book_id UUID NOT NULL,
    version INTEGER NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    settings JSONB NOT NULL CHECK (jsonb_typeof(settings) = 'object'),
    updated_by UUID NOT NULL REFERENCES users(user_id),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (site_id, book_id, version),
    FOREIGN KEY (site_id, book_id, version)
        REFERENCES source_workbook_versions (site_id, book_id, version) ON DELETE CASCADE
);

COMMIT;
