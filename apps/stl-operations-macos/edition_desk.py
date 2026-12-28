"""Read the selected import's *STL* source by native one-based segment number.

The isolated Vue session supplies no identifiers, credentials, URLs or text.
A number selects an entry in the verified import, never a live ordinal in
an arbitrary library. The librarian can match its text before opening Reader.
"""
from hashlib import sha256
import json
from uuid import UUID, uuid5

from catalog.models import Edition, Work
from catalog.services.knowledge_sources import digest
from catalog.services.retrieval.academic_exact import live_scope
from catalog.services.retrieval.locators import current_source_locators
from catalog.services.retrieval.research_review import citation
from context_desk import BASE,access,artifact,guard,private,verify_directory

SEAL="348e17ad98d23bad2e72df0b2d4bee4e40d78de67dc726eb9efea04382c59d72"
SHELF="ac85fb3c713ca45b4defde88b8fd06923c373f6e4d6273ad20d6a8728c6af1ca"


def require(ok):
    if not ok:
        raise ValueError("edition unavailable")


def binding():
    folder=BASE/"edition-standard-1"
    for d in (BASE,folder):
        verify_directory(d)
    path=folder/"public-packets.json"
    require(path.is_file() and private(path) and not path.stat().st_mode&0o077 and path.stat().st_size<=8192)
    raw=path.read_bytes()
    require(sha256(raw).hexdigest()==SEAL)
    return json.loads(raw)


def route(user):
    access(user)
    return str(UUID(binding()["binding"]["kb"]))


def comparison_route(user):
    """Locate the verified cross-work draft, even when another draft has the same title."""
    access(user)
    check=guard()
    check(True)
    base=BASE/"edition-standard-1"
    folder=base/"circulation-1798162536477535000"
    for d in (BASE,base,folder):
        verify_directory(d)
    raw=_read(folder/"results.json",32768)
    require(sha256(raw).hexdigest()=="73f194b3dd46e1e24b45589f50cc3742d3e6d8ca5f8204920f2b827f1ca1dc56")
    receipt=_read(folder/"wiki-versions.json",32768)
    require(sha256(receipt).hexdigest()==json.loads(raw)["wiki"])
    data=json.loads(receipt)
    require(not data["autopublish"] and data["native_edit_source"]=="pipeline"
            and data["slug"]=="stl-d2-auto-"+data["exercise"][:24])
    deps=data["versions"][-1]["dependencies"]
    editions=[r["edition"] for r in deps]
    require(len(deps)==len(set(editions))==len({r["work"] for r in deps})==2)
    who,statuses,items=live_scope(user,editions)
    require(who and all(r["access"]=="public" for r in items))
    locs=current_source_locators([{"anchor_id":e["anchor"]} for e in deps],["public"])
    for e in deps:
        current,=[r for r in items if r["edition"]==e["edition"]]
        loc=locs[e["anchor"]]
        require(current["rev"]==loc["document_revision_id"]==e["revision"]
                and current["asset"]==loc["asset_id"]==e["asset"] and current["work"]==loc["work_id"]==e["work"]
                and loc["edition_id"]==e["edition"] and loc["content_hash"]==e["checksum"]
                and any(s["page_number"]==e["page"] and s["start"]<=e["start"]<e["end"]<=s["end"]
                        and s["validation"]=="verified_text" and s["offset_unit"]=="unicode_code_point"
                        for s in loc["segments"]))
    kb=str(UUID(json.loads(_read(BASE.parent/"wiki.json",8192))["kb"]))
    check(True)
    access(user)
    require((who,statuses,items)==live_scope(user,editions))
    return dict(kb=kb,slug=data["slug"])


def _read(path,limit):
    require(path.is_file() and not path.is_symlink() and private(path)
            and not path.stat().st_mode&0o077 and path.stat().st_size<=limit)
    return path.read_bytes()


def _documents(only=None):
    pilot=binding()
    index=artifact(pilot["manifest"])
    records={v["document"]:(ed,v) for ed,v in index["books"].items()}
    require(len(records)==len(index["books"]))
    folder=BASE/"edition-standard-1"
    live=folder/"shelf-native-1"
    entries=[dict(pilot,access="public")]
    first=str(uuid5(UUID(pilot["binding"]["kb"]),pilot["document"]))
    if only!=first and (folder/"shelf-requests.json").exists():
        raw=_read(folder/"shelf-requests.json",1024*1024)
        require(sha256(raw).hexdigest()==SHELF)
        sealed=json.loads(raw)
        require(sealed["scope"]==index["scope"])
        if live.exists():
            verify_directory(live)
            entries.extend(sealed["documents"])
    for i,entry in enumerate(entries):
        kb=str(UUID(entry["binding"]["kb"]))
        doc=str(uuid5(UUID(kb),entry["document"]))
        if only is not None and doc!=only:
            continue
        ed,ref=records[entry["document"]]
        if i:
            path=live/(entry["document"]+".json")
            if not path.exists():
                continue
            receipt=json.loads(_read(path,65536))
            require(receipt["source"]==SHELF and receipt["document"]==doc and
                    receipt["level"]==entry["access"] and not receipt["read_only"] and
                    receipt["count"]==entry["count"] and receipt["number"]==i)
        yield ed,ref,entry,kb,doc


