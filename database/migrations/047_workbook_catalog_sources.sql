-- Exact server-recorded provenance. Workbook deletion must not erase this history.
BEGIN;
CREATE TABLE workbook_catalog_sources (
    site_id UUID NOT NULL,
    import_id UUID NOT NULL,
    book_id UUID NOT NULL,
    version INTEGER NOT NULL CHECK (version > 0),
    source_sha256 CHAR(64) NOT NULL CHECK (source_sha256 ~ '^[0-9a-f]{64}$'),
    recorded_by UUID NOT NULL REFERENCES users(user_id) ON DELETE RESTRICT,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (site_id, import_id, book_id, version),
    FOREIGN KEY (site_id, import_id)
        REFERENCES regulation_catalog_imports(site_id, import_id) ON DELETE RESTRICT
);
CREATE INDEX workbook_catalog_sources_book_version
    ON workbook_catalog_sources(site_id, book_id, version, import_id);
COMMIT;
