-- Informational manual demand. No plan, norm, inventory or order backfill.
BEGIN;
CREATE TABLE procurement_sheets (
    sheet_id UUID PRIMARY KEY,
    site_id UUID NOT NULL REFERENCES sites(site_id),
    draft_id UUID NOT NULL,
    plan_revision INTEGER NOT NULL CHECK (plan_revision>0),
    revision INTEGER NOT NULL CHECK (revision>0),
    created_by UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(site_id,sheet_id),
    UNIQUE(site_id,draft_id,plan_revision),
    FOREIGN KEY(site_id,draft_id,plan_revision) REFERENCES planning_draft_versions(site_id,draft_id,revision),
    FOREIGN KEY(site_id,created_by) REFERENCES site_memberships(site_id,user_id)
);

CREATE TABLE procurement_line_versions (
    line_version_id UUID PRIMARY KEY,
    site_id UUID NOT NULL,
    sheet_id UUID NOT NULL,
    sheet_revision INTEGER NOT NULL CHECK (sheet_revision>0),
    source_key TEXT NOT NULL CHECK (source_key ~ '^[a-f0-9]{64}$'),
    line_revision INTEGER NOT NULL CHECK (line_revision>0),
    source JSONB NOT NULL CHECK (jsonb_typeof(source)='object'),
    source_snapshot JSONB NOT NULL CHECK (jsonb_typeof(source_snapshot)='object'),
    equipment_id UUID NOT NULL,
    item_code TEXT NOT NULL CHECK (length(trim(item_code)) BETWEEN 1 AND 128),
    modification TEXT NOT NULL CHECK (length(modification)<=128),
    unit TEXT NOT NULL CHECK (length(trim(unit)) BETWEEN 1 AND 32),
    name TEXT NOT NULL CHECK (length(trim(name)) BETWEEN 1 AND 256),
    quantity NUMERIC(15,3) NOT NULL CHECK (quantity>0 AND quantity<1000000000000),
    quantity_basis TEXT NOT NULL CHECK (length(trim(quantity_basis)) BETWEEN 1 AND 2000),
    needed_on DATE,
    unit_price NUMERIC(15,2) CHECK (unit_price>=0 AND unit_price<10000000000000),
    price_basis TEXT,
    price_on DATE,
    lead_time_months INTEGER CHECK (lead_time_months BETWEEN 0 AND 1200),
    purchase_day SMALLINT CHECK (purchase_day BETWEEN 1 AND 31),
    purchase_month_end_rule TEXT CHECK (purchase_month_end_rule IN ('clip','same_day')),
    active BOOLEAN NOT NULL,
    recorded_by UUID NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK ((unit_price IS NULL AND price_basis IS NULL AND price_on IS NULL) OR
        (unit_price IS NOT NULL AND price_basis IS NOT NULL AND length(trim(price_basis)) BETWEEN 1 AND 2000 AND price_on IS NOT NULL)),
    CHECK ((purchase_day IS NULL) = (purchase_month_end_rule IS NULL)),
    UNIQUE(site_id,sheet_id,source_key,line_revision),
    UNIQUE(site_id,sheet_id,sheet_revision),
    FOREIGN KEY(site_id,sheet_id) REFERENCES procurement_sheets(site_id,sheet_id),
    FOREIGN KEY(site_id,equipment_id) REFERENCES equipment(site_id,equipment_id),
    FOREIGN KEY(site_id,recorded_by) REFERENCES site_memberships(site_id,user_id)
);

CREATE TABLE procurement_command_receipts (
    site_id UUID NOT NULL,
    actor_user_id UUID NOT NULL,
    sheet_id UUID NOT NULL,
    idempotency_key UUID NOT NULL,
    request_sha256 TEXT NOT NULL CHECK (request_sha256 ~ '^[a-f0-9]{64}$'),
    response_snapshot JSONB NOT NULL CHECK (jsonb_typeof(response_snapshot)='object'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY(site_id,actor_user_id,sheet_id,idempotency_key),
    FOREIGN KEY(site_id,sheet_id) REFERENCES procurement_sheets(site_id,sheet_id),
    FOREIGN KEY(site_id,actor_user_id) REFERENCES site_memberships(site_id,user_id)
);
COMMIT;
