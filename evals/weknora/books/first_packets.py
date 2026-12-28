"""First reading only, with a full compiler replay required before committing the result.

The caller holds the archive's single-writer lease and refreshes the current shelf scope.
No book, credentials, model client or permission decision is kept across batches.
"""
from itertools import islice
from books import compile_book
from d2_discourse_plan import key, valid


def inputs(queue, group):
    for i in group["runs"]:
        for j,p in enumerate(queue["runs"][i]["packets"]):
            yield i,j,p


def empty(queue, group, archive, check):
    """Even an unbound answer at the far end of the group must force recovery."""
    count = 0
    for _,_,p in inputs(queue,group):
        check()
        if archive.get(p["input"]) is not None:
            return False
        count += 1
    valid(count==group["counts"]["packets"]>0,"missing_first_input")
    return True


def unfinished(queue, group, ledger):
    return islice(((r,j,p) for r,j,p in inputs(queue,group) if p["input"] not in ledger["replies"]),4)


def open_queue(store, part, root):
    from catalog.services.research import book_compilation as bc
    fetch = compile_book.fetcher(store)
    queue,history = fetch(part["queue"]),fetch(part["legacy"])
    atlas,ledger = fetch(queue["atlas"]),fetch(part["entry"]["ledger"])
    valid(queue["model"]==compile_book.MODEL
          and part["entry"]["snapshot"]==queue["snapshot"]==atlas["snapshot"]
          and atlas["edition"]==part["edition"] and ledger==bc.rp.project(queue,atlas,history,ledger["replies"])
          and (part["entry"]["bindings"] or bc.summarize(atlas,queue,ledger,[])==part["summary"]),
          "changed_first_queue")
    group = bc.select(part["summary"],root)
    valid(group["stage"]=="first","not_first")
    return queue,history,atlas,ledger,group


def pristine(store, part, root, current, check):
    """Shortcut only an empty, never-started edition's initial orphan scan.

    No advance, no return of source content, and no independent certification of coverage.
    """
    from catalog.services.research import compilation_receipts as journal
    if part["summary"]["counts"]["first"] or part["entry"]["bindings"]:
        return False
    current()
    queue,_,_,ledger,group = open_queue(store,part,root)
    valid(not ledger["replies"] and not part["entry"].get("private"),"not_pristine")
    clean = empty(queue,group,journal.Branch(store),check)
    current()
    return clean


def eligible(part, group):
    # A shorter batch must still allow second readings. Keep the existing mixed path.
    return (not part["entry"]["bindings"] and group["stage"]=="first"
            and group["counts"]["packets"]>=4)


def continuation(part,group):
    """Only four *new first* inputs. Rebind all prior readings before using the fast path."""
    return bool(part["entry"]["bindings"] and group["stage"]=="first"
                and group["counts"]["packets"]>=4 and part["summary"]["counts"].get("second",0)>0
                and group["counts"].get("second")==0)


def stage(store,watch,budget,current,item,access,part,root):
    """Use the standard role reader. Only the four selected inputs need their original rows."""
    from catalog.services.research import book_compilation as bc, compilation_receipts as journal
    current()
    queue,history,atlas,ledger,group = open_queue(store,part,root)
    valid((eligible(part,group) or continuation(part,group)) and
          part["edition"]==item["edition"], "not_first_only")
    branch = journal.Branch(store)
    todo = list(unfinished(queue,group,ledger))
    valid(len(todo)==4 and all(branch.get(p["input"]) is None for _,_,p in todo), "replay_first")
    book,plan = compile_book.volume(item,access,store,watch,current)
    bc.rp.rq.anchors(book,plan,atlas)
    valid(part["entry"]["snapshot"]==book.snapshot and book.source["edition"]==item["edition"]
          and book.source["access"]==item["access"], "wrong_book")
    records = []
    if part["entry"]["bindings"]:
        read = journal.bound(compile_book.fetcher(store),ledger,part["entry"])
        records,_,prior = bc.replay(book,plan,atlas,queue,history,ledger,part["entry"],read,watch)
        valid(prior==part["summary"] and bc.select(prior,root)==group,"different_prior")
    replies = dict(ledger["replies"])
    reader = compile_book.Reader(watch,branch,1)
    reader.chapter_budget = budget
    previous = None
    try:
        for r,j,p in todo:
            current()
            if previous!=r:
                rows = bc.rp.rq.reopen(book,plan,atlas,queue,r,queue["model"],watch)
                previous = r
            req = bc.oc.cr.request(book,rows,p["start"],p["stop"],queue["model"])
            h,prompt,body,schema,limit = req
            valid(h==p["input"] and h not in replies,"changed_first_request")
            current()
            budget.before_request(reader.calls)
            answer = reader.ask("ordered-role",h,prompt,body,schema,current,limit)
            budget.after_receipt(reader.calls)
            valid(answer is not None and branch.get(h)==answer,"unsaved_first")
            replies[h],_ = bc.rp.inspect_answer(book,queue["runs"][r],rows,queue["model"],j,answer)
    finally:
        reader.finish()
    current()
    valid(reader.calls==4 and ledger["replies"].items()<=replies.items(),"lost_first")
    updated = bc.rp.project(queue,atlas,history,replies)
    entry = branch.register(updated,bc.edition_entry(book,updated,records))
    valid(entry["bindings"]==part["entry"]["bindings"] and entry["graph"]==part["entry"]["graph"]
          and set(part["entry"].get("private",()))<=set(entry.get("private",())),"changed_previous_work")
    valid(key(updated)==entry["ledger"],"changed_ledger")
    store.put(entry["ledger"],updated)
    summary = bc.summarize(atlas,queue,updated,records)
    valid(summary["counts"]["first"]-part["summary"]["counts"]["first"]==
          sum(p["stop"]-p["start"] for _,_,p in todo),"unexpected_progress")
    current()
    return dict(part,entry=entry,summary=summary)
