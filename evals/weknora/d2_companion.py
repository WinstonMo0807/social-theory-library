"""Local private companion to a sealed primary response, plus draft withdrawal and recovery tests.

Never opens targets while generating secondary lists. No vectors, inference,
Web writes, publication, or collection of personal evaluations.
"""
from collections import Counter, defaultdict
from dataclasses import asdict
from pathlib import Path
from time import monotonic

from d2_route_questions import ROOT,KINDS,valid,key,sha,locked,freeze,guarded,safe,desk,load_routes
from d2_reading_routes import authority,inventory,volume,summary,independent
from d2_route_resume import validate

CATALOGUE = "2d634b3fcbd855396ad4f44531654e8a8979b136d352f3fc79694cb357d72876"
RESULTS = dict(chapter="db947557465edae0fcb3f68418a495c9aa0a54bb38ba7ec6ce8f06a61a996881",
               excerpt="2fd9bf6d24662b9c2c3ef821c8985acd1a81247fbac0a2062f5304e064e09c77")
LIMIT=8


def fingerprint():
    from catalog.services.retrieval import reading_dependencies, parallel_reading, reading_draft
    from catalog.services import academic_links,academic_notebook
    return key([sha(Path(__file__)),*[sha(Path(m.__file__)) for m in
                (reading_dependencies,parallel_reading,reading_draft,academic_links,academic_notebook)]])


def signed_units(check,store,receipt,linked,items,access,current):
    from catalog.services.retrieval import ordered_compilation as oc
    def read(handle,sig):
        raw=store.get(handle)
        valid(key(raw)==sig,"changed_receipt")
        return raw
    claims={}
    source,snapshot,_=linked
    for item in items:
        ed=item["edition"]
        if ed not in receipt["books"]:
            continue
        book,plan=volume(item,access,store,check,current)
        data=receipt["books"][ed]
        queue,atlas,ledger=inventory(oc,store,source,snapshot,item)
        records,view=oc.replay(book,plan,atlas,queue,ledger,data,read,check)
        valid(summary(records,view)==data["counts"] and
              all(data[k]==v for k,v in independent(view,records).items()),"bindings")
        for row in records:
            for entry in row["entries"]:
                unit=entry["unit"]
                uid=unit["id"]
                valid(uid not in claims,"repeat")
                claims[uid]=(unit,view.notes[uid])
    valid(len(claims)==receipt["counts"]["proposals"],"wrong_count")
    return claims


def proof_ids(page):
    return set(page.originals)|{k for _,src,dst in page.comparisons for k in (src,dst)}


def verify_sources(guide,items,access,check,current,ids):
    from catalog.services.academic_reading import authorized_volume
    grouped=defaultdict(list)
    for pid in ids:
        ref=guide.positions[pid]["proof"]
        grouped[ref["edition"]].append(ref)
    witness={}
    for ed,refs in grouped.items():
        check()
        book=authorized_volume(items[ed],access,check,raw_only=True)
        for ref in refs:
            valid(book.verify(ref) and ref["id"] not in witness,"different_page")
            witness[ref["id"]]=key(ref)
        del book
    current()
    valid(set(witness)==set(ids),"missing_page")
    return witness


