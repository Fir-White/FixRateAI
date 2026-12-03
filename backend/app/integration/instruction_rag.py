"""PostgreSQL search projection for the engineering instruction library."""
from hashlib import sha256
import re

from sqlalchemy import text

from ml_service.app.rag.extractor import normalize_search_text
from ml_service.app.rag.guardrails import PromptInjectionDefense
from ml_service.app.rag.index import GENERIC_STEMS, stem_russian_word
from ml_service.app.rag.schemas import Chunk

from app.security.permissions import has_role

from .source_import import enqueue_revision

ENTITY_TYPE = "technical_instruction"
LIBRARY_ROLES = ("chief_engineer", "engineer")


def enqueue_instruction(v, document_id, revision):
    enqueue_revision(v.session, site_id=v.principal.site_id, actor_id=v.principal.user_id,
                     scope="instruction", source_revision=revision, source_sha256=None,
                     entity_type=ENTITY_TYPE, entity_id=document_id, change_type="source_revision", payload={})


def index_instruction(session, event):
    params = {"site": event["site_id"], "document": event["entity_id"], "revision": event["source_revision"]}
    status = session.scalar(text("""
        SELECT status FROM technical_instruction_revisions
        WHERE site_id=:site AND document_id=:document AND revision=:revision AND approved_at IS NOT NULL
        FOR SHARE
    """), params)
    if status == "archived":
        return
    if status != "approved":
        raise ValueError("Missing approved instruction revision")
    session.execute(text("""
        INSERT INTO technical_instruction_search (site_id,document_id,revision,part_index,search_vector)
        SELECT r.site_id,r.document_id,r.revision,p.nr,
               to_tsvector('russian',technical_instruction_search_text(
                   concat_ws(' ',r.title,p.part->>'section',p.part->>'text')))
        FROM technical_instruction_revisions r
        CROSS JOIN LATERAL jsonb_array_elements(r.parts) WITH ORDINALITY AS p(part,nr)
        WHERE r.site_id=:site AND r.document_id=:document AND r.revision=:revision
        ON CONFLICT (site_id,document_id,revision,part_index) DO NOTHING
    """), params)


def _excerpt(content, query):
    if len(content) <= 1800:
        return content
    match = content.casefold().find(query.casefold())
    if match < 0:
        stems = {stem_russian_word(word) for word in normalize_search_text(query).split()}
        stems = stems - GENERIC_STEMS or stems
        match = next((word.start() for word in re.finditer(r"\w+(?:[.-]\w+)*", content)
                      if stem_russian_word(word.group()) in stems), 0)
    start = max(0, match - 450)
    end = start + 1800
    return ("… " if start else "") + content[start:end] + (" …" if end < len(content) else "")


def instruction_chunks(v, query):
    if not has_role(v.principal.role, LIBRARY_ROLES, exact=True):
        return []
    rows = v.session.execute(text("""
        WITH q AS (
            SELECT plainto_tsquery('russian',technical_instruction_search_text(:query)) AS words,
                   CAST(now() AT TIME ZONE :timezone AS date) AS local_day
        )
        SELECT i.document_id,i.revision,i.part_index,r.title,t.code AS equipment_class,
               r.parts -> (i.part_index - 1) AS part
        FROM technical_instruction_search i
        JOIN technical_instruction_revisions r USING (site_id,document_id,revision)
        LEFT JOIN equipment e ON e.site_id=r.site_id AND e.equipment_id=r.equipment_id
        LEFT JOIN equipment_types t USING (equipment_type_id)
        CROSS JOIN q
        WHERE i.site_id=:site AND i.search_vector @@ q.words
          AND r.status='approved' AND r.effective_from<=q.local_day
          AND (CAST(:equipment_class AS text) IS NULL OR t.code=:equipment_class)
          AND (CAST(:requested AS text) IS NULL OR concat('rev-', i.revision)=:requested)
          AND NOT EXISTS (
              SELECT 1 FROM technical_instruction_revisions newer
              WHERE newer.site_id=i.site_id AND newer.document_id=i.document_id AND newer.revision>i.revision
                AND newer.approved_at IS NOT NULL AND newer.effective_from<=q.local_day
          )
        ORDER BY ts_rank_cd(i.search_vector,q.words) DESC,i.document_id,i.part_index
        LIMIT :limit
    """), dict(site=v.principal.site_id, timezone=v.principal.timezone, query=query.query,
               equipment_class=query.equipment_class, requested=query.requested_revision,
               limit=4 * query.top_k)).mappings().all()
    from .technical_instructions import BASE

    chunks = []
    for row in rows:
        part = row["part"]
        page = part.get("page")
        title = PromptInjectionDefense.sanitize_untrusted_text(row["title"])
        section = PromptInjectionDefense.sanitize_untrusted_text(part.get("section")) or (
            f"Страница {page}" if page else title)
        content = PromptInjectionDefense.sanitize_untrusted_text(part["text"])
        if not content.strip():
            continue
        content = _excerpt(content, query.query)
        clean_text = normalize_search_text(f"{title} {section} {content}")
        document, revision = str(row["document_id"]), row["revision"]
        chunks.append(Chunk(
            chunk_id=f"{document}:rev-{revision}#{row['part_index']}",
            document_id=document, document_title=title, source_revision=f"rev-{revision}",
            section_title=section, section_path=section, chunk_index=row["part_index"],
            content=content, clean_text=clean_text, equipment_class=row["equipment_class"],
            site_acl=[str(v.principal.site_id)], role_acl=list(LIBRARY_ROLES),
            source_ref=f"{BASE}/{document}/revisions/{revision}" + (f"#page={page}" if page else ""),
            sha256=sha256(content.encode("utf-8")).hexdigest(),
        ))
    return chunks
