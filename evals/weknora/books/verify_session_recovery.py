"""Check a real mid-session stop against private first-pass receipts, never regenerate."""
from argparse import ArgumentParser
from contexts.session import safe,protected
from books import compile_book,session_interruption
from d2_discourse_plan import BASE, desk,valid,sha,key
from pathlib import Path


def verify(check,store,interruption,recovery):
    from catalog.services.research import book_compilation as bc,compilation_receipts as journal,book_review,scan_dependencies
    from d2_ordered_wiki import sources
    import ordered_desk as ui
    items,_,_,_,preview,edits,_,fresh=sources(check)
    valid(len(items)==58,"shelf_size")
    fetch=compile_book.fetcher(store)
    probe=fetch(interruption)
    done=fetch(recovery)
    session=fetch(done["session"])
    plan=fetch(session["plan"])
    valid(done["disposition"]=="recovered" and done["calls"]==0 and done["projections"]==1 and
       probe["plan"]==session["plan"] and probe["interrupted"] is True and
       probe["program"]==sha(Path(session_interruption.__file__)) and
       probe["heads"]==[plan[k] for k in ("source","knowledge","layout")],"wrong_interruption")
    head,after=ui.compilation(ui.latest())
    before=fetch(plan["source"])
    valid(done["source"]==head["checkpoint"] and
       after["origin"]==before["origin"] and after["origin"]["preview"]==preview
       and after["origin"]["edits"]==key(edits),"moved")
    expected=dict(probe["receipt_digests"])
    observed={}
    selected={r["book"]:r["root"] for r in plan["order"][:2]}
    numbers=[]
    for i,item in enumerate(items,1):
        check()
        ed=item["edition"]
        if i not in selected:
            valid(before["books"][ed]==after["books"][ed],"foreign_progress")
            continue
        fresh()
        prior,current=(fetch(r["books"][ed]) for r in (before,after))
        old,new=(fetch(p["entry"]["ledger"])["replies"] for p in (prior,current))
        valid(old.items()<=new.items() and prior["entry"]["bindings"]==current["entry"]["bindings"],"lost")
        changes=dict(new.items()-old.items())
        valid(all(h in current["entry"]["private"] and store.get(h) is None and
                  key(store.get(journal.private_key(h)))==v for h,v in changes.items()),"wrong_branch")
        observed.update(changes)
        numbers.append(len(changes))
    fresh()
    valid(numbers==[4,1] and observed==expected and len(expected)==5 and head==desk.last(BASE/bc.STATUS)
       and [desk.last(BASE/x)["checkpoint"] for x in (book_review.STATUS,scan_dependencies.STATUS)]==
       [done["knowledge"],done["layout"]],"wrong_binding")
    report=dict(probe=interruption,done=recovery,verified_receipts=numbers,others_unchanged=56,
             first=after["counts"]["first"]-before["counts"]["first"],calls=0,published=False)
    check()
    store.put(key(report),report)
    valid(fetch(key(report))==report,"lost_report")
    print(key(report),report)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--probe",required=True)
    cli.add_argument("--completion",required=True)
    args = cli.parse_args()
    safe(lambda:protected("shelf-recovered-proof",False,
                           lambda check,store:verify(check,store,args.probe,args.completion)))
