"""The native reader shares STL's current task scope and per-account incident receipts."""

import pytest
from django.contrib.auth import get_user_model
from catalog.models import HealthIncident
from catalog.services.editorial_issues import EditConflict
from catalog.services.operations import acknowledge, incident_rows
from catalog.services.operations_runs import run_detail, run_list
from ingestion.models import ProcessingJob


@pytest.fixture
def operator(db):
    return get_user_model().objects.create_user(
        username="local-ops", email="local-ops@example.invalid", role="admin"
    )


def test_current_history_and_real_page_count(operator):
    running = ProcessingJob.objects.create(
        job_type="text_extraction",
        status="running",
        stats={"completed_pages": 2, "total_pages": 7},
    )
    ProcessingJob.objects.create(job_type="document_structure", status="succeeded")
    ProcessingJob.objects.create(job_type="editorial_assistance", status="running")
    assert run_list(operator, {})["total"] == 1
    assert run_list(operator, {"scope": "history"})["total"] == 2
    row = run_detail(operator, "processing_job", running.pk)["run"]
    assert row["progress"] == {"done": 2, "total": 7, "unit": "页"}


def test_incident_read_is_private_and_checks_episode(operator, tmp_path, monkeypatch):
    monkeypatch.setenv("STL_OPERATIONS_STATE", str(tmp_path / "host.json"))
    from django.utils import timezone

    event = HealthIncident.objects.create(
        incident_key="native-test", probe_key="worker", severity="critical"
    )
    episode = incident_rows({}, actor=operator)["rows"][0]["episode"]
    first = acknowledge(operator, "health", event.pk, episode)
    assert first == acknowledge(operator, "health", event.pk, episode)
    colleague = get_user_model().objects.create_user(
        username="other-local-ops", email="other-ops@example.invalid", role="admin"
    )
    assert incident_rows({}, actor=colleague)["rows"][0]["read_at"] is None
    event.status, event.resolved_at = "resolved", timezone.now()
    event.save()
    with pytest.raises(EditConflict):
        acknowledge(operator, "health", event.pk, episode)


@pytest.mark.django_db
def test_compilation_board_distinguishes_version_review_and_waiting(operator):
    from types import SimpleNamespace
    from catalog.services.operations_review import phase

    run = SimpleNamespace(document_revision_id="r1", status="waiting")
    assert phase(None, "r1", 0) == "new"
    assert phase(run, "r2", 0) == "stale"
    assert phase(run, "r1", 1) == "review"
    assert phase(run, "r1", 0) == "waiting"
    run.status = "failed"
    assert phase(run, "r1", 0) == "failed"


def test_review_desk_is_read_only_and_pinned_to_published_sources(operator):
    from catalog.services.operations_desk import display
    from tests.test_discovery_sessions_v308 import fixture_source
    from catalog.models import CurationRun

    edition, _, _, _ = fixture_source(count=2)
    def view(route, **params):
        return display({"route": route, **params}, operator, None, {})

    result = view("collectionReview", filter="new")
    assert result["groups"][0]["rows"][0]["link"]["key"] == str(edition.pk)
    detail = view("chapterReview", key=str(edition.pk))
    assert str(edition.active_catalog_revision.document_revision_id) in detail["note"]
    assert not view("parallelPages", query="正式检索材料 1 | 正式检索材料 2")["groups"]
    assert not CurationRun.objects.exists()


def test_review_desk_denies_reader(reader_user):
    from catalog.services.operations_desk import display
    from rest_framework.exceptions import PermissionDenied
    with pytest.raises(PermissionDenied):
        display({"route": "collectionReview"}, reader_user, None, {})
