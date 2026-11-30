"""Exhausted projection retries must stay bounded across automatic recovery."""
from unittest.mock import patch

import pytest

from catalog.models import Work
from catalog.services.projection_refresh import _claim, queue_projection_refresh
from ingestion.models import ProcessingJob


@pytest.mark.django_db
def test_automatic_recovery_keeps_budget_and_manual_retry_is_explicit():
    work = Work.objects.create(title="Projection recovery check")
    with patch("catalog.services.projection_refresh._schedule_job_capability"):
        job = queue_projection_refresh(target_type="work", target_id=str(work.pk))
        job.status = ProcessingJob.Status.FAILED
        job.attempt = job.max_attempts
        job.error_code = "projection_partial_failure"
        job.save()
        for force, preserve in [(False, False), (True, True)]:
            recovered = queue_projection_refresh(target_type="work", target_id=str(work.pk),
                                                 force=force, preserve_attempts=preserve)
            assert recovered.status == "failed" and recovered.attempt == job.max_attempts
            assert recovered.error_code == "projection_partial_failure"
        # Old deployments can leave an already-exhausted pending wakeup.
        job.status = "pending"
        job.save(update_fields=["status"])
        blocked, claimed = _claim(str(job.pk), "")
        assert not claimed and blocked.status == "failed"
        assert blocked.attempt == job.max_attempts
        assert blocked.error_code == "max_attempts_exhausted"
        retried = queue_projection_refresh(target_type="work", target_id=str(work.pk), force=True)
        assert retried.status == "pending" and retried.attempt == 0


@pytest.mark.django_db
def test_publication_stops_waiting_for_its_exhausted_projection_owner():
    from catalog.models import KnowledgePublicationEvent, KnowledgeProjectionDelivery, ProjectionState
    from catalog.services.knowledge_publication import process_knowledge_event
    work = Work.objects.create(title="Exhausted publication check")
    job = ProcessingJob.objects.create(job_type="projection_refresh", status="failed", attempt=3,
        max_attempts=3, stats={"target_type": "work", "target_id": str(work.pk)})
    state = ProjectionState.objects.create(object_type="work", object_id=work.pk,
        projection_type="semantic", source_revision=1, projected_revision=0,
        status="waiting_for_capability", task_owner_type="ProcessingJob", task_owner_key=str(job.pk))
    event = KnowledgePublicationEvent.objects.create(event_type="catalog_updated", object_type="work",
        object_id=work.pk, attempts=100, idempotency_key="exhausted-publication-check")
    delivery = KnowledgeProjectionDelivery.objects.create(event=event, consumer="semantic", source_revision=1,
        idempotency_key="exhausted-delivery-check", result={"required_projections": ["semantic"]})
    result = process_knowledge_event(event.pk)
    delivery.refresh_from_db()
    assert result.status == "dead_letter" and result.next_attempt_at is None
    assert delivery.status == "failed" and delivery.last_error_code == "projection_failed"
    assert process_knowledge_event(event.pk).attempts == 101
    # An actually completed projection must still win over its owner's old failure.
    state.projected_revision = 1; state.save(update_fields=["projected_revision"])
    event.status = "pending"; event.save(update_fields=["status"])
    assert process_knowledge_event(event.pk).status == "completed"


@pytest.mark.django_db
def test_authorized_publication_retry_restarts_exhausted_same_projection(admin_user):
    from django.utils import timezone
    from catalog.models import DomainChangeEvent, KnowledgePublicationEvent
    from catalog.services.knowledge_publication import retry_knowledge_publication
    work = Work.objects.create(title="Manual publication recovery")
    source = DomainChangeEvent.objects.create(object_type="work", object_id=work.pk,
        canonical_revision=1, change_kind="publish", processed_at=timezone.now(),
        idempotency_key="manual-publication-recovery-source")
    event = KnowledgePublicationEvent.objects.create(event_type="entity_published",
        object_type="work", object_id=work.pk, domain_event=source,
        status="failed", attempts=3, idempotency_key="manual-publication-recovery-event")
    with patch("catalog.services.projection_refresh._schedule_job_capability"), patch(
        "catalog.services.knowledge_publication.dispatch_knowledge_event"
    ):
        job = queue_projection_refresh(target_type="work", target_id=str(work.pk), source_event=source)
        job.status = "failed"
        job.attempt = job.max_attempts
        job.error_code = "TimeoutError"
        job.save()
        retried = retry_knowledge_publication(event.pk, actor=admin_user)
        job.refresh_from_db()
        assert retried.pk == event.pk and retried.status == "pending"
        assert job.status == "pending" and job.attempt == 0 and not job.error_code
        assert job.stats["manual_retry"]["previous_status"] == "failed"
        assert ProcessingJob.objects.filter(idempotency_key=job.idempotency_key).count() == 1
        # A repeat click while pending must not replace or reset the active job.
        job.attempt = 1
        job.save(update_fields=["attempt"])
        retry_knowledge_publication(event.pk, actor=admin_user)
        job.refresh_from_db()
        assert job.attempt == 1


