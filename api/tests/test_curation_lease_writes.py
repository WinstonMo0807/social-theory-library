"""Late workers must preserve the current run, source receipts and drafts."""
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest
from django.db import connections, DatabaseError
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from catalog import intelligence_tasks, models
from catalog.services import intelligence as runner
from common.task_runtime import register_executor_heartbeat, claim_specific_demand
from tests.test_compilation_plan import config
from tests.test_knowledge_core import source


@pytest.fixture
def run_and_demand(source, admin_user):
    run = models.CurationRun.objects.create(work=source.asset.edition.work, edition=source.asset.edition,
        document_revision=source, created_by=admin_user, request_id=uuid4(), status="running")
    demand = models.CapabilityDemand.objects.create(owner_type="curation_run", owner_key=str(run.pk),
        capability="llm_large", idempotency_key=f"curation:{run.pk}:{run.version}", state="ready",
        payload={"task_kind": "curation_run", "run_id": str(run.pk), "version": run.version})
    run.demand = demand
    run.save(update_fields=["demand"])
    return run, demand


def acquire(demand):
    name = "stl-intelligence-single"
    register_executor_heartbeat(executor_id=name, capabilities=["llm_large"], kind="nas",
        concurrency=1, ttl_seconds=600, metadata={"task_kinds": ["curation_run"]})
    lease = claim_specific_demand(demand.pk, executor_id=name, lease_seconds=600)
    assert lease
    return lease


def test_late_task_failure_preserves_reclaimed_run(run_and_demand, monkeypatch):
    run, demand = run_and_demand
    def replaced_worker(current, config, lease):
        models.CapabilityDemand.objects.filter(pk=demand.pk).update(lease_expires_at=timezone.now()-timedelta(seconds=1))
        replacement = acquire(demand)
        assert replacement.lease_token != lease.lease_token
        runner._update_progress(current, replacement, status="running", stage=5, error={})
        raise RuntimeError("late exception")
    monkeypatch.setattr(runner, "execute", replaced_worker)
    intelligence_tasks.execute_curation.run(str(run.pk), run.version)
    run.refresh_from_db()
    demand.refresh_from_db()
    assert (run.status, run.stage, run.error, demand.state) == ("running", 5, {}, "claimed")


def test_duplicate_delivery_keeps_failed_run_and_error(run_and_demand):
    run, demand = run_and_demand
    models.CapabilityDemand.objects.filter(pk=demand.pk).update(state="failed")
    models.CurationRun.objects.filter(pk=run.pk).update(status="failed", error={"code": "original_error"})
    intelligence_tasks.execute_curation.run(str(run.pk), run.version)
    run.refresh_from_db()
    assert (run.status, run.error) == ("failed", {"code": "original_error"})


def test_wrong_executor_and_expired_lease_preserve_receipt(run_and_demand):
    run, demand = run_and_demand
    lease = acquire(demand)
    entry = runner._save_artifact(run, 1, "source", {}, {"ok": 1}, lease=lease)
    with pytest.raises(ValidationError, match="租约"):
        runner._save_artifact(run, 1, "source", {}, {"wrong": 1}, lease=replace(lease, executor_id="another"))
    models.CapabilityDemand.objects.filter(pk=demand.pk).update(lease_expires_at=timezone.now()-timedelta(seconds=1))
    with pytest.raises(ValidationError, match="租约"):
        runner._update_progress(run, lease, stage=8)
    entry.refresh_from_db()
    run.refresh_from_db()
    assert entry.output == {"ok": 1} and run.stage == 1


@pytest.mark.postgres_integration
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("provider_fails", [True, False])
def test_demand_and_run_locked_at_receipt_write(run_and_demand, monkeypatch, provider_fails):
    if connections["default"].vendor != "postgresql":
        pytest.skip("independent row locks require PostgreSQL")
    run, demand = run_and_demand
    lease = acquire(demand)
    from ingestion.services.ai_client import AIResult
    def answer(*args, **kwargs):
        if provider_fails:
            raise RuntimeError("model call failed")
        return AIResult({"ok": True}, "local", "fixture", "v1", 1, 1, {})
    monkeypatch.setattr(runner, "map_analysis", answer)
    monkeypatch.setattr(runner, "prepare_call", lambda *args: ("prompt", {}, {}, None, False))
    original = models.CurationArtifact.objects.update_or_create
    locked = []
    def check_locks(**kwargs):
        # A second, independent connection must see a real lock on both rows.
        other = connections["default"].copy()
        try:
            for row in (demand, run):
                with pytest.raises(DatabaseError) as caught, other.cursor() as cursor:
                    cursor.execute(f"SELECT id FROM {row._meta.db_table} WHERE id=%s FOR UPDATE NOWAIT", [row.pk])
                cause = caught.value.__cause__
                assert getattr(cause, "sqlstate", None) == "55P03" or getattr(cause, "pgcode", None) == "55P03"
                locked.append(row.pk)
        finally:
            other.close()
        return original(**kwargs)
    monkeypatch.setattr(models.CurationArtifact.objects, "update_or_create", check_locks)
    args = (run, 3, "fold:0", {}, "prompt", {}, config(), lease)
    if provider_fails:
        with pytest.raises(RuntimeError, match="model call failed"):
            runner._model_artifact(*args)
    else:
        runner._model_artifact(*args)
    assert locked == [demand.pk, run.pk]
    assert run.artifacts.get().status == ("failed" if provider_fails else "succeeded")


def test_recovery_requeues_only_expired_provider_work_once(run_and_demand, monkeypatch, django_capture_on_commit_callbacks):
    from catalog.services.knowledge_automation import recover_interrupted_runs

    run, demand = run_and_demand
    acquire(demand)
    old = timezone.now() - timedelta(hours=1)
    models.CurationRun.objects.filter(pk=run.pk).update(updated_at=old)
    sent = []
    monkeypatch.setattr(intelligence_tasks.execute_curation, "apply_async", lambda **kwargs: sent.append(kwargs))
    with django_capture_on_commit_callbacks(execute=True):
        recover_interrupted_runs()
    assert not sent
    models.CapabilityDemand.objects.filter(pk=demand.pk).update(lease_expires_at=old)
    with django_capture_on_commit_callbacks(execute=True):
        recover_interrupted_runs()
        recover_interrupted_runs()
    assert sent == [{"args": [str(run.pk), run.version], "queue": "intelligence"}]
    run.refresh_from_db()
    assert run.demand_id == demand.pk and run.status == "running"
