CREATE TABLE technical_instruction_documents (
    site_id UUID NOT NULL REFERENCES sites(site_id) ON DELETE RESTRICT,
    document_id UUID NOT NULL,
    PRIMARY KEY (site_id, document_id)
);

CREATE TABLE technical_instruction_revisions (
    site_id UUID NOT NULL,
    document_id UUID NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    request_id UUID NOT NULL,
    request_hash CHAR(64) NOT NULL,
    title TEXT NOT NULL CHECK (length(trim(title)) BETWEEN 1 AND 240),
    description TEXT NOT NULL DEFAULT '',
    document_type TEXT NOT NULL CHECK (document_type IN ('procedure','manual','regulation','passport','other')),
    equipment_id UUID,
    model TEXT,
    manufacturer TEXT,
    edition_label TEXT,
    effective_from DATE,
    source_ref TEXT,
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','approved','archived')),
    parts JSONB NOT NULL CHECK (jsonb_typeof(parts) = 'array'),
    warnings JSONB NOT NULL CHECK (jsonb_typeof(warnings) = 'array'),
    extraction_error TEXT,
    original_name TEXT,
    original_sha256 CHAR(64),
    original_content BYTEA CHECK (octet_length(original_content) BETWEEN 1 AND 5242880),
    original_revision INTEGER,
    created_by UUID NOT NULL REFERENCES users(user_id) ON DELETE RESTRICT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    approved_by UUID REFERENCES users(user_id) ON DELETE RESTRICT,
    approved_at TIMESTAMPTZ,
    PRIMARY KEY (site_id, document_id, revision),
    UNIQUE (site_id, document_id, request_id),
    FOREIGN KEY (site_id, document_id) REFERENCES technical_instruction_documents ON DELETE RESTRICT,
    FOREIGN KEY (site_id, equipment_id) REFERENCES equipment(site_id,equipment_id) ON DELETE RESTRICT,
    FOREIGN KEY (site_id, document_id, original_revision) REFERENCES technical_instruction_revisions ON DELETE RESTRICT,
    CHECK ((original_content IS NULL) = (original_name IS NULL)),
    CHECK ((original_content IS NULL) = (original_sha256 IS NULL)),
    CHECK (original_revision IS NULL OR (original_revision < revision AND original_content IS NULL)),
    CHECK ((approved_at IS NULL) = (approved_by IS NULL)),
    CHECK (status <> 'approved' OR (approved_at IS NOT NULL AND effective_from IS NOT NULL
           AND jsonb_array_length(parts) > 0 AND extraction_error IS NULL))
);

CREATE TABLE technical_instruction_operations (
    site_id UUID NOT NULL,
    document_id UUID NOT NULL,
    revision INTEGER NOT NULL,
    operation_id UUID NOT NULL,
    PRIMARY KEY (site_id, document_id, revision, operation_id),
    FOREIGN KEY (site_id, document_id, revision) REFERENCES technical_instruction_revisions ON DELETE RESTRICT,
    FOREIGN KEY (site_id, operation_id) REFERENCES operation_templates(site_id,operation_template_id) ON DELETE RESTRICT
);

CREATE INDEX technical_instructions_by_operation
    ON technical_instruction_operations(site_id, operation_id, document_id, revision);