@pytest.mark.django_db
def test_retried_projection_gets_one_new_execution_after_completed_legacy_demand():
    from catalog.models import CapabilityDemand
    from catalog.services.projection_refresh import _schedule_job_capability
    from django.utils import timezone

    work = Work.objects.create(title="Current projection retry")
    job = ProcessingJob.objects.create(job_type="projection_refresh", status="pending",
        stats={"target_type": "work", "target_id": str(work.pk)})
    old = CapabilityDemand.objects.create(owner_type="ProcessingJob", owner_key=str(job.pk),
        capability="projection", state="completed", idempotency_key=f"projection-execution:{job.pk}:1")
    job.stats["manual_retry"] = {"requested_at": timezone.now().isoformat(), "previous_status": "failed"}
    job.save(update_fields=["stats"])
    first = _schedule_job_capability(job)
    again = _schedule_job_capability(job)
    assert first.demand.pk == again.demand.pk and first.demand.pk != old.pk
    assert first.demand.state in ("ready", "waiting_for_capability")
    old.refresh_from_db()
    assert old.state == "completed"


@pytest.mark.django_db
def test_pending_superseded_projection_is_archived_without_a_new_execution():
    from catalog.models import CapabilityDemand, CatalogPublicationRevision
    from catalog.services.projection_refresh import _schedule_job_capability
    from tests.test_discovery_sessions_v308 import fixture_source

    edition, _, _, _ = fixture_source(1)
    old = CatalogPublicationRevision.objects.create(edition=edition, revision=2, status="superseded")
    job = ProcessingJob.objects.create(job_type="projection_refresh", status="pending", stats={
        "target_type": "edition", "target_id": str(edition.pk), "source_event": {"catalog_revision_id": str(old.pk)}})
    assert _schedule_job_capability(job) is None
    job.refresh_from_db()
    assert (job.status, job.error_code) == ("canceled", "publication_superseded")
    assert not CapabilityDemand.objects.filter(owner_key=str(job.pk)).exists()


@pytest.mark.django_db
def test_recovery_of_rolled_back_publication_targets_active_snapshot_at_latest_watermark():
    from django.utils import timezone
    from catalog.models import CatalogPublicationRevision, DomainChangeEvent, ProjectionState
    from catalog.services.projection_refresh import _schedule_recovery_event
    from tests.test_discovery_sessions_v308 import fixture_source

    edition, _, _, _ = fixture_source(1)
    active = edition.active_catalog_revision
    retired = CatalogPublicationRevision.objects.create(edition=edition, revision=2, status="superseded")
    def event(revision):
        return DomainChangeEvent.objects.create(object_type="edition", object_id=edition.pk,
            catalog_revision=revision, canonical_revision=revision.revision, change_kind="update",
            processed_at=timezone.now(), idempotency_key=f"rollback-test:{revision.pk}")
    active_event, retired_event = event(active), event(retired)
    state = ProjectionState.objects.create(object_type="edition", object_id=edition.pk,
        projection_type="semantic", source_revision=2, projected_revision=0, status="stale")
    earlier = queue_projection_refresh(target_type="edition", target_id=str(edition.pk), source_event=active_event)
    earlier.status = "succeeded"
    earlier.save(update_fields=["status"])
    recovery = _schedule_recovery_event(retired_event)
    assert recovery.pk != earlier.pk and recovery.stats["source_event"]["catalog_revision_id"] == str(active.pk)
    assert recovery.stats["superseded_event_id"] == str(retired_event.pk)
    assert _schedule_recovery_event(retired_event).pk == recovery.pk
    assert recovery.stats["projection_plan"]["states"][0]["source_revision"] == 2
    state.refresh_from_db()
    assert state.task_owner_key == str(recovery.pk) and state.projected_revision == 0
