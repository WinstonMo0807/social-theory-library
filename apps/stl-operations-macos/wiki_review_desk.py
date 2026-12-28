"""Verify the last native history audit locally. No Wiki login, model, task or network request."""
from hashlib import sha256
import json
import re
from uuid import UUID

from catalog.services.academic_reading import digest
from catalog.services.research.edition_labels import publications
from catalog.services.retrieval.academic_exact import live_scope
from compilation_status import last, verify_directory
from context_desk import BASE, access, artifact, guard
from edition_desk import _read, require

AUDIT = "f5947400405ed0704a1a4c2bfaca1543730e33650f1d4cc285024cb17c754249"
OVERLAP = "9af4d3e535a9c924ddfd6e0365ce678ecbfc773a7c377cfe626871855889e190"
PROOF = "90161a47c9bee5bb83ca8bd0cd161437cd0eb1a63b1134b3259c8ec773309fdb"
PLAN = "6a13e0935e6cefa8463f6e32e1d9d06cad022f2094c927f3860e5e75b7a55315"


def verified(path, expected, limit=32768):
    raw = _read(path,limit)
    require(sha256(raw).hexdigest()==expected)
    return raw


def journal(projection, proof):
    require(re.fullmatch("[a-f0-9]{64}",projection) and len(proof)==22)
    root = BASE/"ordered-native-1"
    paths = [root,root/projection]
    for sub in ("source-drill","overlap","annotations"):
        paths.append(paths[-1]/sub)
    for path in paths:
        verify_directory(path)
    identity = None
    for i in range(1,12):
        home = paths[1 if i<=4 else 2 if i<=6 else 3 if i<=10 else 4]
        def get(kind):
            name = f"v{i}-{kind}.json"
            return json.loads(verified(home/name,proof[name],4096))
        intent,ack = get("intent"),get("verified")
        require(ack["version"]==i and ack["page"] and (not identity or ack["page"]==identity)
                and intent==dict(ack,page=identity))
        identity = ack["page"]
    # A later local write or an unacknowledged intent needs its own independent audit.
    for path,limit in zip(paths[1:],(4,6,10,11),strict=True):
        for item in path.iterdir():
            match = re.fullmatch(r"v([0-9]+)-(intent|verified)\.json",item.name)
            if match:
                require(int(match[1])<=limit)


def read_run(run,mode,seal,phase,version):
    require(mode in ("delivery","vue") and phase in ("overlap","annotation","increment")
            and re.fullmatch(f"{phase}-{mode}-[0-9]+",run["folder"]))
    root = BASE/"edition-standard-1"
    folder = root/run["folder"]
    verify_directory(root)
    verify_directory(folder)
    rows = [json.loads(line) for line in verified(folder/"steps.jsonl",run["steps"]).splitlines()]
    by_stage = {s["stage"]:s for s in rows}
    wanted = ["login"] if mode=="delivery" else ["start","login","wikiDraft","state"]
    require(len(rows)==len(by_stage) and list(by_stage)==["selected","headroom",*wanted,"verified","shutdown","complete"]
            and rows[0]["at"]==run["start"] and rows[0]["directory"]==folder.name
            and rows[0]["seal"]==rows[-1]["seal"]==seal and rows[-1]["at"]==run["end"]
            and rows[-1]["production"] is False and rows[-1]["models"]==0
            and by_stage["verified"]["versions"]==rows[-1]["versions"]==version
            and by_stage["shutdown"]["inactive"] is True and by_stage["shutdown"]["restored"]==run["program"])
    if mode=="delivery":
        require(by_stage["login"]["normal"] is True)
    else:
        state=by_stage["state"]["response"]["value"]
        require(all(by_stage[k]["response"]["ok"] is True for k in wanted)
                and state["login"]==1 and state["authStatus"]==200 and not any(
                    state[k] for k in ("refresh","blocked","external","errors","uiErrors")))
    return by_stage


def runs(proof,phase,version):
    a,b = proof["delivery"],proof["vue"]
    require(a["end"]<b["start"] and a["program"]==b["program"])
    return tuple(read_run(proof[k],k,proof["seal"],phase,version) for k in ("delivery","vue"))


