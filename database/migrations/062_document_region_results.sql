BEGIN;
CREATE TABLE document_region_results (
    site_id uuid NOT NULL,
    analysis_id uuid NOT NULL,
    payload_sha256 char(64) NOT NULL CHECK (payload_sha256 ~ '^[0-9a-f]{64}$'),
    reply jsonb NOT NULL CHECK (jsonb_typeof(reply)='object'),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (site_id,payload_sha256,analysis_id),
    FOREIGN KEY (site_id,analysis_id) REFERENCES workbook_analysis_runs(site_id,analysis_id) ON DELETE CASCADE
);
COMMIT;
