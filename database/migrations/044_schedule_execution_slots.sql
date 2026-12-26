BEGIN;

-- Existing recurrence, calendar and manual writers still own slot 1.
ALTER TABLE schedule_entries
    ADD COLUMN execution_slot SMALLINT NOT NULL DEFAULT 1
        CHECK (execution_slot BETWEEN 1 AND 64);

CREATE UNIQUE INDEX schedule_entries_binding_source_slot
    ON schedule_entries(site_id, binding_id, source_date, execution_slot)
    WHERE binding_id IS NOT NULL AND source_date IS NOT NULL;

DROP INDEX schedule_entries_binding_source_date;

COMMIT;
