"""Idle recovery must preserve real work, including withdrawals and rollbacks."""
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.utils import timezone

from catalog.models import (
    CatalogPublicationRevision, DomainChangeEvent, KnowledgeProjectionDelivery,
    KnowledgePublicationEvent, ProjectionState, Work,
)
from catalog.services.knowledge_publication import process_knowledge_event, recover_knowledge_events
from catalog.services.projection_refresh import (
    _event_idempotency_key, queue_projection_refresh, reconcile_projection_runtime,
)
from ingestion.models import ProcessingJob
from tests.test_discovery_sessions_v308 import fixture_source

pytestmark = pytest.mark.django_db


def waiting_event(edition, revision, *, kind="catalog_updated", attempts=28200):
    event = KnowledgePublicationEvent.objects.create(
        event_type=kind, catalog_revision=revision, object_type="work",
        object_id=edition.work_id, idempotency_key=str(uuid4()), attempts=attempts,
    )
    delivery = KnowledgeProjectionDelivery.objects.create(
        event=event, consumer="semantic", source_revision=3, idempotency_key=str(uuid4()),
        result={"required_projections": ["semantic"]}, attempts=attempts,
    )
    return event, delivery


def test_superseded_work_event_stops_without_publishing_or_erasing_receipts():
    edition, *_ = fixture_source(1)
    active = edition.active_catalog_revision_id
    old = CatalogPublicationRevision.objects.create(edition=edition, revision=2, status="superseded")
    event, delivery = waiting_event(edition, old)
    done = KnowledgeProjectionDelivery.objects.create(
        event=event, consumer="fulltext", status="completed", attempts=12,
        completed_at=timezone.now(), idempotency_key=str(uuid4()),
    )
    with patch("catalog.services.knowledge_publication._activate_completed_revision") as activate, \
         patch("catalog.services.retrieval.source_schedule.publication_changed") as enroll:
        for _ in range(2):
            result = process_knowledge_event(event.pk)
            assert (result.status, result.last_error_code) == ("dead_letter", "publication_superseded")
            assert result.attempts == 28200 and result.next_attempt_at is None
            assert result.lease_token is None and result.lease_expires_at is None
        assert recover_knowledge_events()["candidates"] == 0
        activate.assert_not_called()
        enroll.assert_not_called()
    delivery.refresh_from_db()
    assert (delivery.status, delivery.attempts, delivery.last_error_code) == ("skipped", 28200, "publication_superseded")
    assert KnowledgeProjectionDelivery.objects.get(pk=done.pk).updated_at == done.updated_at
    edition.refresh_from_db()
    old.refresh_from_db()
    assert edition.active_catalog_revision_id == active and old.status == "superseded"


def test_live_lease_and_withdrawal_are_not_retired():
    edition, *_ = fixture_source(1)
    old = CatalogPublicationRevision.objects.create(edition=edition, revision=2, status="superseded")
    event, delivery = waiting_event(edition, old)
    event.status, event.lease_token = "processing", uuid4()
    event.lease_expires_at = timezone.now() + timedelta(minutes=5)
    event.save()
    assert process_knowledge_event(event.pk).lease_token == event.lease_token
    delivery.refresh_from_db()
    assert delivery.status == "pending"
    withdrawal, _ = waiting_event(edition, old, kind="catalog_withdrawn", attempts=0)
    assert process_knowledge_event(withdrawal.pk).status == "pending"


def test_waiting_at_smallint_limit_can_still_finish(settings, django_capture_on_commit_callbacks):
    edition, *_ = fixture_source(1)
    event, delivery = waiting_event(edition, None, attempts=32767)
    settings.DISCOVERY_ENABLED = True
    with patch("catalog.discovery_signals._wake") as wake:
        with django_capture_on_commit_callbacks(execute=True):
            result = process_knowledge_event(event.pk)
        assert result.status == "pending" and result.attempts == 32767
        delivery.refresh_from_db()
        assert delivery.attempts == 32767
        wake.assert_not_called()
        ProjectionState.objects.create(object_type="work", object_id=event.object_id,
            projection_type="semantic", source_revision=3, projected_revision=3, status="current")
        with django_capture_on_commit_callbacks(execute=True):
            assert process_knowledge_event(event.pk).status == "completed"
        wake.assert_called_once()


def test_data_edits_still_wake_discovery(settings, django_capture_on_commit_callbacks):
    edition, *_ = fixture_source(1)
    event, _ = waiting_event(edition, None)
    settings.DISCOVERY_ENABLED = True
    with patch("catalog.discovery_signals._wake") as wake, django_capture_on_commit_callbacks(execute=True):
        event.payload = {"changed": True}
        event.save(update_fields=["payload", "updated_at"])
        edition.save(update_fields=["state", "updated_at"])
    assert wake.call_count == 2


def change(work, revision):
    return DomainChangeEvent.objects.create(object_type="work", object_id=work.pk,
        canonical_revision=revision, change_kind="update", processed_at=timezone.now(),
        idempotency_key=str(uuid4()))