def exercise(index,guide,claims,live,holds,verify,renew,check,current):
    from catalog.services.retrieval.reading_draft import compose
    from catalog.services.retrieval.reading_dependencies import CurrentReadings
    state=Counter()
    pages=dict(live.pages)
    valid(pages.keys()==claims.keys() and not live.pending,"missing_note")
    def draft(uid):
        page=live.get(uid)
        record=compose(live,*claims[uid],verify,related=tuple(k for k,_,_ in page.comparisons))
        valid(record.block==claims[uid][1] and record.state=="machine_draft" and
              not record.publication_eligible and {k for k,_ in record.sources}==proof_ids(page),"draft")
        return record.version
    versions={}
    for uid,page in sorted(pages.items()):
        check()
        versions[uid]=draft(uid)
        state.update(notes=1,originals=len(page.originals),linked=len(page.comparisons))
    def rebind(page):
        return all(verify(guide.positions[k]["proof"]) for k in proof_ids(page))
    def change(keys):
        holds[0]+=1
        holds[1]=keys
        live.sync()
    def refresh(view):
        count=0
        while view.pending:
            current()
            count+=len(view.refresh(rebind,check,limit=16))
        return count
    # Use the first shared literal with more than one originating note; no targets or queries.
    shared=defaultdict(set)
    for uid,page in pages.items():
        for pid in page.originals:
            shared[pid].add(uid)
    pid=next(k for k in sorted(shared) if len(shared[k])>=2)
    uid=sorted(shared[pid])[0]
    other=sorted(shared[pid])[1]
    change({uid})
    valid(live.get(uid) is None and live.get(other) is pages[other] and
          pid in live.available(check).positions,"shared")
    valid(refresh(live)==1 and uid not in live.pages,"held_unit")
    change(set())
    valid(refresh(live)==1 and live.get(uid)==pages[uid],"restore_unit")
    change({pid})
    impacted=set(live.pending)
    valid(shared[pid]<=impacted and impacted<pages.keys() and
          all(live.get(k) is None for k in impacted),"held_excerpt")
    valid(pid not in live.available(check).positions,"withdrawn_suggestion")
    state.update(affected=len(impacted),unaffected=len(pages)-len(impacted),
                 blocked_routes=len(live.blocked.routes),shared=len(shared[pid]))
    live.refresh(rebind,check,limit=1)
    # A new reader with only the authority state may not reuse any stale cached output.
    restarted=CurrentReadings(index,lambda:tuple(holds))
    refresh(restarted)
    valid(refresh(live)==len(impacted)-1 and live.pages==restarted.pages and
          all(live.pages[k] is pages[k] for k in pages.keys()-impacted),"changed_unrelated")
    change(set())
    valid(all(live.get(k) is None for k in impacted),"automatic_reuse")
    renew(set().union(*(proof_ids(pages[k]) for k in impacted)))
    valid(refresh(live)==len(impacted) and live.pages==pages and
          all(draft(k)==versions[k] for k in impacted),"restore")
    # A distinct comparison can disappear without withdrawing the original note.
    uid=next(k for k in sorted(pages) if pages[k].comparisons)
    edge,src,dst=pages[uid].comparisons[0]
    change({edge})
    valid(live.pending=={uid} and refresh(live)==1 and live.get(uid).originals==pages[uid].originals
          and len(live.get(uid).comparisons)==len(pages[uid].comparisons)-1
          and draft(uid)!=versions[uid],"wrong_link")
    change(set())
    renew(proof_ids(pages[uid]))
    valid(refresh(live)==1 and draft(uid)==versions[uid],"relink")
    doc=guide.positions[dst]["windows"][0]
    change({doc})
    valid(not live.pending and live.pages==pages and doc not in live.available(check).documents
          and draft(uid)==versions[uid],"changed_historic_note")
    state.update(window_routes=len(live.blocked.routes),resumed=1,link_only=1,restored=len(impacted))
    change(set())
    current()
    valid(live.available(check) is guide and not live.pending and live.pages==pages,"incomplete")
    return dict(counts=dict(state),versions=key(versions),real_withdrawal=False,human=0)


