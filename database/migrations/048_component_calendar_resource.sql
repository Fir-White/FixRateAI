-- Additive only: old policies, meter readings, photographs and rows remain unchanged.
BEGIN;
ALTER TABLE equipment_components ADD COLUMN calendar_resource JSONB;
ALTER TABLE equipment_components ADD CONSTRAINT component_calendar_resource_valid CHECK (
    (calendar_resource IS NULL OR (
        resource_limit IS NULL AND resource_basis IS NOT NULL AND length(trim(resource_basis)) > 0
        AND jsonb_typeof(calendar_resource) = 'object'
        AND calendar_resource ?& ARRAY['format_version','unit','count','anchor_on','month_end_rule']
        AND calendar_resource - ARRAY['format_version','unit','count','anchor_on','month_end_rule'] = '{}'::jsonb
        AND jsonb_typeof(calendar_resource->'format_version') = 'number'
        AND calendar_resource->>'format_version' = '1'
        AND calendar_resource->>'unit' IN ('month','year')
        AND calendar_resource->>'month_end_rule' IN ('clip','same_day')
        AND CASE WHEN jsonb_typeof(calendar_resource->'count') = 'number'
            THEN calendar_resource->>'count' ~ '^[1-9][0-9]*$'
            ELSE false END
        AND CASE WHEN calendar_resource->'anchor_on' = 'null'::jsonb THEN true
            WHEN jsonb_typeof(calendar_resource->'anchor_on') = 'string'
                AND calendar_resource->>'anchor_on' ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
            THEN (calendar_resource->>'anchor_on')::date::text = calendar_resource->>'anchor_on'
            ELSE false END
    )) IS TRUE
);

CREATE TABLE component_resource_commands (
    site_id UUID NOT NULL,
    actor_user_id UUID NOT NULL REFERENCES users(user_id),
    component_id UUID NOT NULL,
    idempotency_key UUID NOT NULL,
    request_sha256 TEXT NOT NULL CHECK (request_sha256 ~ '^[a-f0-9]{64}$'),
    response_snapshot JSONB NOT NULL CHECK (jsonb_typeof(response_snapshot) = 'object'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY(site_id,actor_user_id,component_id,idempotency_key),
    FOREIGN KEY(site_id,component_id) REFERENCES equipment_components(site_id,component_id) ON DELETE CASCADE
);
COMMIT;
