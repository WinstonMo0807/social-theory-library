"""Private hot copies. Never grant access or select a different rendition here."""
from collections import defaultdict
from functools import lru_cache
from hashlib import sha256, md5
from base64 import b64encode
import logging
from hmac import compare_digest
import re
import tempfile

from django.conf import settings

from catalog.models import Asset
from catalog.services.publication_eligibility import active_asset_q
from . import edge_budget as budget

log = logging.getLogger(__name__)
PREFIX = "reading-v1/"
DIGEST = re.compile("[a-f0-9]{64}")
OBJECT = re.compile(r"reading-v1/([a-f0-9]{64})\.pdf")
WINDOW = 14


def key(digest):
    if not DIGEST.fullmatch(digest):
        raise ValueError("invalid digest")
    return PREFIX + digest + ".pdf"


def regional_opt_in(request):
    # A routing hint only. Never affects permission, even if a client spoofs it.
    country = request.headers.get("CF-IPCountry", "").upper()
    return (settings.STL_EDGE_PDF and request.get_host().split(":")[0] == "books.winstonmo.com"
            and bool(re.fullmatch("[A-Z]{2}", country)) and country not in {"CN", "XX", "ZZ"})


def eligible(anchor, asset, *, selected=False):
    if (anchor.access_status not in {"public", "registered", "inherit"}
            or asset.access_status == "restricted" or not asset.byte_size
            or (asset.access_status == "private" and asset.kind != "web_derivative")
            or asset.edition_id != anchor.edition_id or asset.status != "ready"
            or asset.validation_status != "valid" or not DIGEST.fullmatch(asset.sha256)
            or asset.page_count != anchor.page_count or not asset.page_count
            or asset.byte_size > 512_000_000):
        return False
    if anchor.pk == asset.pk:
        return anchor.kind == "normalized"
    if asset.kind == "ocr_pdf":
        details = asset.validation_details or {}
        return (details.get("visual_source_sha256") == anchor.sha256
                and details.get("source_normalized_asset_id") == str(anchor.pk)
                and details.get("geometry_status") == "validated")
    if asset.kind == "web_derivative":
        # These files are private-by-construction. Only the currently authorized
        # download selector may resolve the active bookmarked file, never an id from a caller.
        from catalog.services.outline_exports import current_download_copy
        return (asset.processor == "adopted-outline-export"
                and asset.source_asset_id == anchor.pk
                and asset.validation_details.get("source_sha256") == anchor.sha256
                and asset.validation_details.get("title_page_position_roundtrip") is True
                and (selected or current_download_copy(anchor) == asset))
    return False


def auto_copy(anchor, download=None):
    """Return only an already downloadable, validated, same-page OCR artifact."""
    from .services import validated_ocr_rendition
    from .views import _download_file_asset
    if anchor.edition.reader_rendition_policy != "auto" or anchor.edition.ocr_status != "succeeded":
        return None
    ocr = validated_ocr_rendition(anchor)
    if not ocr or not eligible(anchor, ocr):
        return None
    target = download or _download_file_asset(anchor)[0]
    if target == ocr:
        return target
    details = target.validation_details or {}
    if (target.kind == "web_derivative" and details.get("export_base_id") == str(ocr.pk)
            and details.get("export_base_sha256") == ocr.sha256 and eligible(anchor, target, selected=True)):
        return target
    return None


@lru_cache(maxsize=2)
def _manifest(path, inode, modified):
    # Writes use atomic replacement. A new inode invalidates the process-local copy.
    return budget.load("ready.json")


def ready_sizes():
    path = budget.root() / "ready.json"
    stat = path.stat()
    return _manifest(path, stat.st_ino, stat.st_mtime_ns)


def pinned_auto(anchor, requested=None, *, download=None):
    from django.core.signing import Signer
    from rest_framework.exceptions import NotFound
    # New sessions only after an on-disk verified upload. Existing pointers keep
    # the identical NAS bytes on eviction; a stale pointer must never mix revisions.
    if requested is None:
        try:
            if not settings.STL_EDGE_PDF or not ready_sizes():
                return None, ""
        except (OSError, TypeError, ValueError, budget.BudgetUnavailable):
            return None, ""
    candidate = auto_copy(anchor, download)
    if candidate:
        signature = Signer(salt="stl.reading-copy.v1").signature(
            f"{anchor.pk}:{anchor.sha256}:{candidate.pk}:{candidate.sha256}"
        )
        if requested is None:
            if observe(anchor, candidate, "", 0, selected=True):
                return candidate, signature
        elif requested.isascii() and compare_digest(requested, signature):
            return candidate, signature
    if requested is not None:
        raise NotFound("阅读副本已更新，请重新打开此书。")
    return None, ""


