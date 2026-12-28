"""Advance one authorized chapter, then reconcile the dependent private knowledge receipt.

The book and knowledge heads are independent append-only logs. A stopped process may
leave them out of sync. Repair the older projection without another model call first.
"""
from argparse import ArgumentParser,Namespace
from pathlib import Path

from contexts.session import protected
from d2_discourse_plan import BASE,desk,key,safe,sha,valid


def coordinate(expected,requested,read,compile_step,refresh,ready):
    """At most one generation batch. Recovered answers consume this invocation instead."""
    initial = read()
    valid(initial["source"]==expected,"stale_book")
    def synchronized(state):
        if state["knowledge_source"]!=state["source"]:
            refresh()
            later = read()
            valid(later["source"]==state["source"]==later["knowledge_source"],"incomplete_refresh")
            return later
        return state
    if initial["source"]!=initial["knowledge_source"]:
        return "repaired",synchronized(initial)
    compile_step(0)
    before = synchronized(read())
    if before!=initial:
        return "recovered",before
    if not requested or not before["remaining"]:
        return ("replayed" if before["remaining"] else "awaiting_review"),before
    if not ready():
        raise InterruptedError("not_idle")
    valid(read()==before,"stale_book")
    compile_step(1)
    after = synchronized(read())
    valid(after["remaining"]<=before["remaining"],"lost_coverage")
    if after["source"]==before["source"]:
        valid(after==before,"stale_projection")
        return "coverage_unchanged",after
    return "advanced",after


def run(check,store,args,*,refresh=None):
    import ordered_desk as ui
    from catalog.services.research import book_compilation as bc, book_knowledge as bk, book_review
    from books import compile_book,knowledge
    from d2_ordered_wiki import sources
    from d2_scholar_trial import limited
    from d2_voice_cycle import resident
    from pressure_guard import mac_level
    from resource_cycle import inactive
    watch,_ = limited(store,check)
    items,_,_,stages,preview,edits,_,fresh = sources(watch)
    valid(len(items)==58 and 1<=args.book<=58,"changed_inventory")
    item = items[args.book-1]
    ed = item["edition"]
    fetch = compile_book.fetcher(store)

    def read():
        watch()
        fresh()
        branch,data = ui.compilation(ui.latest())
        head = desk.last(BASE/bk.STATUS)
        valid(data["origin"]["edits"]==key(edits) and data["origin"]["preview"]==preview,"edited")
        target = fetch(data["books"][ed])
        idx = stages[-1][3]["index"][ed]
        valid(target["edition"]==ed and target["ordinal"]==args.book==idx["ordinal"] and
              target["queue"]==idx["queue"] and target["legacy"]==idx["legacy"] and
              target["entry"]["snapshot"]==idx["snapshot"],"different_book")
        group = bc.select(target["summary"],args.root)
        counts = group["counts"]
        stamp = head.get("checkpoint")
        report = fetch(stamp) if stamp else None
        if report and report["source"]==branch["checkpoint"]:
            book_review.active(branch,head,report)
            valid(report["code"]==[sha(Path(m.__file__)) for m in (knowledge,bk)],"stale_program")
        valid(branch==desk.last(BASE/bc.STATUS) and head==desk.last(BASE/bk.STATUS),"moved")
        return dict(source=branch["checkpoint"],knowledge=stamp,
                    knowledge_source=report["source"] if report else None,
                    root=group["root"],stage=group["stage"],kind=group["kind"],
                    counts=counts,remaining=counts["need_first"]+counts["need_second"])

    def compile_step(n):
        compile_book.run(check,store,Namespace(book=args.book,root=args.root,after=args.after,batches=n))

    def ready():
        return mac_level()==1 and inactive() and not resident(watch) and mac_level()==1

    reason,result = coordinate(args.after,args.batch,read,compile_step,
                               refresh or (lambda:knowledge.run(check,store,False)),ready)
    valid(read()==result and result["source"]==result["knowledge_source"],"stale_projection")
    record = dict(version="chapter-continuation-1",book=args.book,root=args.root,after=args.after,
                  code={p.name:sha(p) for p in (Path(__file__),Path(knowledge.__file__),
                        Path(compile_book.__file__),Path(protected.__code__.co_filename))},
                  disposition=reason,checkpoint=result,academic_review=None)
    uid = key(record)
    store.put(uid,record)
    valid(fetch(uid)==record,"lost_receipt")
    print("receipt",uid,reason,result,flush=True)


if __name__=="__main__":
    parser = ArgumentParser()
    parser.add_argument("--book",type=int,choices=range(1,59),required=True)
    parser.add_argument("--root",type=int,required=True)
    parser.add_argument("--after",required=True)
    parser.add_argument("--batch",action="store_true",help="Allow up to four local calls after a clean replay")
    args = parser.parse_args()
    safe(lambda:protected("book-and-knowledge",args.batch,lambda check,store:run(check,store,args)))
