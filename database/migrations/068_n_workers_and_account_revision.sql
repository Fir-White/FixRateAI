BEGIN;
-- School planning supports any number of active employees, not only three slots.
ALTER TABLE training_site_workers DROP CONSTRAINT IF EXISTS training_site_workers_slot_check;
ALTER TABLE training_site_workers ADD CONSTRAINT training_site_workers_slot_check CHECK (slot >= 1);
-- Optimistic concurrency for account-level edits and password resets.
ALTER TABLE users ADD COLUMN IF NOT EXISTS revision INTEGER NOT NULL DEFAULT 1 CHECK (revision > 0);
COMMIT;
