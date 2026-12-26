BEGIN;
CREATE TABLE document_batch_members (
    site_id uuid NOT NULL,
    batch_id uuid NOT NULL,
    analysis_id uuid NOT NULL,
    PRIMARY KEY (site_id,batch_id,analysis_id),
    FOREIGN KEY (site_id,analysis_id)
        REFERENCES workbook_analysis_runs(site_id,analysis_id) ON DELETE CASCADE
);
CREATE INDEX document_batch_analysis ON document_batch_members(site_id,analysis_id);
CREATE INDEX document_material_lookup ON workbook_analysis_blocks(site_id,(node->'material'->>'key'))
    WHERE node ? 'material';
CREATE INDEX document_registry_conflict_lookup ON workbook_analysis_blocks(site_id,(node->>'value'))
    WHERE node ? 'registry_conflict';
CREATE VIEW document_registry_conflicts AS
    SELECT DISTINCT b.site_id,b.node->>'value' AS asset_code
    FROM workbook_analysis_blocks b JOIN workbook_analysis_runs r USING(site_id,analysis_id)
    WHERE b.node ? 'registry_conflict' AND r.state IN ('partial','completed')
      AND NOT EXISTS (SELECT 1 FROM source_workbook_versions newer WHERE newer.site_id=r.site_id
          AND newer.book_id=r.book_id AND newer.version>r.version);
COMMIT;
