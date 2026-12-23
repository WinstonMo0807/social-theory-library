"""STL Intelligent. Private checkpoints and a small set of bounded, typed tools."""

import hashlib
import json
from copy import deepcopy

from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView
from .services import intelligent_capture as capture
from drf_spectacular.utils import extend_schema, OpenApiTypes

from common.capabilities import Capability, has_capability, capability_snapshot
from .editorial_read import AdminPrivateResponseMixin
from .intelligent_queue import PERMISSIONS
from .models import Edition, IntelligentStep
from .relation_source_anchor import public_anchor_rows, valid_locator
from .workspace_receipt_views import actor_for
from .services import intelligent_batch as batch, intelligent_changes as changes, intelligent_materials as materials
from .services import intelligent_audit as audit
from .services.intelligent_guide import SECTIONS
from .services.intelligent_review import Changed
from .services.intelligent_skills import select
from .services.intelligent_citations import trace
from .services.intelligent_memory import digest_page, evidence_window
from .services.workspace_edits import workspace_edit_version
from .intelligent_views import Input

# Deliberately no arbitrary execute, publication, deletion, merge or unlock tool.
READ = {
    "get_page_context",
    "get_book_metadata",
    "get_scholar_profile",
    "get_academic_relations",
    "search_collection",
    "search_passages",
    "verify_citation",
}
RECORD = {
    "save_task_checkpoint",
    "fork",
    "review_record",
    "propose_metadata_patch",
    "preview_batch_changes",
    "commit_changes",
    "verify_changes",
    "rollback_changes",
    "save_evidence",
    "audit_collection",
    "add_discovery",
    "review_source",
    "order_route",
    "add_records",
}
SUMMARY_TOOLS = {"audit_collection", "review_source", "order_route", "add_discovery"}
LIBRARY = {"commit_changes", "rollback_changes"}


class Patch(serializers.Serializer):
    edition_id = serializers.UUIDField()
    work_id = serializers.UUIDField()
    field = serializers.ChoiceField(choices=list(changes.FIELDS))
    value = serializers.CharField(max_length=120)
    version = serializers.CharField(max_length=100)


class Selection(materials.Reference):
    version = serializers.CharField(max_length=100, required=False, allow_blank=True)


class Request(serializers.Serializer):
    tool = serializers.ChoiceField(choices=sorted(READ | RECORD | {"history", "resume", "summarize", "continue_batch", "compare_record"}))
    step = serializers.UUIDField(required=False)
    request_id = serializers.UUIDField(required=False)
    heads = serializers.BooleanField(default=False)
    source_key = serializers.RegexField(r"^[0-9a-f]{64}$", required=False)
    stance = serializers.ChoiceField(choices=["supports", "limits", "unclear"], required=False)
    order = serializers.ListField(child=serializers.IntegerField(min_value=0, max_value=499), min_length=2, max_length=8, required=False)
    publication = serializers.UUIDField(required=False)
    publication_version = serializers.CharField(max_length=120, required=False)
    section = serializers.ChoiceField(choices=sorted(SECTIONS), required=False)
    goal = serializers.CharField(max_length=240, required=False)
    criteria = serializers.CharField(max_length=400, required=False, allow_blank=True)
    records = Selection(many=True, max_length=60, required=False)
    query = serializers.CharField(max_length=80, required=False)
    index = serializers.IntegerField(min_value=0, max_value=499, required=False)
    offset = serializers.IntegerField(min_value=0, max_value=100000, default=0)
    verdict = serializers.ChoiceField(choices=["confirmed", "disputed", "pending"], required=False)
    comment = serializers.CharField(max_length=400, required=False)
    patches = Patch(many=True, min_length=1, max_length=20, required=False)
    confirm = serializers.CharField(max_length=64, required=False)
    citation = serializers.DictField(required=False)
    manual = serializers.BooleanField(default=False)

    def validate(self, d):
        tool = d["tool"]
        if set(self.initial_data) - set(self.fields):
            raise ValidationError("含未允许的操作参数。")
        if tool in LIBRARY and (d.get("manual") is not True or not d.get("confirm")):
            raise PermissionDenied("请先核对原值和新值，再由管理员确认。")
        if tool in RECORD and not d.get("request_id"):
            raise ValidationError("本次操作缺少请求编号。")
        required = {
            "save_task_checkpoint": ["goal", "section"],
            "review_record": ["index", "comment", "verdict"],
            "search_collection": ["query"],
            "search_passages": ["query"],
            "audit_collection": ["query"],
            "add_discovery": ["source_key"],
            "review_source": ["source_key", "comment", "stance"],
            "order_route": ["order"],
            "add_records": ["records"],
            "compare_record": ["step", "index"],
            "verify_citation": ["citation"],
            "save_evidence": ["citation"],
            "preview_batch_changes": ["patches"],
            "propose_metadata_patch": ["patches"],
        }
        if any(k not in d for k in required.get(tool, [])):
            raise ValidationError("请补齐任务资料。")
        return d


