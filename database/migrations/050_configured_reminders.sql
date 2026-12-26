-- Opt-in only. No default month/day, recipient, enabled setting or backfill.
BEGIN;
CREATE TABLE procurement_reminder_settings (
    site_id UUID PRIMARY KEY REFERENCES sites(site_id),
    sheet_id UUID,
    recipient_user_id UUID,
    enabled BOOLEAN NOT NULL,
    revision INTEGER NOT NULL CHECK (revision>0),
    updated_by UUID NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (NOT enabled OR (sheet_id IS NOT NULL AND recipient_user_id IS NOT NULL)),
    FOREIGN KEY(site_id,sheet_id) REFERENCES procurement_sheets(site_id,sheet_id),
    FOREIGN KEY(site_id,recipient_user_id) REFERENCES site_memberships(site_id,user_id),
    FOREIGN KEY(site_id,updated_by) REFERENCES site_memberships(site_id,user_id)
);
CREATE TABLE component_reminder_settings (
    site_id UUID NOT NULL,
    component_id UUID NOT NULL,
    recipient_user_id UUID,
    lead_time_months INTEGER CHECK (lead_time_months BETWEEN 0 AND 1200),
    reminder_day SMALLINT CHECK (reminder_day BETWEEN 1 AND 31),
    reminder_month_end_rule TEXT CHECK (reminder_month_end_rule IN ('clip','same_day')),
    enabled BOOLEAN NOT NULL,
    revision INTEGER NOT NULL CHECK (revision>0),
    updated_by UUID NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY(site_id,component_id),
    CHECK ((reminder_day IS NULL) = (reminder_month_end_rule IS NULL)),
    CHECK (NOT enabled OR (recipient_user_id IS NOT NULL AND lead_time_months IS NOT NULL AND reminder_day IS NOT NULL)),
    FOREIGN KEY(site_id,component_id) REFERENCES equipment_components(site_id,component_id),
    FOREIGN KEY(site_id,recipient_user_id) REFERENCES site_memberships(site_id,user_id),
    FOREIGN KEY(site_id,updated_by) REFERENCES site_memberships(site_id,user_id)
);
CREATE TABLE reminder_command_receipts (
    site_id UUID NOT NULL REFERENCES sites(site_id),
    actor_user_id UUID NOT NULL,
    setting_kind TEXT NOT NULL CHECK (setting_kind IN ('procurement','component')),
    target_id UUID NOT NULL,
    idempotency_key UUID NOT NULL,
    request_sha256 TEXT NOT NULL CHECK (request_sha256 ~ '^[a-f0-9]{64}$'),
    response_snapshot JSONB NOT NULL CHECK (jsonb_typeof(response_snapshot)='object'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY(site_id,actor_user_id,setting_kind,target_id,idempotency_key),
    CHECK (setting_kind<>'procurement' OR target_id=site_id),
    FOREIGN KEY(site_id,actor_user_id) REFERENCES site_memberships(site_id,user_id)
);
-- Delivery history survives inbox deletion and settings disable/re-enable.
CREATE UNIQUE INDEX configured_reminder_delivery_once ON audit_events
    (site_id,(after_snapshot->>'delivery_key'))
    WHERE action='configured_reminder_sent';
COMMIT;
