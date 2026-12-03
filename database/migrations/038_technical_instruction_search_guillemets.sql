CREATE FUNCTION technical_instruction_search_text(value TEXT) RETURNS TEXT
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE
AS $$
    SELECT translate(lower(value COLLATE pg_catalog.pg_unicode_fast), '«»', '  ');
$$;

WITH refreshed AS (
    SELECT i.site_id,i.document_id,i.revision,i.part_index,
           to_tsvector('russian',technical_instruction_search_text(source.value)) AS search_vector
    FROM technical_instruction_search i
    JOIN technical_instruction_revisions r USING (site_id,document_id,revision)
    CROSS JOIN LATERAL (SELECT r.parts -> (i.part_index - 1) AS part) p
    CROSS JOIN LATERAL (SELECT concat_ws(' ',r.title,p.part->>'section',p.part->>'text') AS value) source
    WHERE source.value LIKE ANY (ARRAY['%«%', '%»%'])
)
UPDATE technical_instruction_search i
SET search_vector=refreshed.search_vector
FROM refreshed
WHERE (i.site_id,i.document_id,i.revision,i.part_index) =
      (refreshed.site_id,refreshed.document_id,refreshed.revision,refreshed.part_index)
  AND i.search_vector<>refreshed.search_vector;
