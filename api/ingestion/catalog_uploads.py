"""Explicitly pair a new bibliography and a received or in-flight file."""
from uuid import UUID

from django.db import transaction
from django.db.models import CharField, Exists, OuterRef, Value
from django.db.models.functions import Cast, Coalesce, NullIf
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from catalog.editorial_read import AdminPrivateResponseMixin
from catalog.editorial_issue_views import EditorialErrorMixin
from catalog.models import Asset, CatalogingSession, Edition
from catalog.services.cataloging_sessions import OPEN_STATUSES, open_cataloging_session, CatalogingSessionConflict
from catalog.services.editorial_issues import EditConflict
from common.capabilities import Capability, has_capability
from common.permissions import CanEditMetadata
from ingestion.intake_confirmation import actor_for
from ingestion.models import AuditEvent, CatalogUploadSlot, UploadBatch, UploadItem

STOPPED = ("failed", "deleted", "withdrawn", "duplicate")


def eligible_edition(edition):
    return (edition.state == "draft" and not edition.active_catalog_revision_id
            and not edition.assets.filter(kind=Asset.Kind.ORIGINAL).exists()
            and not UploadItem.objects.filter(edition=edition).exists())


def transfer_token(item):
    return item.processing_token or str(item.pk)


def transfer_identity():
    return Coalesce(NullIf("processing_token", Value("")), Cast("pk", CharField()))


def find_item(batch_id, token):
    item = UploadItem.objects.filter(batch_id=batch_id, processing_token=token).first()
    if item is not None:
        return item
    try:
        legacy = UUID(token)
    except ValueError:
        return None
    return UploadItem.objects.filter(batch_id=batch_id, pk=legacy, processing_token="").first()


def consolidate_sessions(item, edition, actor):
    sessions = CatalogingSession.objects.select_for_update().filter(status__in=OPEN_STATUSES)
    source = sessions.filter(upload_item=item, edition__isnull=True).first()
    target = sessions.filter(edition=edition).first()
    if target and target.status == CatalogingSession.Status.PUBLISHING:
        raise CatalogingSessionConflict("此版本正在发布，无法关联文件。")
    if source and target:
        if source.status == CatalogingSession.Status.PUBLISHING or target.upload_item_id:
            raise CatalogingSessionConflict("编目状态已变化，请先核对现有任务。")
        before = source.status
        source.status = CatalogingSession.Status.ABANDONED
        source.save(update_fields=["status", "updated_at"])
        AuditEvent.objects.create(
            actor=actor, action="cataloging_session.consolidate", object_type="cataloging_session",
            object_id=str(source.pk), before={"status": before},
            after={"canonical_session": str(target.pk), "upload_item": str(item.pk)},
        )
    return open_cataloging_session(actor=actor, edition_id=edition.pk, upload_item_id=item.pk)


def settle_assignment(item_id):
    """Called on dispatch completion and selection. Only bind after preflight is idle."""
    with transaction.atomic():
        source = UploadItem.objects.only("batch_id", "processing_token").filter(pk=item_id).first()
        if not source:
            return
        slot = CatalogUploadSlot.objects.select_for_update().filter(batch_id=source.batch_id, token=transfer_token(source), edition__isnull=False).first()
        if not slot:
            return
        edition = Edition.objects.select_for_update().get(pk=slot.edition_id)
        item = UploadItem.objects.select_for_update().get(pk=item_id)
        if item.edition_id == edition.pk:
            return
        if item.dispatch_status in {"pending", "queued", "running"} or not item.file:
            return
        if item.source_filename != slot.filename:
            slot.message = "收到的文件名与选择时的记录不一致，请回到收件台核对。"
            slot.save(update_fields=["message", "updated_at"])
            return
        if (item.edition_id or item.asset_id or item.status != "needs_review" or item.workflow_state in {"archived","cancelled"} or not eligible_edition(edition)
                or not slot.selected_by or not slot.selected_by.is_active or not has_capability(slot.selected_by, Capability.EDIT_METADATA)
                or Asset.objects.filter(kind=Asset.Kind.ORIGINAL, sha256=item.sha256).exists()):
            slot.message = "文件或版本状态已变化，请到收件台核对后重新选择。"
            slot.save(update_fields=["message", "updated_at"])
            return
        try:
            with transaction.atomic():
                item.edition = edition
                item.document_type_hint = edition.work.document_type
                item.preflight_summary = {**(item.preflight_summary or {}), "intake_identity": {
                    "confirmed": True, "mode": "use_edition", "edition_id": str(edition.pk), "work_id": str(edition.work_id),
                    "next_url": f"/admin/library/works/{edition.work_id}?edition={edition.pk}", "request_id": str(slot.pk)},
                    "catalog_reconciliation": {"mode": "existing_edition", "edition_id": str(edition.pk),
                    "work_id": str(edition.work_id), "requires_review": False, "decision_source": "catalog_file_selection"}}
                item.status, item.stage_progress = "received", 25
                item.save(update_fields=["edition", "document_type_hint", "preflight_summary", "status", "stage_progress", "updated_at"])
                consolidate_sessions(item, edition, slot.selected_by)
                AuditEvent.objects.create(actor=slot.selected_by, action="catalog_file_attached", object_type="UploadItem", object_id=str(item.pk),
                                          after={"edition_id": str(edition.pk), "slot": str(slot.pk)})
                from ingestion.services.dispatch import schedule_upload_item
                schedule_upload_item(str(item.pk))
        except CatalogingSessionConflict as exc:
            slot.message = str(exc)[:240]
            slot.save(update_fields=["message", "updated_at"])


