"""Minimal site catalog, not equipment or maintenance regulations."""
import json
import logging

from sqlalchemy import text

logger = logging.getLogger(__name__)
DEFAULT_SYSTEMS = (
    ("WATER", "Вода", "water"),
    ("AIR", "Воздух", "air"),
    ("ELECTRICITY", "Электрика", "electricity"),
)


def ensure_site_systems(connection, site_id):
    """Use the caller's transaction; preserve every existing system and its identity."""
    connection.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                       {"key": f"catalog:{site_id}"})
    rows = connection.execute(text(
        "SELECT code,name,system_group,is_active FROM engineering_systems WHERE site_id=:site"),
        {"site": site_id}).mappings().all()
    for code, name, group in DEFAULT_SYSTEMS:
        # A manual canonical name, classified system or occupied code is not replaced,
        # even if inactive. Startup must not undo an administrator's catalog decisions.
        matches = [row for row in rows if row["system_group"] == group
                   or row["name"].strip().casefold() == name.casefold()
                   or row["code"].strip().upper() == code]
        if matches:
            if not any(row["is_active"] and row["system_group"] == group for row in matches):
                logger.warning("Default system %s not added: existing catalog entry at site %s", group, site_id)
            continue
        system_id = connection.scalar(text("""INSERT INTO engineering_systems(site_id,code,name,system_group)
            VALUES (:site,:code,:name,:group) RETURNING system_id"""),
            {"site": site_id, "code": code, "name": name, "group": group})
        connection.execute(text("""INSERT INTO audit_events(site_id,actor_type,entity_type,entity_id,action,after_snapshot)
            VALUES (:site,'system','engineering_systems',:id,'initialize_default',CAST(:snapshot AS jsonb))"""),
            {"site": site_id, "id": system_id,
             "snapshot": json.dumps({"code": code, "name": name, "system_group": group})})


def initialize_site_systems(engine):
    with engine.connect() as connection:
        sites = connection.scalars(text("SELECT site_id FROM sites WHERE is_active AND NOT is_training ORDER BY site_id")).all()
    for site_id in sites:
        with engine.begin() as connection:
            ensure_site_systems(connection, site_id)