def digest(value):
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode()
    ).hexdigest()


def resolve(actor, ref):
    kind = ref["kind"]
    obj = get_object_or_404(materials.queryset(kind, actor), pk=ref["id"])
    item = {"kind": kind, "id": str(obj.pk), "version": obj.updated_at.isoformat()}
    if kind == "scholar":
        item["version"] = digest([obj.updated_at, obj.person.updated_at])
    if ref.get("edition_id"):
        edition = get_object_or_404(Edition.objects.select_related("work"), pk=ref["edition_id"], work=obj)
        item.update(edition_id=str(edition.pk), version=workspace_edit_version(edition))
        if ref.get("file") or ref.get("recheck"):
            item["file"] = batch.file_key(edition)
    return obj, item


def ensure_access(actor, state):
    ids = set(state.get("issues", [])) | {r["id"] for r in state["records"] if r["kind"] == "issue"}
    if ids and materials.queryset("issue", actor).filter(pk__in=ids).distinct().count() != len(ids):
        raise Http404


def add_records(actor, state, refs):
    def key(item):
        return (item["kind"], str(item["id"]), str(item.get("edition_id", "")))

    seen = {key(r) for r in state["records"]}
    for ref in refs:
        if key(ref) in seen:
            continue
        _, row = resolve(actor, ref)
        if ref.get("version") and row["version"] != ref["version"]:
            raise Changed()
        state["records"].append(row)
        seen.add(key(ref))
    if len(seen) > 500:
        raise ValidationError("任务已达 500 项。请分批新建任务。")


def brief(step):
    s = step.state
    done = sum(item.get("verdict") == "confirmed" for item in s["records"])
    return dict(
        id=str(step.pk),
        parent=str(step.parent_id or ""),
        operation=step.operation,
        goal=s["goal"],
        section=s["section"],
        time=step.created_at.isoformat(),
        done=done,
        total=len(s["records"]),
        disputed=sum(item.get("verdict") == "disputed" for item in s["records"]),
    )


def batch_summary(info):
    if info:
        return {"size": info["size"], "clear": len(info["clear"]), "unavailable": len(info["unavailable"]),
                "optional": info["optional"], "urgent": info["exceptions"] - info["optional"]}


