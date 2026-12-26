BEGIN;
ALTER TABLE site_source_operations
    ADD COLUMN system_id uuid,
    ADD COLUMN operation_template_id uuid,
    ADD COLUMN operation_revision bigint,
    ADD COLUMN system_revision integer,
    ADD CONSTRAINT source_operation_registry_fk
        FOREIGN KEY(site_id,system_id,operation_template_id)
        REFERENCES operation_templates(site_id,system_id,operation_template_id),
    ADD CONSTRAINT complete_source_operation_binding CHECK (
        num_nonnulls(system_id,operation_template_id,operation_revision,system_revision) IN (0,4)
    );
CREATE INDEX source_operation_registry_lookup ON site_source_operations(site_id,operation_template_id)
    WHERE operation_template_id IS NOT NULL;
COMMIT;
