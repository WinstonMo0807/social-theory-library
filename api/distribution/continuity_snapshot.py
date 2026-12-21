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


def _rows(serializer_type, rows, owner, *, versions=False):
    from types import SimpleNamespace
    serializer = serializer_type(context={"request": SimpleNamespace(user=owner)})
    # Only include the fields used in the reader. Don't export another copy of each work card.
    serializer.fields.pop("work")
    data = []
    for item in rows.select_related("page").order_by("-updated_at", "pk")[:1001]:
        if len(data) == 1000 or item.page.asset_id != item.asset_id:
            raise ValidationError("记录过多或页码不一致，未生成快照。")
        data.append(serializer.to_representation(item))
        if versions:
            data[-1]['_version'] = row_version(item)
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


def row_version(item):
    return hashlib.sha256(f"{item.pk}/{item.updated_at.isoformat()}".encode()).hexdigest()


def shelf_card(card):
    """Only the reader centre and notebook summary, never a second full work page."""
    if not card:
        return None
    summary = {k:card.get(k) for k in ("id", "title", "subtitle", "document_type", "language",
                                      "cover", "recommendation_image")}
    for category in ("topics", "theories"):
        summary[category] = [{"name":v.get("name"), "slug":v.get("slug")} for v in (card.get(category) or [])[:1]]
    for name in ("cover_media", "recommendation_media"):
        media = card.get(name)
        if media:
            summary[name] = {k:media.get(k) for k in ("display_uses","alt_text")}
            summary[name]["renditions"] = [dict(media["renditions"][0])] if media.get("renditions") else []
    version = card.get("edition")
    if version:
        edition = {k:version.get(k) for k in ("id", "public_slug", "publication_year", "version_label",
                                               "access_state", "readable_asset")}
        edition["contributors"] = [{"role":"author", "person":{
            k:(row.get("person") or {}).get(k) for k in ("preferred_name","scholar_slug")
        }} for row in version.get("contributors", []) if row.get("role")=="author"
           and (row.get("scope") or {}).get("kind")!="chapter" and row.get("person")]
        summary["edition"] = edition
    return summary


@transaction.atomic
def prepare_shelf(user, rule, assets, key, previous=None):
    """One private object per account. Never export unreadable assets or unpublished cards."""
    from types import SimpleNamespace
    from reading.models import SavedItem, ReadingProgress, ReadingHistory
    from reading.serializers import _reader_work_data
    from reading.privacy import retention_enabled

    owner = command_owner(user)
    ids = rule["assets"]
    if (readable_assets_for_user(owner).filter(pk__in=ids).count() != len(ids) or
            rule["note"] != retention_enabled(owner, "personal_notes") or
            rule["history"] != retention_enabled(owner, "reading_history")):
        raise PermissionDenied("阅读权限或隐私设置已变更。")
    context = {"request": SimpleNamespace(user=owner, build_absolute_uri=lambda url:url)}
    files, cards = {}, {}
    for aid in ids:
        asset = assets[aid]
        version = asset.edition
        work = str(version.work_id)
        files[aid] = dict(work=work, document=str(version.active_catalog_revision.document_revision_id),
                          sha=asset.sha256, primary=version.is_primary)
        if work not in cards:
            cards[work] = shelf_card(_reader_work_data(version.work, context))
        if rule["edit"]:
            files[aid].update(title=(cards[work] or {}).get("title") or version.work.title,
                              version=version.version_label or str(version.pk)[:8])
    shelf = dict(files=files, cards=cards, history_enabled=bool(rule["history"]),
                 progress=[], saved=[], history=[], annotations=[], bookmarks=[])
    for name, model, fields in (
        ("progress", ReadingProgress, ("asset_id","current_page","progress_ratio","last_position","updated_at")),
        ("saved", SavedItem, ("work_id","created_at")),
        ("history", ReadingHistory, ("asset_id","page_index","session_seconds","created_at","updated_at")),
    ):
        if name == "history" and not rule["history"]:
            continue
        allowed = {"work_id__in":list(cards)} if name == "saved" else {"asset_id__in":ids}
        for item in model.objects.filter(user=owner, **allowed).order_by("-updated_at","id")[:1001]:
            if len(shelf[name]) == 1000:
                raise ValidationError("阅读记录超出当前离线范围。")
            data = {k.removesuffix("_id"):getattr(item,k) for k in fields}
            shelf[name].append(dict(data, id=item.pk, _version=row_version(item)))
    if rule["note"]:
        for name, model, serializer in (("annotations",Annotation,AnnotationSerializer),
                                        ("bookmarks",Bookmark,BookmarkSerializer)):
            shelf[name] = _rows(serializer, model.objects.filter(user=owner,asset_id__in=ids),owner,versions=True)
    payload = json.dumps(shelf, ensure_ascii=False, allow_nan=False, cls=DjangoJSONEncoder,
                         separators=(",", ":")).encode()
    if len(payload)>4*1024*1024:
        raise ValidationError("个人阅读快照超出限制。")
    aad = json.dumps(["stl.shelf.v1",str(owner.pk),owner.token_version,rule["policy"]],
                     separators=(",", ":")).encode()
    stamp = hmac.digest(key, aad + payload, "sha256").hex()
    if previous and previous["stamp"] == stamp:
        return previous
    iv = os.urandom(12)
    blob = iv + AESGCM(key).encrypt(iv, payload, aad)
    return dict(hash=hashlib.sha256(blob).hexdigest(), sealed=base64.b64encode(blob).decode(), stamp=stamp)
