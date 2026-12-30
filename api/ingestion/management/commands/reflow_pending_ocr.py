"""Replay geometry for a partially processed, unpublished upload at a checkpoint."""

import json
from collections import Counter

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from catalog.models import Edition, Page, PublicationState
from catalog.services.document_intelligence import document_asset_is_published
from ingestion.models import AuditEvent, ProcessingJob
from ingestion.services.catalog_ocr import ensure_source_current
from ingestion.services.extract import ExtractedBlock, ExtractedPage, persist_page_batch
from ingestion.services.ocr_layout import LAYOUT_VERSION, arrange_ocr_blocks
from ingestion.services.processing import ocr_page_selection


def replay(page):
    blocks = [ExtractedBlock(b.order, b.text, b.bbox, b.block_type, b.confidence)
              for b in page.blocks.all()]
    if not blocks or "\n\n".join(b.text for b in blocks) != page.text:
        return None
    before = [(b.text, b.bbox, b.block_type) for b in blocks]
    layout = arrange_ocr_blocks(blocks, page.width, page.height)
    if layout == "original" or before == [(b.text, b.bbox, b.block_type) for b in blocks]:
        return None
    return ExtractedPage(
        index=page.index, printed_label=page.printed_label, chapter_title=page.chapter_title,
        width=page.width, height=page.height, text="\n\n".join(b.text for b in blocks),
        source=page.text_source, confidence=page.confidence, blocks=blocks,
        label_source=page.label_source, label_confidence=page.label_confidence,
        geometry=page.geometry, ocr_metadata={"layout": layout, "layout_version": LAYOUT_VERSION},
    )


class Command(BaseCommand):
    help = "Dry run by default. Replay completed OCR blocks of one paused draft intake; never publish or resume."

    def add_arguments(self, parser):
        parser.add_argument("--job", required=True)
        parser.add_argument("--sha256", required=True)
        parser.add_argument("--apply", action="store_true")

    @transaction.atomic
    def handle(self, *args, **options):
        query = ProcessingJob.objects.filter(pk=options["job"], job_type="ocr", upload_item__isnull=False)
        edition_id = query.values_list("edition_id", flat=True).first()
        if not edition_id:
            raise CommandError("没有找到上传识别任务。")
        if options["apply"]:
            Edition.objects.select_for_update().get(pk=edition_id)
            query = query.select_for_update(of=("self",))
        job = query.select_related("edition", "asset", "upload_item").get(edition_id=edition_id)
        asset = job.asset
        if (job.edition.state != PublicationState.DRAFT or job.edition.active_catalog_revision_id
                or not asset or asset.sha256 != options["sha256"] or not asset.is_current
                or job.upload_item.edition_id != edition_id or not asset.sha256
                or job.status not in {"running", "pending", "paused"} or job.stats.get("requested_mode")
                or document_asset_is_published(asset)):
            raise CommandError("只允许处理来源匹配、尚未完成的未发布上传草稿。")
        if options["apply"] and job.status != "paused":
            raise CommandError("写入前请先暂停该任务并等待当前页落盘。")
        ensure_source_current(job)
        _, targets, _ = ocr_page_selection(asset, job)
        pages = asset.pages.filter(
            text_source=Page.TextSource.OCR, index__in=targets,
            is_text_manual=False, manual_text_revision__isnull=True, reviewed_text_revision__isnull=True,
        ).prefetch_related("blocks").order_by("index")
        models = dict(job.stats.get("page_models") or {})
        changed = []
        for page in pages.iterator(chunk_size=32):
            metadata = models.get(str(page.index)) or {}
            if metadata.get("layout_version") == LAYOUT_VERSION:
                continue
            result = replay(page)
            if result:
                changed.append(result)
                models[str(page.index)] = {**(metadata or {"legacy": True}), **result.ocr_metadata}
        counts = dict(Counter(p.ocr_metadata["layout"] for p in changed))
        report = {"job": str(job.pk), "changed": len(changed), "layouts": counts,
                  "version": LAYOUT_VERSION, "apply": options["apply"]}
        if options["apply"] and changed:
            persist_page_batch(asset, changed)
            job.stats = {**job.stats, "page_models": models}
            job.save(update_fields=["stats", "updated_at"])
            AuditEvent.objects.create(action="ocr.reflow", object_type="processing_job",
                                      object_id=str(job.pk), after=report)
        self.stdout.write(json.dumps(report))
