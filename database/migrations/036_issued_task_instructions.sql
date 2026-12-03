CREATE FUNCTION applicable_technical_instructions(
    p_site uuid, p_operation uuid, p_equipment uuid[], p_day date
) RETURNS TABLE (
    document_id uuid, revision integer, title text, edition_label text, effective_from date, equipment_id uuid
) LANGUAGE sql STABLE AS $$
    WITH current_revision AS (
        SELECT DISTINCT ON (r.document_id) r.document_id,r.revision,r.title,r.edition_label,
            r.effective_from,r.equipment_id,r.model,r.manufacturer,r.status
        FROM technical_instruction_revisions r
        WHERE r.site_id=p_site AND r.approved_at IS NOT NULL AND r.effective_from<=p_day
            AND EXISTS (SELECT 1 FROM technical_instruction_operations prior
                        WHERE prior.site_id=p_site AND prior.operation_id=p_operation AND prior.document_id=r.document_id)
        ORDER BY r.document_id,r.revision DESC
    )
    SELECT r.document_id,r.revision,r.title,r.edition_label,r.effective_from,r.equipment_id
    FROM current_revision r JOIN technical_instruction_operations link
        ON link.site_id=p_site AND link.operation_id=p_operation
           AND link.document_id=r.document_id AND link.revision=r.revision
    WHERE r.status='approved' AND (
        (r.equipment_id IS NULL AND r.model IS NULL AND r.manufacturer IS NULL)
        OR EXISTS (
            SELECT 1 FROM equipment e WHERE e.site_id=p_site AND e.equipment_id=ANY(p_equipment) AND (
                r.equipment_id=e.equipment_id OR (
                    r.equipment_id IS NULL
                    AND (r.model IS NULL OR lower(trim(e.properties->>'model'))=lower(r.model))
                    AND (r.manufacturer IS NULL OR lower(trim(e.properties->>'manufacturer'))=lower(r.manufacturer))
                )
            )
        )
    )
$$;

-- Scope by task IDs on publication; on upgrade pin the last currently visible
-- set without guessing which version a legacy executor had seen in the past.
CREATE FUNCTION pin_issued_instruction_snapshots(p_site uuid, p_tasks uuid[])
RETURNS integer LANGUAGE sql VOLATILE AS $$
    WITH snapshots AS (
        SELECT o.work_order_id, coalesce((
            SELECT jsonb_agg(to_jsonb(i) ORDER BY i.title,i.document_id)
            FROM applicable_technical_instructions(o.site_id,r.operation_template_id,
                ARRAY(SELECT link.equipment_id FROM work_order_equipment link
                      WHERE link.site_id=o.site_id AND link.work_order_id=o.work_order_id),
                CAST(statement_timestamp() AT TIME ZONE s.timezone AS date)) i
        ),'[]'::jsonb) AS instructions
        FROM work_orders o JOIN sites s USING(site_id)
        LEFT JOIN maintenance_rules r USING(site_id,maintenance_rule_id)
        WHERE (p_site IS NULL OR o.site_id=p_site)
            AND (p_tasks IS NULL OR o.work_order_id=ANY(p_tasks))
            AND o.status='assigned' AND o.started_at IS NULL AND NOT o.operation_snapshot ? 'instruction_revisions'
            AND NOT EXISTS (SELECT 1 FROM work_reports p WHERE p.site_id=o.site_id AND p.work_order_id=o.work_order_id)
    ), pinned AS (
        UPDATE work_orders o
        SET operation_snapshot=jsonb_set(o.operation_snapshot,'{instruction_revisions}',s.instructions)
        FROM snapshots s WHERE o.work_order_id=s.work_order_id
        RETURNING jsonb_array_length(s.instructions) AS item_count
    )
    SELECT coalesce(max(item_count),0) FROM pinned
$$;

SELECT pin_issued_instruction_snapshots(NULL,NULL);