def observe(anchor, asset, mode, byte_count, *, selected=False):
    """Only identifiers, not users, URLs or reading positions. Never stall the reader for stats."""
    if not settings.STL_EDGE_PDF or mode == "original":
        return False
    try:
        if not eligible(anchor, asset, selected=selected):
            return False
        digest = asset.sha256
        if byte_count > 0:
            try:
                # Spread a large collection over 16 independent files. A busy volume
                # must not cause unrelated books to lose their heat observations.
                with budget.lock("heat-" + digest[0], wait=False):
                    name = f"heat-{budget.today()}-{digest[0]}.json"
                    heat = budget.load(name) if (budget.root() / name).exists() else {}
                    item = f"{anchor.pk}:{mode or 'read'}:{digest}"
                    row = heat.setdefault(item, [0, 0])
                    row[0] += 1
                    row[1] += min(byte_count, 4_194_304)
                    budget.save(name, heat, durable=False)
            except BlockingIOError:
                pass
        return ready_sizes().get(digest) == asset.byte_size
    except (OSError, KeyError, TypeError, ValueError, budget.BudgetUnavailable):
        log.warning("edge unavailable; serving authorized source", exc_info=False)
        return False


def scores():
    result = defaultdict(float)
    day = budget.today()
    for path in budget.root().glob("heat-*.json"):
        match = re.fullmatch(r"heat-(\d+)(?:-[a-f0-9])?\.json", path.name)
        if not match:
            continue
        name = path.name
        age = day - int(match.group(1))
        if not 0 <= age < WINDOW:
            continue
        for item, (calls, volume) in budget.load(name).items():
            # Declining weight with a weekly half-life. Cap any one day's influence.
            result[item] += min(volume + 65536*calls, 512_000_000) * 2 ** (-age / 7)
    return result


def candidates():
    from .views import _download_file_asset, _reader_file_asset
    heat = scores()
    requested = {tuple(name.split(":")[:2]) for name in heat}
    ids = {pk for pk, _ in requested}
    anchors = Asset.objects.filter(active_asset_q(asset_prefix=""), pk__in=ids,
        kind="normalized", status="ready", is_current=True).select_related("edition").in_bulk()
    ranking, copies = defaultdict(float), {}
    for anchor in anchors.values():
        for mode, get in (("preferred", _download_file_asset), ("read", _reader_file_asset)):
            prefix = f"{anchor.pk}:{mode}:"
            if (str(anchor.pk),mode) not in requested:
                continue
            asset, _ = get(anchor)
            score = heat.get(prefix + asset.sha256, 0)
            if mode == "read" and asset == anchor:
                preferred = auto_copy(anchor)
                if preferred:
                    score += heat.get(prefix + preferred.sha256, 0)
                    asset = preferred
            if score and eligible(anchor, asset, selected=True):
                ranking[asset.sha256] += score
                copies[asset.sha256] = asset
    return ranking, copies


def choose(weights, copies, ready, capacity=budget.HOT_BYTES):
    # New objects must amortize at least a portion of a full upload.
    def priority(k):
        return (weights[k] / copies[k].byte_size * (1.25 if k in ready else 1)
                * (1.2 if copies[k].kind in ("ocr_pdf", "web_derivative") else 1))
    chosen = {}
    for k in sorted(copies, key=lambda k: (-priority(k), k)):
        obj = copies[k]
        if k not in ready and weights[k] < min(8_000_000, obj.byte_size * 0.20):
            continue
        if obj.byte_size <= capacity:
            chosen[k] = obj
            capacity -= obj.byte_size
    return chosen


def continuity_copies(weights, copies, manifest):
    """Keep enrolled reading copies in the existing private bucket, even with no recent reads."""
    if not settings.STL_CONTINUITY_PINS:
        return choose(weights, copies, manifest)
    from .views import _reader_file_asset
    pins = budget.load("continuity-pins.json")
    if not pins or len(pins) > 2000 or not all(isinstance(v, str) and DIGEST.fullmatch(v) for v in pins.values()):
        raise budget.BudgetUnavailable("离线阅读清单不完整。")
    current = Asset.objects.filter(active_asset_q(asset_prefix=""), pk__in=pins, is_current=True,
        access_status__in=["public", "registered"]).select_related("edition__active_catalog_revision__document_revision")
    selected = {}
    count = 0
    for asset in current:
        revision = asset.edition.active_catalog_revision
        if (not eligible(asset, asset) or pins.get(str(asset.pk)) != asset.sha256
                or revision.reader_asset_id != asset.pk or not revision.document_revision_id
                or revision.document_revision.source_checksum != asset.sha256 or _reader_file_asset(asset)[0] != asset):
            raise budget.BudgetUnavailable("阅读文件或版本已变更，须核对授权清单。")
        selected[asset.sha256] = asset
        count += 1
    if count != len(pins):
        raise budget.BudgetUnavailable("离线阅读清单中有版本已不可用。")
    if sum(item.byte_size for item in selected.values()) > budget.offline_limit():
        raise budget.BudgetUnavailable("离线阅读清单超过预留容量。")
    selected.update(choose(weights, {k:v for k,v in copies.items() if k not in selected}, manifest))
    return selected