def counters(plan, initial, delivered, browser):
    require(plan["exercise"] is True and plan["publication"] is False and len(plan["stages"])==10
            and plan["stages"][3]==plan["stages"][5]==plan["stages"][9] and len(initial["sizes"])==4)
    writes = delivered["verified"]
    result = browser["wikiDraft"]["response"]["value"]
    require(writes["first"]==6 and writes["writes"]==4 and writes["repeat_writes"]==0
            and writes["versions"]==10 and writes["publication"] is False
            and result["checks"]==[True]*9 and result["draft"] is True and result["readerMatch"] is True
            and result["rows"]==result["automatic"]==10 and result["manual"]==0 and result["active"]==1
            and result["notice"] is True and result["links"]==browser["verified"]["urls"]>0)
    a,both,b,clear = plan["counts"]
    total = initial["sizes"][-1]
    require([r["open_cases"] for r in plan["counts"]]==[1,2,1,0]
            and all(r["cited"]+r["context_only"]==r["held"]==total-r["visible"] for r in plan["counts"])
            and clear["held"]==0 and max(a["held"],b["held"])<both["held"]<a["held"]+b["held"])
    return dict(versions=result["rows"], links=result["links"], baseline=total,
                first=a["visible"], both=both["visible"], second=b["visible"], restored=clear["visible"],
                shared=a["held"]+b["held"]-both["held"], direct=both["cited"], context=both["context_only"])


def annotated(history, plan, previous, initial, proof, note, delivered, browser):
    """The evidence annotation extends the restored worksheet. It is not another withdrawal."""
    require(history["seal"]==PLAN==note["baseline"] and note["history"]==OVERLAP
            and len(history["journal"])==20 and history["journal"].items()<=proof["journal"].items()
            and history["vue"]["end"]<proof["delivery"]["start"]
            and note["target"]==plan["target"] and note["selection"]==initial["selection"]
            and note["publication"] is False and len(note["stages"])==11
            and note["stages"][:-1]==plan["stages"] and note["stages"][-1]!=plan["stages"][-1])
    n=note["counts"]
    put=delivered["verified"]
    page=browser["wikiDraft"]["response"]["value"]
    require(n["pages"]==n["available"]==1 and n["blocked"]==0 and
            n["blank"]+n["written"]==n["drafts"]==previous["restored"] and
            put["first"]==10 and put["writes"]==1 and put["repeat_writes"]==0
            and put["publication"] is False and put["states"].count("written")==1
            and page["rows"]==page["automatic"]==put["versions"]==11 and page["active"]==1
            and page["manual"]==0 and page["checks"]==[True]*10 and page["readerMatch"] is True
            and page["draft"] is True and page["notice"] is True
            and page["links"]==browser["verified"]["urls"]==n["links"]>previous["links"]
            and all(type(n[k]) is int and n[k]>=0 for k in ("scope_ranges","blank","groups","voice")))
    return dict(previous,versions=page["rows"],links=page["links"],exerciseVersion=previous["versions"],
                exerciseLinks=previous["links"],scopeLinks=n["scope_ranges"],blankScope=n["blank"],
                sharedGroups=n["groups"],voiceWarnings=n["voice"])


