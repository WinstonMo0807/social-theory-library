"""Single Mac shared by Gunicorn/Celery. Do not put counters on a NAS or in a user session."""
import json
import os
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from django.conf import settings


class BudgetUnavailable(RuntimeError):
    pass


# Decimal GB. Upload staging is isolated. Only evictable hot copies can borrow idle reserve.
HOT_BYTES = 6_000_000_000
STAGE_BYTES = 1_000_000_000
OFFLINE_BYTES = 3_000_000_000
OFFLINE_PREFIX = "continuity-v1/"
OFFLINE_OBJECT = re.compile(r"continuity-v1/[a-f0-9]{64}")
DAILY_AI = 160
PER_ADMIN = 40


def root():
    path = getattr(settings, "STL_EDGE_STATE", "")
    if not path or not Path(path).is_absolute() or not Path(path).is_dir():
        raise BudgetUnavailable("未配置本机额度记录。")
    return Path(path)


@contextmanager
def lock(name, *, wait=True):
    import fcntl
    with (root() / (name + ".lock")).open("a") as fp:
        fcntl.flock(fp, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        yield


def save(name, data, *, durable=True):
    with tempfile.NamedTemporaryFile("w", dir=root(), delete=False) as fp:
        try:
            json.dump(data, fp, separators=(",", ":"), allow_nan=False)
            fp.flush()
            if durable:
                os.fsync(fp.fileno())
            os.replace(fp.name, root() / name)
        finally:
            Path(fp.name).unlink(missing_ok=True)


def load(name):
    value = json.loads((root() / name).read_text())
    if not isinstance(value, dict):
        raise BudgetUnavailable("额度记录不完整。")
    return value


def today():
    return int(datetime.now(timezone.utc).timestamp() // 86400)


def reserve(kind, amount=1, *, actor=None, observe=False):
    """Reserve BEFORE work, never refund timeouts. Rolling 32 days covers billing boundaries."""
    if kind not in ("a", "b", "ai") or amount <= 0:
        raise ValueError("Invalid counter")
    with lock("budget"):
        state = load("budget.json")
        day = today()
        if state.get("schema") != 1 or state["day"] > day:
            raise BudgetUnavailable("额度记录或时间异常。")
        state["day"] = day
        buckets = state["usage"]
        for key in list(buckets):
            if int(key) < day - 31:
                del buckets[key]
        row = buckets.setdefault(str(day), {})
        if kind == "ai":
            if not actor:
                raise ValueError("Missing administrator")
            who = "admin:" + str(actor)
            remaining = min(DAILY_AI - row.get(kind, 0), PER_ADMIN - row.get(who, 0))
            if row.get("ai_stop"):
                remaining = 0
            if row.get("dialog"):
                from .intelligent_budget import _read
                remaining = min(remaining, _read(actor)[-1])
            remaining = max(0, remaining)
        else:
            # Presigned parts include a retry allowance. Worker bindings do not go
            # through this ledger and must be included in account-wide monitoring.
            remaining = {"a": 400000, "b": 1000000}[kind] - sum(r.get(kind, 0) for r in buckets.values())
        if observe:
            return max(0, remaining)
        if remaining < amount:
            raise BudgetUnavailable("已达免费保护上限。")
        row[kind] = row.get(kind, 0) + amount
        if kind == "ai":
            row[who] = row.get(who, 0) + amount
        save("budget.json", state)
        return remaining - amount


def charge_s3(request, **kwargs):
    # botocore before-send runs for retries too. Lists are Class A even though GET.
    if request.method == "DELETE":
        return
    kind = "b" if request.method == "HEAD" or (
        request.method == "GET" and "list-type=" not in request.url
        and "uploadId=" not in request.url and "uploads" not in request.url.split("?")[-1]
    ) else "a"
    try:
        reserve(kind)
    except (OSError, ValueError, TypeError, KeyError, BudgetUnavailable) as exc:
        from ingestion.services.r2_staging import R2UploadCapacityError
        raise R2UploadCapacityError("R2 额度暂时不可用，请选择书库中转。") from exc


def offline_limit():
    other = getattr(settings, "STL_CONTINUITY_OTHER_BYTES", 0)
    if type(other) is not int or not 0 <= other <= OFFLINE_BYTES:
        raise BudgetUnavailable("其他桶用量配置无效。")
    return OFFLINE_BYTES - other


def capacity(offline_bytes, promised=0):
    """Only count physically distinct objects. Promised includes the next release in progress."""
    limit = offline_limit()
    if not 0 <= max(offline_bytes, promised) <= limit or min(offline_bytes, promised) < 0:
        raise BudgetUnavailable("离线必需数据超过可用额度，保留上次完整版本。")
    return HOT_BYTES + limit - max(offline_bytes, promised)


def promised_space():
    path = root() / "continuity-reservation.json"
    value = load(path.name)["bytes"] if path.exists() else 0
    if type(value) is not int or value < 0:
        raise BudgetUnavailable("离线预留容量无效。")
    return value


def protected():
    """Durable protection survives a restart, a disabled sync job and a partial publish."""
    path = root() / "continuity-protected.json"
    pins = load(path.name) if path.exists() else {}
    if any(not re.fullmatch("[a-f0-9]{64}", k) or type(v) is not int or v <= 0 for k,v in pins.items()):
        raise BudgetUnavailable("离线保护清单无效。")
    return pins


def partition(objects, pins=None):
    pins = protected() if pins is None else pins
    hot, offline = {}, {}
    for name, size in objects.items():
        pdf = re.fullmatch(r"reading-v1/([a-f0-9]{64})\.pdf", name)
        if not pdf and not OFFLINE_OBJECT.fullmatch(name):
            raise BudgetUnavailable("发现未计入预算的对象。")
        if type(size) is not int or size < 0:
            raise BudgetUnavailable("对象大小无效。")
        if pdf and pdf[1] in pins and size != pins[pdf[1]]:
            raise BudgetUnavailable("离线副本大小不符。")
        target = hot if pdf and pdf[1] not in pins else offline
        target[name] = size
    return hot, offline


def check_protection(objects):
    if not (root() / "continuity-protected.json").exists() and (
            any(OFFLINE_OBJECT.fullmatch(k) for k in objects) or
            (root() / "continuity-reservation.json").exists()):
        raise BudgetUnavailable("离线保护清单丢失，暂停轮换和写入。")


def inventory(client):
    """Account deployment has one private bucket. Reject unknown prefixes and orphan uploads."""
    bucket = settings.R2_BUCKET
    hot, staging = {}, {}
    # The two listings have no dependency. Share the S3 connection pool, keep both
    # quota hooks, and never cache available space between editor requests.
    with ThreadPoolExecutor(max_workers=1) as pool:
        listing = pool.submit(client.list_multipart_uploads, Bucket=bucket)
        for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket):
            for entry in page.get("Contents", []):
                key = entry["Key"]
                if key.startswith("reading-v1/") or OFFLINE_OBJECT.fullmatch(key):
                    hot[key] = entry["Size"]
                elif key.startswith("staging/"):
                    staging[key] = entry["Size"]
                else:
                    raise BudgetUnavailable("发现未计入预算的对象。")
        reply = listing.result()
    if reply.get("IsTruncated"):
        raise BudgetUnavailable("分片上传数过多。")
    multipart = {(u["Key"], u["UploadId"]) for u in reply.get("Uploads", [])}
    return hot, staging, multipart


def check_staging(file_size, client):
    """Called inside the existing transaction before creating an UploadItem."""
    from django.db import connection
    from ingestion.models import UploadItem
    from ingestion.services.r2_staging import R2UploadCapacityError
    if file_size > STAGE_BYTES:
        raise R2UploadCapacityError("文件超过 R2 中转上限，请选择书库中转。")
    try:
        started = datetime.now(timezone.utc)
        hot, stage, uploads = inventory(client)
        # Serialize the final DB reservation, never network I/O across batches.
        # Re-read live reservations even when an overlapping inventory saw nothing.
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(%s)", [782314019])
        from django.db.models import Q
        rows = UploadItem.objects.filter(staging_backend="r2").exclude(
            Q(staging_status__in=["aborted", "cleaned", "expired"]) |
            Q(staging_status="imported", updated_at__lt=started)
        ).values_list("staging_object_key", "staging_file_size", "staging_upload_id",
                      "staging_status", "updated_at")
        for key, size, upload, status, modified in rows:
            if (status == "uploading" and upload and modified < started - timedelta(days=1)
                    and (key, upload) not in uploads and key not in stage):
                # Cloudflare has aborted this multipart session already.
                continue
            stage[key] = max(size, stage.get(key, 0))
            uploads.discard((key, upload))
        check_protection(hot)
        hot, offline = partition(hot)
        if (uploads or sum(hot.values()) > capacity(sum(offline.values()))
                or sum(stage.values()) + file_size > STAGE_BYTES):
            raise BudgetUnavailable("中转容量不足或存在待核对的分片。")
    except Exception as exc:
        raise R2UploadCapacityError("暂时无法在免费容量内接收，请稍后继续或选择书库中转。") from exc
