"""Private single-host spool. No page text, instructions or generated material in checkpoints."""
import hashlib
from types import SimpleNamespace

from celery import shared_task
from django.contrib.auth import get_user_model
from django.conf import settings

from common.permissions import IsLibraryAdmin, CanEditMetadata, CanRunEnrichment
from distribution import edge_budget as ledger
from distribution.intelligent_budget import status
from .models import Edition
from .services.intelligent_review import review, snapshot, Changed
from .services.workspace_edits import workspace_edit_version

PERMISSIONS = (IsLibraryAdmin, CanEditMetadata, CanRunEnrichment)


def read(name):
    return ledger.load(name) if (ledger.root() / name).exists() else {}


def identifier(actor):
    return hashlib.sha256(str(actor.pk).encode()).hexdigest()


def preference(actor, edition, field="", scope="", hidden=False):
    """Explicit opt-out only. Never infer preferences from an edit, unlock or dismissal."""
    with ledger.lock("review-settings"):
        who = identifier(actor)
        local = "review-settings-" + who + ".json"
        global_name = "review-defaults.json"
        personal, library = read(local), read(global_name)
        obj = str(edition)
        if scope == "library":
            library[field] = hidden
            ledger.save(global_name, library)
        elif scope == "object" and edition:
            personal.setdefault(obj, {})[field] = hidden
            ledger.save(local, personal)
        return {"library": sorted(k for k, v in library.items() if v),
                "object": sorted(k for k, v in personal.get(obj, {}).items() if v)}


def candidates():
    return Edition.objects.filter(state="draft", active_catalog_revision__isnull=True,
                                  assets__is_current=True, assets__kind="normalized", assets__status="ready",
                                  assets__validation_status="valid").select_related("work").distinct().order_by("-updated_at")


def manage(actor, data):
    action = data["action"]
    if action == "list":
        return {"choices": [{"id": str(e.pk), "title": e.work.title, "version": workspace_edit_version(e)}
                            for e in candidates()[:20]],
                "scheduler": "stl-intelligent-review" in settings.CELERY_BEAT_SCHEDULE}
    path = "review-queue-" + identifier(actor) + ".json"
    if action == "start":
        items = []
        for entry in data["items"]:
            edition, asset, stamp = snapshot(entry["id"], entry["version"])
            if not asset or edition.state != "draft" or edition.active_catalog_revision_id:
                raise Changed()
            items.append({"edition": str(edition.pk), "version": entry["version"], "fingerprint": stamp})
    with ledger.lock("review-queue"):
        job = read(path)
        if action == "start":
            if job and job["position"] < len(job["items"]):
                raise Changed("已有未完成的批次。请继续或结束原批次。")
            job = {"actor": str(actor.pk), "items": items, "position": 0, "results": [],
                   "online": data["online"], "cloud": data["cloud"], "state": "running"}
        elif job and action in ("pause", "resume", "cancel") and job["position"] < len(job["items"]):
            if action == "cancel":
                job = {}
            else:
                job["state"] = "paused" if action == "pause" else "running"
                if action == "resume":
                    job.pop("after", None)
        if action != "status":
            ledger.save(path, job)
        return {"job": {"state": job["state"], "done": job["position"], "total": len(job["items"]),
                        "results": job["results"]} if job else None}


def advance(path):
    with ledger.lock("review-queue"):
        job = read(path)
        if not job or job["state"] not in ("running", "tomorrow") or job.get("after", 0) > ledger.today():
            return False
        index = job["position"]
        item = job["items"][index]
    who = get_user_model().objects.filter(pk=job["actor"], is_active=True).first()
    request = SimpleNamespace(user=who, headers={"X-Editor-Owner": job["actor"]})
    quota = status(str(who.pk)) if who and job["cloud"] else None
    new_state = "running"
    result = {"edition": item["edition"]}
    try:
        if not who or not all(p().has_permission(request, None) for p in PERMISSIONS):
            new_state = "paused"
        elif quota and (quota["tier"] != "all" or quota["calls"] <= 10):
            new_state = "tomorrow"  # hold the last ten slots for live work
        else:
            edition, asset, stamp = snapshot(item["edition"], item["version"])
            if not asset or stamp != item["fingerprint"] or edition.state != "draft" or edition.active_catalog_revision_id:
                raise Changed()
            content = review({**item, "command": "", "kind": "catalog", "online": job["online"],
                              "cloud": job["cloud"]}, who, batch=True)
            result["fields"] = sorted({r["field"] for r in content["entries"] if r["category"] == "review"})
            result.update(work=str(edition.work_id), review=sum(r["category"] == "review" for r in content["entries"]),
                          missing=sum(r["category"] == "missing" for r in content["entries"]),
                          fallback=any("暂不可用" in n or "未配置" in n for n in content["notes"]))
    except ledger.BudgetUnavailable:
        new_state = "tomorrow"
    except (Changed, Edition.DoesNotExist):
        result["skipped"] = True
    except Exception:
        new_state = "paused"
    with ledger.lock("review-queue"):
        if read(path) != job:  # paused or cancelled while a request was in flight
            return True
        job["state"] = new_state
        if new_state == "tomorrow":
            job["after"] = ledger.today() + 1
        if new_state == "running":
            job["position"] += 1
            job["results"].append(result)
            if job["position"] == len(job["items"]):
                job["state"] = "complete"
        ledger.save(path, job)
    return True


@shared_task(name="catalog.intelligent_queue.tick", ignore_result=True, queue="celery")
def tick():
    try:
        with ledger.lock("review-worker", wait=False):
            for path in sorted(ledger.root().glob("review-queue-*.json"), key=lambda p: p.stat().st_mtime):
                if advance(path.name):
                    break  # one edition per beat, across all administrators
    except (BlockingIOError, ledger.BudgetUnavailable):
        return
