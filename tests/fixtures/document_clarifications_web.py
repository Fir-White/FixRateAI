"""Synthetic school workbook and database oracle for interactive clarifications."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from openpyxl import Workbook
from sqlalchemy import text


def workbook_bytes():
    book = Workbook()
    sheet = book.active
    sheet.title = "Январь"
    sheet["A1"] = "Система теплоснабжения"
    for i, label in enumerate(["№", "Наименование операции", "Вид ТО", "Периодичность", "Время на опер. Ч"], 1):
        sheet.cell(3, i, label)
    sheet.cell(2, 6, "Январь")
    for day in range(1, 32):
        sheet.cell(3, 5 + day, day)
    daily = ["день\nночь" if day in (1, 2, 3) else None for day in range(1, 32)]
    monthly = ["ТО1" if 5 <= day <= 7 else None for day in range(1, 32)]
    sheet.append(["1.1", "Осмотр оборудования", "ТО1", "2/сутки", None, *daily])
    sheet.append(["1.2", "Проверка связи", "ТО1", "1/мес", 0.5, *monthly])
    stream = BytesIO()
    book.save(stream)
    return stream.getvalue()


_DIGEST = ""


def prepare(root):
    global _DIGEST
    path = Path(root) / "Кларификации.xlsx"
    data = workbook_bytes()
    _DIGEST = sha256(data).hexdigest()
    path.write_bytes(data)
    return str(path)


def verify_database(engine):
    digest = _DIGEST
    if not digest:
        raise AssertionError("Fixture was not prepared in this verification process")
    with engine.connect() as conn:
        site = conn.scalar(text("SELECT site_id FROM sites WHERE is_training LIMIT 1"))
        if not site:
            raise AssertionError("Training site was not prepared")
        decisions = conn.scalar(text("""SELECT count(*) FROM document_clarifications
            WHERE site_id=:site AND status='confirmed'"""), dict(site=site))
        events = conn.scalar(text("""SELECT count(*) FROM document_clarification_events
            WHERE site_id=:site AND action='confirm'"""), dict(site=site))
        source = conn.scalar(text("""SELECT count(*) FROM source_workbook_versions
            WHERE site_id=:site AND sha256=:sha"""), dict(site=site, sha=digest))
        orders = conn.scalar(text("SELECT count(*) FROM work_orders WHERE site_id=:site"), dict(site=site))
        accepted = conn.scalar(text("""SELECT count(*) FROM acceptance_reviews r
            JOIN work_orders w USING(site_id,work_order_id)
            WHERE r.site_id=:site AND r.decision='accepted'"""), dict(site=site))
        decisions_rows = conn.execute(text("""SELECT clarification_id, scope_key, kind, status, option, payload
            FROM document_clarifications WHERE site_id=:site ORDER BY clarification_id"""),
            dict(site=site)).mappings().all()
        if decisions < 1 or events < 1:
            raise AssertionError("Clarification decision was not persisted")
        if not source:
            raise AssertionError("Original immutable source is missing")
        if orders < 1 or accepted < 1:
            raise AssertionError("Released order or accepted history is missing")
        return dict(site_id=str(site), source_sha256=digest, decisions=decisions, events=events,
                    orders=orders, accepted=accepted,
                    clarification_rows=[dict(row) for row in decisions_rows])
