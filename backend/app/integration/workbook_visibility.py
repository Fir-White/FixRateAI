"""Serialize DI registration and publication of identical bytes via legacy imports."""
from fastapi import HTTPException
from sqlalchemy import text


def lock_source_digest(v, checksum, *, sharing):
    site = v.principal.site_id
    v.session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                      {"key":f"workbook-source:{site}:{checksum}"})
    if sharing and v.session.scalar(text("""SELECT 1 FROM source_workbooks
            WHERE site_id=:site AND original_sha256=:sha AND analysis_only"""),
            dict(site=site, sha=checksum)):
        raise HTTPException(409, "Для этой книги не подтверждён доступ ко всем разделам.")
