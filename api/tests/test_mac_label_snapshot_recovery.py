"""Synthetic regressions for the observed post-revision page-label mutation."""
from hashlib import sha256

import pytest
from django.core.files.base import ContentFile
from rest_framework.exceptions import PermissionDenied, ValidationError

from catalog.models import Asset, CatalogPublicationRevision, DocumentRevision, Edition, Page, TextBlock, Work
from catalog.services.document_intelligence import document_text_checksum
from catalog.services.knowledge_snapshot_recovery import recover_blank_label_snapshot
from catalog.services.knowledge_sources import snapshot_revision
from ingestion.models import AuditEvent, ProcessingJob
from ingestion.services.processing import run_page_label_job


@pytest.fixture
def labeled_source(db, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    settings.MAC_INTELLIGENCE_ENABLED = True
    settings.MAC_SOURCE_UPDATES_ENABLED = False
    work = Work.objects.create(title="合成页码恢复测试")
    edition = Edition.objects.create(work=work)
    content = b"synthetic retained file; this is not corpus acceptance"
    asset = Asset.objects.create(edition=edition, kind="normalized", status="ready", validation_status="valid",
        sha256=sha256(content).hexdigest(), byte_size=len(content), page_count=2)
    asset.file.save("synthetic.pdf", ContentFile(content))
    for index in (1, 2):
        page = Page.objects.create(asset=asset, index=index, text=f"原文😀{index}", normalized_text=f"原文😀{index}",
            text_source="embedded", height=100, width=80, confidence=1)
        TextBlock.objects.create(page=page, order=1, text=str(index + 11), bbox=[5, 1, 15, 5], confidence=1)
    revision = DocumentRevision.objects.create(asset=asset, revision=1, parser_name="synthetic",
        extraction_method="synthetic", source_checksum=asset.sha256, text_checksum=document_text_checksum(asset))
    return revision


@pytest.mark.django_db
def test_exact_label_only_recovery_preserves_originals_and_replays(labeled_source, admin_user):
    revision = labeled_source
    revision.asset.pages.update(printed_label="新页码")
    pages_before = list(revision.asset.pages.order_by("index").values())
    original = DocumentRevision.objects.filter(pk=revision.pk).values().get()
    with pytest.raises(ValidationError):
        snapshot_revision(revision)  # Ordinary snapshots remain strict.
    rows = recover_blank_label_snapshot(revision, admin_user, reason="Observed label job", request_id="one")
    assert len(rows) == 2 and all(row.printed_label == "" for row in rows)
    assert list(revision.asset.pages.order_by("index").values()) == pages_before
    assert DocumentRevision.objects.filter(pk=revision.pk).values().get() == original
    again = recover_blank_label_snapshot(revision, admin_user, reason="Resume same request", request_id="one")
    assert [row.pk for row in again] == [row.pk for row in rows]
    assert AuditEvent.objects.filter(action="document_revision_label_snapshot_recovered").count() == 1


@pytest.mark.django_db
def test_changed_text_cannot_be_disguised_as_labels(labeled_source, admin_user):
    labeled_source.asset.pages.update(printed_label="新页码", normalized_text="不同正文")
    with pytest.raises(ValidationError, match="完整历史摘要"):
        recover_blank_label_snapshot(labeled_source, admin_user, reason="Diagnostic", request_id="text-change")
    assert not labeled_source.page_snapshots.exists()


@pytest.mark.django_db
def test_recovery_verifies_actual_file(labeled_source, admin_user):
    labeled_source.asset.pages.update(printed_label="新页码")
    with open(labeled_source.asset.file.path, "wb") as file:
        file.write(b"changed")
    with pytest.raises(ValidationError, match="实际保留文件"):
        recover_blank_label_snapshot(labeled_source, admin_user, reason="Diagnostic", request_id="file-change")
    assert not labeled_source.page_snapshots.exists()


@pytest.mark.django_db
def test_reader_cannot_recover_snapshots(labeled_source, reader_user):
    with pytest.raises(PermissionDenied):
        recover_blank_label_snapshot(labeled_source, reader_user, reason="Diagnostic", request_id="reader")


@pytest.mark.django_db
@pytest.mark.parametrize("published", [True, False])
def test_label_job_creates_matching_revision_without_mutating_publication(labeled_source, admin_user, published):
    revision = labeled_source
    asset, edition = revision.asset, revision.asset.edition
    if published:
        publication = CatalogPublicationRevision.objects.create(edition=edition, revision=1, status="active",
            reader_asset=asset, document_revision=revision, metadata_ready=True, fulltext_ready=True)
        edition.state, edition.active_catalog_revision = "published", publication
        edition.save()
    before = list(asset.pages.order_by("index").values())
    job = ProcessingJob.objects.create(job_type="page_labels", asset=asset, edition=edition, created_by=admin_user)
    result = run_page_label_job(str(job.pk))
    assert result.status == "succeeded"
    assert list(result.asset.pages.order_by("index").values_list("printed_label", flat=True)) == ["12", "13"]
    target_revision = result.asset.document_revisions.get(is_active=True)
    assert target_revision.text_checksum == document_text_checksum(result.asset)
    edition.refresh_from_db()
    if published:
        assert result.asset_id != asset.pk and not result.asset.is_current
        assert list(asset.pages.order_by("index").values()) == before
        assert edition.active_catalog_revision_id == publication.pk
        revision.refresh_from_db()
        assert revision.is_active and revision.text_checksum == document_text_checksum(asset)
    else:
        assert result.asset_id == asset.pk
        assert target_revision.pk != revision.pk