def test_terminal_jobs_do_not_consume_recovery_budget_or_block_new_revisions():
    for status in ["failed", "canceled"]:
        work = Work.objects.create(title="Historical source")
        event = change(work, 1)
        ProcessingJob.objects.create(job_type="projection_refresh", status=status,
            idempotency_key=_event_idempotency_key(event), max_attempts=3,
            attempt=3 if status == "failed" else 0,
            error_code="publication_superseded" if status == "canceled" else "projection_partial_failure")
        ProjectionState.objects.create(object_type="work", object_id=work.pk,
            projection_type="public", status="stale", source_revision=1)
    with patch("catalog.services.projection_refresh._schedule_recovery_event") as schedule:
        assert reconcile_projection_runtime(limit=1)["objects_scheduled"] == 0
        schedule.assert_not_called()
    next_event = change(work, 2)
    with patch("catalog.services.projection_refresh._schedule_job_capability"):
        assert reconcile_projection_runtime(limit=1)["objects_scheduled"] == 1
        assert ProcessingJob.objects.get(idempotency_key=_event_idempotency_key(next_event)).status == "pending"
        retried = queue_projection_refresh(target_type="work", target_id=str(work.pk),
            source_event=event, force=True)
        assert retried.status == "pending" and retried.attempt == 0


def test_retired_edition_job_does_not_hide_rollback_recovery():
    edition, *_ = fixture_source(1)
    active = edition.active_catalog_revision
    old = CatalogPublicationRevision.objects.create(edition=edition, revision=2, status="superseded")
    for revision in (active, old):
        event = DomainChangeEvent.objects.create(object_type="edition", object_id=edition.pk,
            catalog_revision=revision, canonical_revision=revision.revision, change_kind="update",
            processed_at=timezone.now(), idempotency_key=str(uuid4()))
    ProcessingJob.objects.create(job_type="projection_refresh", status="canceled",
        idempotency_key=_event_idempotency_key(event), error_code="publication_superseded")
    ProjectionState.objects.create(object_type="edition", object_id=edition.pk,
        projection_type="semantic", status="stale", source_revision=2)
    with patch("catalog.services.projection_refresh._schedule_job_capability"):
        assert reconcile_projection_runtime()["objects_scheduled"] == 1
    job = ProcessingJob.objects.get(job_type="projection_refresh", status="pending")
    assert job.stats["source_event"]["catalog_revision_id"] == str(active.pk)
    assert job.stats["superseded_event_id"] == str(event.pk)


def test_waiting_claim_checks_provenance_and_wakes_when_executor_returns():
    from django.db import connection
    from catalog.models import CapabilityDemand, CapabilityExecutor, EvidenceSpan
    from common.task_runtime import _stale_demand_reason, reconcile_capability_runtime

    edition, *_ = fixture_source(1)
    span = EvidenceSpan.objects.get(document_revision=edition.active_catalog_revision.document_revision)
    claim = CapabilityDemand.objects.create(
        capability="llm_small", owner_type="evidence_span", owner_key=str(span.pk),
        state="waiting_for_capability", idempotency_key=str(uuid4()),
        payload={"task_kind": "claim_extraction", "evidence_span_id": str(span.pk)},
    )
    other = CapabilityDemand.objects.create(
        capability="projection", owner_type="other", owner_key="non-uuid",
        state="ready", idempotency_key=str(uuid4()),
    )
    mismatched = CapabilityDemand.objects.create(
        capability="llm_small", owner_type="evidence_span", owner_key=str(span.pk),
        state="waiting_for_capability", idempotency_key=str(uuid4()),
        payload={"task_kind": "claim_extraction", "evidence_span_id": str(uuid4())},
    )
    with patch("common.task_runtime._stale_demand_reason", wraps=_stale_demand_reason) as checked:
        reconcile_capability_runtime()
        if connection.vendor == "postgresql":
            assert claim.pk not in {call.args[0].pk for call in checked.call_args_list}
    claim.refresh_from_db()
    other.refresh_from_db()
    mismatched.refresh_from_db()
    assert claim.state == other.state == "waiting_for_capability"
    assert mismatched.state == "canceled"
    CapabilityExecutor.objects.create(executor_id="local-test", kind="mac_native", status="online",
        capabilities=["llm_small"], heartbeat_expires_at=timezone.now() + timedelta(minutes=1))
    reconcile_capability_runtime()
    claim.refresh_from_db()
    assert claim.state == "ready"


def test_desk_keeps_retired_history_without_inviting_retry(admin_user, api_client):
    from catalog.services.publication_desk import desk
    from tests.test_publication_invariants_v305 import published_edition

    edition, current = published_edition("Active after rollback")
    serving, _ = waiting_event(edition, current)
    serving.status = "completed"
    serving.save(update_fields=["status"])
    old = CatalogPublicationRevision.objects.create(edition=edition, revision=2, status="superseded")
    event, _ = waiting_event(edition, old)
    process_knowledge_event(event.pk)
    row = next(row for row in desk(edition)["events"] if row["id"] == str(event.pk))
    assert row["status"] == "superseded" and "已停止" in row["detail"]
    api_client.force_authenticate(admin_user)
    status = api_client.get(f"/api/catalog/admin/editions/{edition.pk}/knowledge-status/")
    assert status.status_code == 200 and status.data["event_id"] == str(serving.pk)
    assert not status.data["can_retry"]
