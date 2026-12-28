"""Resumable chapter traversal. Reuse prior model replies only on identical signed inputs."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import sleep

from d2_continuous import BASE, ROOT, CATALOG, FOLDER, MODEL, Reader, key, guarded, safe, sha, locked, freeze, valid
from d2_continuous_audit import LEDGER
from d2_discourse_plan import PILOT
from d2_work import desk, shelf, volume
from d2_verify import SNAPSHOTS

OUT = BASE/"sequence-1"


def fetch(store, k):
    value = store.get(k)
    valid(key(value)==k, "changed_object")
    return value


def baseline():
    desk.verify_directory(OUT)
    prior = locked(FOLDER/"ledger.json",LEDGER)
    guide = locked(ROOT/"chapter-catalog.json",CATALOG)
    valid(prior["prior"]==CATALOG and prior["model"]==MODEL, "baseline")
    return prior,guide


def inventory(check,store):
    from catalog.services.retrieval import chapter_sequence as seq
    from d2_continuous import pilot
    OUT.mkdir(mode=0o700,exist_ok=True)
    prior,guide=baseline()
    items,statuses,current=shelf(check)
    counts, selected, books = Counter(), [], {}
    for n,item in enumerate(items,1):
        check()
        ed=item["edition"]
        meta=guide["editions"][ed]
        valid(all(meta["source"][k]==item[k] for k in
                  ("work","edition","asset","rev","revision","scope","access")), "changed_edition")
        atlas=fetch(store,meta["atlas"])
        units=seq.groups(atlas)
        valid([i for u in units for i in u["runs"]]==list(range(len(atlas["runs"]))),"omitted_section")
        counts.update(books=1,units=len(units),runs=len(atlas["runs"]),
                      windows=sum(u["stop"]-u["first"] for u in units),slots=sum(u["slots"] for u in units),
                      subordinates=sum(len(u["runs"])-1 for u in units),
                      mapped=int(meta["source"]["structure_status"]=="mapped"))
        counts.update(u["kind"] for u in units)
        counts.update("flag_"+flag for u in units for flag in u["flags"])
        stamp=key(units)
        store.put(stamp,units)
        books[ed]=dict(atlas=meta["atlas"],units=stamp,ordinal=n)
        if n in PILOT:
            run=pilot(meta,atlas)
            idx=atlas["runs"].index(run)
            position,=[j for j,u in enumerate(units) if idx in u["runs"]]
            selected.extend([[n,position],[n,position+1]])
        if not n%4:
            current()
    current()
    valid(counts["books"]==58 and counts["windows"]==26417 and counts["slots"]==384773,"incomplete")
    info=dict(guide=CATALOG,previous=LEDGER,books=books,selected=selected,counts=dict(counts),
              version=sha(Path(seq.__file__)),protocol=sha(Path(seq.cr.__file__)),model=MODEL)
    print("inventory",freeze(OUT/"inventory.json",info),dict(counts),selected,flush=True)


def validate(info):
    from catalog.services.retrieval import chapter_sequence as seq
    valid(info["guide"]==CATALOG and info["previous"]==LEDGER and info["model"]==MODEL and
          info["version"]==sha(Path(seq.__file__)) and info["protocol"]==sha(Path(seq.cr.__file__)),"code")
    return seq


def stream(check,store,info,selection):
    seq=validate(info)
    prior,guide=baseline()
    items,statuses,current=shelf(check)
    valid(selection and len(selection)==len(set(map(tuple,selection))),"duplicates")
    for n,j in selection:
        check()
        valid(type(n) is type(j) is int and 1<=n<=len(items),"bad_edition")
        item=items[n-1]
        ed=item["edition"]
        source=info["books"][ed]
        units=fetch(store,source["units"])
        valid(n==source["ordinal"] and 0<=j<len(units) and source["atlas"]==guide["editions"][ed]["atlas"],
              "changed_range")
        book,plan=volume(item,statuses,store,check,current)
        atlas=fetch(store,source["atlas"])
        unit=units[j]
        valid(seq.groups(atlas)==units, "wrong_unit")
        for row,lines,packets in seq.prepare(book,plan,atlas,unit,MODEL,check):
            current()
            saved=dict(row, ordinal=n, index_in_book=j, unit=unit["id"], snapshot=book.snapshot,
                       edition=ed, atlas=source["atlas"])
            yield saved,book,plan,atlas,lines,packets,current,seq.cr
            current()


def plan_batch(check,store,scope,selection):
    info=locked(OUT/"inventory.json",scope)
    selected=selection or info["selected"]
    entries=[]
    counts=Counter()
    for row,_,_,_,lines,packets,current,cr in stream(check,store,info,selected):
        counts.update(runs=1,lines=len(lines),packets=len(packets),slots=row["source_slots"],
                      windows=row["windows"],gaps=len(row["run"]["gaps"]))
        entries.append(row)
    inputs=[h for row in entries for h in row["requests"]]
    valid(len(inputs)==len(set(inputs)), "repeated_input")
    counts["cached"]=sum(store.get(h) is not None for h in inputs)
    data=dict(scope=scope,selection=selected,entries=entries)
    print("batch",freeze(OUT/(key(selected)+".json"),data),dict(counts),flush=True)


def batch(scope,seal,selection=None):
    info=locked(OUT/"inventory.json",scope)
    selected=selection or info["selected"]
    spec=locked(OUT/(key(selected)+".json"),seal)
    valid(spec["scope"]==scope and spec["selection"]==selected, "batch")
    return info,spec


def run(check,store,args):
    if not args.scope:
        valid(not args.seal and not args.batches and not args.pick,"freeze_first")
        return inventory(check,store)
    if not args.seal:
        valid(not args.batches,"freeze_inputs")
        return plan_batch(check,store,args.scope,args.pick)
    from catalog.services.retrieval import continuous_review as rv
    info,spec=batch(args.scope,args.seal,args.pick)
    old,guide=baseline()
    leaves=fetch(store,SNAPSHOTS["leaves"])
    notes, entries, visits, roles, totals = {}, [], {}, Counter(), Counter(old["total"])
    reader=Reader(check,store,args.batches)
    try:
        it=stream(check,store,info,spec["selection"])
        for row,book,plan,atlas,lines,packets,current,cr in it:
            valid(spec["entries"][len(entries)]==row, "inputs")
            ed,n=row["edition"],row["ordinal"]
            ledger=visits.get(ed) or fetch(store,old["editions"].get(ed,guide["editions"][ed])["ledger"])
            tags={}
            for (a,b),handle in zip(packets,row["requests"],strict=True):
                handle2,task,body,shape,limit=cr.request(book,lines,a,b,MODEL)
                valid(handle==handle2 and handle not in notes, "repeated_input")
                response=reader.ask("sequence-role",handle,task,body,shape,current,limit)
                if response is None:
                    print("pending",len(entries),len(notes),flush=True)
                    return
                tags.update(cr.bind(book,lines,a,b,MODEL,response))
                notes[handle]=key(response)
                if not len(notes)%4:
                    sleep(.3)
            current()
            new=rv.ledger(book,plan,row["run"],lines,tags,ledger,store.get(leaves["keys"][n-1]),check)
            totals.subtract(ledger["counts"])
            totals.update(new["counts"])
            roles.update(tags.values())
            visits[ed]=new
            entries.append(dict(tags=key(tags),route=row["route"],ledger=key(new)))
            store.put(key(new),new)
            print("through",n,row["index_in_book"],len(entries),len(notes),totals["visited"],flush=True)
    finally:
        reader.finish()
    current()
    valid(len(entries)==len(spec["entries"]) and totals["visited"]+totals["blank"]+totals["unread"]==26417
          and totals["visited"]==totals["blocked"] and totals["eligible"]==0, "coverage")
    result=dict(batch=args.seal,scope=args.scope,entries=entries,replies=notes,roles=dict(roles),
                visits={k:key(v) for k,v in visits.items()},total=dict(totals),state="review_only")
    print("result",freeze(OUT/(args.seal+".json"),result),dict(roles),dict(totals),flush=True)


if __name__=="__main__":
    p=ArgumentParser()
    p.add_argument("--scope")
    p.add_argument("--seal")
    p.add_argument("--pick",action="append",nargs=2,type=int,metavar=("EDITION","UNIT"))
    p.add_argument("--batches",type=int,choices=range(25),default=0)
    args=p.parse_args()
    safe(lambda:guarded("chapter-sequence",lambda check,store:run(check,store,args)))
