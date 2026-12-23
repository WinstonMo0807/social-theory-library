"""Observe validated Intelligent work only. A journal failure never reruns business code."""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import timedelta
from functools import wraps
import hashlib
import json
import logging
import math
import re
import time
from uuid import UUID, uuid4, uuid5

from django.conf import settings
from django.core.cache import cache
from django.core.serializers.json import DjangoJSONEncoder
from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from catalog.models import IntelligentAttempt as Attempt, IntelligentInteraction as Interaction
from distribution import intelligent_budget as budget

current = ContextVar("intelligent_capture", default=None)
log = logging.getLogger(__name__)
SKIP = {"quota", "status", "list", "history", "workload", "resume", "continue_batch"}
CATEGORIES = {
    "问答": {"answer"},
    "检索": {"references", "materials", "search_collection", "search_passages", "add_discovery"},
    "证据复核": {"review", "verify", "citations", "verify_citation", "save_evidence", "review_source", "audit_collection"},
    "策展": {"guide", "review_record", "order_route", "preference", "get_page_context"},
    "编目": {"entry", "extract", "preview", "check", "get_book_metadata", "propose_metadata_patch"},
    "学术关系": {"get_academic_relations", "get_scholar_profile"},
    "批量": {"start", "pause", "cancel", "resume_local", "batch_review", "preview_batch_changes", "compare_record"},
    "任务": {"save_task_checkpoint", "fork", "add_records", "summarize", "commit_changes", "verify_changes", "rollback_changes"},
}
SECRET = re.compile(r"password|secret|token(?!s$)|ticket|cookie|signature|auth(?:orization)?$|api[_-]?key|"
                    r"reasoning|thinking|system|prompt_ref|^prior$|^confirm$|^cursor$|^headers?$", re.I)
INLINE = re.compile(r"(?i)(?:bearer\s+|(?:password|secret|(?:api[_-]?)?key|cookie|token|密码|密钥|令牌)\s*[:=：]\s*)[^\s，；]+"
                    r"|sk-[a-z0-9_-]{16,}|eyJ[\w-]+\.[\w-]+\.[\w-]+")
GAP = "stl:archive:write-gap:v1"


def enabled():
    try:
        return (settings.STL_ARCHIVE_ENABLED and bool(re.fullmatch(r"[A-Za-z0-9._-]{1,40}", settings.STL_ARCHIVE_NOTICE))
                and 1 <= int(settings.STL_ARCHIVE_DAYS) <= 3650 and int(settings.STL_ARCHIVE_MAX_BYTES) > 0)
    except (ValueError, TypeError):
        return False


def _clean(value):
    if isinstance(value, dict):
        return {str(k): _clean(v) for k, v in value.items() if not SECRET.search(str(k))}
    if isinstance(value, (tuple, list)):
        return [_clean(v) for v in value]
    if isinstance(value, str):
        return INLINE.sub("〔已隐藏〕", value)
    return value


def safe(value):
    raw = json.dumps(_clean(value), cls=DjangoJSONEncoder, ensure_ascii=False, allow_nan=False)
    if len(raw.encode()) > 1_200_000:
        raise ValueError
    return json.loads(raw)


def gap():
    log.error("Intelligent archive incomplete. Inspect the local archive and storage policy.")
    try:
        cache.set(GAP, True, 86400)
    except Exception:
        pass


def best_effort(func):
    @wraps(func)
    def guarded(*args, **kwargs):
        if current.get() is None:
            return
        try:
            with transaction.atomic():
                return func(*args, **kwargs)
        except Exception:
            gap()
    return guarded


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest() if isinstance(text, str) and text else ""


def capacity():
    if connection.vendor != "postgresql":
        return False
    with connection.cursor() as cur:
        cur.execute("SELECT pg_total_relation_size(%s) + pg_total_relation_size(%s)",
                    [Interaction._meta.db_table, Attempt._meta.db_table])
        return cur.fetchone()[0] < int(settings.STL_ARCHIVE_MAX_BYTES)


