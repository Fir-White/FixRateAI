BEGIN;
-- Partial indexes keep background/read projections proportional to due work, not history.
CREATE INDEX IF NOT EXISTS work_orders_overdue_candidates
    ON work_orders (site_id, regulatory_deadline_at)
    WHERE status <> ALL (ARRAY['completed'::text, 'cancelled'::text])
      AND overdue_since_at IS NULL;
CREATE INDEX IF NOT EXISTS work_reports_photo_pending
    ON work_reports (site_id, submitted_at)
    WHERE status = 'submitted';
CREATE INDEX IF NOT EXISTS audit_configured_reminder_lookup
    ON audit_events (site_id, (after_snapshot->>'recipient_user_id'), (after_snapshot->>'event_key'))
    WHERE action = 'configured_reminder_sent';
COMMIT;