def replay(check,store,live,guide,verify,staff,books,access,current,folder,plan):
    from readonly import g
    from matched_shelf import verified
    from catalog.services.retrieval.parallel_reading import supplement
    from d2_four import summary
    for kind in KINDS:
        path=ROOT/kind
        desk.verify_directory(path)
        results=locked(path/"results.json",RESULTS[kind])
        data=locked(path/"seal.json",results["seal"])
        prompts=locked(path/"queries.json",data["questions"])
        valid(len(prompts)==24 and data["catalogue"]==CATALOGUE and data["kind"]==kind and
              prompts.keys()==results["entries"].keys(),"inputs")
        outcomes={}
        timings=[]
        for qid,(handle,sig) in results["entries"].items():
            current()
            row=store.get(handle)
            valid(key(row)==sig and row["seal"]==results["seal"] and row["query"]==qid,"record")
            primary=tuple(row["arms"]["C"])
            refs=verified(g,primary,access,books,check)
            valid(all(row["refs"][k]==refs[k] for k in primary),"stale_primary")
            def follow():
                start=monotonic()
                more=supplement(staff,live,g,prompts[qid],current,
                                original=tuple(refs.values()),limit=LIMIT)
                ms=round((monotonic()-start)*1000,2)
                valid(key(row)==sig and tuple(row["arms"]["C"])==primary and
                      len(more)<=LIMIT and all(asdict(v) in row["route"]["offers"] for v in more)
                      and all(verify(guide.positions[k]["proof"]) for v in more
                              for k in (v.via,v.excerpt)),"unexpected_response")
                return dict(primary=key(primary),question=qid,plan=plan,elapsed_ms=ms,
                            links=[asdict(v) for v in more])
            slot=key(["follow",plan,kind,qid,sig])
            result=store.step("reading-companion",slot,follow,current)
            valid(result["plan"]==plan and result["question"]==qid and result["primary"]==key(primary),
                  "replaced")
            outcomes[qid]=[slot,key(result)]
            timings.append(result["elapsed_ms"])
        current()
        stamp=freeze(folder/(kind+".json"),dict(entries=outcomes,primary=RESULTS[kind],plan=plan))
        print(kind,stamp,len(outcomes),summary(timings),flush=True)


def run(check,store):
    from django.contrib.auth import get_user_model
    from catalog.services.retrieval import route_documents
    from catalog.services.retrieval.reading_dependencies import ReadingDependencies,CurrentReadings
    from catalog.services.retrieval.route_search import ReadingGuide
    from readonly import g
    validate(check,store,complete=True)
    folder=ROOT/"companion-1"
    folder.mkdir(mode=0o700,exist_ok=True)
    desk.verify_directory(folder)
    parts,identity,items,access,current=load_routes(check,store,CATALOGUE)
    staff=get_user_model().objects.get(username="stl-test-admin",is_active=True)
    books={i["edition"]:i for i in items}
    valid(len(books)==58 and set(route_documents.available(staff))==set(access),"denied")
    guide=ReadingGuide(parts,identity["scope"],identity["generation"],check)
    access_now,_=route_documents.expected_scope(staff,guide,g)
    valid(set(access_now)==set(access),"changed_access")
    index=ReadingDependencies(guide,check)
    receipt,linked,*_=authority(check,store,identity["units"])
    claims=signed_units(check,store,receipt,linked,items,access,current)
    holds=[1,set()]
    live=CurrentReadings(index,lambda:tuple(holds))
    witness={}
    def renew(ids):
        witness.update(verify_sources(guide,books,access,check,current,ids))
    def verify(ref):
        return witness.get(ref["id"])==key(ref)
    renew(set(guide.positions))
    while live.pending:
        current()
        live.refresh(lambda p: all(verify(guide.positions[k]["proof"]) for k in proof_ids(p)),check,limit=16)
    print("verified",len(witness),len(live.pages),flush=True)
    report=exercise(index,guide,claims,live,holds,verify,renew,check,current)
    print("impact",report,flush=True)
    current()
    signature=fingerprint()
    plan=freeze(folder/"plan.json",dict(code=signature,primary=RESULTS,limit=LIMIT,source=CATALOGUE,
                kind="opened_diagnostic",draft=report,new_inference=False,rerank=False))
    print("plan",plan,flush=True)
    replay(check,store,live,guide,verify,staff,books,access,current,folder,plan)
    valid(fingerprint()==signature,"program_changed")


if __name__=="__main__":
    safe(lambda:guarded("reading-companion",run))
