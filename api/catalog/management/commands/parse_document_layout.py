"""Run or resume the native layout worker for whole immutable revisions."""
import time
from uuid import uuid5

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from catalog.intelligence_tasks import execute_structure
from catalog.models import CapabilityDemand, DocumentRevision
from catalog.services.document_structure import control_structure, request_structure
from catalog.services.knowledge_core import require_editor
from catalog.services.knowledge_sources import current_structure, require_revision_access
from ingestion.models import ProcessingJob


def next_pages(batches, page_count):
    """Return the first unparsed range, up to the worker's 50-page limit."""
    start = 1
    for first, last in sorted(batch["pages"] for batch in batches):
        if first > start:
            return [start, min(first - 1, start + 49, page_count)]
        start = max(start, last + 1)
        if start > page_count:
            return None
    return [start, min(start + 49, page_count)] if start <= page_count else None


class Command(BaseCommand):
    help = "用原生结构任务解析整个正文修订，复用已有页区间并保留待核范围。"

    def add_arguments(self, parser):
        parser.add_argument("revisions", nargs="+")
        parser.add_argument("--actor", required=True, help="执行此操作的编辑账户 ID")
        parser.add_argument("--retry-failed", action="store_true", help="为先前失败的解析任务发起一次重试")

    def handle(self, *args, **options):
        actor = get_user_model().objects.get(pk=options["actor"])
        require_editor(actor)
        for revision_id in options["revisions"]:
            revision = DocumentRevision.objects.select_related("asset__edition").get(pk=revision_id)
            require_revision_access(revision, actor, editorial=True)
            if not revision.asset.page_count:
                raise CommandError(f"{revision.pk} 缺少 PDF 页数")
            structure = current_structure(revision, prepare=True)
            while pages := next_pages(structure.coverage.get("parse_batches", []), revision.asset.page_count):
                key = uuid5(revision.pk, f"whole-layout:{actor.pk}:{structure.input_hash}:{pages[0]}-{pages[1]}")
                job = request_structure(revision, actor, pages=pages, request_id=key)
                while job.stats.get("retry_replacement_id"):
                    job = ProcessingJob.objects.get(pk=job.stats["retry_replacement_id"], asset=revision.asset)
                if job.status == "failed" and options["retry_failed"]:
                    job = control_structure(job.pk, actor, "retry")
                if job.status in {"running", "pending"}:
                    execute_structure.run(str(job.pk))
                job.refresh_from_db()
                while job.status in {"running", "pending"} and CapabilityDemand.objects.filter(
                    pk=job.stats["demand_id"], state="claimed", lease_expires_at__gt=timezone.now(),
                ).exists():
                    time.sleep(2)
                    job.refresh_from_db()
                if job.status != "succeeded":
                    raise CommandError(f"{revision.pk} {pages} {job.pk} {job.status} {job.error_code}")
                updated = current_structure(revision)
                if not updated or updated.pk == structure.pk:
                    raise CommandError(f"{job.pk} 未取得对应的新结构回执")
                structure = updated
                self.stdout.write(f"{revision.pk} {pages[0]}-{pages[1]} {job.pk} {job.stats.get('elapsed_ms')} ms")
            self.stdout.write(f"{revision.pk} {revision.asset.page_count} 页已解析，{structure.coverage.get('structure_status')}")
