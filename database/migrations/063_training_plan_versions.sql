BEGIN;
CREATE TABLE training_plan_versions (
    site_id uuid NOT NULL,
    analysis_id uuid NOT NULL,
    revision integer NOT NULL CHECK (revision>0),
    actor_id uuid NOT NULL REFERENCES users(user_id),
    request_id uuid NOT NULL,
    intent jsonb NOT NULL,
    snapshot jsonb NOT NULL CHECK (snapshot->>'state' IN ('draft','approved','released')),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(site_id,analysis_id,revision),
    UNIQUE(site_id,actor_id,request_id),
    FOREIGN KEY(site_id,analysis_id) REFERENCES workbook_analysis_runs(site_id,analysis_id)
);
COMMIT;
