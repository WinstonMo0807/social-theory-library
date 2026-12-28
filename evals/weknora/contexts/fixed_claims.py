"""Private, resumable claim checks for requests truncated twice. Default to replay only."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path

from d2_discourse_plan import guarded,key,safe,sha,valid
from d2_ordered_units import BASE,MODEL,Reader,desk
from d2_ordered_wiki import sources
from d2_scholar_trial import limited


def resolve(reader,budget,authorize,args,off):
    from catalog.services.research import context_review as cr
    authorize()
    request,_,_ = cr.prepare(*args,withdrawn=off)
    handle,prompt,body,shape,limit = request
    marker = dict(input=handle,state="incomplete",version=cr.VERSION)
    failure = key(marker)
    stored = reader.store.get(handle)
    halted = reader.store.get(failure)
    valid(failure not in off and all(reader.store.get(r["input"]) is None for r in args[4:6]),
          "conflicting_recovery")
    if halted is not None:
        valid(halted==marker and stored is None,"ambiguous_outcome")
        return dict(input=handle,state="incomplete",failure=failure)
    if stored is None:
        if reader.calls>=reader.maximum:
            return dict(input=handle,state="pending")
        budget.before_request(reader.calls)
        reader.check()
    try:
        answer = reader.ask(cr.VERSION,handle,prompt,body,shape,authorize,limit)
    except ValueError as exc:
        if str(exc)!="incomplete generation" or stored is not None:
            raise
        authorize()
        valid(reader.store.get(handle) is None,"unexpected_answer")
        reader.store.put(failure,marker)
        budget.after_receipt(reader.calls)
        return dict(input=handle,state="incomplete",failure=failure)
    if stored is None:
        budget.after_receipt(reader.calls)
    valid(answer is not None and reader.store.get(handle)==answer,"missing_answer")
    check = cr.bind(*args,answer,withdrawn=off)
    return dict(input=handle,state="reviewed",response=key(answer),check=check["id"])


def run(check,store,checkpoint,plan):
    import chapter_thread_desk as app
    from catalog.services.research import context_review as cr
    retry,rr = cr.retry,cr.retry.rr
    watch,budget = limited(store,check)
    items,access,manifest,stages,preview,edits,off,fresh = sources(watch)
    stage = stages[-1]
    first,report = app.ui.reread_head(dict(checkpoint=preview),stage)
    parent,recovery = app.ui.retry_head(first,report)
    valid(report and recovery and not any(x["counts"].get("pending") for x in (report,recovery))
          and parent["checkpoint"]==checkpoint and report["model"]==MODEL
          and report["edits"]==key(edits),"unfinished_or_changed")
    target = {ed:{k:v for k,v in rows.items() if v["state"]=="incomplete"}
              for ed,rows in recovery["books"].items()}
    valid(sum(map(len,target.values()))==recovery["counts"].get("incomplete",0)>0,"no_failures")
    log,previous = app.ui.claim_head(parent,recovery)
    code = {p.name:sha(p) for p in (Path(__file__),Path(cr.__file__),Path(cr.review.__file__))}
    stamp = key([cr.VERSION,code,checkpoint,MODEL,target])
    if previous:
        valid(previous["plan"]==stamp and previous["code"]==code,"changed_program")
    if plan:
        valid(previous and stamp==plan,"preflight_required")

    def authorize():
        watch()
        fresh()
        valid(desk.last(BASE/rr.STATUS)==first and desk.last(BASE/retry.STATUS)==parent and
              desk.last(BASE/cr.STATUS)==log,"changed_checkpoint")

    authorize()
    books,totals,handles = {},Counter(),set()
    reader = Reader(watch,store,int(bool(plan)))
    reader.chapter_budget = budget
    try:
        for item in items:
            ed = item["edition"]
            if ed not in target:
                continue
            authorize()
            groups = books[ed] = {}
            if not target[ed]:
                continue
            book = app.authorized_volume(item,access,watch)
            records,view = app.ui.rebuild(book,manifest[ed],stage,watch)
            atlas = app.artifact(manifest[ed]["atlas"])
            queue = app.artifact(stage[3]["index"][ed]["queue"])
            for record,rows,_ in rr.rc.windows(book,atlas,queue,records,view,watch):
                rid = record["id"]
                if rid not in target[ed]:
                    continue
                valid(rid not in groups,"duplicate_window")
                original = report["books"][ed][rid]
                retry_row = target[ed][rid]
                retry.reopen(book,rows,record,original,retry_row,app.artifact,withdrawn=off)
                bindings = groups[rid] = {}
                totals["records"] += 1
                if not record["entries"]:
                    totals["without_claims"] += 1
                for entry in record["entries"]:
                    uid = entry["unit"]["id"]
                    valid(uid not in bindings and uid in view.notes and uid in view.graph.nodes,
                          "unavailable_draft")
                    args = (book,rows,record,entry,original,retry_row,app.artifact)
                    if previous:
                        prior = previous["books"][ed][rid][uid]
                        cr.result(*args,prior,withdrawn=off)
                    row = resolve(reader,budget,authorize,args,off)
                    valid(row["input"] not in handles and
                          (not previous or prior==row or prior["state"]=="pending"),"lost_outcome")
                    handles.add(row["input"])
                    value = cr.result(*args,row,withdrawn=off)
                    bindings[uid] = row
                    totals[row["state"]] += 1
                    if value:
                        totals[value["grade"]] += 1
                        totals.update(value["flags"])
                        totals.update(clauses=len(value["clauses"]))
                if previous:
                    valid(bindings.keys()==previous["books"][ed][rid].keys(),"changed_claim_set")
                budget.measure(reader.calls,"claims")
    finally:
        reader.finish()
    authorize()
    valid(books.keys()==target.keys() and all(b.keys()==target[ed].keys() for ed,b in books.items()),
          "missing_window")
    body = dict(version=cr.VERSION,parent=checkpoint,model=MODEL,code=code,plan=stamp,
                state="private_claim_check",books=books,counts=dict(totals))
    rid = key(body)
    store.put(rid,body)
    valid(store.get(rid)==body,"lost_report")
    authorize()
    if log.get("checkpoint")!=rid:
        desk.append(BASE,cr.STATUS,dict(checkpoint=rid,parent=checkpoint,plan=stamp,
                    counts=body["counts"],state=body["state"]))
    store.event(cr.VERSION,rid,"checkpoint",calls=reader.calls,counts=body["counts"])
    print("plan",stamp,"checkpoint",rid,"calls",reader.calls,dict(totals),flush=True)


if __name__=="__main__":
    parser = ArgumentParser()
    parser.add_argument("checkpoint")
    parser.add_argument("--plan",help="Permit one batch of at most four checks against a replayed plan")
    args = parser.parse_args()
    safe(lambda:guarded("context-claims",lambda check,store:run(check,store,args.checkpoint,args.plan)))
