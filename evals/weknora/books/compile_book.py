"""Serial book compilation on the authorized shelf, without moving the original trial heads."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import sleep

from d2_discourse_plan import guarded, key, safe, sha, valid
from d2_ordered_units import BASE, MODEL, SHELF, Reader, desk, make, anticipate, inventory
from d2_ordered_wiki import sources
from d2_scholar_trial import limited
from d2_work import volume


def fetcher(store):
    def fetch(handle, stamp=None):
        value = store.get(handle)
        valid(value is not None and key(value) == (stamp or handle), "missing_or_changed")
        return value
    return fetch


def baseline(store, watch, current, state, item, access, ordinal):
    """Recover one edition. Coarse window history cannot satisfy a sentence or second reading."""
    from catalog.services.research import book_compilation as bc
    fetch = fetcher(store)
    ed = item["edition"]
    source, snapshot = state[3:5]
    idx = source["index"][ed]
    queue, atlas, ledger = inventory(bc.oc, store, source, snapshot, item)
    history = fetch(idx["legacy"])
    current()
    book, plan = volume(item,access,store,watch,current)
    valid(idx["ordinal"] == ordinal and book.snapshot == idx["snapshot"], "wrong_book")
    old = state[2]["books"].get(ed)
    if old:
        original = fetch(old["ledger"])
        valid(original["replies"].items() <= ledger["replies"].items(), "lost_initial")
        original_records, _ = bc.oc.replay(book,plan,atlas,queue,original,old,fetch,watch)
    else:
        original_records = []
    entry = bc.edition_entry(book,ledger,original_records)
    records, _, summary = bc.replay(book,plan,atlas,queue,history,ledger,entry,fetch,watch)
    valid([r["id"] for r in records] == [r["id"] for r in original_records], "lost_seed")
    return dict(edition=ed, ordinal=ordinal, queue=idx["queue"], legacy=idx["legacy"],
                entry=entry, summary=summary)


def run_group(store, watch, budget, fresh, book, plan, atlas, queue, history, ledger,
              records, group, batches, *, repair=None):
    """All new calls share one allowance. Resume first, then extend only this group."""
    from catalog.services.research import book_compilation as bc
    from d2_ordered_units import split_plan
    valid(repair is None or (repair and group["stage"]=="second"), "wrong_repair_stage")
    reader = Reader(watch,store,batches)
    reader.chapter_budget = budget
    totals = Counter()
    fetch = fetcher(store)
    def first(request, expected=None):
        handle,prompt,body,schema,limit = request
        watch()
        if expected is not None:
            return fetch(handle,expected)
        cached = store.get(handle)
        if cached is not None:
            totals["recovered_first"] += 1
            return cached
        if reader.calls >= reader.maximum:
            return None
        fresh()
        budget.before_request(reader.calls)
        answer = reader.ask("ordered-role",handle,prompt,body,schema,fresh,limit)
        valid(answer is not None, "first_missing")
        budget.after_receipt(reader.calls)
        totals["fresh_first"] += 1
        return answer
    recent = {}
    def second(rows, packet, a, b):
        watch()
        if repair is not None:
            from books.reading_priority import restore
            yield from restore(reader,bc.oc,book,rows,packet,a,b,fresh,totals,repair)
            return
        history_here = recent.setdefault(packet.run,[])
        if b-a >= 7:
            handle = bc.oc.request(book,rows,a,b,MODEL)[0]
            prior = split_plan(store,handle,a,b)
            if not prior and reader.calls < reader.maximum:
                fresh()
                anticipate(store,handle,a,b,history_here,True)
        yield from make(reader,bc.oc,book,rows,packet,a,b,fresh,totals,reader.maximum)
        if b-a >= 7:
            if store.get(key(["ordered-truncation",handle])):
                history_here.append(handle)
            elif store.get(handle):
                history_here.clear()
    try:
        fresh()
        result = bc.advance(book,plan,atlas,queue,history,ledger,records,group,watch,first,second)
    finally:
        reader.finish()
    valid(reader.calls <= 4*batches, "batch_overflow")
    fresh()
    print("calls",reader.calls,dict(totals),flush=True)
    return result


def extend(store, watch, budget, current, item, access, prior, root, batches, *, repair=None):
    from catalog.services.research import book_compilation as bc
    current()
    fetch = fetcher(store)
    book,plan = volume(item,access,store,watch,current)
    queue, history = fetch(prior["queue"]), fetch(prior["legacy"])
    atlas = fetch(queue["atlas"])
    ledger = fetch(prior["entry"]["ledger"])
    args = (book,plan,atlas,queue,history)
    from catalog.services.research import compilation_receipts as journal
    receipts = journal.Branch(store)
    read = journal.bound(fetch,ledger,prior["entry"])
    records,_,summary = bc.replay(*args,ledger,prior["entry"],read,watch)
    valid(summary==prior["summary"] and item["edition"]==prior["edition"] and
          queue["model"]==MODEL, "changed_scope")
    group = bc.select(summary,root)
    if group is None:
        return prior
    print("root",group["root"],"stage",group["stage"],"before",group["counts"],flush=True)
    updated, parts, revised = run_group(receipts,watch,budget,current,*args,ledger,
                                       records,group,batches,repair=repair)
    current()
    entry = receipts.register(updated,bc.edition_entry(book,updated,parts))
    store.put(entry["ledger"],updated)
    read = journal.bound(fetch,updated,entry)
    _,_,again = bc.replay(*args,fetch(entry["ledger"]),entry,read,watch)
    valid(again==revised and all(a==b for a,b in zip(summary["groups"],revised["groups"],strict=True)
                                if a["root"]!=group["root"]), "changed_other_chapter")
    current()
    print("after",bc.select(revised,group["root"])["counts"],flush=True)
    return dict(prior,entry=entry,summary=revised)


def run(check, store, args):
    from catalog.services.research import book_compilation as bc
    watch,budget = limited(store,check)
    items, access, _, stages, preview, edits, _, fresh = sources(watch)
    state = stages[-1]
    valid(state[2]["model"] == MODEL and state[2]["shelf"]==SHELF and len(items)==58,"scope")
    origin = dict(version=bc.VERSION, shelf=SHELF, model=MODEL, preview=preview, edits=key(edits),
                  reading=state[1]["checkpoint"], code=bc.signature())
    head = desk.last(BASE/bc.STATUS)
    fetch = fetcher(store)
    def current():
        watch()
        fresh()
        valid(desk.last(BASE/bc.STATUS)==head and desk.last(BASE/"ordered.status.jsonl")==state[1],
              "source_changed")
    current()
    if head:
        receipt = fetch(head["checkpoint"])
        valid(receipt["origin"]==origin and receipt["counts"]==head["counts"] and
              receipt["books"].keys()==state[3]["index"].keys(), "changed_inventory")
        books = dict(receipt["books"])
    else:
        books = {}
    if args.book:
        valid(head and head["checkpoint"]==args.after and 1<=args.book<=len(items),"confirm_scope")
        item = items[args.book-1]
        ed = item["edition"]
        before = fetch(books[ed])
        valid(before["ordinal"]==args.book and before["queue"]==state[3]["index"][ed]["queue"],"edition")
        value = extend(store,watch,budget,current,item,access,before,args.root,args.batches)
        current()
        books[ed] = key(value)
        store.put(books[ed],value)
    else:
        valid(not args.batches and args.root is None and not args.after, "missing_scope")
        for ordinal,item in enumerate(items,1):
            ed = item["edition"]
            idx = state[3]["index"][ed]
            handle = key([origin,ed,ordinal,idx,state[4]["books"][ed]])
            def capture():
                record = baseline(store,watch,current,state,item,access,ordinal)
                stamp = key(record)
                current()
                store.put(stamp,record)
                return dict(source=handle, stamp=stamp)
            pointer = store.step("book-base",handle,capture,current)
            valid(pointer["source"]==handle,"wrong_pointer")
            seed = fetch(pointer["stamp"])
            valid(seed["edition"]==ed and seed["ordinal"]==ordinal and seed["queue"]==idx["queue"]
                  and seed["entry"]["snapshot"]==idx["snapshot"],"wrong_base")
            if ed not in books:
                books[ed] = pointer["stamp"]
            if ordinal%4==0 or ordinal==len(items):
                budget.measure(0,"inventory")
                print("editions",ordinal,flush=True)
                sleep(.25)
    current()
    totals = Counter()
    for item in items:
        watch()
        data = fetch(books[item["edition"]])
        valid(data["edition"]==item["edition"],"wrong_entry")
        totals.update(data["summary"]["counts"])
    valid(totals["lines"]==state[4]["counts"]["sentences"] and
          totals["lines"]==totals["need_first"]+totals["need_second"]+totals["second"] and
          totals["drafts"]>=state[2]["counts"]["proposals"], "incomplete")
    result = dict(origin=origin,books=books,counts=dict(totals),state="private_compilation")
    stamp = key(result)
    current()
    store.put(stamp,result)
    valid(fetch(stamp)==result,"lost_receipt")
    current()
    if head.get("checkpoint")!=stamp:
        desk.append(BASE,bc.STATUS,dict(state=result["state"],counts=dict(totals),checkpoint=stamp))
    store.event(bc.VERSION,stamp,"checked",runner=sha(Path(__file__)),counts=dict(totals))
    print("books",stamp,dict(totals),flush=True)


if __name__=="__main__":
    parser = ArgumentParser()
    parser.add_argument("--after")
    parser.add_argument("--book",type=int,choices=range(1,59))
    parser.add_argument("--root",type=int)
    parser.add_argument("--batches",type=int,choices=(0,1),default=0)
    args = parser.parse_args()
    if bool(args.book)!=bool(args.after) or (not args.book and (args.batches or args.root is not None)):
        parser.error("select one book and its checkpoint before advancing")
    safe(lambda:guarded("book-compilation",lambda check,store:run(check,store,args)))