def catalog(user):
    access(user)
    check=guard()
    check(True)
    who,statuses,visible=live_scope(user,None)
    current={v["edition"]:v for v in visible}
    books=list(_documents())
    frozen={}
    if len(books)>1:
        folder=BASE.parent/"research-tasks-20261224"
        verify_directory(folder)
        raw=_read(folder/"shelf.json",131072)
        require(sha256(raw).hexdigest()==artifact(binding()["manifest"])["scope"])
        frozen={i["edition"]:i for i in json.loads(raw)["items"]}
    titles={str(ed):[title,version,year,publisher] for ed,title,version,year,publisher in
            Edition.objects.filter(pk__in=[e for e,*_ in books if e in current]).values_list(
                "pk","work__title","version_label","publication_year","publisher")}
    result=[]
    for edition,ref,entry,kb,doc in books:
        check()
        if edition not in titles:
            continue
        item=current[edition]
        if not who or entry["access"]!=item["access"] or item["access"] not in statuses:
            continue
        if frozen:
            if not (ref["count"]==entry["count"]==frozen[edition]["kw"] and
                    all(frozen[edition][k]==v for k,v in item.items())):
                continue
        else:
            plan=artifact(ref["key"],ref["body"])
            if not (plan["source_complete"] and plan["info"]["source"]==item and
                    plan["info"]["expected"]==entry["count"] and plan["info"]["document"]==entry["document"]):
                continue
        label=" · ".join(str(v) for v in titles[edition] if v)
        result.append(dict(id=doc,kb=kb,count=entry["count"],label=label,level=item["access"]))
    check(True)
    access(user)
    require(result and len({x["id"] for x in result})==len(result)
            and (who,statuses,visible)==live_scope(user,None))
    return result


def resolve(user,numbers,document=None):
    access(user)
    check=guard()
    check(True)
    if document is None:
        pilot=binding()
        document=str(uuid5(UUID(pilot["binding"]["kb"]),pilot["document"]))
    require(isinstance(document,str) and str(UUID(document))==document)
    selected=list(_documents(document))
    require(len(selected)==1)
    edition,ref,seal,_,_=selected[0]
    require(0<len(numbers)<=32 and all(type(n) is int and 1<=n<=seal["count"] for n in numbers))
    who,statuses,items=live_scope(user,[edition])
    require(who and seal["access"] in ("public","registered") and
            seal["access"] in statuses and items[0]["access"]==seal["access"])
    book=artifact(ref["key"],ref["body"])
    require(book["source_complete"] and book["info"]["source"]==items[0] and
            book["info"]["document"]==seal["document"] and book["info"]["expected"]==seal["count"])
    rows=[r for group in book["groups"] for r in group["rows"]]
    require(len(rows)==seal["count"])
    wanted=[rows[n-1] for n in numbers]
    locs=current_source_locators([{"anchor_id":r[4]} for r in wanted],[seal["access"]])
    title=Work.objects.values_list("title",flat=True).get(pk=items[0]["work"])
    result=[]
    for n,(_,page,start,end,anchor,checksum,_) in zip(numbers,wanted,strict=True):
        check()
        loc=locs[anchor]
        require(loc["document_revision_id"]==items[0]["rev"] and loc["asset_id"]==items[0]["asset"]
                and loc["work_id"]==items[0]["work"] and loc["edition_id"]==edition and
                loc["anchor_id"]==anchor and len(loc["segments"])==1)
        s=loc["segments"][0]
        require(s["validation"]=="verified_text" and s["offset_unit"]=="unicode_code_point"
                and (s["page_number"],s["start"],s["end"])==(page,start,end) and
                s["exact"]==loc["exact"] and len(s["exact"])==end-start and digest(s["exact"])==checksum)
        result.append(dict(number=n,title=title,physical=page,label=s.get("printed_label") or "",
                           start=start,end=end,quote=s["exact"],url=citation(loc)))
    check(True)
    access(user)
    require((who,statuses,items)==live_scope(user,[edition]))
    return result
