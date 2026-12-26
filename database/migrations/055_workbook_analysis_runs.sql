BEGIN;
ALTER TABLE source_workbook_versions ADD CONSTRAINT workbook_version_content_key
    UNIQUE (site_id, book_id, version, sha256);

CREATE TABLE workbook_analysis_runs (
    analysis_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    site_id uuid NOT NULL,
    book_id uuid NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    source_sha256 char(64) NOT NULL,
    requested_by uuid NOT NULL REFERENCES users(user_id),
    input_digest char(64) NOT NULL CHECK (input_digest ~ '^[0-9a-f]{64}$'),
    state text NOT NULL DEFAULT 'queued'
        CHECK (state IN ('queued','running','completed','partial','failed','cancelled')),
    revision integer NOT NULL DEFAULT 1 CHECK (revision > 0),
    attempt integer NOT NULL DEFAULT 0 CHECK (attempt >= 0),
    claim_token uuid,
    lease_until timestamptz,
    manifest jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(manifest)='object'),
    error_code text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (site_id, book_id, version, source_sha256)
        REFERENCES source_workbook_versions(site_id, book_id, version, sha256),
    CHECK ((state='running') = (claim_token IS NOT NULL)),
    CHECK ((state='running') = (lease_until IS NOT NULL))
);
CREATE UNIQUE INDEX workbook_analysis_active ON workbook_analysis_runs
    (site_id, book_id, version, input_digest) WHERE state IN ('queued','running');
CREATE INDEX workbook_analysis_queue ON workbook_analysis_runs (state, lease_until, created_at, analysis_id)
    WHERE state IN ('queued','running');
COMMIT;
