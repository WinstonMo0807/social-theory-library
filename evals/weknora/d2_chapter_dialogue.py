"""Recover source-bound long-distance evidence and re-read a frozen set of comparisons."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import sleep

from d2_chapter_sequence import (BASE, OUT, MODEL, key, locked, valid, sha, guarded, safe,
                                 Reader, freeze, batch, shelf, volume, fetch, validate)

INVENTORY = "7f5317b15b9f4e6d0023177e04b2225dbefc9732406863c76415ce2bb600ec31"
BATCH = "1c85dbca8b0d3b6b7e0c6cae8b2b75aa2e722a356970196268dfa2cce3a1bb50"


def volumes(check, store, result):
    from catalog.services.retrieval import chapter_dialogue as logic
    items,statuses,current=shelf(check)
    info,spec=batch(INVENTORY,BATCH)
    validate(info)
    roles=locked(OUT/(BATCH+".json"),result)
    valid(roles["batch"]==BATCH and roles["scope"]==INVENTORY and roles["state"]=="review_only","wrong_reading")
    valid({k for r in spec["entries"] for k in r["requests"]}==roles["replies"].keys(),"missing_role")
    for n in sorted(set(row["ordinal"] for row in spec["entries"])):
        current()
        item=items[n-1]
        book,plan=volume(item,statuses,store,check,current)
        entry=info["books"][item["edition"]]
        units=fetch(store,entry["units"])
        atlas=fetch(store,entry["atlas"])
        valid(units==logic.seq.groups(atlas) and entry["ordinal"]==n,"groups")
        def reply(handle):
            check()
            response=store.get(handle)
            valid(key(response)==roles["replies"][handle],"changed_role")
            return response
        lines=[]
        for row,stage in zip(spec["entries"],roles["entries"],strict=True):
            if row["ordinal"]!=n:
                continue
            group=units[row["index_in_book"]]
            valid(row["unit"]==group["id"] and row["index"] in group["runs"] and
                  stage["route"]==row["route"], "stale")
            selected=list(logic.recover(book,plan,atlas,row,MODEL,reply,check))
            valid(key({s.row.proof["id"]:s.role for s in selected})==stage["tags"],"labels")
            lines.extend(selected)
        pairs=logic.candidates(book,lines,check)
        current()
        yield n,book,lines,pairs,current,logic


def nominate(pairs):
    # Fixed independent budget for the first re-read. All remaining pairs stay browsable.
    done=set()
    for pair in pairs:
        if pair["kind"] in done:
            continue
        done.add(pair["kind"])
        yield pair


def plan(check,store,result):
    books,stats={},Counter()
    for n,book,lines,pairs,current,logic in volumes(check,store,result):
        chosen={}
        for p in nominate(pairs):
            a,b=p["positions"]
            chosen[p["id"]]=logic.request(book,lines[a],lines[b],MODEL)[0]
        books[str(n)] = dict(edition=book.source["edition"],lines=len(lines),candidates=key(pairs),
                             selected=chosen,snapshot=book.snapshot)
        stats.update(books=1,lines=len(lines),pairs=len(pairs),selected=len(chosen))
        stats.update(p["kind"] for p in pairs)
        stats.update(cross_page=sum("physical_join" in s.flags for s in lines))
        print("volume",n,len(lines),dict(Counter(p["kind"] for p in pairs)),len(chosen),flush=True)
        current()
    data=dict(readings=result,batch=BATCH,inventory=INVENTORY,books=books,model=MODEL,counts=dict(stats),
              protocol=sha(Path(logic.__file__)))
    valid(len(books)==4 and stats["lines"]==1493, "incomplete")
    print("plan",freeze(OUT/"dialogue-plan.json",data),dict(stats),flush=True)


def run(check,store,args):
    if not args.seal:
        valid(not args.batches,"freeze")
        return plan(check,store,args.roles)
    spec=locked(OUT/"dialogue-plan.json",args.seal)
    valid(spec["readings"]==args.roles and spec["batch"]==BATCH and spec["inventory"]==INVENTORY
          and spec["model"]==MODEL,"wrong_plan")
    reader=Reader(check,store,args.batches)
    entries,stats,by_book={},Counter(),{}
    try:
        for n,book,lines,pairs,current,logic in volumes(check,store,args.roles):
            saved=spec["books"][str(n)]
            valid(spec["protocol"]==sha(Path(logic.__file__)) and saved["snapshot"]==book.snapshot
                  and saved["candidates"]==key(pairs) and saved["lines"]==len(lines),"changed_code")
            decisions=[]
            for pair in nominate(pairs):
                i,j=pair["positions"]
                handle,task,body,shape,limit=logic.request(book,lines[i],lines[j],MODEL)
                valid(saved["selected"][pair["id"]]==handle and handle not in entries,"changed_pair")
                raw=reader.ask("chapter-dialogue",handle,task,body,shape,current,limit)
                if raw is None:
                    print("pending",len(entries),flush=True)
                    return
                d=logic.bind(book,lines[i],lines[j],MODEL,raw)
                decisions.append(d)
                entries[handle]=[key(raw),key(d)]
                stats.update([d["status"]])
                if d["status"]=="candidate":
                    stats.update([d["edge"]["predicate"]])
                print("judgment",n,pair["kind"],d["status"],flush=True)
                current()
                sleep(.3)
            graph=lambda off:logic.notebook(book,decisions,off)
            view=graph([])
            if view.notes:
                page=view.markdown(list(view.notes))
                valid(all("^"+k in page for k in view.notes.values()),"markdown")
                stats.update(private_blocks=len(view.notes),refs=len(view.proofs))
            for x in [*view.notes,*view.proofs]:
                check()
                masked=graph([x])
                valid(set(masked.graph.nodes)==set(view.graph.nodes)-view.graph.affected([x]), "stale")
                stats.update(withdrawals=1)
            valid(graph([]).dependency_map()==view.dependency_map(),"recovery")
            by_book[str(n)]=key(view.dependency_map())
            current()
    finally:
        reader.finish()
    current()
    valid(len(entries)==spec["counts"]["selected"] and by_book.keys()==spec["books"].keys(), "coverage")
    result=dict(plan=args.seal,entries=entries,books=by_book,stats=dict(stats),state="review_only")
    print("dialogue",freeze(OUT/"dialogue-results.json",result),dict(stats),flush=True)


if __name__=="__main__":
    p=ArgumentParser()
    p.add_argument("roles")
    p.add_argument("--seal")
    p.add_argument("--batches",type=int,choices=range(3),default=0)
    args=p.parse_args()
    safe(lambda:guarded("chapter-dialogue",lambda check,store:run(check,store,args)))
