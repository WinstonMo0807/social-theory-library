"""One foreground, bounded step. Never auto-install or launch background workers."""
import argparse
import json
import os
import time
import traceback
from collections import Counter
from pathlib import Path

from deep_read import BASE, SHA, SHELF, desk
from d2_inventory import read_locked
from pressure_guard import TrialGuard


def shelf(check):
    from readonly import g
    from research_tasks import check_scope
    from catalog.services.semantic_search import viewer_access_statuses
    from catalog.services.academic_reading import ensure
    data=read_locked(SHELF,SHA)
    items=data["items"]
    ensure(len(items)==58 and str(g.pk)==data["generation"],"frozen_generation")
    access=viewer_access_statuses(authenticated=True)
    def scope():
        check()
        if desk.request(BASE)!="release":
            raise InterruptedError("operator hold")
        check_scope(g,access,items)
    scope()
    return items,access,scope


def volume(item,access,store,check,scope):
    from catalog.services.academic_reading import authorized_volume, PLAN, digest, ensure
    scope()
    book=authorized_volume(item,access,check)
    plan=store.get(digest([PLAN,SHA,book.snapshot,780]))
    ensure(plan and plan==book.plan(check,780),"missing_or_stale_plan")
    return book,plan


def cross(books,units,model,store,scope,limit):
    from catalog.services.academic_synthesis import cross_proposals,prepare_pair,bind_pair,PROTOCOL,PROMPT
    from catalog.services.academic_reading import ensure,digest
    from catalog.services.academic_notebook import Notebook
    edges,open_cases=[],[]
    used=0
    pending=0
    ensure(len(books)==2 and {u["edition"] for u in units.values()}==set(books),"read_both_first")
    for n,(a,b) in enumerate(cross_proposals(units.values())):
        if n%64==0:
            scope()
        left,right=units[a],units[b]
        data,shape=prepare_pair(left,right,books)
        key=digest([PROTOCOL,model.digest,a,b,data,PROMPT,shape])
        def inference():
            return bind_pair(left,right,model.generate(PROMPT,data,shape,440),model.digest,key)
        value=store.get(key)
        if value is None:
            if used>=limit:
                pending+=1
                continue
            value=store.step("across",key,inference,scope)
            used+=1
        ensure(value["input"]==key,"revisit_identity")
        if value["status"]=="candidate":
            edges.append(value["relation"])
        else:
            open_cases.append(value)
    notebook=Notebook([*units.values(),*edges],books)
    data=dict(books={k:v.snapshot for k,v in books.items()},pairs=edges,unknown=open_cases,
              pending=pending,dependencies=notebook.dependency_map(),state="private_draft")
    scope()
    store.put(digest(data),data)
    return dict(relations=len(edges),holds=len(open_cases),pending=pending,receipt=digest(data))


def run(mode,selection,limit,check):
    items,access,scope=shelf(check)
    from catalog.services.academic_reading import ensure,digest
    from theory_jobs import Archive
    from deep_jobs import start_model,read_batch,synthesize_batch,current_readings
    with Archive(BASE/"artifacts") as store:
        if mode=="schedule":
            counts=Counter()
            rows=[]
            for i in selection:
                book,plan=volume(items[i-1],access,store,check,scope)
                leaves=store.get(digest(["leaves-1",digest(plan)]))
                ensure(leaves and leaves["plan"]==digest(plan),"need_leaves")
                rows.append(dict(edition=i,plan=digest(plan),snapshot=book.snapshot,
                     windows=len(plan["parts"]),leaves=len(leaves["by_order"])))
                counts.update(books=1,windows=rows[-1]["windows"],leaves=rows[-1]["leaves"])
                time.sleep(.1)
            scope()
            key=digest(rows)
            store.put(key,rows)
            return dict(counts,receipt=key)
        model=start_model(check,store,BASE)
        try:
            if mode=="across":
                books,units={},{}
                for i in selection:
                    book,plan=volume(items[i-1],access,store,check,scope)
                    books[book.source["edition"]]=book
                    _,current=current_readings(book,plan,model.digest,store,scope)
                    units.update(current)
                result=cross(books,units,model,store,scope,limit)
            else:
                result=dict(books=0)
                for i in selection:
                    book,plan=volume(items[i-1],access,store,check,scope)
                    row=read_batch(book,plan,model,store,scope,limit=limit)
                    if row.get("invoked") or row["pending"]:
                        result=dict(row,edition=i,phase="read")
                        break
                    start=model.usage["calls"]
                    report=synthesize_batch(book,plan,model,store,scope,limit=limit)
                    result["books"]+=1
                    if model.usage["calls"]>start or report["pair_backlog"]:
                        result=dict(report,edition=i,phase="synthesis")
                        break
                    if not report["volume"]:
                        result["holds"]=result.get("holds",0)+1
                    scope()
            return dict(result,**model.usage)
        finally:
            model.http.close()


def drain(selection,limit,check,step,record,rest=time.sleep):
    """Serial foreground run. On a fresh process, the existing receipts are revalidated."""
    totals=Counter()
    for edition in selection:
        last=None
        while True:
            check()
            row=step("batch",[edition],limit,check)
            calls=row.get("calls",0)
            if not 0<=calls<=limit:
                raise ValueError("model_budget")
            record(row)
            check()
            totals.update(calls=calls,tokens=row.get("tokens",0),ms=row.get("ms",0))
            if not calls:
                if row.get("pending") or row.get("pair_backlog") or row.get("books")!=1:
                    raise RuntimeError("no_progress")
                totals.update(books=1,holds=row.get("holds",0))
                break
            if not row.get("receipt") or row["receipt"]==last:
                raise RuntimeError("repeated_input")
            last=row["receipt"]
            rest(1)
    return dict(totals)


if __name__=="__main__":
    os.umask(0o077)
    cli=argparse.ArgumentParser()
    cli.add_argument("mode",choices=("schedule","batch","across"))
    cli.add_argument("--drain",action="store_true",help="process one book at a time until completion or first hold")
    cli.add_argument("--edition",nargs="+",type=int,choices=range(1,59),metavar="1..58")
    cli.add_argument("--limit",type=int,choices=range(1,17),default=1)
    args=cli.parse_args()
    if args.drain and args.mode!="batch":
        cli.error("--drain requires batch")
    first=[2,35,46,4,36]
    selection=args.edition or first+[i for i in range(1,59) if i not in first]
    if len(set(selection))!=len(selection) or (args.mode=="across" and len(selection)!=2):
        cli.error("use distinct editions, exactly two for across")
    desk.verify_directory(BASE)
    try:
        with TrialGuard(BASE,"d2-"+args.mode) as guard:
            def check():
                guard.check()
                if desk.request(BASE)!="release":
                    raise InterruptedError("operator hold")
            if args.drain:
                def record(row):
                    desk.record(BASE,"batch","finished_batch",row)
                    print(json.dumps(row),flush=True)
                row=drain(selection,args.limit,check,run,record)
            else:
                row=run(args.mode,selection,args.limit,check)
        desk.record(BASE,args.mode,"snapshot" if args.mode=="schedule" else "finished_batch",row)
        print(json.dumps(row))
    except Exception as exc:
        state="deferred" if str(exc)=="idle_required" else "paused" if isinstance(exc,InterruptedError) else "failed"
        desk.record(BASE,args.mode,state,{})
        print(type(exc).__name__,[(Path(t.filename).name,t.lineno) for t in traceback.extract_tb(exc.__traceback__)[-6:]])
        raise SystemExit(42 if isinstance(exc,InterruptedError) else 1)
