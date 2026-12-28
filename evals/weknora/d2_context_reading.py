"""Check complete, pre-audited paths. One model, two presentations. No adoption path."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path

from d2_argument_ranges import (BASE,VOICE,LOG,SHELF,files,inputs,stored,desk,valid,guarded,safe,fetch,
                                shelf,volume,lexicon,key,sha,locked)
from d2_ordered_units import (STATUS,Reader,MODEL,linked_reading,inventory,program,summary,independent)
from d2_context_controls import verify
from d2_ordered_read import LOG as READING

HISTORY="context-reading.status.jsonl"


def rebound(cr,receipt,check,store):
    paths=cr.paths
    oc=cr.oc
    ar=paths.spans
    index,speakers,forms=inputs(store,ar)
    table=fetch(store,receipt["table"])
    units=fetch(store,receipt["units"])
    valid(table["shelf"]==SHELF and table["voice"]==VOICE and table["code"]==files(ar)
          and table["lexicon"]==forms.lexicon and table["state"]=="private_locations"
          and receipt["code"]==[sha(Path(m.__file__)) for m in (paths,paths.literal)],"wrong_table")
    valid(units["state"]=="review_only" and units["model"]==MODEL and units["code"]==program(oc)
          and units["shelf"]==SHELF and units["books"].keys()==receipt["checked"].keys(),"changed_units")
    src,snap,latest=linked_reading(oc,store,units,check)
    items,access,current=shelf(check)
    valid(len(items)==58 and {i["edition"] for i in items}==index["index"].keys(),"wrong_scope")

    def authorize():
        current()
        valid(desk.last(BASE/STATUS)["checkpoint"]==receipt["units"] and
              desk.last(BASE/LOG)["checkpoint"]==receipt["table"] and
              latest["checkpoint"]==receipt["reading"] and
              desk.last(BASE/READING)==latest,"outdated")

    def load(handle,stamp):
        data=store.get(handle)
        valid(key(data)==stamp,"changed_answer")
        return data

    for item in items:
        ed=item["edition"]
        if ed not in units["books"]:
            continue
        authorize()
        book,plan=volume(item,access,store,check,authorize)
        queue,atlas,ledger=inventory(oc,store,src,snap,item)
        entry=units["books"][ed]
        records,view=oc.replay(book,plan,atlas,queue,ledger,entry,load,check)
        outputs=independent(view,records)
        valid(outputs["graph"]==entry["graph"] and outputs["bindings"]==entry["bindings"]
              and summary(records,view)==entry["counts"],"changed_origin")
        turns=stored(store,speakers["books"][ed])
        positions=stored(store,table["books"][ed])
        links=list(paths.find(book,plan,atlas,queue,turns,forms,positions,records,view,check,radius=10))
        valid(key([item.node for item in links])==receipt["checked"][ed],"changed_neighbors")
        proofs={k:p for item in links for k,p in item.points.items()}
        groups=list(cr.groups(book,links,check))
        ids=[k for group in groups for options in group.links for k in options]
        valid(len(ids)==len(set(ids)) and set(ids)=={x.node["id"] for x in links if x.node["distance"]},
              "duplicate_or_incomplete")
        yield book,groups,proofs,authorize
        authorize()
    authorize()
    valid(lexicon(store).fingerprint==forms.lexicon and linked_reading(oc,store,units,check)==(src,snap,latest),
          "scope_change")


def run(check,store,args):
    from catalog.services.retrieval import context_reading as cr
    valid(Path(args.audit).name==args.audit and args.audit.startswith("argument-paths-")
          and args.audit.endswith(".json"),"wrong_path")
    audit=locked(BASE/args.audit,args.seal)
    valid(audit["state"]=="review_only" and not (args.verify and args.batches),"wrong_audit")
    control=verify(cr,store,args.controls,check)
    code=sha(Path(cr.__file__))
    counts,roles,voices=Counter(),Counter(),Counter()
    serial=Reader(check,store,args.batches)
    books={}
    try:
        for book,groups,proofs,current in rebound(cr,audit,check,store):
            ed=book.source["edition"]
            entries={}
            for group in groups:
                check()
                plans=cr.requests(book,MODEL,group,proofs)
                n=sum(map(len,group.links))
                counts.update(groups=1,links=n,distinct=len(group.bases),requests=len(plans))
                entry=dict(links=list(map(list,group.links)),inputs=[req[0] for req,_ in plans],answers=[],held=[])
                entries[group.key]=entry
                if not plans:
                    counts.update(large=n)
                    continue
                answers=[]
                for req,_ in plans:
                    tag=key(["context-incomplete",req[0]])
                    prior=store.get(tag)
                    if prior:
                        valid(prior==dict(input=req[0],status="incomplete") and store.get(req[0]) is None,
                              "inconsistent")
                        entry["held"].append(tag)
                        continue
                    try:
                        answer=serial.ask("context-reading",*req[:4],current,req[4])
                    except ValueError as error:
                        if str(error)!="incomplete generation":
                            raise
                        current()
                        store.put(tag,dict(input=req[0],status="incomplete"))
                        entry["held"].append(tag)
                        continue
                    if answer is None:
                        continue
                    answers.append(answer)
                    entry["answers"].append([req[0],key(answer)])
                counts.update(received=len(answers),truncated=len(entry["held"]))
                if len(answers)!=2:
                    counts.update(held=n if entry["held"] else 0,pending=n if not entry["held"] else 0)
                    continue
                opinions=list(cr.bind(book,MODEL,group,proofs,answers))
                valid(len(opinions)==n and all(not any(row[k] for k in
                      ("speaker_verified","publication_eligible","retrieval_eligible")) for row in opinions),
                      "unsafe")
                entry["opinions"]=key(opinions)
                counts.update(completed=n)
                # Count unique original evidence sets first, not the number of hypotheses that cite them.
                by_path={row["link"]:row for row in opinions}
                for paths in group.links:
                    sample=by_path[paths[0]]
                    valid(all(by_path[path]["opinions"]==sample["opinions"] for path in paths),"not_shared")
                    a,b=sample["opinions"]
                    counts.update(judged=1,equal=int(a==b),role_equal=int(a[0]==b[0]),
                                  voice_equal=int(a[1]==b[1]))
                    roles[a[0] if a[0]==b[0] else "disagree"]+=1
                    voices[a[1] if a[1]==b[1] else "disagree"]+=1
                if args.verify:
                    for target in (group.target,group.bridge[0],group.bases[-1][0][1],
                                   book.source["revision"],key(answers[1]),plans[0][0][0]):
                        valid(not list(cr.bind(book,MODEL,group,proofs,answers,[target])),"withdrawal_failure")
                    left=list(cr.bind(book,MODEL,group,proofs,answers,[opinions[0]["link"]]))
                    valid(left==opinions[1:],"sibling_loss")
            current()
            books[ed]=entries
            print("book",len(books),"groups",len(entries),"cumulative",counts["completed"],flush=True)
    finally:
        serial.finish()
    valid(set(books)==audit["checked"].keys() and counts["links"]==
          audit["measures"]["prior"]+audit["measures"]["later"]==
          sum(counts[k] for k in ("completed","pending","held","large")),"missing")
    report=dict(model=MODEL,state="diagnostic_only",code=code,controls=args.controls,baseline=control,
                version=cr.VERSION,table=audit["table"],units=audit["units"],audit=args.seal,
                books=books,counts=dict(counts),roles=dict(roles),voices=dict(voices))
    stamp=key(report)
    check()
    prior=desk.last(BASE/HISTORY)
    if args.verify:
        valid(report==fetch(store,args.verify) and stamp==args.verify==prior["checkpoint"],"changed_readback")
    else:
        if prior.get("audit")==args.seal:
            old=fetch(store,prior["checkpoint"])
            valid(old["code"]==code and old["controls"]==args.controls,"changed_control")
            for ed,items in old["books"].items():
                valid(items.keys()==books[ed].keys(),"changed_groups")
                for g,before in items.items():
                    after=books[ed][g]
                    valid(before["inputs"]==after["inputs"] and before["links"]==after["links"]
                          and before["answers"]==after["answers"][:len(before["answers"])]
                          and set(before["held"])<=set(after["held"])
                          and ("opinions" not in before or before["opinions"]==after.get("opinions")),
                          "lost_reading")
        store.put(stamp,report)
        check()
        if prior.get("checkpoint")!=stamp:
            desk.append(BASE,HISTORY,dict(checkpoint=stamp,state=report["state"],audit=args.seal,counts=dict(counts)))
    print("audit" if args.verify else "study",stamp,dict(counts),dict(roles),dict(voices),flush=True)


if __name__=="__main__":
    parser=ArgumentParser()
    for field in ("audit","seal","controls"):
        parser.add_argument("--"+field,required=True)
    parser.add_argument("--verify")
    parser.add_argument("--batches",type=int,default=0,choices=range(25))
    args=parser.parse_args()
    safe(lambda:guarded("context-reading",lambda check,store:run(check,store,args)))
