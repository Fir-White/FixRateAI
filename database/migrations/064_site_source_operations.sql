BEGIN;
ALTER TABLE sites ADD COLUMN is_training boolean NOT NULL DEFAULT false;
CREATE FUNCTION fixed_site_mode() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.is_training<>OLD.is_training THEN
        RAISE EXCEPTION 'School mode is fixed at site creation';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER fixed_site_mode BEFORE UPDATE OF is_training ON sites
    FOR EACH ROW EXECUTE FUNCTION fixed_site_mode();
CREATE FUNCTION school_order_scope() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (SELECT is_training FROM sites WHERE site_id=NEW.site_id)
        IS DISTINCT FROM (NEW.operation_snapshot ? 'training_segment') THEN
        RAISE EXCEPTION 'School and production orders cannot share a site';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER school_order_scope BEFORE INSERT OR UPDATE OF site_id,operation_snapshot ON work_orders
    FOR EACH ROW EXECUTE FUNCTION school_order_scope();
-- Provisioned by the operator only on isolated school sites, never inferred from XLSX.
CREATE TABLE training_site_workers (
    site_id uuid NOT NULL,
    slot smallint NOT NULL CHECK (slot BETWEEN 1 AND 3),
    user_id uuid NOT NULL UNIQUE,
    PRIMARY KEY(site_id,slot),
    FOREIGN KEY(site_id,user_id) REFERENCES site_memberships(site_id,user_id)
);
CREATE TABLE site_source_calendars (
    site_id uuid NOT NULL,
    analysis_id uuid NOT NULL,
    basis jsonb NOT NULL,
    PRIMARY KEY(site_id,analysis_id),
    FOREIGN KEY(site_id,analysis_id) REFERENCES workbook_analysis_runs(site_id,analysis_id) ON DELETE CASCADE
);
CREATE TABLE site_source_operations (
    site_id uuid NOT NULL,
    analysis_id uuid NOT NULL,
    sheet text NOT NULL,
    source_row integer NOT NULL CHECK(source_row>0),
    operation jsonb NOT NULL,
    PRIMARY KEY(site_id,analysis_id,sheet,source_row),
    FOREIGN KEY(site_id,analysis_id) REFERENCES site_source_calendars(site_id,analysis_id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX training_segment_once ON work_orders
    (site_id,(operation_snapshot->>'training_segment'))
    WHERE operation_snapshot ? 'training_segment';
COMMIT;
