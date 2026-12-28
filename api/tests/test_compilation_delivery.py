"""A successful replacement must outlive the publisher that committed it."""
from uuid import uuid4

import pytest
from django.db import transaction
from django.utils import timezone

from catalog import models as m
from catalog.intelligence_tasks import refresh_compilations
from catalog.services.knowledge_publication import process_knowledge_event
from catalog.services.knowledge_sources import digest
from tests.test_weknora_standard import book
from tests.test_wiki_revision_change import replace


@pytest.fixture
def changed(book, admin_user, settings):
    settings.MAC_INTELLIGENCE_ENABLED = True
    settings.DISCOVERY_ENABLED = False
    edition, _, docs, _, _ = book
    initial = docs[0].document_revision
    run = m.CurationRun.objects.create(work=edition.work, edition=edition,
        document_revision=initial, created_by=admin_user, status="succeeded", request_id=uuid4())
    sub = m.KnowledgeCompilation.objects.create(edition=edition, updated_by=admin_user,
        scope={"mode":"whole"}, latest_run=run)
    updated = replace(initial)
    for page in m.RevisionPage.objects.filter(document_revision=initial):
        text = page.text + "补订"
        m.RevisionPage.objects.create(document_revision=updated,page_number=page.page_number,
            text=text,content_hash=digest(text),text_source="native")
    edition.refresh_from_db()
    event = m.KnowledgePublicationEvent.objects.create(catalog_revision=edition.active_catalog_revision,
        event_type="catalog_updated", object_type="edition", object_id=edition.pk,
        payload={"requested_fulltext_ready": True}, idempotency_key=uuid4().hex)
    return sub, updated, event


def finish(event, status="completed"):
    event.status = status
    event.processed_at = timezone.now()
    event.save(update_fields=["status","processed_at","updated_at"])


def test_lost_callback_recovered_by_the_regular_worker(changed, django_capture_on_commit_callbacks):
    sub, updated, event = changed
    old = sub.latest_run
    # Exercise activation and finish, but withhold all after-commit notifications.
    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        saved = process_knowledge_event(event.pk)
    assert saved.status == "completed" and callbacks
    sub.refresh_from_db()
    assert sub.pending_refresh and sub.latest_run_id == old.pk
    assert m.CurationRun.objects.count() == 1
    refresh_compilations.run()
    sub.refresh_from_db()
    assert sub.latest_run.document_revision_id == updated.pk, sub.last_error
    assert not sub.pending_refresh and sub.latest_run.pk != old.pk
    new = sub.latest_run
    assert new.scope["compilation_id"] == str(sub.pk)
    assert not new.artifacts.exists()
    finish(event)
    refresh_compilations.run()
    sub.refresh_from_db()
    old.refresh_from_db()
    assert old.status == "succeeded" and sub.latest_run_id == new.pk
    assert m.CurationRun.objects.count() == 2 and not sub.pending_refresh


@pytest.mark.parametrize("case",["rollback","pending","failed","dead_letter","paused","canceled",
                                 "withdrawn","retired","private","checksum","fulltext","disabled",
                                 "unsubscribed","no_change","raw","other_fields","unpersisted_pointer"])
def test_ineligible_event_does_not_revive_or_enroll(changed, settings, case):
    sub, updated, event = changed
    if case=="paused":
        sub.enabled = False
        sub.save()
    elif case=="canceled":
        m.CurationRun.objects.filter(pk=sub.latest_run_id).update(status="canceled")
    elif case=="withdrawn":
        m.Edition.objects.filter(pk=sub.edition_id).update(state="withdrawn")
    elif case=="retired":
        event.catalog_revision = m.CatalogPublicationRevision.objects.get(edition=sub.edition,revision=1)
        event.save(update_fields=["catalog_revision"])
    elif case=="unpersisted_pointer":
        prior = m.CatalogPublicationRevision.objects.get(edition=sub.edition,revision=1)
        m.KnowledgePublicationEvent.objects.filter(pk=event.pk).update(catalog_revision=prior)
    elif case=="private":
        m.Asset.objects.filter(pk=updated.asset_id).update(access_status="private")
    elif case=="checksum":
        m.DocumentRevision.objects.filter(pk=updated.pk).update(source_checksum="x"*64)
    elif case=="fulltext":
        m.CatalogPublicationRevision.objects.filter(pk=event.catalog_revision_id).update(fulltext_ready=False)
    elif case=="disabled":
        settings.MAC_INTELLIGENCE_ENABLED=False
    elif case=="unsubscribed":
        sub.delete()
    elif case=="no_change":
        m.CurationRun.objects.filter(pk=sub.latest_run_id).update(document_revision=updated)
    with transaction.atomic():
        if case=="raw":
            event.status="completed"
            event.save_base(raw=True)
        elif case=="other_fields":
            event.status="completed"
            event.save(update_fields=["updated_at"])
        else:
            finish(event,case if case in ("pending","failed","dead_letter") else "completed")
        if case=="rollback":
            assert m.KnowledgeCompilation.objects.get(pk=sub.pk).pending_refresh
            transaction.set_rollback(True)
    assert not m.KnowledgeCompilation.objects.filter(pending_refresh=True).exists()
    assert m.KnowledgeCompilation.objects.count()==int(case!="unsubscribed")
    assert m.CurationRun.objects.count()==1
