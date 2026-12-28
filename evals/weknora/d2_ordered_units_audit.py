"""Rebuild question/evidence/graph from raw replies, then sweep authorized books serially."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import sleep,time_ns

from d2_continuation_audit import reopen
from d2_ordered_units import (BASE,MODEL,SHELF,STATUS,desk,fetch,key,safe,guarded,shelf,valid,
                              volume,program,linked_reading,inventory,summary,independent,sha)
from d2_voice_scope import lexicon,freeze


def audit(check,store,stamp):
    from django.contrib.auth import get_user_model
    from catalog.services.retrieval import ordered_compilation as oc,ordered_recall as rr
    reader=get_user_model().objects.get(username="stl-test-reader",is_active=True,is_staff=False)
    items,access,current=shelf(check)
    receipt=fetch(store,stamp)
    valid(receipt["state"]=="review_only" and receipt["model"]==MODEL and receipt["code"]==program(oc)
          and receipt["shelf"]==SHELF and desk.last(BASE/STATUS)["checkpoint"]==stamp,"stale")
    source,snapshot,head=linked_reading(oc,store,receipt,check)
    vocab=lexicon(store)
    known={r["term"] for r in vocab.entries.values() if r["kind"] not in ("person","work")}
    origins,counts,verified,types,voices,issues=[],Counter(),set(),Counter(),Counter(),Counter()
    def load(handle,expected):
        raw=store.get(handle)
        valid(raw and key(raw)==expected,"changed_answer")
        return raw
    def recheck(book,proof):
        if proof["id"] in verified:
            return
        check()
        reopen(book,proof,reader,check)
        counts.update(reopened=1,cross_page=int(len(proof["segments"])>1))
        verified.add(proof["id"])
    for i,item in enumerate(items,1):
        ed=item["edition"]
        if ed not in receipt["books"]:
            continue
        current()
        entry=receipt["books"][ed]
        queue,atlas,ledger=inventory(oc,store,source,snapshot,item)
        book,plan=volume(item,access,store,check,current)
        records,view=oc.replay(book,plan,atlas,queue,ledger,entry,load,check)
        actual=independent(view,records)
        valid(entry["graph"]==actual["graph"] and entry["bindings"]==actual["bindings"]
              and summary(records,view)==entry["counts"] and entry["ledger"]==snapshot["books"][ed],"different")
        counts.update(entry["counts"])
        counts.update(origins=1)
        ids={e["unit"]["id"] for r in records for e in r["entries"]}
        cases={}
        for r in records:
            check()
            keys=[r["source"][k] for k in ("initial","initial_response","input","response")]
            if "retry_of" in r["source"]:
                first=r["source"]["retry_of"]
                marker=store.get(key(["ordered-truncation",first]))
                valid(r["stop"]==r["start"]+1 and marker==dict(request=first,issue="incomplete")
                      and store.get(first) is None,"unjustified_retry")
                keys.append(first)
                counts.update(single_recovered=1,retry_proposals=len(r["entries"]))
                for ref in r["context"]:
                    recheck(book,ref)
            for k in keys:
                cases.setdefault(k,set()).update(e["unit"]["id"] for e in r["entries"])
            for ref in r["context"]:
                book.verify(ref)
                for k in [ref["id"],*(s["page_id"] for s in ref["segments"])]:
                    cases.setdefault(k,set()).update(e["unit"]["id"] for e in r["entries"])
            issues.update(reason for j,reason in r["holds"])
            for e in r["entries"]:
                u=e["unit"]
                valid(u["voice"]=="未明" and not any(u[k] for k in
                      ("speaker_verified","retrieval_eligible","publication_eligible")),"promoted")
                types.update([u["kind"]])
                voices.update([u["suggested_voice"]])
                counts.update(omissions=int(bool(u["revisit"])),missing_scope=int(not u["scope"].strip()))
                cases.setdefault(u["id"],set()).add(u["id"])
                for p in e["selected"]:
                    for ref in (p["parent"],p["ref"]):
                        recheck(book,ref)
                        cases.setdefault(ref["id"],set()).add(u["id"])
                    valid(view.graph.backlinks(p["ref"]["id"]),"no_backlinks")
        for k,remove in cases.items():
            check()
            retained=oc.project(book,records,[k])
            valid(ids.intersection(retained.graph.nodes)==ids-remove,"wrong_removal")
            counts.update(withdrawals=1,retained=int(bool(ids-remove)))
        valid(oc.project(book,records).graph.nodes==view.graph.nodes and
              not oc.project(book,records,[item["rev"]]).graph.nodes,"restore")
        origin=rr.origins(book,view,known,check)
        for probe in origin.probes.values():
            recheck(book,probe.ref)
        counts.update(forms=len(origin.probes),seeded=len({origin.graph.nodes[k]["unit"] for k in origin.probes}))
        origins.append(origin)
        current()
        print("source",i,len(ids),len(origin.probes),flush=True)
    valid(counts["origins"]==len(receipt["books"]) and counts["covered"]==receipt["counts"]["covered"]
          and counts["proposals"]==receipt["counts"]["proposals"] and
          counts["single_recovered"]==receipt["counts"].get("single_recovered",0),"partial")
    stats,targets,hits,samples=Counter(),{},set(),{}
    for i,item in enumerate(items,1):
        current()
        ed=item["edition"]
        book,_=volume(item,access,store,check,current)
        results,tally,graph=rr.trace(origins,book,check)
        stats.update(tally)
        stats.update(books=1,pages=len(book.pages),targets=int(bool(results)))
        targets[ed]=key(results)
        chosen={}
        for entry in results:
            r=entry["record"]
            form=graph.nodes[r["origin"]]
            proposal=graph.nodes[form["unit"]]
            valid(r["target"]==entry["line"]["id"] and r["edition"]==ed and
                  not r["publication_eligible"] and not r["retrieval_eligible"],"leak")
            stats["cue_"+r["cue"]]+=1
            stats["with_other_terms"]+=int(r["shared"]>0)
            hits.add(form["unit"])
            chosen.setdefault(r["direction"],entry)
            if r["direction"]=="across":
                samples.setdefault((proposal["edition"],ed),r["id"])
        for entry in chosen.values():
            r=entry["record"]
            for k in ("line","word","signal"):
                recheck(book,entry[k])
                hidden=graph.affected([entry[k]["id"]])
                valid(r["id"] in hidden and graph.nodes[r["origin"]]["unit"] not in hidden,"withdraw_target")
            for k in [r["origin"],r["parents"][0],graph.nodes[r["origin"]]["unit"]]:
                valid(r["id"] in graph.affected([k]),"withdraw_origin")
            stats.update(sampled=1)
        current()
        if not i%4:
            print("target",i,stats["targets"],len(hits),flush=True)
            sleep(.12)
    valid(len(targets)==58 and linked_reading(oc,store,receipt,check)==(source,snapshot,head) and
          lexicon(store).fingerprint==vocab.fingerprint and
          desk.last(BASE/STATUS)["checkpoint"]==stamp,"changed")
    current()
    report=dict(snapshot=stamp,books=targets,audit=dict(counts),comparisons=dict(stats),terms=vocab.fingerprint,
                codes=[sha(Path(m.__file__)) for m in (rr,rr.links,rr.links.ar)],proposals_with_match=len(hits),
                samples=[[a,b,v] for (a,b),v in sorted(samples.items())],types=dict(types),voices=dict(voices),
                holds=dict(issues),state="review_only")
    path=BASE/("ordered-units-check-"+str(time_ns())+".json")
    print(path.name,freeze(path,report),dict(counts),dict(stats),len(hits),dict(types),dict(voices),dict(issues),flush=True)


if __name__=="__main__":
    parser=ArgumentParser()
    parser.add_argument("snapshot")
    args=parser.parse_args()
    safe(lambda:guarded("ordered-u-check",lambda check,store:audit(check,store,args.snapshot)))
