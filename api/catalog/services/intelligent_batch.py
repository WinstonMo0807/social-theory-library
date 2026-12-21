"""Turn a finished private review into a resumable list of exceptions, without another AI call."""
from uuid import NAMESPACE_URL, uuid5

from django.contrib.auth import get_user_model
from django.db import transaction
from rest_framework.exceptions import PermissionDenied

from common.capabilities import Capability, capability_snapshot, has_capability
from catalog.models import Edition, IntelligentStep
from .intelligent_review import Changed, file_identity
from .intelligent_skills import select
from .intelligent_sources import asset_for
from .knowledge_sources import digest
from .workspace_edits import workspace_edit_version


def file_key(edition):
    if edition.state != "draft" or edition.active_catalog_revision_id:
        return None
    asset = asset_for(edition)
    return digest(file_identity(asset)) if asset else None


def reason(result):
    if result.get("skipped"):
        return "书目或文件已变，请重新核对"
    if result.get("duplicate"):
        return "馆内有相近版本，请核对是否重复"
    if result.get("review"):
        return f'{result["review"]} 项需要复核'
    if result.get("fallback"):
        return "有来源暂时无法读取"
    if result.get("missing"):
        return f'{result["missing"]} 项可以补充'
    return ""


@transaction.atomic
def finalize(job):
    """A lost queue-file write after commit must return exactly the same checkpoint."""
    if job["state"] != "complete" or job.get("step"):
        return
    size = len(job["items"])
    if len(job["results"]) != size or job["position"] != size or not 1 <= size <= 20:
        raise Changed()
    actor = get_user_model().objects.select_for_update().filter(pk=job["actor"], is_active=True).first()
    if (not actor or capability_snapshot(actor).access_level not in ("admin", "superadmin")
            or not all(has_capability(actor, cap) for cap in (Capability.EDIT_METADATA, Capability.RUN_ENRICHMENT))):
        raise PermissionDenied()
    request = uuid5(NAMESPACE_URL, f'stl-intelligent/batches/{actor.pk}/{job["batch"]}')
    fingerprint = digest([job["batch"], job["items"], job["results"]])
    old = IntelligentStep.objects.filter(owner=actor, request_id=request).first()
    if old:
        if old.operation != "batch_review" or old.request_hash != fingerprint:
            raise Changed()
        job["step"] = str(old.pk)
        return

    records = []
    clear, unavailable = [], []
    for item, result in zip(job["items"], job["results"], strict=True):
        key = item["edition"]
        if key != result["edition"]:
            raise Changed()
        edition = Edition.objects.select_related("work").filter(pk=key, work_id=item.get("work")).first()
        if not edition:
            unavailable.append(key)
            continue
        stale = (result.get("skipped") or workspace_edit_version(edition) != item["version"]
                 or not item.get("file") or file_key(edition) != item["file"])
        note = "书目或文件已变，请重新核对" if stale else reason(result)
        if not note:
            clear.append(key)
            continue
        optional = not (stale or any(result.get(k) for k in ("duplicate", "review", "fallback")))
        records.append({
            "kind": "work", "id": item["work"], "edition_id": key, "version": item["version"],
            "file": item.get("file"), "recheck": bool(stale), "reason": note, "optional": optional,
            "fields": [] if stale else result.get("fields", [])[:12],
        })
    records.sort(key=lambda r: r["optional"])
    goal = f"批量核对书目 · {size} 本"
    state = {
        "goal": goal, "section": "work", "criteria": "先看冲突、重复和版本变化，再处理可补充的空栏。",
        "records": records, "searches": [], "evidence": [], "skills": select("work", "batch", goal),
        "batch": {"id": job["batch"], "size": size, "clear": clear, "unavailable": unavailable,
                  "exceptions": len(records), "optional": sum(r["optional"] for r in records)},
    }
    step = IntelligentStep.objects.create(
        owner=actor, operation="batch_review", request_id=request, request_hash=fingerprint, state=state,
    )
    job["step"] = str(step.pk)


def require_current(record, edition):
    if record.get("recheck") or (record.get("file") and file_key(edition) != record["file"]):
        raise Changed("文件已变化，请先在任务里按新版本重新核对。")


def compare(actor, record):
    """Re-read only local sources for this exact edition. Never persist excerpts or send them to a model."""
    from .intelligent_review import review, snapshot

    if record.get("kind") != "work" or not record.get("edition_id") or not record.get("file"):
        raise Changed()

    def current():
        try:
            edition, asset, stamp = snapshot(record["edition_id"], record["version"])
        except Edition.DoesNotExist:
            raise Changed()
        if (not asset or edition.state != "draft" or edition.active_catalog_revision_id
                or str(edition.work_id) != record["id"] or record.get("recheck")
                or digest(file_identity(asset)) != record["file"]):
            raise Changed()
        return stamp

    stamp = current()
    result = review({"edition": record["edition_id"], "version": record["version"], "kind": "catalog",
                     "command": "", "cloud": False, "online": False}, actor, batch=True)
    if current() != stamp:
        raise Changed()
    rows = []
    for entry in result["entries"]:
        if entry["category"] == "checked":
            continue
        options = []
        for match in entry["options"][:2]:
            origin = match["sources"][0]
            options.append({"value": match["value"], "label": origin["label"], "page": origin["page"]})
        rows.append({"field": entry["field"], "current": entry["current"], "reason": entry["reason"],
                     "review": entry["category"] == "review", "options": options})
    rows.sort(key=lambda r: (not r["review"], not r["options"]))
    return {"rows": rows[:6], "total": len(rows)}