def present(actor, step, offset=0):
    # Lossless canonical state stays in PostgreSQL. Only one window crosses to the editor.
    state = step.state
    ensure_access(actor, state)
    visible = []
    for i, r in enumerate(state["records"][offset : offset + 20], offset):
        try:
            obj, now = resolve(actor, r)
        except Http404:
            if not state.get("batch") or r["kind"] != "work":
                raise
            visible.append({"index": i, "label": "原版本已不可用", "unavailable": True, "changed": True})
            continue
        changed = (now["version"] != r["version"] or bool(r.get("recheck"))
                   or now.get("file") != r.get("file"))
        item = {key: value for key, value in r.items() if key not in {"file", "recheck"}}
        if changed:
            item.pop("fields", None)
            item.pop("reason", None)
        if "file" in now:
            item["can_compare"] = bool(now["file"]) and not changed
            if not now["file"]:
                item["unavailable"] = True
        visible.append({**item, "index": i, "label": materials.card(r["kind"], obj)["label"],
                        "changed": changed})
    changed_ids = {r.get("edition_id") for r in visible if r.get("changed")}
    confirmable = state.get("phase") == "committed" or (
        state.get("phase") == "preview" and not any(p["edition_id"] in changed_ids for p in state["patches"])
    )
    return {
        **brief(step),
        "batch": batch_summary(state.get("batch")),
        "criteria": state["criteria"],
        "skills": state["skills"],
        "next": next(
            (i for i, r in enumerate(state["records"]) if r.get("verdict", "pending") == "pending"), None
        ),
        "records": visible,
        "offset": offset,
        "searches": state["searches"][-6:],
        "evidence": evidence_window(state["evidence"][-6:], state),
        "evidenceCount": len(state["evidence"]),
        "phase": state.get("phase"),
        "patches": state.get("patches", []),
        "confirmation": digest([step.pk, state["patches"]])
        if confirmable
        else "",
        "branched": step.children.exclude(operation="fork").exists(),
    }


def read(actor, d):
    tool = d["tool"]
    if tool == "verify_citation":
        return citation(actor, d)
    refs = d.get("records", [])
    if not 1 <= len(refs) <= 20:
        raise ValidationError("请选一至二十项材料。")
    groups, rows = {}, []
    for ref in refs:
        obj, item = resolve(actor, ref)
        kind = item["kind"]
        groups.setdefault(kind, {})[obj.pk] = obj
        card = materials.card(kind, obj)
        if tool == "get_book_metadata":
            if kind != "work":
                raise ValidationError("请选择作品。")
            editions = obj.editions.all()
            if ref.get("edition_id"):
                editions = editions.filter(pk=ref["edition_id"])
            card["editions"] = [
                {
                    "id": str(e.pk),
                    "version": workspace_edit_version(e),
                    "label": e.version_label,
                    "year": e.publication_year,
                    "state": e.state,
                    "fields": {name: getattr(e, name) for name in changes.FIELDS},
                }
                for e in editions.order_by("pk")[:20]
            ]
        if tool == "get_scholar_profile":
            if kind != "scholar":
                raise ValidationError("请选择学者。")
            card.update(
                original=obj.person.original_name,
                born=obj.person.birth_year,
                died=obj.person.death_year,
                works=list(map(str, materials.related(kind, obj))),
            )
        rows.append({**card, **item})
    return {
        "records": rows,
        "relations": materials.connections(groups) if tool == "get_academic_relations" else [],
    }


def citation(actor, d):
    data = d["citation"]
    if data.get("action") != "citations":
        raise ValidationError("请提供正文核对请求。")
    form = Input(data=data)
    form.is_valid(raise_exception=True)
    return trace(form.validated_data, actor)


