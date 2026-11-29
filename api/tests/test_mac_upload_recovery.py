"""Synthetic failure windows; run with the integrated candidate, not production."""
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from django.utils import timezone

from ingestion.models import ProcessingAttempt, UploadBatch, UploadItem
from ingestion.services.dispatch import recover_ingestion_dispatches
from ingestion.tasks import _run_tracked


pytestmark = pytest.mark.django_db


def item_for(actor):
    batch = UploadBatch.objects.create(created_by=actor)
    return UploadItem.objects.create(batch=batch, source_filename="fixture.pdf", file="incoming/fixture.pdf",
        dispatch_status="queued", dispatch_task_id="stable-task",
        last_dispatched_at=timezone.now() - timedelta(hours=2))


@pytest.mark.parametrize("broker_ids,expected", [(None, 0), ({"stable-task"}, 0), (set(), 1)])
@pytest.mark.parametrize("dispatch_status", ["pending", "failed", "queued", "running"])
def test_replay_requires_broker_absence_and_preserves_identity(admin_user, django_capture_on_commit_callbacks, broker_ids, expected, dispatch_status):
    item = item_for(admin_user)
    item.dispatch_status = dispatch_status
    item.save(update_fields=["dispatch_status"])
    with patch("ingestion.services.dispatch.broker_task_ids", return_value=broker_ids), patch(
        "ingestion.services.dispatch._task_for_kind"
    ) as task, django_capture_on_commit_callbacks(execute=True):
        result = recover_ingestion_dispatches()
    item.refresh_from_db()
    assert result["scheduled"] == expected
    assert item.dispatch_task_id == "stable-task"
    assert task.return_value.apply_async.call_count == expected


def test_started_attempt_without_owner_resumes_then_deduplicates(admin_user):
    item = item_for(admin_user)
    attempt = ProcessingAttempt.objects.create(upload_item=item, stage="task_execution",
        status="started", idempotency_key="dispatch:stable-task", correlation_id="stable-task")
    task = SimpleNamespace(request=SimpleNamespace(id="stable-task", hostname="fixture"))
    processor = Mock(return_value=item)
    first = _run_tracked(task, str(item.pk), processor)
    repeat = _run_tracked(task, str(item.pk), processor)
    attempt.refresh_from_db()
    assert first["status"] == item.status
    assert repeat["status"] == "already_completed"
    assert processor.call_count == 1
    assert attempt.status == "completed" and attempt.attempt_number == 2
    assert ProcessingAttempt.objects.filter(stage="task_execution", upload_item=item).count() == 1


@pytest.mark.django_db(transaction=True)
def test_late_write_is_fenced_after_task_replacement(admin_user):
    item = item_for(admin_user)
    task = SimpleNamespace(request=SimpleNamespace(id="stable-task", hostname="fixture"))

    def processor(key):
        # Stand-in for an authorized control update by another connection.
        UploadItem.objects.filter(pk=key).update(dispatch_task_id="replacement-task")
        UploadItem.objects.filter(pk=key).update(source_filename="must-not-be-written.pdf")
        raise AssertionError("superseded execution reached the end")

    assert _run_tracked(task, str(item.pk), processor)["status"] == "superseded"
    item.refresh_from_db()
    assert item.source_filename == "fixture.pdf"
    assert item.dispatch_task_id == "replacement-task"


def test_duplicate_inside_live_execution_does_not_reenter(admin_user):
    item = item_for(admin_user)
    task = SimpleNamespace(request=SimpleNamespace(id="stable-task", hostname="fixture"))
    duplicate_processor = Mock()

    def processor(key):
        assert _run_tracked(task, key, duplicate_processor)["status"] == "already_running"
        return UploadItem.objects.get(pk=key)

    _run_tracked(task, str(item.pk), processor)
    duplicate_processor.assert_not_called()
