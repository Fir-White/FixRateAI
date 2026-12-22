BEGIN;

-- Annual equipment list used as the input for the procurement plan (issue #9).
-- A plan is unique per site and year; entries keep their own revision so an
-- edit of one position cannot overwrite a concurrent edit of another one.
CREATE TABLE procurement_plans (
    plan_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    site_id UUID NOT NULL,
    year INTEGER NOT NULL CHECK (year BETWEEN 2000 AND 2100),
    created_by UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (site_id, year),
    UNIQUE (site_id, plan_id),
    FOREIGN KEY (site_id) REFERENCES sites(site_id) ON DELETE RESTRICT,
    FOREIGN KEY (site_id, created_by) REFERENCES site_memberships(site_id, user_id) ON DELETE RESTRICT
);

CREATE TABLE procurement_items (
    item_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    site_id UUID NOT NULL,
    plan_id UUID NOT NULL,
    equipment_id UUID,
    name TEXT NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 256),
    quantity NUMERIC(18,3) NOT NULL CHECK (quantity > 0 AND quantity <= 1000000000),
    unit TEXT NOT NULL CHECK (length(btrim(unit)) BETWEEN 1 AND 64),
    note TEXT CHECK (note IS NULL OR length(btrim(note)) <= 2000),
    request_sha256 CHAR(64) NOT NULL,
    idempotency_key UUID NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1 CHECK (revision > 0),
    created_by UUID NOT NULL,
    updated_by UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (site_id, plan_id, idempotency_key),
    UNIQUE (site_id, item_id),
    FOREIGN KEY (site_id, plan_id) REFERENCES procurement_plans(site_id, plan_id) ON DELETE CASCADE,
    FOREIGN KEY (site_id, equipment_id) REFERENCES equipment(site_id, equipment_id) ON DELETE RESTRICT,
    FOREIGN KEY (site_id, created_by) REFERENCES site_memberships(site_id, user_id) ON DELETE RESTRICT,
    FOREIGN KEY (site_id, updated_by) REFERENCES site_memberships(site_id, user_id) ON DELETE RESTRICT
);

-- One position per registry asset inside a plan. Unlinked purchase positions
-- stay allowed and are distinguished by their name.
CREATE UNIQUE INDEX procurement_items_equipment_once
    ON procurement_items(site_id, plan_id, equipment_id)
    WHERE equipment_id IS NOT NULL;

CREATE INDEX procurement_items_plan_order
    ON procurement_items(site_id, plan_id, created_at, item_id);

COMMIT;