def perform(actor, d, state, parent):
    tool = d["tool"]
    extra = {}
    if tool == "fork":
        if (
            d.get("goal")
            and d["goal"] != state["goal"]
            or "criteria" in d
            and d["criteria"] != state["criteria"]
        ):
            state["goal"] = d.get("goal", state["goal"])
            state["criteria"] = d.get("criteria", state["criteria"])
            state["skills"] = select(state["section"], "", state["goal"])
            state.pop("judgments", None)
            state.pop("route_order", None)
            # A changed claim needs a new decision. The old branch retains all judgements.
            for row in state["records"]:
                row.pop("verdict", None)
                row.pop("comment", None)
            for ev in state["evidence"]:
                ev["recheck"] = True
        state.pop("patches", None)
        state.pop("phase", None)
        state.pop("batch", None)  # The batch shortcut follows the original branch only.
    elif tool == "add_records":
        add_records(actor, state, d["records"])
    elif tool == "review_record":
        if d["index"] >= len(state["records"]):
            raise Changed()
        item = state["records"][d["index"]]
        _, now = resolve(actor, item)
        if "file" in now and not now["file"]:
            raise Changed("当前草稿或文件已不可用，请回到书目页核对。")
        if now["version"] != item["version"] or now.get("file") != item.get("file") or item.get("recheck"):
            if d["verdict"] != "pending":
                raise Changed()
            if state.get("phase") == "preview":
                state.pop("phase")
                state.pop("patches", None)
            for key in ("reason", "fields", "recheck", "optional"):
                item.pop(key, None)
            if "file" in now:
                item["file"] = now["file"]
        item.update(version=now["version"], verdict=d["verdict"], comment=d["comment"])
    elif tool in {"search_collection", "search_passages", "audit_collection"}:
        hits = audit.searches(actor, state, tool, d["query"])
        if tool == "search_collection":
            add_records(actor, state, hits)
        extra = {"hits": hits, "notes": state["searches"][-1]["notes"]}
    elif tool == "add_discovery":
        hit = next((h for group in audit.coverage(state) for h in group["leads"]
                    if h["key"] == d["source_key"] and not h["added"]), None)
        if not hit:
            raise Changed()
        add_records(actor, state, [{"kind": "work", "id": hit["id"], "edition_id": hit["edition_id"]}])
    elif tool in {"review_source", "order_route"}:
        page = present(actor, parent, d["offset"])
        summary = digest_page(actor, parent, page, ensure_access)
        if tool == "review_source":
            audit.review_source(state, page, summary["relations"], d["source_key"], d["stance"], d["comment"])
        else:
            expected = [r["index"] for r in summary["route"]]
            if sorted(d["order"]) != sorted(expected) or d["offset"] % 20:
                raise Changed("选读材料已变化，请重新查看。")
            state.setdefault("route_order", {})[str(d["offset"])] = d["order"]
    elif tool == "save_evidence":
        if not d["citation"].get("fingerprint"):
            raise ValidationError("请先核对原文和版本。")
        results = citation(actor, d)["results"]
        if any(r["state"] != "found" for r in results):
            raise Changed()
        key = str(d["citation"]["object"]["id"])
        if key not in state.setdefault("issues", []):
            state["issues"].append(key)
        for result in results:
            src = result["source"]
            evidence = {
                k: src[k]
                for k in ("id", "work_id", "edition_id", "document_revision_id", "page_start", "start", "end")
            }
            span = public_anchor_rows(authenticated=True).filter(pk=evidence["id"]).first()
            if (not valid_locator(span, evidence["document_revision_id"])
                    or span.page.text[evidence["start"]:evidence["end"]] != src["text"]):
                raise Changed()
            evidence.update(stamp=audit.evidence_stamp(span), issue=key, issue_version=d["citation"]["version"])
            if evidence not in state["evidence"]:
                state["evidence"].append(evidence)
    elif tool in {"propose_metadata_patch", "preview_batch_changes"}:
        if tool == "propose_metadata_patch" and len(d["patches"]) != 1:
            raise ValidationError("请使用批量预览。")
        state["patches"] = changes.propose(actor, state["records"], d["patches"])
        state["phase"] = "preview"
    elif tool in LIBRARY:
        undo = tool == "rollback_changes"
        if state.get("phase") != ("committed" if undo else "preview") or d["confirm"] != digest(
            [parent.pk, state["patches"]]
        ):
            raise Changed("请重新预览要确认的差异。")
        changes.apply(actor, state["records"], state["patches"], undo)
        state["phase"] = "rolled_back" if undo else "committed"
    elif tool == "verify_changes":
        if state.get("phase") not in ("committed", "rolled_back"):
            raise Changed()
        changes.verify(state["patches"], state["phase"] == "rolled_back")
    else:
        raise ValidationError("不支持这项任务。")
    return extra


