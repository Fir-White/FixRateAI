BEGIN;
ALTER TABLE planning_workspaces
    ADD COLUMN selected_draft_id UUID,
    ADD COLUMN selected_revision INTEGER,
    ADD COLUMN selected_for_revision INTEGER,
    ADD COLUMN selected_scope_sha256 CHAR(64),
    ADD CONSTRAINT planning_workspace_selected_plan_complete CHECK (
        (selected_draft_id IS NULL AND selected_revision IS NULL
         AND selected_for_revision IS NULL AND selected_scope_sha256 IS NULL)
        OR
        (selected_draft_id IS NOT NULL AND selected_revision IS NOT NULL AND selected_revision>0
         AND selected_for_revision IS NOT NULL AND selected_for_revision>0
         AND selected_scope_sha256 IS NOT NULL AND selected_scope_sha256 ~ '^[a-f0-9]{64}$')),
    ADD CONSTRAINT planning_workspace_selected_plan_site_fk
        FOREIGN KEY(site_id,selected_draft_id,selected_revision)
        REFERENCES planning_draft_versions(site_id,draft_id,revision);
COMMIT;
