CREATE TABLE technical_instruction_search (
    site_id UUID NOT NULL,
    document_id UUID NOT NULL,
    revision INTEGER NOT NULL,
    part_index INTEGER NOT NULL CHECK (part_index > 0),
    search_vector TSVECTOR NOT NULL,
    PRIMARY KEY (site_id, document_id, revision, part_index),
    FOREIGN KEY (site_id, document_id, revision)
        REFERENCES technical_instruction_revisions ON DELETE CASCADE
);

CREATE INDEX technical_instruction_search_words ON technical_instruction_search USING GIN (search_vector);

INSERT INTO source_revision_events
    (site_id, scope, source_revision, entity_type, entity_id, change_type, payload)
SELECT site_id, 'instruction', revision, 'technical_instruction', document_id, 'source_revision',
       jsonb_build_object('actor_user_id', approved_by, 'revision', revision)
FROM technical_instruction_revisions
WHERE status = 'approved'
ON CONFLICT (site_id, scope, source_revision, entity_type, entity_id) DO NOTHING;
