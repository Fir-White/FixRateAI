BEGIN;

CREATE TABLE source_workbook_row_links (
    site_id UUID NOT NULL,
    book_id UUID NOT NULL,
    version INTEGER NOT NULL,
    sheet TEXT NOT NULL CHECK (length(sheet) BETWEEN 1 AND 255),
    source_row INTEGER NOT NULL CHECK (source_row BETWEEN 1 AND 1048576),
    header_row INTEGER NOT NULL CHECK (header_row BETWEEN 1 AND source_row - 1),
    address TEXT NOT NULL CHECK (address ~ '^[A-Z]{1,3}[1-9][0-9]{0,6}$'),
    revision INTEGER NOT NULL CHECK (revision > 0),
    supersedes_revision INTEGER CHECK (supersedes_revision < revision),
    source_sha256 CHAR(64) NOT NULL CHECK (source_sha256 ~ '^[0-9a-f]{64}$'),
    provenance JSONB NOT NULL CHECK (jsonb_typeof(provenance) = 'object'),
    binding_id UUID NOT NULL,
    binding_revision INTEGER NOT NULL CHECK (binding_revision > 0),
    equipment_id UUID NOT NULL,
    operation_template_id UUID NOT NULL,
    maintenance_rule_id UUID NOT NULL,
    regulation_edition_id UUID NOT NULL,
    rule_version INTEGER NOT NULL CHECK (rule_version > 0),
    edition_code TEXT NOT NULL,
    checked_on DATE NOT NULL,
    reason TEXT NOT NULL CHECK (length(btrim(reason)) BETWEEN 1 AND 1000),
    author_id UUID NOT NULL REFERENCES users(user_id),
    confirmed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (site_id, book_id, version, sheet, source_row, revision),
    FOREIGN KEY (site_id, book_id, version)
        REFERENCES source_workbook_preparations (site_id, book_id, version) ON DELETE CASCADE,
    FOREIGN KEY (site_id, book_id, version, sheet, source_row, supersedes_revision)
        REFERENCES source_workbook_row_links (site_id, book_id, version, sheet, source_row, revision),
    UNIQUE (site_id, book_id, version, sheet, source_row, supersedes_revision)
);

CREATE UNIQUE INDEX source_workbook_row_links_root
    ON source_workbook_row_links (site_id, book_id, version, sheet, source_row)
    WHERE supersedes_revision IS NULL;

COMMIT;
