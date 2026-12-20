"""Prepare one explicitly selected reader/document pair in memory. No network or filesystem writes."""
import base64
import hashlib
import hmac
import json
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from rest_framework.exceptions import PermissionDenied, ValidationError

from reading.models import Annotation, Bookmark
from reading.privacy import command_owner, require_retention
from reading.serializers import AnnotationSerializer, BookmarkSerializer
from reading.services import readable_assets_for_user


def _rows(serializer_type, rows, owner):
    from types import SimpleNamespace
    serializer = serializer_type(context={"request": SimpleNamespace(user=owner)})
    # Only include the fields used in the reader. Don't export another copy of each work card.
    serializer.fields.pop("work")
    data = []
    for item in rows.select_related("page").order_by("-updated_at", "pk")[:1001]:
        if len(data) == 1000 or item.page.asset_id != item.asset_id:
            raise ValidationError("记录过多或页码不一致，未生成快照。")
        data.append(serializer.to_representation(item))
    return data


@transaction.atomic
def prepare_reader(user, asset_id, key, previous=None):
    owner = command_owner(user)
    require_retention(owner, "personal_notes")
    asset = readable_assets_for_user(owner).filter(pk=asset_id).select_related(
        "edition__active_catalog_revision__document_revision").first()
    if not asset:
        raise PermissionDenied("无法核对原阅读权限。")
    revision = asset.edition.active_catalog_revision
    if (not revision or not revision.document_revision_id or revision.reader_asset_id != asset.pk
            or not asset.sha256 or asset.sha256 != revision.document_revision.source_checksum):
        raise ValidationError("阅读版本已变更。")
    notes = _rows(AnnotationSerializer, Annotation.objects.filter(user=owner, asset=asset), owner)
    marks = _rows(BookmarkSerializer, Bookmark.objects.filter(user=owner, asset=asset), owner)
    payload = json.dumps({"notes": notes, "bookmarks": marks}, ensure_ascii=False,
                         allow_nan=False, cls=DjangoJSONEncoder, separators=(",", ":")).encode()
    if len(payload) > 1024 * 1024 or len(key) != 32:
        raise ValidationError("快照超出大小限制或密钥配置有误。")
    identity = ["stl.reader.v1", str(owner.pk), owner.token_version, str(asset.pk),
                str(revision.document_revision_id), asset.sha256]
    iv = os.urandom(12)
    aad = json.dumps(identity, separators=(",", ":")).encode()
    stamp = hmac.digest(key, aad + payload, "sha256").hex()
    if previous and previous["stamp"] == stamp:
        return {"hash": previous["hash"], "stamp": stamp, "note_ids": [item["id"] for item in notes]}
    blob = iv + AESGCM(key).encrypt(iv, payload, aad)
    return {"hash": hashlib.sha256(blob).hexdigest(), "sealed": base64.b64encode(blob).decode(), "stamp": stamp,
            "note_ids": [item["id"] for item in notes]}
