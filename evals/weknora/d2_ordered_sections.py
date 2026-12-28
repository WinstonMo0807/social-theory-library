"""Reconcile the first and second passes by original section. No models or edits."""
from argparse import ArgumentParser
from collections import Counter,defaultdict
from pathlib import Path
from time import time_ns

from d2_ordered_units import (BASE,MODEL,SHELF,STATUS,desk,fetch,key,safe,guarded,shelf,valid,split_plan,
                              volume,program,linked_reading,inventory,summary,independent)
from d2_voice_scope import freeze


def holes(n,ranges):
    cursor=0
    for a,b in sorted(ranges):
        valid(cursor<=a<b<=n,"overlap")
        if cursor<a:
            yield [cursor,a]
        cursor=b
    if cursor<n:
        yield [cursor,n]


def summarize(atlas,queue,ledger,records):
    from catalog.services.retrieval.chapter_sequence import groups
    units=groups(atlas)
    valid(queue["units"]==key(units),"changed_outline")
    packet_run={p["input"]:i for i,run in enumerate(queue["runs"]) for p in run["packets"]}
    active=defaultdict(list)
    for r in records:
        tag=r["source"]["initial"]
        valid(tag in ledger["replies"] and tag in packet_run,"stale")
        active[packet_run[tag]].append(r)
    totals=Counter(chapters=0,chapters_first=0,chapters_second=0)
    runs=[]
    for i,job in enumerate(queue["runs"]):
        n=job["counts"]["lines"]
        classified=ledger["runs"][i]["counts"]["covered"]
        residual=list(holes(n,[(r["start"],r["stop"]) for r in active[i]]))
        annotated=n-sum(b-a for a,b in residual)
        valid(0<=annotated<=classified<=n,"overflow")
        issues=Counter(holds=sum(len(r["holds"]) for r in active[i]),
                       unchecked=sum(bool(r["check"]) for r in active[i]),
                       todo=sum(v["state"] in ("待补读","原文异常") for r in active[i] for v in r["coverage"]),
                       proposals=sum(len(r["entries"]) for r in active[i]))
        run=atlas["runs"][i]
        hazards=bool(run["gaps"] or run["empty"] or run["flags"])
        done=n>0 and annotated==n
        totals.update(lines=n,read=classified,annotated=annotated,
                      awaiting_first=n-classified,awaiting_second=classified-annotated,
                      runs=1,begun=int(annotated>0),partial=int(0<annotated<n),
                      first_complete=int(n>0 and classified==n),second_complete=int(done),
                      unresolved=int(done and (hazards or any(issues[k] for k in ("holds","unchecked","todo")))))
        totals.update(issues)
        runs.append(dict(run=i,lines=n,first=classified,second=annotated,missing=residual,
                         open=dict(issues),hazards=hazards,bindings=[r["id"] for r in active[i]]))
    chapters=[]
    for g in units:
        children=[runs[i] for i in g["runs"]]
        n=sum(v["lines"] for v in children)
        a=sum(v["first"] for v in children)
        b=sum(v["second"] for v in children)
        totals.update(outlines=1,outline_first=int(n>0 and n==a),outline_second=int(n>0 and n==b))
        if g["kind"]=="chapter":
            totals.update(chapters=1,chapters_first=int(n>0 and n==a),chapters_second=int(n>0 and n==b))
        chapters.append(dict(id=g["id"],kind=g["kind"],runs=g["runs"],lines=n,first=a,second=b))
    valid(totals["lines"]==queue["counts"]["lines"]==sum(r["lines"] for r in chapters)
          and totals["read"]==ledger["counts"]["covered"]
          and totals["annotated"]==sum(len(r["coverage"]) for r in records),"missing_lines")
    return dict(counts=dict(totals),runs=runs,groups=chapters,eligible=False)


def run(check,store,stamp):
    from catalog.services.retrieval import ordered_compilation as oc
    receipt=fetch(store,stamp)
    valid(receipt["state"]=="review_only" and receipt["shelf"]==SHELF and receipt["code"]==program(oc)
          and receipt["model"]==MODEL and desk.last(BASE/STATUS)["checkpoint"]==stamp,"stale")
    source,snapshot,head=linked_reading(oc,store,receipt,check)
    items,access,current=shelf(check)
    counts,entries,profile=Counter(),{},defaultdict(Counter)
    valid({it["edition"] for it in items}==source["index"].keys() and len(items)==58,"books")
    def load(handle,signature):
        data=store.get(handle)
        valid(key(data)==signature,"changed_answer")
        return data
    for i,item in enumerate(items,1):
        current()
        ed=item["edition"]
        queue,atlas,ledger=inventory(oc,store,source,snapshot,item)
        records=[]
        if ed in receipt["books"]:
            entry=receipt["books"][ed]
            book,plan=volume(item,access,store,check,current)
            records,view=oc.replay(book,plan,atlas,queue,ledger,entry,load,check)
            valid(summary(records,view)==entry["counts"] and all(entry[k]==v for k,v in
                  independent(view,records).items()),"invalid_unit")
            completed={r["source"]["input"] for r in records}
            found=set()
            def trace(lines,a,b,again=False):
                check()
                req=(oc.retry_request if again else oc.request)(book,lines,a,b,MODEL)
                uid=req[0]
                split=store.get(key(["ordered-truncation",uid]))
                planned=split_plan(store,uid,a,b)
                if planned:
                    valid(not again and uid not in completed,"bad_size_plan")
                    profile["7+"].update(predivided=1)
                    mid=(a+b)//2
                    trace(lines,a,mid)
                    trace(lines,mid,b)
                    return
                if uid not in completed and not split:
                    return
                n=b-a
                width="1" if n==1 else "2-3" if n<=3 else "4-6" if n<=6 else "7+"
                band="retry" if again else width
                if split:
                    valid(split==dict(request=uid,issue="incomplete") and uid not in completed
                          and store.get(uid) is None,"bad_failure")
                    profile[band].update(incomplete=1)
                    if not again:
                        if n==1:
                            trace(lines,a,b,True)
                        else:
                            mid=(a+b)//2
                            trace(lines,a,mid)
                            trace(lines,mid,b)
                else:
                    valid(uid not in found,"duplicate")
                    found.add(uid)
                    profile[band].update(complete=1,lines=n)
            for packet,rows in oc.packets(book,plan,atlas,queue,ledger,MODEL,store.get,check):
                for a,b in oc.partition(book,rows,packet):
                    trace(rows,a,b)
            valid(completed==found,"lost_work")
        result=summarize(atlas,queue,ledger,records)
        counts.update(result["counts"])
        entries[ed]=result
        if records:
            c=result["counts"]
            print("edition",i,[c[k] for k in ("read","annotated","first_complete","second_complete",
                                                "chapters_first","chapters_second")],flush=True)
    current()
    valid(counts["annotated"]==receipt["counts"]["covered"] and
          counts["proposals"]==receipt["counts"]["proposals"] and
          desk.last(BASE/STATUS)["checkpoint"]==stamp and linked_reading(oc,store,receipt,check)==(source,snapshot,head),
          "moved")
    profile={k:dict(v) for k,v in profile.items()}
    report=dict(state="review_only",units=stamp,reading=receipt["reading"],coverage=entries,
                counts=dict(counts),calls=profile)
    path=BASE/("ordered-sections-"+str(time_ns())+".json")
    print(path.name,freeze(path,report),dict(counts),profile,flush=True)


if __name__=="__main__":
    parser=ArgumentParser()
    parser.add_argument("stamp")
    args=parser.parse_args()
    safe(lambda:guarded("ordered-sections",lambda check,store:run(check,store,args.stamp)))
