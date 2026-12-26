-- Durable preparation only; existing normative and execution records are untouched.
BEGIN;
CREATE TABLE planning_workspaces (
    workspace_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    site_id UUID NOT NULL REFERENCES sites(site_id),
    title TEXT NOT NULL CHECK (length(btrim(title)) BETWEEN 1 AND 256),
    intent TEXT NOT NULL CHECK (intent IN ('calculate','transfer')),
    period_kind TEXT,
    period_year INTEGER,
    period_month INTEGER,
    system_ids UUID[] NOT NULL DEFAULT '{}',
    source_refs JSONB NOT NULL DEFAULT '[]' CHECK (
        jsonb_typeof(source_refs)='array' AND jsonb_array_length(source_refs)<=20),
    revision INTEGER NOT NULL DEFAULT 1 CHECK (revision>0),
    created_by UUID NOT NULL,
    updated_by UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(site_id,workspace_id),
    FOREIGN KEY(site_id,created_by) REFERENCES site_memberships(site_id,user_id),
    FOREIGN KEY(site_id,updated_by) REFERENCES site_memberships(site_id,user_id),
    CHECK (cardinality(system_ids)<=100),
    CHECK (CASE
        WHEN period_kind IS NULL THEN period_year IS NULL AND period_month IS NULL
        WHEN period_kind='month' THEN period_year IS NOT NULL AND period_year BETWEEN 2000 AND 2200
            AND period_month IS NOT NULL AND period_month BETWEEN 1 AND 12
        WHEN period_kind='year' THEN period_year IS NOT NULL AND period_year BETWEEN 2000 AND 2200
            AND period_month IS NULL
        ELSE false
    END)
);
CREATE INDEX planning_workspace_site_updated ON planning_workspaces(site_id,updated_at DESC,workspace_id);

CREATE TABLE planning_workspace_commands (
    command_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    site_id UUID NOT NULL REFERENCES sites(site_id),
    actor_user_id UUID NOT NULL,
    operation TEXT NOT NULL CHECK (operation IN ('create','update')),
    workspace_id UUID NOT NULL,
    request_id UUID NOT NULL,
    request_sha256 TEXT NOT NULL CHECK (request_sha256 ~ '^[a-f0-9]{64}$'),
    response_snapshot JSONB NOT NULL CHECK (jsonb_typeof(response_snapshot)='object'),
    response_status SMALLINT NOT NULL CHECK (response_status IN (200,201)),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(site_id,actor_user_id,operation,request_id),
    FOREIGN KEY(site_id,actor_user_id) REFERENCES site_memberships(site_id,user_id),
    FOREIGN KEY(site_id,workspace_id) REFERENCES planning_workspaces(site_id,workspace_id)
);
COMMIT;