def recover_assignments(limit):
    # The worker can stop after writing its completion receipt and before binding.
    matched = CatalogUploadSlot.objects.filter(batch_id=OuterRef("batch_id"), token=OuterRef("transfer_identity"),
                                              edition__isnull=False, message="")
    candidates = UploadItem.objects.annotate(transfer_identity=transfer_identity()).filter(edition__isnull=True, status="needs_review", dispatch_status="completed").filter(Exists(matched))
    for item_id in candidates.order_by("updated_at").values_list("pk", flat=True)[:limit]:
        settle_assignment(item_id)


class SlotChoice(serializers.Serializer):
    batch = serializers.UUIDField()
    token = serializers.CharField(max_length=80)
    remove = serializers.BooleanField(default=False)


class SlotOption(serializers.Serializer):
    batch = serializers.UUIDField()
    token = serializers.CharField()
    filename = serializers.CharField()
    status = serializers.CharField()


class SlotWorkspace(serializers.Serializer):
    options = SlotOption(many=True)
    selected = SlotOption(allow_null=True)


def choice(batch, token, filename, status):
    return {"batch": str(batch), "token": token, "filename": filename, "status": status}


class CatalogUploadView(EditorialErrorMixin, AdminPrivateResponseMixin, APIView):
    permission_classes = [CanEditMetadata]
    editor_owner_methods = ("GET", "POST")

    @extend_schema(parameters=[OpenApiParameter("q", str, description="按文件名查找当前账户的收件。")], responses=SlotWorkspace)
    def get(self, request, edition_id=None):
        actor = actor_for(request)
        edition = get_object_or_404(Edition, pk=edition_id) if edition_id else None
        slots = CatalogUploadSlot.objects.filter(batch__created_by=actor)
        # Older completed uploads have no reservation. Preserve their real identity.
        items = UploadItem.objects.filter(batch__created_by=actor, batch__source="stl4-upload", edition__isnull=True, asset__isnull=True).exclude(status__in=STOPPED)
        occupied = CatalogUploadSlot.objects.filter(batch_id=OuterRef("batch_id"), token=OuterRef("transfer_identity"), edition__isnull=False)
        available = items.annotate(transfer_identity=transfer_identity(), assigned=Exists(occupied)).filter(assigned=False).order_by("-created_at")
        received = UploadItem.objects.filter(batch_id=OuterRef("batch_id"), processing_token=OuterRef("token"))
        waiting = slots.filter(edition__isnull=True).annotate(arrived=Exists(received)).filter(arrived=False).order_by("-created_at")
        query = request.query_params.get("q", "").strip()[:160]
        if query:
            waiting = waiting.filter(filename__icontains=query)
            available = available.filter(source_filename__icontains=query)
        options = []
        if not edition or eligible_edition(edition):
            options.extend(choice(s.batch_id,s.token,s.filename,"传输中或等待续传") for s in waiting[:100])
            options.extend(choice(i.batch_id,transfer_token(i),i.source_filename,"已收件" if i.status=="needs_review" else "处理中") for i in available[:100])
        slot = slots.filter(edition=edition).order_by("-updated_at").first() if edition else None
        selected = None
        if slot:
            item = find_item(slot.batch_id, slot.token)
            status = "已关联" if item and item.edition_id == edition.pk else slot.message or ("文件需处理" if item and item.status in STOPPED else "等待文件接收与核对")
            selected = choice(slot.batch_id,slot.token,slot.filename,status)
        return Response({"options":options,"selected":selected})

    @extend_schema(request=SlotChoice, responses=SlotOption)
    @transaction.atomic
    def post(self, request, edition_id=None):
        if edition_id is None:
            raise ValidationError("请先选定书目版本。")
        actor = actor_for(request, lock=True)
        form = SlotChoice(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        return Response(select_file(actor, edition_id, data))

class CatalogUploadOptions(CatalogUploadView):
    http_method_names = ["get", "head", "options"]


def select_file(actor, edition_id, data):
    batch = get_object_or_404(UploadBatch.objects.select_for_update(), pk=data["batch"], created_by=actor, source="stl4-upload")
    token = data["token"]
    item = find_item(batch.pk, token)
    slot = CatalogUploadSlot.objects.select_for_update().filter(batch=batch,token=token).first()
    if not slot and not item:
        raise ValidationError("请选择当前账户已预留或已接收的文件。")
    edition = get_object_or_404(Edition.objects.select_for_update(),pk=edition_id)
    if data["remove"]:
        if not slot or slot.edition_id != edition.pk or (item and item.edition_id):
            raise EditConflict("当前关联已变化，请刷新。")
        if item is not None:
            # The receipt itself now appears in the picker, including legacy UUID receipts.
            slot.delete()
            return choice(batch.pk,token,slot.filename,"已撤回选择")
        slot.edition = None
        slot.selected_by = None
        slot.message = ""
        slot.save(update_fields=["edition","selected_by","message","updated_at"])
        return choice(batch.pk,token,slot.filename,"已撤回选择")
    if slot and slot.edition_id == edition.pk:
        return choice(batch.pk,token,slot.filename,slot.message or "已记录")
    if (not eligible_edition(edition) or (item and (item.edition_id or item.asset_id or item.status in STOPPED))
            or (slot and slot.edition_id) or CatalogUploadSlot.objects.filter(edition=edition).exists()):
        raise EditConflict("该文件或版本已有关联，请刷新后核对。")
    slot = slot or CatalogUploadSlot(batch=batch,token=token,filename=item.source_filename)
    slot.edition = edition
    slot.selected_by = actor
    slot.save()
    if item:
        settle_assignment(item.pk)
    return choice(batch.pk,token,slot.filename,"已记录")
