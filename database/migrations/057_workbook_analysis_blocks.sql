BEGIN;
ALTER TABLE workbook_analysis_runs ADD CONSTRAINT workbook_analysis_site_identity
    UNIQUE (site_id, analysis_id);
CREATE TABLE workbook_analysis_blocks (
    site_id uuid NOT NULL,
    analysis_id uuid NOT NULL,
    block_id char(64) NOT NULL CHECK (block_id ~ '^[0-9a-f]{64}$'),
    node jsonb NOT NULL CHECK (jsonb_typeof(node)='object'),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (site_id, analysis_id, block_id),
    FOREIGN KEY (site_id,analysis_id)
        REFERENCES workbook_analysis_runs(site_id,analysis_id) ON DELETE CASCADE
);
COMMIT;
