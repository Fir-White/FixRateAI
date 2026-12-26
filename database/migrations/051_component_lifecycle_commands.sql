-- Opt-in exact receipts. Existing instances, policies, readings and photos stay.
BEGIN;
CREATE TABLE component_lifecycle_commands (
    command_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    site_id UUID NOT NULL REFERENCES sites(site_id),
    actor_user_id UUID NOT NULL,
    operation TEXT NOT NULL CHECK (operation IN ('install','replace')),
    equipment_id UUID,
    old_component_id UUID,
    idempotency_key UUID NOT NULL,
    request_sha256 TEXT NOT NULL CHECK (request_sha256 ~ '^[a-f0-9]{64}$'),
    response_snapshot JSONB NOT NULL CHECK (jsonb_typeof(response_snapshot)='object'),
    response_status SMALLINT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK ((operation='install' AND equipment_id IS NOT NULL AND old_component_id IS NULL AND response_status=201)
        OR (operation='replace' AND equipment_id IS NULL AND old_component_id IS NOT NULL AND response_status=200)),
    FOREIGN KEY(site_id,actor_user_id) REFERENCES site_memberships(site_id,user_id),
    FOREIGN KEY(site_id,equipment_id) REFERENCES equipment(site_id,equipment_id),
    FOREIGN KEY(site_id,old_component_id) REFERENCES equipment_components(site_id,component_id)
);
CREATE UNIQUE INDEX component_install_command_once ON component_lifecycle_commands
    (site_id,actor_user_id,equipment_id,idempotency_key) WHERE operation='install';
CREATE UNIQUE INDEX component_replace_command_once ON component_lifecycle_commands
    (site_id,actor_user_id,old_component_id,idempotency_key) WHERE operation='replace';
COMMIT;
