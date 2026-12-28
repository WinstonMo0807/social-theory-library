"""Existing capability leases; one dedicated heavy queue."""
from celery import shared_task
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from catalog.models import CurationRun
from common.task_runtime import (
    register_executor_heartbeat,
    claim_specific_demand,
    complete_demand,
    release_demand,
    configured_executor_kind,
)


@shared_task(name="catalog.knowledge.refresh_compilations", ignore_result=True, queue="intelligence")
def refresh_compilations():
    from catalog.services.knowledge_compilation import reconcile_pending
    reconcile_pending()


@shared_task(name="catalog.intelligence.refresh_source", ignore_result=True, queue="intelligence")
def refresh_source(job_id, task_id):
    from catalog.services.knowledge_source_updates import execute_source_update
    execute_source_update(job_id, task_id)


@shared_task(name="catalog.intelligence.structure", ignore_result=True, queue="structure")
def execute_structure(job_id):
    import os,time
    from django.db import transaction
    from catalog.models import CapabilityDemand
    from ingestion.models import ProcessingJob
    from catalog.services.document_structure import structure_job, parse_pdf, complete_structure
    from ingestion.services.files import materialize_field_file
    job = ProcessingJob.objects.get(pk=job_id)
    if job.status in {"succeeded","canceled"}: return
    executor_id = "stl-structure-single"
    register_executor_heartbeat(executor_id=executor_id,capabilities=["document_parse"],kind=configured_executor_kind(),
        concurrency=1,ttl_seconds=3600,metadata={"task_kinds":["document_structure"]})
    lease = claim_specific_demand(demand_id=job.stats["demand_id"],executor_id=executor_id,lease_seconds=3600)
    if not lease: return
    cleanup=None
    try:
        demand = CapabilityDemand.objects.get(pk=lease.demand_id)
        job,revision = structure_job(demand)
        job.status="running";job.started_at=timezone.now();job.save()
        path,cleanup = materialize_field_file(revision.asset.file)
        start=time.monotonic()
        parsed=parse_pdf(path,checksum=revision.source_checksum,pages=job.stats["input"]["pages"],
            artifacts_path=os.getenv("STL_DOCLING_ARTIFACTS", ""))
        # Complete under the same lease guard used by remote computation.
        with transaction.atomic():
            demand = CapabilityDemand.objects.select_for_update().get(pk=demand.pk)
            if demand.state != "claimed" or demand.lease_token != lease.lease_token or demand.lease_expires_at <= timezone.now():
                raise ValueError("结构执行租约已失效。")
            complete_structure(demand,parsed,elapsed_ms=round((time.monotonic()-start)*1000),executor_id=executor_id)
            complete_demand(demand.pk,lease.lease_token,executor_id=executor_id)
    except Exception as exc:
        if CapabilityDemand.objects.filter(pk=lease.demand_id,state="claimed",lease_token=lease.lease_token).exists():
            ProcessingJob.objects.filter(pk=job_id).exclude(status="canceled").update(status="failed",error_code="structure_failed",error_message=str(exc)[:1200])
        try: release_demand(lease.demand_id,lease.lease_token,executor_id=executor_id,error_code="structure_failed",error_message=str(exc)[:1200],retry=False)
        except ValueError: pass
    finally:
        if cleanup: cleanup()


@shared_task(name="catalog.intelligence.execute", ignore_result=True, queue="intelligence")
def execute_curation(run_id, version):
    from catalog.services.intelligence import execute, _update_progress
    from catalog.services.knowledge_compilation import run_configuration, AgentStagePending
    from ingestion.services.ai_client import (
        AIProviderRateLimited,
        AIProviderTimeout,
        AIServiceUnavailable,
    )
    from catalog.services.intelligence_remote import RemoteStagePending
    run = CurationRun.objects.filter(pk=run_id, version=version).exclude(status="canceled").first()
    if not run or run.status not in {"waiting", "waiting_resource", "waiting_executor", "running"}:
        return
    config = run_configuration(run)
    executor_id = "stl-intelligence-single"
    lease_seconds = max(int(config.timeout) + 180, 900)
    register_executor_heartbeat(executor_id=executor_id, capabilities=["llm_large","document_parse"], kind=configured_executor_kind(),
        concurrency=1, ttl_seconds=lease_seconds, metadata={"task_kinds":["curation_run"], "task_profile": config.profile_key})
    lease = claim_specific_demand(demand_id=run.demand_id, executor_id=executor_id, lease_seconds=lease_seconds)
    if not lease:
        from catalog.models import CapabilityDemand
        with transaction.atomic():
            demand = CapabilityDemand.objects.select_for_update().get(pk=run.demand_id)
            if demand.state in {"failed", "completed", "canceled"}:
                return
            if demand.state == "claimed" and demand.lease_expires_at and demand.lease_expires_at > timezone.now():
                return
            CurationRun.objects.filter(pk=run_id, version=version, demand_id=demand.pk).update(
                status="waiting_resource", updated_at=timezone.now())
        return
    try:
        run.status = "running"
        run.started_at = run.started_at or timezone.now()
        _update_progress(run, lease, status="running", started_at=run.started_at, updated_at=timezone.now())
        ordered = "ordered_owner" in run.coverage
        if (settings.MAC_ORDERED_INTAKE_PROFILE and settings.MAC_INTELLIGENCE_ENABLED
                and settings.INTELLIGENCE_EXECUTION == "local"
                and run.profile_key == settings.MAC_ORDERED_INTAKE_PROFILE
                and run.plan_version == 2 and run.stage == 1 and run.execution_mode == "provider"
                and run.scope.get("compilation_id") and run.scope.get("mode") == "whole"):
            from catalog.models import KnowledgeCompilation
            reader = getattr(settings, "MAC_ORDERED_READER", None)
            if reader and KnowledgeCompilation.objects.filter(pk=run.scope["compilation_id"],
                    latest_run=run, profile_key=run.profile_key).exists():
                from catalog.services.research import ordered_worker
                ordered_worker.execute(run, config, lease, reader)
                return
            if not ordered:
                from catalog.services.research.compilation_preflight import record
                record(run, config, lease)
        if ordered:
            raise AIServiceUnavailable("顺读执行程序或订阅配置不可用，已停在原进度。")
        execute(run,config,lease)
        complete_demand(lease.demand_id,lease.lease_token,executor_id=executor_id)
    except (RemoteStagePending, AgentStagePending):
        complete_demand(lease.demand_id,lease.lease_token,executor_id=executor_id)
    except Exception as exc:
        # Native model eviction and transient gateway failures must remain a
        # durable resource wait. Permanent authentication, configuration, and
        # schema failures still finish as failed runs.
        waiting = isinstance(exc, (AIProviderRateLimited, AIProviderTimeout))
        if isinstance(exc, AIServiceUnavailable):
            cause = exc.__cause__ or exc.__context__
            response = getattr(cause, "response", None)
            status_code = getattr(response, "status_code", None)
            waiting = status_code is None or status_code >= 500
        with transaction.atomic():
            # Release validates the persisted owner, token and expiry under lock.
            # A late exception must leave the replacement worker's state intact.
            try:
                release_demand(lease.demand_id, lease.lease_token, executor_id=executor_id,
                    error_code="resource_busy" if waiting else "curation_failed", error_message=str(exc)[:1200], retry=False)
            except ValueError:
                return
            CurationRun.objects.filter(pk=run_id, version=version, demand_id=lease.demand_id).exclude(status="canceled").update(
                status="waiting_resource" if waiting else "failed",
                error={"code": getattr(exc, "code", type(exc).__name__), "message": str(exc)[:1200]}, updated_at=timezone.now())
