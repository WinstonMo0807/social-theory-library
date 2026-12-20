"""Apply a cloud operation inside the caller's locked account and receipt transaction."""
from types import SimpleNamespace
from uuid import UUID

from django.utils.dateparse import parse_datetime
from ingestion.models import AuditEvent
from reading import research
from reading.models import Annotation, Bookmark, ReadingProgress, ReadingHistory, SavedItem
from reading.privacy import require_retention
from reading.serializers import (AnnotationSerializer, BookmarkSerializer, ReadingProgressSerializer,
                                 ReadingHistorySerializer, SavedItemSerializer)
from reading.services import readable_assets_for_user, ensure_saved_work_progress
from reading.views import AnnotationViewSet

from .continuity import ACTION, require
from .continuity_snapshot import row_version


def apply_reader(actor, event, row, after):
    body = event["body"]
    resource, method, values = body["resource"], body["method"], body["values"]
    asset, work = event["asset"], event["work"]
    uid, slot = body["id"], body["slot"]
    require(str(UUID(uid)) == uid and str(UUID(slot)) == slot and
            row["series"] == f"reader:{actor.pk}:{resource}:{slot}")
    require(readable_assets_for_user(actor).filter(pk=asset,sha256=event["sha"],
            edition_id=event["edition"],access_status__in=["registered","public"]).exists())
    model, serializer = {
        "annotations": (Annotation, AnnotationSerializer), "bookmarks": (Bookmark, BookmarkSerializer),
        "progress": (ReadingProgress, ReadingProgressSerializer), "history": (ReadingHistory, ReadingHistorySerializer),
        "saved": (SavedItem, SavedItemSerializer),
    }[resource]
    if model in (Annotation, Bookmark):
        require_retention(actor, "personal_notes")
    if model is ReadingHistory:
        require_retention(actor, "reading_history")
    request = SimpleNamespace(user=actor)
    target = {"work_id":work} if model is SavedItem else {"asset_id":asset}
    records = model.objects.select_for_update().filter(user=actor, **target)
    current = records.first() if model in (ReadingProgress,SavedItem) else records.filter(pk=uid).first()
    expected = body["expected"]
    if expected and len(expected)==36:
        previous = AuditEvent.objects.get(action=ACTION, actor=actor, request_id=expected,
                                          object_type="continuity.reader")
        require(row["parent"]==expected and current and previous.after["record"]==str(current.pk))
        expected = previous.after["version"]
    if current and not expected and model is ReadingProgress:
        # Saving a book can create an initial progress row in this same replay.
        require(AuditEvent.objects.filter(action=ACTION,actor=actor,object_type="continuity.reader",
                after__seed=row_version(current),after__epoch=event["epoch"]).exists())
    else:
        require(expected == (row_version(current) if current else ""))
    if current and model is not ReadingProgress:
        require(str(current.pk)==uid)
    if model is Bookmark:
        require(slot==(str(current.page_id) if current else values["page"]))
    elif model is SavedItem:
        require(slot==work)
    elif model is ReadingProgress:
        require(slot==asset)
    else:
        require(slot==uid)
    if method=="DELETE":
        require(current and model in (Annotation, Bookmark, SavedItem) and not values)
        if model is Annotation:
            view = AnnotationViewSet()
            view.request = request
            view._privacy_contexts = research.memory_contexts(actor,lock=True)
            view.perform_destroy(current)
        else:
            current.delete()
        return
    if method=="PATCH":
        require(current and model in (Annotation, Bookmark) and values and
                set(values) <= ({"label"} if model is Bookmark else {"body","color","tags"}))
    else:
        require(method=="POST" and (not current or model in (ReadingProgress,ReadingHistory)))
        require(values.get("work")==work if model is SavedItem else values.get("asset")==asset)
        if model is Annotation:
            require(values["request_id"]==uid==row["operation"])
    form = serializer(instance=current if method=="PATCH" else None, data=values, partial=method=="PATCH",
                      context={"request":request})
    form.is_valid(raise_exception=True)
    if model is SavedItem:
        item = SavedItem.objects.create(id=uid,user=actor,**form.validated_data)
        had_progress = ReadingProgress.objects.filter(user=actor,asset__edition__work_id=work).exists()
        progress = ensure_saved_work_progress(user=actor,work=item.work, fallback_asset=form._validated_reader_asset)
        if progress and not had_progress:
            after.update(seed=row_version(progress),epoch=event["epoch"])
    elif model is ReadingHistory:
        # Session boundaries were chosen when the page was read, not when the Mac restarted.
        if current:
            item = current
            item.page_index = form.validated_data["page_index"]
            item.session_seconds += form.validated_data["session_seconds"]
            item.save(update_fields=["page_index","session_seconds","updated_at"])
        else:
            item = ReadingHistory.objects.create(id=uid,user=actor,**form.validated_data)
        clock = parse_datetime(row["created"])
        ReadingHistory.objects.filter(pk=item.pk).update(updated_at=clock,**({} if current else {"created_at":clock}))
        item.refresh_from_db()
    else:
        item = form.save(**({"id":uid} if model is Bookmark and not current else {}))
    after.update(record=str(item.pk),version=row_version(item))
