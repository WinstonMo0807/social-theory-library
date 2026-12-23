"""Private native DTO v1. Revalidate sources before revealing even a search hit."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone as utc
import json
import re
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

from django.core import signing
from django.core.cache import cache
from django.db import transaction
from django.db.models import Avg, Count, Max, Min, Q, Sum
from django.db.models.functions import TruncDate
from django.http import Http404
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied, Throttled, ValidationError

from accounts.ownership import is_library_owner
from catalog.models import (Asset, Edition, IntelligentAttempt as Attempt,
                            IntelligentInteraction as Interaction, IntelligentStep)
from catalog.relation_source_anchor import public_anchor_rows, valid_locator
from common.capabilities import has_capability, Capability
from ingestion.models import AuditEvent
from . import intelligent_capture as capture, intelligent_materials as materials


def privileged(user):
    return is_library_owner(user) and has_capability(user, Capability.VIEW_AUDIT_LOG)


def permitted(user):
    return user.is_active and all(has_capability(user, cap) for cap in (
        Capability.VIEW_SYSTEM_STATUS, Capability.VIEW_EVIDENCE, Capability.RUN_ENRICHMENT, Capability.EDIT_METADATA))


def scope(user):
    if not capture.enabled() or not permitted(user):
        raise PermissionDenied
    rows = Interaction.objects.filter(hidden_at=None, expires_at__gt=timezone.now(), owner__is_active=True)
    return rows if privileged(user) else rows.filter(owner=user)


def audit(user, action, target="", result="ok"):
    AuditEvent.objects.create(actor=user, action="intelligent.archive."+action, object_type="IntelligentInteraction",
                              object_id=str(target), after={"result":result, "version":1})


def _rate(user, op):
    key = f"stl:archive:{user.pk}:{op}:{int(timezone.now().timestamp()//60)}"
    if not cache.add(key, 1, 70) and cache.incr(key) > (5 if op == "export" else 60):
        raise Throttled


def aggregate(user, start):
    rows = scope(user)
    since = rows.aggregate(t=Min("created_at"))["t"]
    recent = rows.filter(created_at__gte=start)
    summary = {}
    for r in recent.values("owner_id").annotate(
        interactions=Count("id"), succeeded=Count("id", filter=Q(status="completed")),
        failed=Count("id", filter=Q(status="failed")), latest=Max("created_at"), mean_ms=Avg("elapsed_ms"),
    ):
        uid = r.pop("owner_id")
        summary[uid] = dict(**r, attempts=0, models=[], dates=[], last=r["latest"].timestamp())
        del summary[uid]["latest"]
    for uid, date in recent.annotate(day=TruncDate("created_at", tzinfo=utc.utc)).values_list("owner_id", "day").distinct():
        summary[uid]["dates"].append(date.isoformat())
    calls = Attempt.objects.filter(interaction__in=recent)
    for r in calls.values("interaction__owner_id").annotate(
        attempts=Count("id"), prompt=Sum("prompt"), completion=Sum("completion"), neurons=Sum("neurons"),
    ):
        summary[r.pop("interaction__owner_id")].update(r)
    for uid, model in calls.filter(status="received").values_list("interaction__owner_id", "model").distinct():
        summary[uid]["models"].append(model)
    gaps = recent.filter(Q(status="unknown") | Q(status="pending", created_at__lt=timezone.now()-timedelta(minutes=10))).count()
    if summary:
        audit(user, "summary")
    return summary, dict(enabled=capture.enabled(), since=since.timestamp() if since else None,
                         gaps=gaps+int(bool(cache.get(capture.GAP)) and privileged(user)))


def _uuid(value):
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        raise ValidationError


def _references(tree, refs):
    if isinstance(tree, list):
        for v in tree:
            _references(v, refs)
    elif isinstance(tree, dict):
        kind = tree.get("kind")
        if isinstance(kind, str) and kind in materials.NAMES and tree.get("id"):
            refs[kind].add(_uuid(tree["id"]))
        for k, v in tree.items():
            if isinstance(v, (dict, list)):
                _references(v, refs)
            elif v and k in ("edition", "edition_id", "asset", "asset_id", "passage", "span_id",
                             "document_revision_id", "revision", "issue_id", "scholar"):
                if re.fullmatch(r"[0-9a-fA-F-]{36}", str(v)):
                    refs[{"span_id":"passage", "document_revision_id":"revision"}.get(k,k.removesuffix("_id"))].add(_uuid(v))
            elif k in ("url", "reader_url", "reader_href") and isinstance(v, str) and "passage=" in v:
                query = parse_qs(urlsplit(v).query)
                for field in ("passage", "revision"):
                    refs[field].update(_uuid(n) for n in query.get(field, []))
        if tree.get("type") == "span" and tree.get("id"):
            refs["passage"].add(_uuid(tree["id"]))
        if tree.get("placement_kind") == "issue" and tree.get("placement"):
            refs["issue"].add(_uuid(tree["placement"]))


def index_sources(row):
    refs = defaultdict(set)
    _references([row.submitted, row.visible], refs)
    steps = {str(v) for v in (row.step_id, row.submitted.get("step"), row.submitted.get("checkpoint")) if v}
    return {"refs": {kind: sorted(map(str, ids)) for kind, ids in refs.items()}, "steps": sorted(steps)}


def page_access(page, user):
    # Ordinary object references can be resolved per type, not per row.
    # Step and editorial permissions still use their original services.
    refs = defaultdict(set)
    for row in page:
        for kind, ids in row.bindings.get("access", {}).get("refs", {}).items():
            if kind in materials.NAMES and kind != "issue":
                refs[kind].update(ids)
    return {kind: set(materials.queryset(kind, user).filter(pk__in=ids).values_list("pk", flat=True))
            for kind, ids in refs.items()}


def allowed(row, user, page=None, depth=0):
    if not permitted(row.owner) or (user.pk != row.owner_id and not privileged(user)):
        return False
    if row.source == "draft" or (row.source == "review" and row.parent_id):
        if depth >= 32:
            return False
        parent = scope(user).select_related("owner").filter(pk=row.parent_id, owner_id=row.owner_id).first()
        if not parent or not allowed(parent, user, depth=depth+1):
            return False
        if row.source == "draft":
            return parent.source == "review"
    refs = defaultdict(set)
    try:
        # Unfinished writes may lack the source version needed to release their evidence.
        access = row.bindings.get("access")
        if access is None:
            return False
        for kind, ids in access["refs"].items():
            refs[kind].update(_uuid(n) for n in ids)
        if row.source == "editorial":
            from .editorial_assistance import _sources
            _sources(row.submitted["references"])
        steps = access["steps"]
        if steps:
            matching = list(IntelligentStep.objects.filter(owner=row.owner, pk__in=steps).only("state"))
            if len(matching) != len({str(k) for k in steps}):
                return False
            from catalog.intelligent_tasks import ensure_access
            for step in matching:
                ensure_access(user, step.state)
                ensure_access(row.owner, step.state)
                _references(step.state, refs)
        for kind in refs.keys() & materials.NAMES.keys():
            if not steps and page is not None and kind in page:
                if not refs[kind].issubset(page[kind]):
                    return False
                continue
            for actor in (user, row.owner) if user.pk != row.owner_id else (user,):
                if materials.queryset(kind, actor).filter(pk__in=refs[kind]).distinct().count() != len(refs[kind]):
                    return False
        if refs["edition"] and Edition.objects.filter(pk__in=refs["edition"]).count() != len(refs["edition"]):
            return False
        assets = Asset.objects.filter(is_current=True, status="ready", validation_status="valid",
                                      access_status__in=("registered","public","inherit"))
        files = row.bindings.get("files", {})
        if files:
            live = {str(a):[sha, rev, access] for a,sha,rev,access in assets.filter(pk__in=files.keys()).values_list(
                "pk", "sha256", "text_revision", "access_status")}
            if live != files:
                return False
        if refs["asset"] and assets.filter(pk__in=refs["asset"]).count() != len(refs["asset"]):
            return False
        if refs["edition"] and (row.source in ("edition", "queue") or row.operation == "review"):
            if assets.filter(edition_id__in=refs["edition"], kind="normalized").values("edition_id").distinct().count() != len(refs["edition"]):
                return False
        if refs["passage"] or refs["revision"]:
            spans = public_anchor_rows(authenticated=True)
            if refs["revision"]:
                spans = spans.filter(document_revision_id__in=refs["revision"])
                if spans.values("document_revision_id").distinct().count() != len(refs["revision"]):
                    return False
            if refs["passage"]:
                found = spans.filter(pk__in=refs["passage"]).select_related("page__asset", "document_revision")
                if sum(valid_locator(s, s.document_revision_id) for s in found) != len(refs["passage"]):
                    return False
        return True
    except (ValueError, KeyError, TypeError, ValidationError, Http404, PermissionDenied):
        return False


def brief(row):
    return dict(id=str(row.pk), time=row.created_at.timestamp(), account=row.owner_id,
                category=row.category, operation=row.operation, status=row.status,
                conversation=str(row.conversation), request=str(row.request_id), source=row.source)


def detail(row):
    calls = []
    for c in row.attempts.order_by("created_at"):
        calls.append(dict(id=str(c.pk), at=c.created_at.isoformat(), lane=c.lane, provider=c.provider,
                          contract_model=c.model, status=c.status, elapsed_ms=c.elapsed_ms, mode="cloud",
                          settlement=c.settlement, reserved_units=c.reserved_units, settled_units=c.settled_units,
                          prompt_tokens=c.prompt, completion_tokens=c.completion, neurons=c.neurons,
                          evidence=c.evidence))
    return dict(**brief(row), elapsed_ms=row.elapsed_ms, policy=row.policy, expires=row.expires_at.isoformat(),
                step=str(row.step_id or ""), parent=str(row.parent_id or ""), submitted=row.submitted,
                visible=row.visible, bindings=row.bindings, attempts=calls)


def browse(user, data):
    op = data.get("kind")
    if op not in ("list","detail","export") or data.get("version") != 1:
        raise ValidationError
    try:
        _rate(user, op)
        rows = scope(user).select_related("owner").order_by("-created_at","-id")
        if op != "list":
            if set(data) != {"kind","version","id"}:
                raise ValidationError
            row = rows.filter(pk=_uuid(data["id"])).first()
            if not row or not allowed(row, user):
                raise NotFound
            body = json.dumps(detail(row), ensure_ascii=False, indent=2)
            if len(body.encode()) > 2_700_000:
                raise ValidationError
            audit(user, op, row.pk)
            return {"version":1, "body":body, "id":str(row.pk)}
        filters = {"account","category","model","status","q","days","conversation","operation"}
        if data.keys() - filters - {"kind","version","cursor"}:
            raise ValidationError
        args = {k:data[k] for k in filters if data.get(k)}
        if any(not isinstance(v, str) or len(v)>100 for k,v in args.items() if k!="days"):
            raise ValidationError
        days = data.get("days", 7)
        if type(days) is not int or days not in (1,7,30):
            raise ValidationError
        start = timezone.now().astimezone(utc.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        rows = rows.filter(created_at__gte=start-timedelta(days=days-1))
        if "account" in args:
            if not re.fullmatch(r"[1-9][0-9]{0,17}", args["account"]):
                raise ValidationError
            rows = rows.filter(owner_id=int(args["account"]))
        if "conversation" in args:
            rows = rows.filter(conversation=_uuid(args["conversation"]))
        for field in ("category","operation","status"):
            if field in args:
                rows = rows.filter(**{field:args[field]})
        if "model" in args:
            rows = rows.filter(pk__in=Attempt.objects.filter(model=args["model"]).values("interaction_id"))
        if "q" in args:
            rows = rows.filter(Q(submitted__icontains=args["q"]) | Q(visible__icontains=args["q"]))
        salt = f"operations.v1.{user.pk}."+capture.digest(json.dumps(args,sort_keys=True))
        if data.get("cursor"):
            try:
                at, pk = signing.loads(data["cursor"], salt=salt, max_age=1800)
                at = datetime.fromisoformat(at)
            except (signing.BadSignature, TypeError, ValueError, AttributeError):
                raise ValidationError
            rows = rows.filter(Q(created_at__lt=at) | Q(created_at=at, pk__lt=pk))
        # Scan bounded batches so a revoked or incomplete row cannot reveal a
        # hidden ID in the cursor, or eclipse the next visible result.
        items, cursor = [], None
        candidates = rows.defer("submitted", "visible")
        for offset in range(0, 100, 20):
            page = list(candidates[offset:offset+21])
            access = page_access(page[:20], user)
            for row in page[:20]:
                if allowed(row, user, page=access):
                    items.append(brief(row))
                    last = row
                    if len(items) == 20:
                        break
            if len(items) == 20 or len(page) < 21 or offset == 80:
                if items and (len(page) == 21 or last.pk != page[-1].pk and len(items) == 20):
                    cursor = signing.dumps([last.created_at.isoformat(), str(last.pk)], salt=salt)
                break
        audit(user, op)
        return {"version":1, "items":items, "cursor":cursor}
    except (ValidationError, NotFound, PermissionDenied, Throttled):
        audit(user, op, result="denied")
        raise


@transaction.atomic
def hide(user, key, restore=False):
    """No native command. Reversible retention action for a separately approved operator."""
    if not privileged(user):
        raise PermissionDenied
    row = Interaction.objects.select_for_update().get(pk=key, expires_at__gt=timezone.now())
    row.hidden_at = None if restore else timezone.now()
    row.save(update_fields=["hidden_at"])
    audit(user, "restore" if restore else "hide", row.pk)


def reconcile(user):
    """Only link a durable checkpoint to a stalled record. Never resubmit the business request."""
    if not privileged(user):
        raise PermissionDenied
    from .intelligent_recovery import recover
    linked = recover(user)
    rows = Interaction.objects.filter(status="pending", created_at__lt=timezone.now()-timedelta(minutes=10))
    for row in rows.order_by("created_at")[:100]:
        step = None
        if row.source == "task":
            step = IntelligentStep.objects.filter(owner=row.owner, request_id=row.request_id,
                                                  operation=row.operation).first()
        linked += Interaction.objects.filter(pk=row.pk, status="pending").update(
            status="unknown", step_id=step.pk if step else None)
    audit(user, "reconcile")
    return linked


def draft_event(actor, payload):
    """A client receipt for an explicit draft edit. Never a publication or confirmed DB write."""
    from rest_framework import serializers

    class Edit(serializers.Serializer):
        field = serializers.CharField(max_length=120)
        value = serializers.CharField(max_length=12000, allow_blank=True, trim_whitespace=False)

    class Receipt(serializers.Serializer):
        action = serializers.ChoiceField(choices=["draft_event"])
        change = serializers.ChoiceField(choices=["insert", "undo"])
        request_id = serializers.UUIDField()
        interaction = serializers.UUIDField()
        edits = Edit(many=True, min_length=1, max_length=40)

    if not capture.enabled():
        raise NotFound
    form = Receipt(data=payload)
    form.is_valid(raise_exception=True)
    data = form.validated_data
    _rate(actor, "draft")
    parent = scope(actor).filter(owner=actor, pk=data["interaction"], source="review", status__in=("completed","partial")).first()
    if not parent or not allowed(parent, actor):
        raise NotFound
    if not capture.capacity():
        capture.gap()
        raise Throttled
    submitted = capture.safe({"edits":data["edits"]})
    row, _ = Interaction.objects.get_or_create(
        owner=actor, source="draft", request_id=data["request_id"],
        defaults=dict(operation=data["change"], category=parent.category, parent_id=parent.pk,
                      conversation=parent.conversation, submitted=submitted, policy=parent.policy,
                      visible={"stage":"client_draft", "change":data["change"]}, status="completed",
                      expires_at=parent.expires_at))
    if row.parent_id != parent.pk or row.submitted != submitted or row.operation != data["change"]:
        raise ValidationError
    return {"owner_id":str(actor.pk), "recorded":True}