class TaskView(AdminPrivateResponseMixin, APIView):
    permission_classes = PERMISSIONS

    @extend_schema(request=Request, responses=OpenApiTypes.OBJECT)
    @capture.record("task")
    def post(self, request):
        form = Request(data=request.data)
        form.is_valid(raise_exception=True)
        d = form.validated_data
        tool = d["tool"]
        actor = actor_for(request)
        capture.accepted(actor, d)

        def reply(**result):
            return Response({"owner_id": str(actor.pk), **result})

        steps = IntelligentStep.objects.filter(owner=actor)
        if tool == "history":
            items = []
            if d["heads"]:
                from django.db.models import Exists, OuterRef
                successors = steps.filter(parent=OuterRef("pk")).exclude(operation="fork")
                steps = steps.filter(~Exists(successors))
            for step in steps.order_by("-created_at", "-id")[d["offset"] : d["offset"] + 20]:
                try:
                    ensure_access(actor, step.state)
                except Http404:
                    continue
                items.append(brief(step))
            return reply(history=items)
        if tool == "summarize":
            step = get_object_or_404(steps, pk=d.get("step"))
            page = present(actor, step, d["offset"])
            return reply(step=page, summary=digest_page(actor, step, page, ensure_access))
        if tool == "compare_record":
            step = get_object_or_404(steps, pk=d["step"])
            ensure_access(actor, step.state)
            if d["index"] >= len(step.state["records"]):
                raise Changed()
            return reply(comparison=batch.compare(actor, step.state["records"][d["index"]]))
        if tool == "continue_batch":
            root = get_object_or_404(steps, pk=d.get("step"), operation="batch_review")
            latest = steps.filter(state__batch__id=root.state["batch"]["id"]).order_by("-created_at", "-id").first()
            if not latest:
                raise Http404
            ensure_access(actor, latest.state)
            pending = next((i for i, r in enumerate(latest.state["records"])
                            if r.get("verdict", "pending") == "pending"), 0)
            return reply(step=present(actor, latest, pending // 20 * 20))
        if tool == "resume":
            return reply(step=present(actor, get_object_or_404(steps, pk=d.get("step")), d["offset"]))
        if tool in READ - {"search_collection", "search_passages"}:
            return reply(**read(actor, d))
        if not d.get("request_id"):
            raise ValidationError("操作缺少请求编号。")
        # Serialize requests per editor. A retry returns the identical immutable checkpoint.
        with transaction.atomic():
            actor = actor_for(request, lock=True)
            if capability_snapshot(actor).access_level not in ("admin", "superadmin") or not has_capability(
                actor, Capability.RUN_ENRICHMENT
            ):
                raise PermissionDenied()
            fingerprint = digest(d)
            old = steps.filter(request_id=d["request_id"]).first()
            if old:
                if old.request_hash != fingerprint:
                    raise Changed()
                page = present(actor, old, d["offset"])
                extra = {"summary": digest_page(actor, old, page, ensure_access)} if tool in SUMMARY_TOOLS else {}
                return reply(step=page, replayed=True, **extra)
            if d.get("publication") and tool in ("add_records", "save_task_checkpoint"):
                from .services.publication_desk import version

                ed = get_object_or_404(Edition.objects.select_related("work"), pk=d["publication"])
                if version(ed) != d.get("publication_version"):
                    raise Changed()
                d.setdefault("records", []).append({"id": ed.work_id, "kind": "work", "edition_id": ed.pk})
            parent = None
            extra = {}
            if tool == "save_task_checkpoint":
                if d.get("step"):
                    raise Changed()
                state = {
                    "goal": d["goal"],
                    "section": d["section"],
                    "criteria": d.get("criteria", ""),
                    "records": [],
                    "searches": [],
                    "evidence": [],
                    "skills": select(d["section"], "", d["goal"]),
                }
                add_records(actor, state, d.get("records", []))
            else:
                parent = get_object_or_404(steps, pk=d.get("step"))
                if tool != "fork" and parent.children.exclude(operation="fork").exists():
                    raise Changed("这一步之后已有记录。请继续最新进度，或另开分支。")
                state = deepcopy(parent.state)
                ensure_access(actor, state)
                extra = perform(actor, d, state, parent)
            if len(json.dumps(state, ensure_ascii=False).encode()) > 768000:
                raise ValidationError("本任务资料过多，请分开整理。")
            step = IntelligentStep.objects.create(
                owner=actor,
                parent=parent,
                operation=tool,
                request_id=d["request_id"],
                request_hash=fingerprint,
                state=state,
            )
            page = present(actor, step, d["offset"])
            if tool in SUMMARY_TOOLS:
                extra["summary"] = digest_page(actor, step, page, ensure_access)
            return reply(step=page, **extra)
