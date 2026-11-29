"""Explicit recovery of legacy snapshots changed only by inferred page labels.

Never rewrites Page, DocumentRevision, existing snapshots or publication state.
An exact match of the full original checksum is required; a close text match
or a file checksum alone is insufficient.
"""
from hashlib import sha256

from django.db import transaction
from rest_framework.exceptions import PermissionDenied, ValidationError

from catalog.models import Asset, DocumentRevision, EvidenceSpan, Page, Passage
from catalog.services.document_intelligence import document_text_checksum, _document_text_checksum
from catalog.services.knowledge_sources import _store_revision_pages, digest
from common.capabilities import Capability, has_capability
from ingestion.models import AuditEvent


@transaction.atomic
def recover_blank_label_snapshot(revision, actor, *, reason, request_id):
    if not (actor and actor.is_active and has_capability(actor, Capability.VIEW_EVIDENCE)
            and has_capability(actor, Capability.EDIT_DRAFT_AUTHORITY)):
        raise PermissionDenied("需要原文查看与草稿编辑权限。")
    if not isinstance(reason, str) or not reason.strip() or not request_id:
        raise ValidationError("历史快照恢复必须记录原因和请求身份。")
    revision = DocumentRevision.objects.select_for_update().get(pk=revision.pk)
    asset = Asset.objects.select_for_update().get(pk=revision.asset_id)
    revision.asset = asset
    action = "document_revision_label_snapshot_recovered"
    existing = list(revision.page_snapshots.order_by("page_number"))
    if existing:
        audit = AuditEvent.objects.filter(action=action, object_id=str(revision.pk)).last()
        if audit and all(row.content_hash == digest(row.text) for row in existing) and audit.after.get("snapshot_digest") == digest([
                [row.page_number, row.printed_label, row.content_hash] for row in existing]):
            return existing
        raise ValidationError("已有快照不属于本恢复回执，不能覆盖。")
    if (not revision.is_active or asset.status != "ready" or asset.validation_status != "valid"
            or revision.source_checksum != asset.sha256):
        raise ValidationError("修订或保留文件身份不可验证。")
    pages = list(Page.objects.select_for_update().filter(asset=asset).order_by("index").prefetch_related("blocks"))
    list(Passage.objects.select_for_update().filter(page__asset=asset).values_list("pk", flat=True))
    if not pages or not any(page.printed_label for page in pages):
        raise ValidationError("不存在可核对的页码变动。")
    if EvidenceSpan.objects.filter(document_revision=revision).exclude(printed_page_label="").exists():
        raise ValidationError("原证据包含非空页码，不符合此恢复规则。")
    current = document_text_checksum(asset)
    historical = _document_text_checksum(asset, blank_printed_labels=True)
    if current == revision.text_checksum or historical != revision.text_checksum:
        raise ValidationError("仅恢复空白页码不能精确匹配完整历史摘要。")
    file_digest, file_bytes = sha256(), 0
    with asset.file.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            file_digest.update(block)
            file_bytes += len(block)
    if file_digest.hexdigest() != revision.source_checksum or file_bytes != asset.byte_size:
        raise ValidationError("实际保留文件与修订摘要或字节数不符。")
    rows = _store_revision_pages(revision, pages, blank_printed_labels=True)
    AuditEvent.objects.create(actor=actor, action=action, object_type="DocumentRevision",
        object_id=str(revision.pk), request_id=str(request_id)[:120],
        before={"current_page_checksum": current, "revision_checksum": revision.text_checksum,
                "existing_snapshots": 0},
        after={"policy": "blank_printed_labels_full_sha256_match_v1", "reason": str(reason)[:1200],
               "restored_checksum": historical, "file_sha256": file_digest.hexdigest(), "file_bytes": file_bytes,
               "snapshot_count": len(rows), "snapshot_digest": digest([
                   [row.page_number, row.printed_label, row.content_hash] for row in rows]),
               "current_pages_unchanged": True, "revision_unchanged": True})
    return rows