def put(client, asset):
    """One immutable object, no multipart remnants. Read the NAS once and verify before writing."""
    checksum = sha256()
    md = md5(usedforsecurity=False)
    with tempfile.TemporaryFile() as tmp, asset.file.open("rb") as source:
        while data := source.read(1024 * 1024):
            checksum.update(data)
            md.update(data)
            tmp.write(data)
            if tmp.tell() > asset.byte_size:
                raise ValueError("size regression")
        if tmp.tell() != asset.byte_size or checksum.hexdigest() != asset.sha256:
            raise ValueError("source mismatch")
        tmp.seek(0)
        client.put_object(Bucket=settings.R2_BUCKET, Key=key(asset.sha256), Body=tmp,
            ContentLength=asset.byte_size, ContentType="application/pdf", CacheControl="private, no-store",
            ContentMD5=b64encode(md.digest()).decode(), Metadata={"sha256": asset.sha256})
        head = client.head_object(Bucket=settings.R2_BUCKET, Key=key(asset.sha256))
        if (head["ContentLength"] != asset.byte_size or head["Metadata"].get("sha256") != asset.sha256
                or head["ETag"].strip('"') != md.hexdigest()):
            raise ValueError("hot copy verification failed")


def reconcile(*, apply=False):
    from ingestion.services.r2_staging import r2_client
    with budget.lock("sync", wait=False):
        client = r2_client()
        objects, stage, pending = budget.inventory(client)
        budget.check_protection(objects)
        pins = budget.protected()
        if sum(stage.values()) > budget.STAGE_BYTES:
            raise budget.BudgetUnavailable("发现未托管对象或中转超限。")
        manifest = budget.load("ready.json")
        weights, copies = candidates()
        if settings.STL_CONTINUITY_PINS:
            selected = continuity_copies({}, {}, manifest)
            pins.update({k: a.byte_size for k, a in selected.items()})
        else:
            selected = {}
        hot, offline = budget.partition(objects, pins)
        projected = {**offline, **{key(k): size for k, size in pins.items()}}
        capacity = budget.capacity(sum(projected.values()), budget.promised_space())
        selected.update(choose(weights, {k:v for k,v in copies.items() if k not in pins}, manifest, capacity))
        keep = {k: a.byte_size for k, a in selected.items()
                if objects.get(key(k)) == a.byte_size == manifest.get(k)}
        keep.update({k: size for k, size in pins.items() if objects.get(key(k)) == size == manifest.get(k)})
        stale = set(hot) - {key(k) for k in keep}
        added = 0
        if apply:
            if not settings.STL_EDGE_PDF:
                raise budget.BudgetUnavailable("未启用阅读副本。")
            if pins:
                budget.save("continuity-protected.json", pins)
            budget.save("ready.json", keep)
            # Delete only objects previously created by this manager. Never a staging object.
            for object_key in sorted(stale):
                digest = OBJECT.fullmatch(object_key).group(1)
                if digest not in manifest:
                    head = client.head_object(Bucket=settings.R2_BUCKET, Key=object_key)
                    if head["Metadata"].get("sha256") != digest:
                        raise budget.BudgetUnavailable("无法核实云端对象归属。")
                client.delete_object(Bucket=settings.R2_BUCKET, Key=object_key)
            if not pending:
                for digest, asset in selected.items():
                    if digest in keep:
                        continue
                    if added >= 4:
                        break
                    if digest not in pins and sum(v for k,v in keep.items() if k not in pins) + asset.byte_size > capacity:
                        break
                    put(client, asset)
                    keep[digest] = asset.byte_size
                    added += 1
                    budget.save("ready.json", keep)
            for f in budget.root().glob("heat-*.json"):
                match = re.fullmatch(r"heat-(\d+)(?:-[a-f0-9])?\.json", f.name)
                if match and int(match.group(1)) <= budget.today()-WINDOW:
                    f.unlink(missing_ok=True)
        hot_used = sum(v for k,v in keep.items() if k not in pins)
        return dict(applied=apply, eligible=len(copies), selected=len(selected), stale=len(stale),
                    hot_capacity=capacity, hot_bytes=hot_used, borrowed_bytes=max(0,hot_used-budget.HOT_BYTES),
                    offline_bytes=sum(offline.values()),
                    added=added, ready=len(keep), ready_bytes=sum(keep.values()), multipart=len(pending))