@best_effort
def accepted(actor, data, **extra):
    ctx = current.get()
    source = ctx["source"]
    if "row" in ctx:
        return
    action = data.get("tool") or data.get("action", "review")
    if action in SKIP and not (action == "resume" and source == "review"):
        return
    if not capacity():
        gap()
        return
    kind = next((k for k, names in CATEGORIES.items() if action in names), "其他")
    if data.get("passage") or data.get("pin"):
        kind = "辅助阅读"
    if source == "queue":
        kind = "批量"
    if source == "editorial":
        kind = "策展"
    op = action + ("."+data["stage"] if action == "entry" else "")
    # Only validated fields, preserving the original whitespace of submitted questions.
    raw = ctx.get("raw", {})
    submitted = {k: raw[k] if k in raw and isinstance(v, str) and isinstance(raw[k], str) else v
                 for k, v in data.items() if not raw or k in raw}
    submitted.update(extra)
    step = data.get("step") or data.get("checkpoint")
    parent = None
    previous = Interaction.objects.filter(owner=actor, hidden_at=None, expires_at__gt=timezone.now()).only("id", "conversation")
    if step:
        parent = previous.filter(step_id=step).order_by("created_at").first()
    elif data.get("prior") or data.get("ticket"):
        parent = previous.filter(continuation=digest(data.get("prior") or data.get("ticket"))).order_by("-created_at").first()
    request_id = uuid4()
    if source in ("task","editorial") and data.get("request_id"):
        request_id = data["request_id"]
    if source == "queue":
        request_id = uuid5(UUID(data["batch"]), str(data["position"])+"/"+str(data["generation"]))
    uid = uuid4()
    row, fresh = Interaction.objects.get_or_create(
        owner=actor, request_id=request_id, source=source,
        defaults=dict(id=uid, operation=op, category=kind, submitted=safe(submitted),
                      conversation=parent.conversation if parent else data.get("batch") or data.get("job") or uid,
                      parent_id=parent.pk if parent else None, policy=settings.STL_ARCHIVE_NOTICE,
                      expires_at=timezone.now()+timedelta(days=int(settings.STL_ARCHIVE_DAYS))))
    if fresh:
        ctx["row"] = row
        if ctx.get("files"):
            row.bindings["files"] = ctx["files"]


@best_effort
def reserved(receipt, lane, payload):
    ctx = current.get()
    if "row" not in ctx:
        return
    item = Attempt.objects.create(interaction=ctx["row"], lane=lane, provider="cloudflare",
                                  model="@cf/zai-org/glm-4.7-flash", reserved_units=budget._maximum(lane),
                                  evidence=safe(payload.get("lines", []) if isinstance(payload, dict) else payload))
    ctx["calls"][receipt] = (item, time.monotonic())


@best_effort
def responded(receipt, reply=None, status="received"):
    item, began = current.get()["calls"][receipt]
    usage = reply.get("usage") if isinstance(reply, dict) else None
    item.elapsed_ms = int((time.monotonic()-began)*1000)
    item.status = status
    if isinstance(usage, dict):
        for key in ("prompt", "completion"):
            n = usage.get(key+"_tokens")
            if type(n) is int and 0 <= n < 2**31:
                setattr(item, key, n)
        n = usage.get("neurons")
        if type(n) in (int, float) and 0 < n < 1e10 and math.isfinite(n):
            item.neurons = n
    item.save()


@best_effort
def settled(receipt, charged, measured):
    item, _ = current.get()["calls"][receipt]
    item.settled_units = charged
    item.settlement = "metered" if measured else "conservative"
    item.save(update_fields=["settlement", "settled_units"])


