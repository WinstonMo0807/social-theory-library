"""One private recovery pass over terminal, incomplete adjacent-context requests only."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path

from d2_discourse_plan import guarded,key,safe,sha,valid
from d2_ordered_units import BASE,MODEL,Reader,desk
from d2_ordered_wiki import sources
from d2_scholar_trial import limited


def resolve(reader,budget,authorize,book,rows,record,original,fetch,off):
    from catalog.services.research import context_retry as retry
    authorize()
    request,_ = retry.prepare(book,rows,record,original,fetch,withdrawn=off)
    handle,prompt,body,shape,limit = request
    identity = retry.identity(original,request)
    marker = retry.failure(handle)
    fail = key(marker)
    stored = reader.store.get(handle)
    incomplete = reader.store.get(fail)
    valid(reader.store.get(original["input"]) is None and fail not in off,"conflicting_original")
    if incomplete is not None:
        valid(incomplete==marker and stored is None,"ambiguous_result")
        return dict(identity,state="incomplete",failure=fail)
    if stored is None:
        if reader.calls>=reader.maximum:
            return dict(identity,state="pending")
        budget.before_request(reader.calls)
        reader.check()
    try:
        answer = reader.ask(retry.VERSION,handle,prompt,body,shape,authorize,limit)
    except ValueError as exc:
        if str(exc)!="incomplete generation" or stored is not None:
            raise
        authorize()
        valid(reader.store.get(handle) is None,"unexpected_receipt")
        reader.store.put(fail,marker)
        budget.after_receipt(reader.calls)
        return dict(identity,state="incomplete",failure=fail)
    if stored is None:
        budget.after_receipt(reader.calls)
    valid(answer is not None and reader.store.get(handle)==answer,"missing_receipt")
    comparison = retry.bind(book,rows,record,original,answer,fetch,withdrawn=off)
    return dict(identity,state="compared",response=key(answer),comparison=comparison["id"])


def run(check,store,checkpoint,plan):
    from catalog.services.research import context_retry as retry
    import chapter_thread_desk as app
    rr = retry.rr
    watch,budget = limited(store,check)
    items,access,manifest,stages,preview,edits,off,fresh = sources(watch)
    state = stages[-1]
    first,report = app.ui.reread_head(dict(checkpoint=preview),state)
    valid(report and first["checkpoint"]==checkpoint and report["model"]==MODEL
          and report["edits"]==key(edits) and report["counts"].get("pending",0)==0,"finish_originals_first")
    head = desk.last(BASE/retry.STATUS)
    previous = app.artifact(head["checkpoint"]) if head else None
    code = {p.name:sha(p) for p in (Path(__file__),Path(retry.__file__))}
    target = {ed:{uid:r for uid,r in entries.items() if r["state"]=="incomplete"}
              for ed,entries in report["books"].items()}
    valid(sum(map(len,target.values()))==report["counts"].get("incomplete",0)>0,"no_failures")
    stamp = key([retry.VERSION,code,checkpoint,MODEL,retry.LIMIT,target])
    if previous:
        valid(previous["plan"]==head["plan"]==stamp and previous["original"]==checkpoint and
              previous["books"].keys()==target.keys() and previous["counts"]==head["counts"],"changed_plan")
    if plan:
        valid(previous and stamp==plan,"preflight_required")
    def authorize():
        watch()
        fresh()
        valid(desk.last(BASE/rr.STATUS)==first and desk.last(BASE/retry.STATUS)==head,"changed_checkpoint")
    def fetch(handle,stamp=None):
        value = store.get(handle)
        valid(value is not None and key(value)==(stamp or handle),"missing_source")
        return value
    authorize()
    reader = Reader(watch,store,int(bool(plan)))
    reader.chapter_budget = budget
    books,totals = {},Counter()
    try:
        for item in items:
            ed = item["edition"]
            if ed not in target:
                continue
            authorize()
            books[ed] = {}
            if not target[ed]:
                continue
            book = app.authorized_volume(item,access,watch)
            records,view = app.ui.rebuild(book,manifest[ed],state,watch)
            atlas = app.artifact(manifest[ed]["atlas"])
            queue = app.artifact(state[3]["index"][ed]["queue"])
            for record,rows,_ in rr.rc.windows(book,atlas,queue,records,view,watch):
                uid = record["id"]
                if uid not in target[ed]:
                    continue
                original = target[ed][uid]
                valid(uid not in books[ed],"duplicate")
                if previous:
                    before = previous["books"][ed][uid]
                    retry.reopen(book,rows,record,original,before,fetch,withdrawn=off)
                row = resolve(reader,budget,authorize,book,rows,record,original,fetch,off)
                if previous:
                    valid(before["state"]=="pending" or before==row,"lost_outcome")
                result = retry.reopen(book,rows,record,original,row,fetch,withdrawn=off)
                books[ed][uid] = row
                totals[row["state"]] += 1
                if result:
                    totals.update(drafts=len(result["entries"]),holds=len(result["holds"]))
                    totals.update(d["state"] for d in result["differences"])
            budget.measure(reader.calls,"retry")
    finally:
        reader.finish()
    authorize()
    valid(books.keys()==target.keys() and all(rows.keys()==target[ed].keys() for ed,rows in books.items()),
          "partial_replay")
    data = dict(version=retry.VERSION,original=checkpoint,plan=stamp,model=MODEL,books=books,
                counts=dict(totals),code=code,state="private_retry")
    rid = key(data)
    store.put(rid,data)
    valid(fetch(rid)==data,"lost_report")
    authorize()
    if head.get("checkpoint")!=rid:
        desk.append(BASE,retry.STATUS,dict(checkpoint=rid,original=checkpoint,plan=stamp,
                                          counts=dict(totals),state=data["state"]))
    store.event(retry.VERSION,rid,"checkpoint",calls=reader.calls,counts=dict(totals))
    print("plan",stamp,"checkpoint",rid,"calls",reader.calls,dict(totals),flush=True)


if __name__=="__main__":
    parser = ArgumentParser()
    parser.add_argument("checkpoint")
    parser.add_argument("--plan",help="Only a previously verified plan permits up to four local requests")
    args = parser.parse_args()
    safe(lambda:guarded("context-retry",lambda check,store:run(check,store,args.checkpoint,args.plan)))
