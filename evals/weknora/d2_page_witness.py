"""Read back sealed per-edition evidence. Materialize only authorized working notes, in memory."""
from collections import Counter,defaultdict
from pathlib import Path
import time

from d2_discourse_plan import guarded
from d2_prefix import safe
from d2_unseen import SHA,sha,shelf,valid
from d2_edition_proofs import load

SOURCE="fafcad911409c049f8eed711ae6f52b206b014b3c5e8d0a27ee811238098b9cf"


def audit(check,store):
    import context_desk as desk
    from catalog.services.retrieval import edition_proofs as ep,page_witness as witness
    from catalog.services.academic_reading import digest,authorized_volume
    from catalog.services.retrieval.locators import current_source_locators
    items,statuses,current=shelf(check)
    documents=desk.artifact(SOURCE)
    wording=desk.artifact(documents["wording"])
    code=[sha(Path(m.__file__)) for m in (ep,ep.wording,ep.wording.speech,ep.wording.context_names)]
    valid(documents["scope"]==wording["scope"]==SHA and documents["code"]==code and
          documents["state"]=="internal_only","snapshot")
    totals=Counter()
    started=time.monotonic()
    books={}
    by_term=defaultdict(set)
    for i,item in enumerate(items):
        if i and not i%4:
            time.sleep(.4)
        current()
        ed=item["edition"]
        book=authorized_volume(item,statuses,check,raw_only=True)
        bundle=load(documents["books"][ed],desk)
        rows=load(wording["books"][ed],desk)["rows"]
        keys=sorted(bundle["anchors"])
        locs={}
        for j in range(0,len(keys),64):
            check()
            locs.update(current_source_locators([{"anchor_id":k} for k in keys[j:j+64]],[item["access"]]))
        current()
        valid(locs.keys()==bundle["anchors"].keys(),"anchor_status")
        def render(*off):
            return witness.PageProjection(bundle,rows,book,locs,check,withdrawn=off)
        view=render()
        blocks=view.graph.collection(kind="wiki_block")
        stamps=set()
        page_ids=set()
        anchors=set()
        refs={}
        for idx,node in enumerate(blocks):
            if not idx%24:
                check()
            key=node["id"]
            draft=witness.sheet(view,key,locs)
            valid(draft["review_required"] and not any(draft[k] for k in (
                  "publication_eligible","retrieval_eligible","speaker_verified","can_reuse_as_source")),"promotion")
            dependencies=set()
            pages=set()
            needed=False
            for source in draft["sources"].values():
                for role in source["roles"].values():
                    valid(book.verify(book.evidence(role["spans"]))==role["segments"],"mismatch")
                    if role["page_sources"]:
                        needed=True
                    for part in role["page_sources"]:
                        page=book.pages[part["page_number"]-1]
                        valid(page.key==part["page_id"] and key in view.backlinks(page.key) and
                              key in view.backlinks(part["id"]) and
                              page.text[part["start"]:part["end"]].isspace(),"stale_gap")
                        pages.add(part["page_id"])
                        page_ids.add(part["page_id"])
                        stamps.add(part["id"])
                    for anchor,_,_ in role["parts"]:
                        dependencies.add(anchor)
                        if role["page_sources"]:
                            anchors.add(anchor)
            valid(draft["links"].keys()==dependencies and all(key in view.backlinks(k) for k in dependencies),"deps")
            refs[key]=digest(draft)
            totals["depends_on_blank"]+=needed
            totals["linked_speech"]+=len(draft["sources"])>1
            totals["several_anchors"]+=len(dependencies)>1
            totals["several_pages"]+=len({locs[k]["segments"][0]["page_number"] for k in dependencies})>1
            if node.get("term"):
                by_term[node["term"]].add(item["work"])
        for choices,label in ((page_ids,"page"),(stamps,"whitespace"),(anchors,"anchor")):
            if choices:
                k=max(sorted(choices),key=lambda x:len(view.backlinks(x)))
                lost=set(view.backlinks(k))
                held=render(k)
                valid(lost and set(refs)-lost=={b["id"] for b in held.graph.collection(kind="wiki_block")}
                      and all(held.draft(x) is None for x in lost),"failure_to_hide")
                valid(all(digest(witness.sheet(held,b,locs))==refs[b] for b in set(refs)-lost),"changed_sibling")
                totals[label+"_drills"]+=1
                totals[label+"_held"]+=len(lost)
        if stamps:
            restored=render()
            valid(all(digest(witness.sheet(restored,k,locs))==v for k,v in refs.items()),"restoration")
        totals["bound"]+=len(blocks)
        totals["bound_"+item["access"]]+=len(blocks)
        totals["proofs"]+=len(view.lines)
        totals["books"]+=1
        current()
        books[ed]=digest(refs)
        if not (i+1)%12:
            print("rechecked",i+1,"drafts",totals["bound"],flush=True)
    totals["multi_work_spelling"]=sum(len(works)>1 for works in by_term.values())
    receipt=dict(input=SOURCE,books=books,scope=SHA,code=sha(Path(witness.__file__)),counts=dict(totals),
                 model_calls=0,withdrawal="simulation",state="internal_only")
    current()
    store.put(digest(receipt),receipt)
    valid(desk.artifact(digest(receipt))==receipt,"unreadable")
    print("page_sources",digest(receipt),dict(totals),round(time.monotonic()-started,2),flush=True)


if __name__=="__main__":
    safe(lambda:guarded("edition-page-sources",audit))
