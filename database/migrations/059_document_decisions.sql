BEGIN;
CREATE TABLE document_decisions (
    decision_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    site_id uuid NOT NULL,
    analysis_id uuid NOT NULL,
    block_id char(64) NOT NULL,
    equipment_id uuid NOT NULL,
    equipment_revision integer NOT NULL CHECK (equipment_revision > 0),
    preview_sha256 char(64) NOT NULL CHECK (preview_sha256 ~ '^[0-9a-f]{64}$'),
    reason text NOT NULL CHECK (length(reason) BETWEEN 1 AND 1000),
    confirmed_by uuid NOT NULL REFERENCES users(user_id),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(site_id,analysis_id,block_id),
    FOREIGN KEY(site_id,analysis_id,block_id)
        REFERENCES workbook_analysis_blocks(site_id,analysis_id,block_id) ON DELETE RESTRICT,
    FOREIGN KEY(site_id,equipment_id)
        REFERENCES equipment(site_id,equipment_id)
);
COMMIT;
