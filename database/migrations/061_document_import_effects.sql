BEGIN;
CREATE TABLE document_import_effects (
    site_id uuid NOT NULL,
    analysis_id uuid NOT NULL,
    block_id char(64) NOT NULL,
    equipment_id uuid NOT NULL,
    system_id uuid NOT NULL,
    system_created boolean NOT NULL,
    system_revision integer NOT NULL CHECK (system_revision>0),
    action text NOT NULL CHECK (action IN ('create','fill_serial','support')),
    revision integer NOT NULL CHECK (revision>0),
    before_value jsonb,
    after_value jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(site_id,analysis_id,block_id),
    FOREIGN KEY(site_id,analysis_id,block_id)
        REFERENCES workbook_analysis_blocks(site_id,analysis_id,block_id) ON DELETE RESTRICT,
    FOREIGN KEY(site_id,equipment_id) REFERENCES equipment(site_id,equipment_id),
    FOREIGN KEY(site_id,system_id) REFERENCES engineering_systems(site_id,system_id)
);
CREATE INDEX document_effect_asset ON document_import_effects(site_id,equipment_id,revision);
CREATE INDEX document_registry_verified ON workbook_analysis_blocks(site_id,(node->>'value'))
    WHERE node ? 'verified_row';
CREATE OR REPLACE VIEW document_registry_conflicts AS
    WITH active AS (
        SELECT b.site_id,b.node->>'value' AS asset_code,b.node,
               b.node->'verified_row'->'fields' AS fields
        FROM workbook_analysis_blocks b JOIN workbook_analysis_runs r USING(site_id,analysis_id)
        WHERE (b.node ? 'verified_row' OR b.node ? 'registry_conflict')
          AND r.state IN ('partial','completed') AND NOT (r.manifest ? 'undone')
          AND NOT EXISTS (SELECT 1 FROM source_workbook_versions newer WHERE newer.site_id=r.site_id
              AND newer.book_id=r.book_id AND newer.version>r.version)
    )
    SELECT site_id,asset_code FROM active GROUP BY site_id,asset_code
    HAVING bool_or(node ? 'registry_conflict')
        OR count(DISTINCT fields->'system_code'->>'text')>1
        OR count(DISTINCT fields->'system_name'->>'text')>1
        OR count(DISTINCT fields->'name'->>'text')>1
        OR count(DISTINCT fields->'serial_number'->>'text')>1;
COMMIT;
