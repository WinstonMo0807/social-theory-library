"""Mac-only research pilot. Authenticated IPC, no web listener or privileged Vue bridge."""
import fcntl
import json
import stat
import os
from pathlib import Path
from uuid import UUID
from urllib.parse import urlsplit

from django.conf import settings
from common.capabilities import Capability, has_capability
from catalog.services.discovery_projection import active_generation, discovery_candidates
from catalog.services.discovery_sources import edition_scope_records
from catalog.services.knowledge_sources import digest
from catalog.services.retrieval.exact_reading import literal
from catalog.services.retrieval.locators import current_source_locators, attach_locators
from catalog.services.retrieval.research_review import citation, live_proofs, project, question_leads
from reading.research import access_for, citation_reader
from weknora_control import ROOT, private

BUNDLE = "research-desk-v1.json"


THEORY = "theory-desk-v1.json"


def load(theory=False):
    file = ROOT / (THEORY if theory else BUNDLE)
    if (not ROOT.is_dir() or not private(ROOT) or not file.is_file() or not private(file)
            or file.stat().st_mode & 0o077 or file.stat().st_size > 2_000_000):
        raise ValueError("no private snapshot")
    data = json.loads(file.read_bytes())
    if data["schema"] != "stl.research-desk.v1" or data["state"] != "machine_draft":
        raise ValueError("unexpected research snapshot")
    return data


def confirm(user, bundle, key):
    # Immutable, per-user, per-revision receipts. Never approve a claim or alter a manuscript.
    review = ROOT / "desk-checks"
    review.mkdir(mode=0o700,exist_ok=True)
    if not private(review) or review.stat().st_mode & 0o077:
        raise ValueError("invalid review directory")
    entry = bundle["refs"][key]
    identity = digest([str(user.pk),entry["ref"],entry["offset"],entry["end"],entry["check"]])
    receipt = {"status":"location_only","identity":identity}
    file = review / (identity + ".json")
    try:
        fd = os.open(file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        if not private(file) or file.stat().st_size > 1024 or json.loads(file.read_bytes()) != receipt:
            raise ValueError("review conflict")
        return "此前已核过这处位置，观点仍待审。"
    with os.fdopen(fd,"w") as output:
        json.dump(receipt,output)
        output.flush()
        os.fsync(output.fileno())
    return "仅在本机记下已核位置，未批准观点。"


def review_queue(user, data, request, blocks):
    """Append-only, personal holds on the research desk. No server changes."""
    frozen = digest(data)
    path = ROOT / ("theory-holds-" + digest([str(user.pk), frozen]) + ".jsonl")
    target = request.get("holdPage", "")
    if not target and not path.exists():
        return set(), digest([frozen, []])
    available = {b["id"] for b in blocks if b["kind"].startswith("Wiki")}
    if target and (target not in available or request.get("confirm") or request.get("query")
                   or request.get("linksOnly") or type(request.get("restore")) is not bool):
        raise ValueError("no current page")
    mode = (os.O_APPEND | os.O_CREAT | os.O_RDWR) if target else os.O_RDONLY
    fd = os.open(path, mode | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd,"a+" if target else "r") as f:
        fcntl.flock(fd,fcntl.LOCK_EX if target else fcntl.LOCK_SH)
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_nlink!=1
                or info.st_mode & 0o077 or info.st_size>4_000_000):
            raise ValueError("unexpected review history")
        f.seek(0)
        history,held = [],set()
        for line in f:
            entry=json.loads(line)
            if (not isinstance(entry,list) or len(entry)!=2 or type(entry[0]) is not str
                    or type(entry[1]) is not bool or entry[1]!=(entry[0] in held)):
                raise ValueError("invalid review event")
            history.append(entry)
            (held.discard if entry[1] else held.add)(entry[0])
        if target:
            restore=request["restore"]
            if (request.get("stamp")!=digest([frozen,history]) or restore!=(target in held)
                    or digest(load(True))!=frozen):
                raise ValueError("refresh this review first")
            history.append([target,restore])
            print(json.dumps(history[-1]),file=f,flush=True)
            os.fsync(fd)
            (held.discard if restore else held.add)(target)
        return held,digest([frozen,history])


