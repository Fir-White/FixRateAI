from uuid import uuid4

import pytest

from ml_service.app.rag import OutboxEvent, RAGService


@pytest.mark.parametrize("entity_type", ["regulation_doc", "source_import"])
@pytest.mark.parametrize("latest_change", ["updated", "revoked"])
def test_delayed_outbox_delivery_does_not_restore_old_text(entity_type, latest_change):
    service = RAGService()
    site_id, document_entity = uuid4(), uuid4()

    def event(revision, change, description):
        return OutboxEvent(
            event_id=uuid4(),
            site_id=site_id,
            scope="maintenance_catalog" if entity_type == "source_import" else "instruction",
            entity_type=entity_type,
            entity_id=uuid4() if entity_type == "source_import" else document_entity,
            source_revision=revision,
            change_type=change,
            payload=(
                {"rows": [{"code": "VALVE-47", "title": description}]}
                if entity_type == "source_import"
                else {"markdown_text": f"# Узлы\n\n## Проверки\nVALVE-47 {description}\nПодтвердить запись в журнале осмотра."}
            ),
        )

    assert service.sync_outbox(events=[event(1, "created", "Осмотр корпуса клапана")]).published_events == 1
    assert service.sync_outbox(events=[event(3, latest_change, "Проверка привода клапана")]).published_events == 1
    before = service.query("VALVE-47", site_id=str(site_id)).citations
    assert bool(before) == (latest_change == "updated")
    result = service.sync_outbox(events=[event(2, "updated", "Очистка штока клапана")])
    assert result.failed_events == 0

    citations = service.query("VALVE-47", site_id=str(site_id)).citations
    if latest_change == "revoked":
        assert not citations
    else:
        assert citations
        assert all(c.source_revision == "rev-3" for c in citations)


def test_denied_search_does_not_disclose_document_metadata():
    service = RAGService()
    private_site, other_site = uuid4(), uuid4()
    service.index_catalog_rows(
        [{"title": "Межобъектная проверка клапана"}],
        site_id=str(private_site),
        source_revision=1,
    )

    result = service.query("Межобъектная проверка клапана", site_id=str(other_site))
    assert result.status == "ACCESS_DENIED"
    assert not result.citations
    assert str(private_site) not in result.model_dump_json()
