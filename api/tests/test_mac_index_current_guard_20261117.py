"""Every edition guard rechecks ownership and live publication in one SQL."""
from uuid import uuid4

import pytest
from catalog.discovery_index_models import DiscoverySourceState
from catalog.models import Asset, CatalogPublicationRevision, DocumentRevision, Edition, SemanticIndexVersion, Topic
from catalog.services import discovery_indexing as indexing, discovery_sources as sources
from ingestion.models import ProcessingJob
from tests.test_discovery_sessions_v308 import fixture_source

pytestmark = pytest.mark.django_db


def claimed_source(kind='edition'):
    edition, asset, _, docs = fixture_source(1)
    source = edition if kind == 'edition' else Topic.objects.create(name='公开主题', slug=uuid4().hex, editorial_status='published')
    generation = docs[0].generation
    header = sources.get_source(kind, source.pk)[1]
    job = ProcessingJob.objects.create(job_type='discovery_index', task_id=str(uuid4()), status='running',
        stats={'source_type':kind, 'source_id':str(source.pk), 'source_revision':header['source_revision']})
    owner = DiscoverySourceState.objects.create(generation=generation, source_type=kind, source_id=source.pk,
        source_revision=header['source_revision'], job=job)
    return job, generation, header, owner, edition, asset


@pytest.mark.parametrize('change', ['none', 'task', 'job_status', 'generation', 'owner', 'source_id',
    'withdrawn', 'metadata', 'fulltext', 'catalog', 'document', 'checksum', 'access',
    'private', 'asset_invalid', 'asset_pending', 'asset_kind', 'reader_asset'])
def test_edition_guard_equivalence_and_single_round_trip(change, django_assert_num_queries):
    job, generation, header, owner, edition, asset = claimed_source()
    with django_assert_num_queries(1):
        assert indexing._is_current(job, generation, header)
    revision = edition.active_catalog_revision
    if change == 'task': ProcessingJob.objects.filter(pk=job.pk).update(task_id=str(uuid4()))
    elif change == 'job_status': ProcessingJob.objects.filter(pk=job.pk).update(status='pending')
    elif change == 'generation': SemanticIndexVersion.discovery_objects.filter(pk=generation.pk).update(status='failed')
    elif change == 'owner': DiscoverySourceState.objects.filter(pk=owner.pk).update(job=None)
    elif change == 'source_id': job.stats = {**job.stats, 'source_id':str(uuid4())}
    elif change == 'withdrawn': Edition.objects.filter(pk=edition.pk).update(state='withdrawn')
    elif change in {'metadata', 'fulltext'}:
        CatalogPublicationRevision.objects.filter(pk=revision.pk).update(**{change+'_ready':False})
    elif change in {'catalog', 'document', 'reader_asset'}:
        document = revision.document_revision
        if change == 'document':
            DocumentRevision.objects.filter(pk=document.pk).update(is_active=False)
            document = DocumentRevision.objects.create(asset=asset, revision=2, source_checksum=asset.sha256, text_checksum='b'*64)
        CatalogPublicationRevision.objects.filter(pk=revision.pk).update(status='superseded')
        other = CatalogPublicationRevision.objects.create(edition=edition, revision=2, status='active', metadata_ready=True,
            fulltext_ready=True, reader_asset=None if change=='reader_asset' else asset, document_revision=document, snapshot={}, content_fingerprint='new')
        Edition.objects.filter(pk=edition.pk).update(active_catalog_revision=other)
        if change == 'document':
            # Isolate the document identity check from the new catalog ID.
            header = {**header, 'source_revision':sources.edition_revision(other.pk, revision.document_revision_id, 'b'*64, asset.access_status)}
    elif change == 'checksum': DocumentRevision.objects.filter(pk=revision.document_revision_id).update(text_checksum='c'*64)
    elif change in {'access', 'private'}: Asset.objects.filter(pk=asset.pk).update(access_status='registered' if change=='access' else 'private')
    elif change == 'asset_invalid': Asset.objects.filter(pk=asset.pk).update(validation_status='invalid')
    elif change == 'asset_pending': Asset.objects.filter(pk=asset.pk).update(status='pending')
    elif change == 'asset_kind': Asset.objects.filter(pk=asset.pk).update(kind='original')
    with django_assert_num_queries(1):
        assert indexing._is_current(job, generation, header) is (change == 'none')


def test_non_edition_live_revision_and_ownership_unchanged():
    job, generation, header, owner, _, _ = claimed_source('topic')
    assert indexing._is_current(job, generation, header)
    Topic.objects.filter(pk=job.stats['source_id']).update(editorial_status='draft')
    assert not indexing._is_current(job, generation, header)
    Topic.objects.filter(pk=job.stats['source_id']).update(editorial_status='published')
    assert indexing._is_current(job, generation, header)
    DiscoverySourceState.objects.filter(pk=owner.pk).update(job=None)
    assert not indexing._is_current(job, generation, header)
