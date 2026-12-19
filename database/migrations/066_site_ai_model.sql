-- One explicit GigaChat model per site, used by the assistant and Excel analysis.
BEGIN;
CREATE TABLE site_ai_settings (
    site_id UUID PRIMARY KEY REFERENCES sites(site_id),
    provider TEXT NOT NULL DEFAULT 'gigachat' CHECK (provider = 'gigachat'),
    model TEXT NOT NULL CHECK (length(model) BETWEEN 1 AND 100 AND model ~ '^[A-Za-z0-9][A-Za-z0-9._:/-]*$'),
    revision INTEGER NOT NULL DEFAULT 1 CHECK (revision > 0),
    updated_by UUID NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (site_id, updated_by) REFERENCES site_memberships(site_id, user_id)
);
COMMIT;