def serve(user, request):
    if not user.is_authenticated or not user.is_active or not all(has_capability(user,c) for c in (
            Capability.MANAGE_SEARCH_RUNTIME, Capability.VIEW_EVIDENCE)):
        raise PermissionError
    if "survey" in request:
        from survey_desk import serve as survey
        return survey(user, request)
    if "workTrace" in request:
        from work_trace_desk import inspect
        return inspect(user,request)
    if "selectionUses" in request:
        from selection_desk import open_selection
        return open_selection(user,request)
    if request.get("proofSheet") is True:
        from proof_desk import source_packet
        return source_packet(user,request)
    if request.get("discourse") is True:
        if request.get("section") == "turns":
            from voice_scope_desk import open_turns
            return open_turns(user,request)
        if request.get("section") == "transitions":
            from transition_desk import open_transitions
            return open_transitions(user,request)
        if request.get("section") == "continuous":
            if request.get("view") == "sequence":
                from sequence_desk import open_sequence
                return open_sequence(user,request)
            if request.get("view") == "passages":
                from passage_desk import open_passages
                return open_passages(user,request)
            from continuous_desk import open_continuous
            return open_continuous(user,request)
        if request.get("section") == "atlas":
            from chapter_catalog import open_catalog
            return open_catalog(user,request)
        if request.get("section") == "chapter":
            from chapter_desk import open_chapter
            return open_chapter(user,request)
        from discourse_desk import open_readings
        return open_readings(user,request)
    if "supplement" in request:
        from context_desk import supplement
        return supplement(user,request)
    if request.get("voiceSample") is True:
        if "scopeReview" in request:
            from voice_scope_desk import first_reading
            return first_reading(user,request)
        from voice_review import open_sample
        return open_sample(user, request)
    if request.get("blind") is True:
        from blind_review import open_item
        return open_item(user, request)
    if request.get("context") is True:
        if request.get("role") in ("return","comparison"):
            from return_desk import search
            return search(user,request)
        from context_desk import open_context
        return open_context(user, request)
    theory = request.get("theory") is True
    data = load(True) if theory else load()
    statuses = access_for(citation_reader(user))
    active = {str(k):rev for k,rev,_ in edition_scope_records(statuses)}
    generation = active_generation()
    if str(getattr(generation,"pk",None)) != data["generation"]:
        raise ValueError("refresh the snapshot")
    books = [b for b in data["shelf"] if active.get(b["edition"]) == b["revision"]]
    by_id = {x["edition"]:x for x in books}
    chosen = list(dict.fromkeys(str(UUID(k)) for k in request.get("editions",[])))
    if len(chosen)>2 or any(k not in by_id for k in chosen):
        raise ValueError("selection no longer available")
    allowed = {key:active[key] for key in chosen or by_id.keys()}
    if not allowed:
        raise ValueError("no scope")
    refs = data["refs"]
    proofs = live_proofs(refs, allowed, statuses)
    blocks = project(data["blocks"], proofs, data["withdrawn"])
    stamp = digest(data)
    if theory:
        held,stamp=review_queue(user,data,request,blocks)
        if request.get("heldOnly") is True:
            blocks=[b for b in blocks if b["id"] in held]
        else:
            blocks=project(data["blocks"],proofs,set(data["withdrawn"]) | held)
    if not chosen and not request.get("query"):
        for block in blocks:
            if block["id"] in data.get("addition", {}).get("changed", []):
                block["kind"] += " · 模拟补书后新增"
    message = "本机试验副本，专题均待学术审核。"
    if len(books)!=len(data["shelf"]) or len(active)!=len(books):
        message = "馆藏已变化，仅显示快照与当前权限一致的版本。"
    anchors = [{"anchor_id":b["anchor"]} for b in books]
    locations = current_source_locators(anchors,statuses)
    shelf = []
    for b in books:
        loc = locations.get(b["anchor"])
        url = ""
        if loc and (loc["edition_id"],loc["document_revision_id"],loc["content_hash"]) == (
                b["edition"],b["rev"],b["checksum"]):
            url = citation(loc)
        shelf.append(dict(id=b["edition"],title=b["title"],info=b["info"],url=url))
    hits = []
    q = request.get("query","")
    if not isinstance(q,str) or len(q)>500:
        raise ValueError("invalid query")
    if q.strip():
        if request.get("literal") is True:
            result = literal(q,allowed,statuses)
            rows = result["rows"]
            message = "按修订原字查找。"
            if result["truncated"]:
                message += "结果截至前20段。"
            if result["rejected"]:
                message += "有位置未通过核验。"
        else:
            if urlsplit(settings.MEILISEARCH_URL).hostname not in ("localhost","::1","127.0.0.1"):
                raise ValueError("local index required")
            filters = {"_excluded_edition_ids":sorted(set(active)-set(allowed)),
                       "_baseline":True,"_keyword_only":True}
            ctx = {"verify_generation_index":True, "generation":generation}
            reply = discovery_candidates(q,"passages",filters,statuses,limit=20,request_context=ctx)
            if reply["warnings"] or set(ctx.get("passage_scopes") or []) != {
                    s for k,rev,s in edition_scope_records(statuses) if allowed.get(str(k))==rev}:
                raise ValueError("query failed")
            rows = attach_locators(reply["sparse"])
            message = "当前版本关键词检索，未调用模型。"
        valid = current_source_locators(rows,statuses)
        for row in rows:
            loc = valid.get(row.get("anchor_id"))
            if (loc and loc["exact"] == row["text"] and
                    allowed.get(loc["edition_id"]) == row["source_revision"]):
                hits.append(dict(id=row["id"],title=by_id[loc["edition_id"]]["title"],
                    info=loc["exact"][:420],url=citation(loc)))
        if not hits:
            message += "范围内没有可核验命中。"
        # No draft is added to the ranked results. Restrict all dependent blocks too.
        leads = question_leads(q,data["blocks"],{b["id"] for b in blocks})
        blocks = [b for b in blocks if any(p["key"] in leads for p in b["proofs"])]
    if theory:
        if request.get("linksOnly") is True:
            blocks = [b for b in blocks if b["kind"].startswith("图谱")]
        else:
            blocks = [b for b in blocks if b["kind"].startswith("Wiki")]
        message += f" 当前范围有 {len(blocks)} 项。发言角色和解释均待核。"
    if request.get("confirm"):
        key = request["confirm"]
        if (request.get("stamp") != stamp or key not in proofs or
                not any(p["key"]==key for b in blocks for p in b["proofs"])):
            raise ValueError("stale confirmation")
        latest = (review_queue(user,load(True),{},blocks)[1] if theory else digest(load()))
        if latest != stamp:
            raise ValueError("snapshot changed")
        message = confirm(user,data,key)
    return dict(shelf=shelf,blocks=blocks,hits=hits,stamp=stamp,message=message)
