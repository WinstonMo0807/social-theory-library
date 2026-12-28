"""Look up actual anchors and direct and indirect back-references for one current reading."""
from hashlib import sha256
from pathlib import Path
from uuid import UUID

from catalog.services.academic_reading import authorized_volume,ensure
from catalog.services.retrieval import edition_proofs as ep,page_witness as witness,correction_impact
from catalog.services.retrieval.locators import current_source_locators
from catalog.services.retrieval.academic_exact import live_scope
from context_desk import artifact,access,guard
import wording_desk

INDEX="17d191ceb41152528fcf15ecfaa121fc84936ed3c6d09ee8cfdb618716bec762"


def code(module):
    return sha256(Path(module.__file__).read_bytes()).hexdigest()


def source_packet(user,data):
    from chapter_catalog import current_operator
    access(user)
    user=current_operator(user)
    check=guard()
    check(True)
    ed=str(UUID(data["edition"]))
    ensure(ed==data["edition"] and isinstance(data["origin"],str),"selection")
    who,statuses,items=live_scope(user,[ed])
    item,=items
    ensure(who and item["revision"]==data["stamp"] and item["rev"]==data["revision"],"source_changed")
    proof=artifact(INDEX)
    index=artifact(proof["input"])
    wp=ep.wording
    ensure(proof["state"]==index["state"]=="internal_only" and proof["code"]==code(witness) and
           index["code"]==[code(m) for m in (ep,wp,wp.speech,wp.context_names)] and
           index["wording"]==wording_desk.RECEIPT and proof["scope"]==index["scope"],"offline")
    def load(pointer):
        return artifact(pointer["key"],pointer["body"])
    pack=load(index["books"][ed])
    wording=load(artifact(index["wording"])["books"][ed])
    ensure(wording["source"]==pack["source"] and all(pack["source"][k]==v for k,v in item.items()),"out_of_date")
    rows=wording["rows"]
    focus=[row for row in rows if row["origin"]==data["origin"]]
    ensure(len(focus)==1,"missing")
    book=authorized_volume(item,statuses,check,raw_only=True)
    locs={}
    required=sorted(pack["anchors"])
    for j in range(0,len(required),64):
        check()
        locs.update(current_source_locators([dict(anchor_id=k) for k in required[j:j+64]],[item["access"]]))
    view=witness.PageProjection(pack,rows,book,locs,check)
    blocks=[b for b in view.graph.backlinks(focus[0]["id"]) if b["kind"]=="wiki_block"]
    ensure(len(blocks)==1,"missing_source")
    key=blocks[0]["id"]
    draft=witness.sheet(view,key,locs)
    ensure(draft and draft["focus"]==focus[0]["id"] and draft["review_required"] and not
           (draft["speaker_verified"] or draft["publication_eligible"] or draft["retrieval_eligible"]),"identity")
    usage={}
    blanks=set()
    for uid,frame in draft["sources"].items():
        for role,details in frame["roles"].items():
            label=("" if uid==draft["focus"] else "关联发言 · ")+wording_desk.label(role)
            for witness_part in details["page_sources"]:
                blanks.add(witness_part["id"])
            for anchor,a,b in details["parts"]:
                usage.setdefault(anchor,set()).add((a,b,label))
    records=[]
    impacts=correction_impact.CorrectionImpact(book,view,pack["anchors"],check)
    for anchor,roles in sorted(usage.items(),key=lambda pair:pack["anchors"][pair[0]][:3]):
        check()
        n,left,right,_=pack["anchors"][anchor]
        page=book.pages[n-1]
        start=min(a for a,_,_ in roles)
        end=max(b for _,b,_ in roles)
        backlinks=view.backlinks(anchor)
        ensure(key in backlinks and left<=start<end<=right,"orphan")
        records.append(dict(id=anchor,physical=n,printed=str(page.label or ""),url=draft["links"][anchor],
                            exact=page.text[start:end],start=start,end=end,uses=len(backlinks),
                            ranges=[dict(start=a,end=b,label=label,
                                         impact=impacts.summary(book.evidence([(n,a,b)]),key))
                                    for a,b,label in sorted(roles)]))
    check(True)
    user=current_operator(user)
    ensure(records and (who,statuses,items)==live_scope(user,[ed]),"stale")
    return dict(records=records,blanks=len(blanks),reviewRequired=True)
