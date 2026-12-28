"""Incremental, authorized first-pass register. Reopen every original served, store no quotations."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import monotonic
from books import compile_book, knowledge, shelf_step
from contexts.session import protected, safe
from d2_discourse_plan import BASE, desk, key, sha, valid
from d2_scholar_trial import limited


def assemble(check,store,args):
    from catalog.services.academic_reading import authorized_volume
    from catalog.services.research import reading_register as rr
    watch,budget = limited(store,check)
    fetch = compile_book.fetcher(store)
    started = monotonic()
    plan,items,access,receipt,current = shelf_step.prepare(watch,store,args)
    status = desk.last(BASE/rr.STATUS)
    scope = {k:plan[k] for k in ("source","knowledge","layout")}
    program = sha(Path(__file__))
    rules = rr.rules()
    old = rr.available(status,status.get("scope"),fetch) if status else None
    active = fetch(scope["knowledge"])["result"]["units"]
    if old and old["program"]!=program:
        old = None
    index,cards,totals,books,uses = {},{},Counter(),{},set()
    work = Counter()
    for i,item in enumerate(items,1):
        current()
        ed = item["edition"]
        ref = receipt["books"][ed]
        part = fetch(ref)
        valid(part["ordinal"]==i and part["edition"]==ed,"wrong_volume")
        before = old["index"].get(ed) if old else None
        if before and before["part"]==ref and not args.reference:
            book = authorized_volume(item,access,watch)
            value = fetch(before["register"])
            work.update(reused=1)
        else:
            book,records,_,_ = knowledge.reopen(item,access,part,watch)
            value = rr.collect(book,book.plan(watch,780),part,records,fetch,watch)
            work.update(rebuilt=1)
            del records
        valid(item["access"]==book.source["access"] and value["snapshot"]==book.snapshot
              and value["part"]==ref, "wrong_source")
        counts = rr.summary(value)
        cc = part["summary"]["counts"]
        valid(counts["初读"]==cc["first"] and counts["已二读"]==cc["second"],"wrong_count")
        found = set()
        for r in value["rows"]:
            found.update(row[0] for row in r[7])
        valid(len(found)==cc["drafts"] and not found & uses and found <= active.keys(),"lost_draft")
        uses.update(found)
        # Even reused entries must round-trip on this run's authorized revision.
        order = set()
        for row in rr.cards(book,part,value,"",watch):
            valid(row["id"] not in order and all(book.verify(p) for p,_ in row["evidence"]),"wrong_evidence")
            order.add(row["id"])
        valid(len(order)==counts["初读"],"incomplete_index")
        cases = [row["id"] for row in rr.cards(book,part,value,"#归属",watch)]
        valid(len(cases)==counts["归属"] and set(cases)<=order,"wrong_filter")
        cards[ed] = cases
        books[ed] = dict(counts)
        totals.update(counts)
        stamp = key(value)
        index[ed] = dict(part=ref,register=stamp)
        if not args.reference and not (before and before["register"]==stamp):
            store.put(stamp,value)
        valid(fetch(stamp)==value,"lost_index")
        del book,value
        if i%4==0 or i==len(items):
            budget.measure(0,"register")
            print("rechecked",i,"first",totals["初读"],flush=True)
    current()
    valid(active.keys()==uses and len(index)==58 and receipt["counts"]["first"]==totals["初读"]
          and receipt["counts"]["second"]==totals["已二读"] and status==desk.last(BASE/rr.STATUS)
          and program==sha(Path(__file__)) and rules==rr.rules(),"changed_scope")
    report = dict(scope=scope,rules=rules,program=program,counts=dict(totals),books=books,index=index,
                  cases=cards,publication=False,academic_acceptance=None)
    stamp = key(report)
    state = dict(state=rr.VERSION,scope=scope,rules=rules,checkpoint=stamp)
    if args.reference:
        valid(old==report and state.items()<=status.items(),"different_register")
    else:
        store.put(stamp,report)
        valid(rr.available(state,scope,fetch)==report,"lost_register")
        current()
        valid(desk.last(BASE/rr.STATUS)==status,"moved")
        if not status or not state.items()<=status.items():
            desk.append(BASE,rr.STATUS,state)
    current()
    valid(state.items()<=desk.last(BASE/rr.STATUS).items(),"lost_head")
    elapsed = round(monotonic()-started,2)
    print("register",stamp,dict(work),elapsed,dict(totals),flush=True)


if __name__=="__main__":
    parser = ArgumentParser()
    parser.add_argument("--after",required=True)
    parser.add_argument("--reference",action="store_true")
    parser.set_defaults(resume=None)
    args = parser.parse_args()
    safe(lambda:protected("reading-register",False,lambda check,store:assemble(check,store,args)))