@best_effort
def finish(output, status):
    ctx = current.get()
    row = ctx.get("row")
    if not row:
        return
    if status == "completed" and any(item.status != "received" or item.settlement == "reserved"
                                     for item, _ in ctx["calls"].values()):
        status = "partial"
    row.elapsed_ms = int((time.monotonic()-ctx["start"])*1000)
    row.status = status
    row.visible = safe(output)
    if isinstance(output, dict):
        row.continuation = digest(output.get("prompt_ref") or output.get("ticket"))
        if isinstance(output.get("step"), dict):
            row.step_id = output["step"].get("id")
        if isinstance(output.get("job"), dict) and output["job"].get("batch"):
            row.conversation = output["job"]["batch"]
    # Build a compact ACL index once. List queries should not read every answer.
    from .intelligent_archive import index_sources
    row.bindings["access"] = index_sources(row)
    from . import intelligent_recovery as recovery
    try:
        row.save(update_fields=(*recovery.FIELDS, "updated_at"))
    except DatabaseError:
        recovery.stage(row)
        raise
    return str(row.pk)


@contextmanager
def scope(source, raw=None):
    token = current.set(dict(source=source, start=time.monotonic(), calls={}, raw=raw or {}))
    try:
        yield
    except Exception as exc:
        code = getattr(exc, "status_code", 500)
        finish({"http":code}, "failed" if code < 500 else "unknown")
        raise
    finally:
        current.reset(token)


def record(source):
    def decorator(func):
        @wraps(func)
        def wrapper(self, request, *args, **kwargs):
            if not enabled():
                return func(self, request, *args, **kwargs)
            with scope(source, request.data):
                reply = func(self, request, *args, **kwargs)
                status = "completed" if reply.status_code < 400 else "failed"
                if status == "completed" and isinstance(request.data, dict) and request.data.get("action") == "cancel":
                    status = "cancelled"
                key = finish(reply.data if reply.status_code < 400 else {"http":reply.status_code}, status)
                if source == "review" and isinstance(reply.data, dict) and reply.status_code < 400:
                    # Existing callers compare cached answers byte-for-byte.
                    # Only editors negotiating the receipt contract need a per-turn key.
                    if key and request.headers.get("X-STL-Archive-Version") == "1":
                        reply.data = {**reply.data, "archive_ref":key}
                    if isinstance(request.data, dict) and request.data.get("action") == "quota":
                        reply.data["archive_days"] = int(settings.STL_ARCHIVE_DAYS)
                return reply
        return wrapper
    return decorator


def queue_review(review, data, actor, job):
    if not enabled():
        return review(data, actor, batch=True)
    with scope("queue"):
        accepted(actor, {**data, "action":"batch_review", "batch":job["batch"], "position":job["position"],
                         "generation":job.get("generation", 0)})
        result = review(data, actor, batch=True)
        finish(result, "completed")
        return result


@best_effort
def bind_file(asset):
    """Bind the exact source observed by the business call, without copying pages."""
    ctx = current.get()
    if asset:
        target = ctx["row"].bindings if "row" in ctx else ctx
        target.setdefault("files", {})[str(asset.pk)] = [
            asset.sha256, asset.text_revision, asset.access_status,
        ]


def editorial(func):
    @wraps(func)
    def execute(job, *args):
        if not enabled() or "cloud_titles" not in job.stats:
            return func(job, *args)
        with scope("editorial"):
            journal_job(job, job.created_by, "generate", job.task_id)
            result = func(job, *args)
            finish({k:result.stats[k] for k in ("suggestions","stage","model","edit_version") if k in result.stats},
                   {"succeeded":"completed","canceled":"cancelled","failed":"failed"}.get(result.status, "unknown"))
            return result
    return execute


@best_effort
def journal_job(job, actor, action, request_id, **edits):
    fields = ("issue_id", "question", "assistant_operation", "edit_version", "references", "cloud_titles", "cloud_question")
    accepted(actor, {**{k:job.stats[k] for k in fields if k in job.stats}, **edits, "job":str(job.pk),
                     "request_id":request_id or str(uuid4()), "action":action})


def job_receipt(job, actor, action, request_id, **edits):
    if enabled() and "cloud_titles" in job.stats:
        with scope("editorial"):
            journal_job(job, actor, action, request_id, **edits)
            finish({"job_status":job.status,"adoption_version":job.stats.get("adoption_version")},
                   "cancelled" if action=="cancel" else "completed")
