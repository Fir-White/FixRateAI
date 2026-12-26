BEGIN;
CREATE TABLE document_clarifications (
    decision_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    site_id uuid NOT NULL,
    analysis_id uuid NOT NULL,
    clarification_id text NOT NULL CHECK (length(clarification_id) BETWEEN 1 AND 256),
    scope_key text NOT NULL DEFAULT 'all' CHECK (length(scope_key) BETWEEN 1 AND 128),
    kind text NOT NULL CHECK (length(kind) BETWEEN 1 AND 64),
    status text NOT NULL CHECK (status IN ('confirmed', 'deferred')),
    option text,
    payload jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(payload) = 'object'),
    sheet text,
    actor_id uuid NOT NULL REFERENCES users(user_id),
    revision integer NOT NULL DEFAULT 1 CHECK (revision > 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (site_id, analysis_id, clarification_id, scope_key),
    FOREIGN KEY (site_id, analysis_id)
        REFERENCES workbook_analysis_runs(site_id, analysis_id) ON DELETE CASCADE
);
CREATE INDEX document_clarifications_lookup
    ON document_clarifications(site_id, analysis_id);
CREATE TABLE document_clarification_events (
    event_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    site_id uuid NOT NULL,
    analysis_id uuid NOT NULL,
    clarification_id text NOT NULL,
    scope_key text NOT NULL,
    revision integer NOT NULL CHECK (revision > 0),
    action text NOT NULL CHECK (action IN ('confirm', 'defer', 'reset')),
    option text,
    payload jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(payload) = 'object'),
    actor_id uuid NOT NULL REFERENCES users(user_id),
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (site_id, analysis_id)
        REFERENCES workbook_analysis_runs(site_id, analysis_id) ON DELETE CASCADE
);
CREATE INDEX document_clarification_events_lookup
    ON document_clarification_events(site_id, analysis_id, clarification_id, created_at);
CREATE TABLE site_clarification_rules (
    rule_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    site_id uuid NOT NULL,
    analysis_id uuid NOT NULL,
    profile_signature text NOT NULL DEFAULT '',
    kind text NOT NULL CHECK (length(kind) BETWEEN 1 AND 64),
    match_hash char(64) NOT NULL CHECK (match_hash ~ '^[0-9a-f]{64}$'),
    match jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(match) = 'object'),
    answer jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(answer) = 'object'),
    active boolean NOT NULL DEFAULT true,
    created_by uuid NOT NULL REFERENCES users(user_id),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (site_id, profile_signature, kind, match_hash),
    FOREIGN KEY (site_id, analysis_id)
        REFERENCES workbook_analysis_runs(site_id, analysis_id) ON DELETE CASCADE
);
CREATE INDEX site_clarification_rules_lookup
    ON site_clarification_rules(site_id, profile_signature, active);
COMMIT;
