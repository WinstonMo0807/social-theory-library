"""Resolve the last independently verified serial reading. Never choose a user-supplied destination."""
import json
import re
from hashlib import sha256
from uuid import UUID

import wiki_review_desk as history
from catalog.services.academic_reading import digest
from catalog.services.retrieval.academic_exact import live_scope
from compilation_status import last, verify_directory
from context_desk import BASE, access, artifact, guard
from edition_desk import _read, require

STATUS="wiki-increment.status.jsonl"


def verified_records(plan,proof):
    outcome,browser=history.runs(proof,"increment",6)
    selected=outcome["verified"]
    result=browser["wikiDraft"]["response"]["value"]
    summary=plan["results"]
    rows=summary["stages"]
    first=selected["first"]
    require(plan["production"] is False and plan["academic_acceptance"] is None
            and len(plan["stages"])==len(rows)==6 and plan["stages"][1]==plan["stages"][-1]
            and len(set(plan["stages"]))==5 and rows[1]==rows[-1]
            and rows[0]["visible"]==summary["before"] and summary["shared_added"]>0
            and rows[-1]["visible"]==summary["current"]==summary["before"]+summary["added"]
            and 0<rows[3]["visible"]<min(rows[2]["visible"],rows[4]["visible"])
            and max(rows[2]["visible"],rows[4]["visible"])<summary["current"]
            and type(first) is int and 0<=first<=6 and selected["confirmed"]==6
            and selected["writes"]==6-first and selected["repeat_writes"]==0
            and selected["interrupted"] is (first<4) and selected["recovered"] in ((1,) if first<4 else (0,1))
            and selected["publication"] is False and result["draft"] and result["notice"]
            and result["readerMatch"] and result["links"]==rows[-1]["links"]==browser["verified"]["urls"]
            and result["checks"]==[True]*5 and result["manual"]==0
            and result["active"]==1 and result["automatic"]==result["rows"]==6)
    return summary


def receipts(plan,proof):
    projection=plan["selection"]
    require(re.fullmatch("[0-9a-f]{64}",projection) and len(proof["journal"])==12)
    base=BASE/"ordered-native-1"
    home=base/projection
    verify_directory(base)
    verify_directory(home)
    require(json.loads(_read(home/"increment-selection.json",2048))==dict(seal=proof["seal"])
            and {p.name for p in home.iterdir()}==set(proof["journal"])|{"increment-selection.json"})
    previous=None
    for i in range(1,7):
        def read(kind):
            name=f"v{i}-{kind}.json"
            return json.loads(history.verified(home/name,proof["journal"][name],4096))
        a,b=read("intent"),read("verified")
        require(b["version"]==i and b["page"] and (not previous or b["page"]==previous)
                and a==dict(b,page=previous))
        previous=b["page"]
    return b


def reproduce(item,statuses,plan,heads,check):
    """A later reading may add units. Never silently add them to the already verified native edition."""
    import compiled_sources_desk as sources, book_review_desk as review
    from catalog.services.discovery_sources import source_queryset
    from catalog.services.research import worksheet_evidence as ev

    snapshot=review.latest()
    branch,receipt=review.compilation(snapshot)
    require(branch==heads[0])
    visible=sources.eligible(heads)
    ed=item["edition"]
    seed=artifact(artifact(plan["receipt"])["books"][ed])
    part=artifact(receipt["books"][ed])
    require(seed["edition"]==part["edition"]==ed and part["ordinal"]==seed["ordinal"]==plan["edition"]
            and seed["queue"]==part["queue"] and seed["entry"]["snapshot"]==part["entry"]["snapshot"])
    rows=[]
    view=review.reopen(item,statuses,part,snapshot[1]["index"][ed],visible,check,rows)
    book=view.book
    wanted=[r[-1] for r in seed["entry"]["bindings"]]
    ids=set(wanted)
    earlier=[r for r in rows if r["id"] in ids]
    require([r["id"] for r in earlier]==wanted)
    published=source_queryset("edition",["public"]).filter(pk=ed,work_id=item["work"],
        active_catalog_revision__document_revision_id=item["rev"],active_catalog_revision__reader_asset_id=item["asset"]
        ).values_list("active_catalog_revision__snapshot",flat=True).first()
    require(published and book.source["access"]=="public")
    sheets=ev.wiki.pages(book,earlier,artifact(part["queue"]),published["work"]["title"],check)
    selected=[s for s in sheets if s.spec["page_metadata"]["projection"]==plan["selection"]]
    require(len(selected)==1)
    sheet=selected[0]
    findings=ev.attribution.assess(book,part,rows,artifact,check)
    page=ev.project(book,earlier,sheet,findings,visible,check)
    require(len(page.scope)==plan["results"]["current"] and digest(page.page)==plan["stages"][-1])
    return page.page


def resolve(user,request):
    import compiled_sources_desk as sources
    access(user)
    user=sources.current_operator(user)
    require(request=={"op":"wikiIncrement"})
    check=guard()
    check(True)
    verify_directory(BASE)
    pointer=last(BASE/STATUS)
    require(pointer and pointer.get("checkpoint"))
    proof=artifact(pointer["checkpoint"])
    plan=artifact(proof["seal"])
    require(plan["version"]=="public-worksheet-change-1")
    directory=BASE.parent/"research-tasks-20261224"
    verify_directory(directory)
    shelf=json.loads(history.verified(directory/"shelf.json",artifact(history.AUDIT)["shelf"],131072))["items"]
    i=plan["edition"]
    require(type(i) is int and 1<=i<=len(shelf)==58)
    item=shelf[i-1]
    def authority():
        return live_scope(sources.current_operator(user),[item["edition"]])
    actor,statuses,scope=authority()
    require(actor and len(scope)==1 and scope[0]["access"]=="public"
            and all(item[k]==v for k,v in scope[0].items()))
    facts=verified_records(plan,proof)
    final=receipts(plan,proof)
    state=sources.heads()
    page=reproduce(scope[0],statuses,plan,state,check)
    def destination():
        return str(UUID(json.loads(_read(BASE.parent/"wiki.json",8192))["kb"]))
    kb=destination()
    slug=page["spec"]["slug"]
    require(sha256(json.dumps(kb).encode()).hexdigest()==plan["target"]
            and slug=="stl-d2-auto-"+plan["selection"][:24]
            and digest(page["draft"]["dependencies"])==final["proof"])
    check(True)
    require(last(BASE/STATUS)==pointer and receipts(plan,proof)==final and sources.heads()==state
            and authority()==(actor,statuses,scope) and destination()==kb)
    return dict(kb=kb,slug=slug,summary=f'上次核验共 {facts["current"]} 份机稿，新增 {facts["added"]} 份。待学术审核。')
