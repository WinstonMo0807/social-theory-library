import pytest

from catalog import models as m
from catalog.services import shared_curation
from catalog.services.knowledge_sources import digest
from tests.test_external_library import BASE, grant
from tests.test_v307_shared_curation import data_for, source_fixture


@pytest.mark.django_db
def test_published_paired_readings_follow_each_original_and_withdrawal(reader_client, admin_user):
    topic = m.Topic.objects.create(name="比较选读", slug="paired-reading-topic", editorial_status="published")
    spans = []
    for title in ("第一本", "第二本"):
        span, _ = source_fixture(title=title, snapshot={"work": {"title": title},
            "knowledge": {"topics": [{"id": str(topic.pk)}]}})
        asset = span.page.asset
        asset.file = "public/test.pdf"
        asset.save(update_fields=["file"])
        revision = span.document_revision
        m.DocumentRevision.objects.filter(pk=revision.pk).update(source_checksum=asset.sha256)
        m.RevisionPage.objects.create(document_revision=revision, page_number=3, text=span.page.text,
                                     text_source="native", content_hash=digest(span.page.text))
        spans.append(span)
    payload = data_for(spans[0])
    payload["items"].extend(data_for(spans[1])["items"])
    payload["items"][1]["order"] = 1
    draft = shared_curation.save_curation("topic", topic.pk, payload, admin_user)
    client = grant(reader_client)
    work = spans[0].page.asset.edition.work
    args = {"tool": "knowledge", "work_id": str(work.pk)}
    initial = client.get(BASE, args).data
    assert initial["cross_book_readings"] == []
    assert initial["editorial"] == client.get(BASE, {"tool": "editorial", "work_id": str(work.pk)}).data["editorial"]
    shared_curation.publish_curation("topic", topic.pk, draft["edit_version"], admin_user)
    group, = client.get(BASE, args).data["cross_book_readings"]
    assert group["title"] == topic.name
    assert group["relation_type"] == "selected_in_same_editorial_entry"
    assert client.get(BASE, args).data["stated_work_relations"] == []
    for item in group["selections"]:
        original = item["original"]
        check = client.get(BASE, {"tool": "verify", "citation": original["citation"]})
        assert check.status_code == 200 and check.data["quote"] == original["quote"] == "真实原文。"
        assert item["editorial_note"] == "本页关联理由"
    other_asset = spans[1].page.asset
    m.Asset.objects.filter(pk=other_asset.pk).update(access_status="restricted")
    current = client.get(BASE, args).data
    assert current["cross_book_readings"] == []
    assert current["editorial_selections"][0]["work_ids"] == [str(work.pk)]
    m.Asset.objects.filter(pk=other_asset.pk).update(access_status="public")
    published = client.get(BASE, args).data["cross_book_readings"]
    assert len(published) == 1
    previous = spans[1].document_revision
    m.DocumentRevision.objects.filter(pk=previous.pk).update(is_active=False)
    replacement = m.DocumentRevision.objects.create(asset=other_asset, revision=2,
        source_checksum=other_asset.sha256, text_checksum=digest("替换后的正文"))
    publication = m.CatalogPublicationRevision.objects.get(edition=other_asset.edition, status="active")
    m.CatalogPublicationRevision.objects.filter(pk=publication.pk).update(status="superseded")
    new_catalog = m.CatalogPublicationRevision.objects.create(edition=other_asset.edition, revision=2,
        status="active", metadata_ready=True, fulltext_ready=True, reader_asset=other_asset,
        document_revision=replacement, snapshot=publication.snapshot, content_fingerprint=digest("第二版"))
    m.Edition.objects.filter(pk=other_asset.edition_id).update(active_catalog_revision=new_catalog)
    assert client.get(BASE, args).data["cross_book_readings"] == []
    old_citation = next(item["original"]["citation"] for item in published[0]["selections"]
                        if item["original"]["document_revision_id"] == str(previous.pk))
    assert client.get(BASE, {"tool": "verify", "citation": old_citation}).status_code == 404
    m.DocumentRevision.objects.filter(pk=replacement.pk).update(is_active=False)
    m.DocumentRevision.objects.filter(pk=previous.pk).update(is_active=True)
    m.CatalogPublicationRevision.objects.filter(pk=new_catalog.pk).update(status="superseded")
    m.CatalogPublicationRevision.objects.filter(pk=publication.pk).update(status="active")
    m.Edition.objects.filter(pk=other_asset.edition_id).update(active_catalog_revision=publication)
    assert len(client.get(BASE, args).data["cross_book_readings"]) == 1
    row = m.EvidenceCuration.objects.get(object_type="topic", object_id=topic.pk)
    # Withdrawing the active selection must remove both sides immediately.
    m.EvidenceCuration.objects.filter(pk=row.pk).update(active_revision=None)
    assert client.get(BASE, args).data["cross_book_readings"] == []