def current_page(item,statuses,audit,selected,note,state,check):
    """Require the selected original records and the complete annotated revision to reproduce today."""
    import book_review_desk as review
    import compiled_sources_desk as current
    from catalog.services.discovery_sources import source_queryset
    from catalog.services.research import worksheet_evidence as evidence

    snapshot=review.latest()
    branch,receipt=review.compilation(snapshot)
    if branch!=state[0] or receipt["origin"]["preview"]!=audit["preview"]:
        return False
    visible=current.eligible(state)
    ed=item["edition"]
    part=artifact(receipt["books"][ed])
    require(part["ordinal"]==selected["index"] and item["access"]=="public")
    records=[]
    view=review.reopen(item,statuses,part,snapshot[1]["index"][ed],visible,check,records)
    book=view.book
    seed=artifact(artifact(audit["preview"])["inputs"]["preview"])["books"][ed]
    wanted=[row[-1] for row in seed["bindings"]]
    original=set(wanted)
    early=[r for r in records if r["id"] in original]
    if (seed["snapshot"]!=book.snapshot or [r["id"] for r in early]!=wanted
            or digest(evidence.wiki.oc.project(book,early).dependency_map())!=seed["graph"]):
        return False
    published=source_queryset("edition",["public"]).filter(pk=ed,work_id=item["work"],
        active_catalog_revision__document_revision_id=item["rev"],
        active_catalog_revision__reader_asset_id=item["asset"]).values_list(
            "active_catalog_revision__snapshot",flat=True).first()
    if not published:
        return False
    sheets=evidence.wiki.pages(book,early,artifact(part["queue"]),published["work"]["title"],check)
    pages=[s for s in sheets if s.spec["page_metadata"]["projection"]==selected["projection"]]
    if len(pages)!=1 or digest(pages[0].render())!=note["stages"][1]:
        return False
    sheet=pages[0]
    if not sheet.blocks.keys()<=view.entries.keys():
        return False
    findings=evidence.attribution.assess(book,part,records,artifact,check)
    subset=[r for r in records if any(e["unit"]["id"] in sheet.blocks for e in r["entries"])]
    page=evidence.project(book,subset,sheet,findings,visible,check)
    return page.scope.keys()==sheet.blocks.keys() and digest(page.page)==note["stages"][-1]


def inspect(user, request):
    import compiled_sources_desk as current
    access(user)
    user=current.current_operator(user)
    require(request=={"op":"wikiHistory"})
    check = guard()
    check(True)
    verify_directory(BASE)
    audit,history,proof=artifact(AUDIT),artifact(OVERLAP),artifact(PROOF)
    note,plan=artifact(proof["seal"]),artifact(PLAN)
    inventory=artifact(note["inventory"])
    parent = artifact(plan["parent"])
    initial = artifact(parent["parent"])
    selected, = audit["series"]
    root = BASE.parent/"research-tasks-20261224"
    verify_directory(root)
    shelf = json.loads(verified(root/"shelf.json",audit["shelf"],131072))["items"]
    require(1<=selected["index"]<=len(shelf))
    source = shelf[selected["index"]-1]
    ed = source["edition"]
    actor,statuses,scope = live_scope(user,[ed])
    require(actor and len(scope)==1 and scope[0]["access"]=="public"
            and all(source[k]==v for k,v in scope[0].items()))
    card = publications({ed:scope[0]},statuses)[ed]
    projection = selected["projection"]
    require(projection in inventory["projections"] and inventory["publication"] is False
            and inventory["delivered"] is False and inventory["models"]==0)
    journal(projection,proof["journal"])
    def destination():
        return str(UUID(json.loads(_read(BASE.parent/"wiki.json",8192))["kb"]))
    kb=destination()
    require(sha256(json.dumps(kb).encode()).hexdigest()==plan["target"])
    previous=counters(plan,initial,*runs(history,"overlap",10))
    facts=annotated(history,plan,previous,initial,proof,note,*runs(proof,"annotation",11))
    def heads():
        return [last(BASE/(name+".status.jsonl"))["checkpoint"] for name in
                ("book-compilation","book-knowledge","layout-review")]
    status=heads()
    state=current.heads()
    matched=(status==[h["checkpoint"] for h in state] and
             current_page(scope[0],statuses,audit,selected,note,state,check))
    moved=status!=[inventory[k] for k in ("source","knowledge","layout")]
    check(True)
    journal(projection,proof["journal"])
    user=current.current_operator(user)
    require(live_scope(user,[ed])==(actor,statuses,scope) and status==heads()
            and state==current.heads() and destination()==kb)
    return dict(facts,at=proof["vue"]["end"],caption=card["caption"],matched=matched,shelfMoved=moved,
                kb=kb if matched else "",slug="stl-d2-auto-"+projection[:24] if matched else "",
                live=False,publication=False)
