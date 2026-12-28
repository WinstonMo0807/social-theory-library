"""Reconcile every exact cue, ordinary-reader samples and all pilot context dependencies."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import time_ns,sleep
from d2_argument_ranges import (LOG,VOICE,BASE,SHELF,files,inputs,stored,desk,valid,guarded,safe,fetch,
                                shelf,volume,source,lexicon,key,sha)
from d2_ordered_units import STATUS,MODEL,linked_reading,inventory,program,summary,independent
from d2_continuation_audit import reopen
from d2_voice_scope import freeze,locked


def audit(check,store,args):
    from django.contrib.auth import get_user_model
    from catalog.services.retrieval import argument_paths as paths,ordered_compilation as oc
    ar=paths.spans
    reader=get_user_model().objects.get(username="stl-test-reader",is_active=True,is_staff=False)
    manifest,speakers,forms=inputs(store,ar)
    report=fetch(store,args.table)
    receipt=fetch(store,args.units)
    valid(report["shelf"]==SHELF and report["voice"]==VOICE and report["code"]==files(ar) and
          report["lexicon"]==forms.lexicon and report["state"]=="private_locations" and
          desk.last(BASE/LOG)["checkpoint"]==args.table,"ranges")
    valid(receipt["state"]=="review_only" and receipt["model"]==MODEL and receipt["code"]==program(oc)
          and receipt["shelf"]==SHELF and desk.last(BASE/STATUS)["checkpoint"]==args.units,"stale")
    previous,snapshot,head=linked_reading(oc,store,receipt,check)
    items,access,current=shelf(check)
    valid(len(items)==58 and {v["edition"] for v in items}==report["books"].keys(),"shelf")
    counts,measures,clips=Counter(),Counter(),Counter()
    if args.reuse:
        name,seal=args.reuse
        valid(Path(name).name==name and name.startswith("argument-paths-") and name.endswith(".json"),"path")
        prior=locked(BASE/name,seal)
        valid(prior["state"]=="review_only" and prior["table"]==args.table and
              prior["code"]==[sha(Path(m.__file__)) for m in (paths,paths.literal)]
              and prior["counts"]["books"]==58 and prior["counts"]["samples"]>0 and
              all(prior["counts"][k]==report["counts"][k] for k in ("indexed","frames","voice","both")),
              "wrong_prior")
    verified,checked=set(),{}
    hits={n:dict(paths=0,units=set(),lines=set(),wording=set(),speech=set(),shared=set()) for n in paths.DISTANCES}

    def load(handle,expected):
        raw=store.get(handle)
        valid(raw and key(raw)==expected,"changed_answer")
        return raw

    def recheck(book,proof,usage):
        if proof["id"] not in verified:
            check()
            reopen(book,proof,reader,check)
            verified.add(proof["id"])
            counts.update([usage])
            counts.update(reopened=1,cross_page=int(len(proof["segments"])>1))
    for i,item in enumerate(items,1):
        current()
        ed=item["edition"]
        book,plan=volume(item,access,store,check,current)
        atlas,queue=source(book,store,manifest)
        voices=stored(store,speakers["books"][ed])
        table=stored(store,report["books"][ed])
        ar.verify(book,atlas,voices,forms,table)
        seen=set()
        if args.reuse:
            # The complete prior location audit remains separate. Reopen every live
            # revision, but do not run its historical sampling exercise a second time.
            counts.update({k:table["counts"].get(k,0) for k in ("indexed","frames","voice","both")})
        for pos,row in enumerate(() if args.reuse else table["rows"]):
            if not pos%32:
                check()
            ref,frames,turns=ar.resolve(book,atlas,voices,forms,row)
            counts.update(indexed=1,frames=len(frames),voice=int(bool(turns)),both=int(bool(frames and turns)))
            for node,parts in frames:
                family=node["family"]
                if family in seen:
                    continue
                seen.add(family)
                for p in [ref,*parts.values()]:
                    recheck(book,p,"samples")
        counts.update(books=1,sampled_families=len(seen))
        if ed in receipt["books"]:
            entry=receipt["books"][ed]
            job,signed,ledger=inventory(oc,store,previous,snapshot,item)
            valid(queue==job and atlas==signed and entry["ledger"]==snapshot["books"][ed],"different_source")
            records,view=oc.replay(book,plan,atlas,queue,ledger,entry,load,check)
            actual=independent(view,records)
            valid(entry["graph"]==actual["graph"] and entry["bindings"]==actual["bindings"]
                  and summary(records,view)==entry["counts"],"changed_proposals")
            linked=list(paths.find(book,plan,atlas,queue,voices,forms,table,records,view,check,radius=10))
            graph=paths.graph(book,view,linked)
            valid(len(graph.collection(kind="reading_context"))==len(linked) and
                  not paths.graph(book,view,linked,withdrawn=[book.source["revision"]]).nodes,"withdraw_revision")
            measures.update(editions=1,units=sum(len(r["entries"]) for r in records))
            chosen={}
            for jump in linked:
                check()
                n=jump.node
                uid=jump.source["id"]
                d=n["distance"]
                valid(not any(n[k] for k in ("speaker_verified","retrieval_eligible","publication_eligible")) and
                      n["id"] in graph.affected([uid]) and all(n["id"] in graph.affected([k]) for k in n["refs"]),
                      "lost_dependency")
                for proof in jump.points.values():
                    recheck(book,proof,"pilot" if args.reuse else "pilot_extra")
                for links in n["relation_to_words"].values():
                    clips.update(kind for _,kind in links)
                measures.update(paths=1,prior=int(d<0),later=int(d>0),inside=int(not d),
                                shared=int(bool(n["shared"])),pointer=int(n["discourse_pointer"]),
                                beyond_one=int(abs(d)>1),dependencies=len(n["refs"]))
                chosen.setdefault("before" if d<0 else "after" if d else "here",jump)
                for radius,group in hits.items():
                    if abs(d)>radius:
                        continue
                    group["paths"]+=1
                    group["units"].add(uid)
                    group["lines"].add(n["target"])
                    if jump.frames:
                        group["wording"].add(uid)
                    if jump.turns:
                        group["speech"].add(uid)
                    if n["shared"]:
                        group["shared"].add(uid)
            for jump in chosen.values():
                key_id=jump.node["id"]
                for off in (jump.node["target"],jump.source["id"]):
                    check()
                    rest=paths.graph(book,view,linked,withdrawn=[off])
                    valid(key_id not in rest.nodes and rest.nodes.keys()==graph.nodes.keys()-graph.affected([off]),
                          "withdraw_neighbor")
                    measures.update(removals=1)
            checked[ed]=key([jump.node for jump in linked])
        current()
        if not i%4:
            print("through",i,counts["indexed"],counts["reopened"],measures["paths"],flush=True)
            sleep(.16)
    current()
    valid(all(counts[k]==report["counts"][k] for k in ("indexed","frames","voice","both")) and
          receipt["books"].keys()==checked.keys() and lexicon(store).fingerprint==forms.lexicon and
          linked_reading(oc,store,receipt,check)==(previous,snapshot,head) and
          desk.last(BASE/STATUS)["checkpoint"]==args.units and desk.last(BASE/LOG)["checkpoint"]==args.table,
          "changed")
    radius={str(n):{k:v if type(v) is int else len(v) for k,v in row.items()} for n,row in hits.items()}
    report=dict(table=args.table,units=args.units,reading=head["checkpoint"],checked=checked,
                code=[sha(Path(m.__file__)) for m in (paths,paths.literal)],radius=radius,counts=dict(counts),
                clips=dict(clips),measures=dict(measures),state="review_only")
    if args.reuse:
        report["previous_location_audit"]=args.reuse
    path=BASE/("argument-paths-"+str(time_ns())+".json")
    print(path.name,freeze(path,report),dict(counts),dict(measures),dict(clips),radius,flush=True)


if __name__=="__main__":
    parser=ArgumentParser()
    parser.add_argument("table")
    parser.add_argument("units")
    parser.add_argument("--reuse",nargs=2,metavar=("AUDIT","SHA256"))
    args=parser.parse_args()
    safe(lambda:guarded("argument-paths",lambda check,store:audit(check,store,args)))
