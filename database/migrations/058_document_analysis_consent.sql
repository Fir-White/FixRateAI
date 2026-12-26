BEGIN;
ALTER TABLE workbook_analysis_runs
    ADD COLUMN external_consent boolean NOT NULL DEFAULT false,
    ADD COLUMN consent_at timestamptz,
    ADD CONSTRAINT workbook_analysis_consent_time
        CHECK (external_consent = (consent_at IS NOT NULL));
COMMIT;
