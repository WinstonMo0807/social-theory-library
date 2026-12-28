"""Trace timed second readings to their original ranges, including recovered splits.

Resolve request identities against the actual private branch. No generation,
question inspection, proposed edits, automatic eligibility or changing the plan.
"""
from argparse import ArgumentParser, Namespace
from collections import Counter
import json
from pathlib import Path
import re

from books import compile_book, knowledge, pass_audit, shelf_step
from contexts import session, preflight
from d2_discourse_plan import key, valid, sha
from d2_ordered_units import split_plan
from maintenance import reading_costs as costs


def timed_calls(report, intervals, jobs, model_rows, model, check):
    actual = costs.summarize(intervals,jobs,model_rows,model,check)
    valid(all(actual[k]==report[k] for k in actual), "changed_costs")
    calls = {}
    for row in intervals:
        events = [j for t,j in jobs if row["first"]<=t<=row["control_at"]
                  and j["job"] in costs.ORDERED.values() and j["status"] in ("saved","failed")]
        times = [x for x in model_rows if row["first"]<=x["at"]<row["control_at"]+1]
        for event,timing in zip(events,times,strict=True):
            if event["job"] == costs.ORDERED["second"]:
                handle = event["key"]
                valid(handle not in calls, "duplicate_attempt")
                calls[handle] = (row["edition"],timing)
    valid(len(calls)==report["counts"]["second_requests"], "missing_attempt")
    return calls


def register(groups, width, level, timing, complete, recovered):
    valid(type(width) is int and 1<=width<=9 and level in ("root","part","retry")
          and type(recovered) is bool and type(complete) is bool
          and timing["complete"] is complete and (not complete or not recovered), "wrong_outcome")
    row = groups.setdefault(level,{}).setdefault(width,Counter())
    row.update(requests=1, model_ms=timing["ms"], clipped=int(not complete),
               clipped_ms=0 if complete else timing["ms"], fully_recovered=int(recovered),
               saved_sentences=width if complete else 0)


def inspect_book(check, store, part, book, records, queue, calls, stats, visit=None):
    from catalog.services.research import book_compilation as bc, compilation_receipts as ledger
    fetch = compile_book.fetcher(store)
    branch = ledger.Branch(store)
    entry = part["entry"]
    atlas, first = fetch(queue["atlas"]), fetch(entry["ledger"])
    bound = ledger.bound(fetch,first,entry)
    packets = bc.oc.packets(book,book.plan(check,780),atlas,queue,first,queue["model"],
                            lambda h:bound(h,first["replies"][h]),check)
    existing = {r["source"]["input"]:r for r in records}
    valid(len(existing)==len(records) and queue["model"]==compile_book.MODEL,"ambiguous_ledger")
    for packet, rows in packets:
        for a,b in bc.oc.partition(book,rows,packet):
            attempts = []
            def inspect(i,j,retry):
                request = bc.oc.retry_request if retry else bc.oc.request
                handle = request(book,rows,i,j,queue["model"])[0]
                failure = branch.get(key(["ordered-truncation",handle]))
                planned = split_plan(branch,handle,i,j)
                record = existing.pop(handle,None)
                if record is not None:
                    valid(not planned and failure is None and record["source"]["initial"]==packet.handle
                          and (record["start"],record["stop"])==(i,j),"changed_range")
                    state = "complete"
                else:
                    valid(branch.get(handle) is None, "missing_binding")
                    state = "planned" if planned else "pending"
                    if failure is not None:
                        valid(not planned and failure==dict(request=handle,issue="incomplete"),"bad_marker")
                        state = "truncated"
                uid = ledger.private_key(handle)
                if uid in calls:
                    ordinal, timing = calls.pop(uid)
                    valid(ordinal==part["ordinal"] and state in ("complete","truncated"),"misplaced")
                    level = "retry" if retry else "root" if (i,j)==(a,b) else "part"
                    attempts.append((i,j,level,timing,state=="complete"))
                return state

            _, gaps = pass_audit.trace(a,b,inspect,check)
            for i,j,level,timing,complete in attempts:
                recovered = not complete and not any(i<v and u<j for u,v,_ in gaps)
                register(stats,j-i,level,timing,complete,recovered)
                if visit is not None:
                    visit(book,rows,packet,i,j,level,timing,complete,recovered,records)
    valid(not existing, "unaccounted_answer")


def extend_scope(fetch, before, after, check):
    """Only later readings may be added. All editions and earlier evidence remain bound."""
    valid(before["origin"] == after["origin"] and len(before["books"]) == 58
          and before["books"].keys() == after["books"].keys(), "changed_shelf")
    for edition, old in before["books"].items():
        check()
        new = after["books"][edition]
        if old == new:
            continue
        a, b = fetch(old), fetch(new)
        x, y = a["entry"], b["entry"]
        valid(a["edition"] == b["edition"] == edition
              and all(a[k] == b[k] for k in ("ordinal","queue","legacy"))
              and x["snapshot"] == y["snapshot"]
              and fetch(x["ledger"])["replies"].items() <= fetch(y["ledger"])["replies"].items()
              and set(map(tuple,x["bindings"])) <= set(map(tuple,y["bindings"])),
              "lost_prior_evidence")


def successor(check, store, start, end):
    """Anchor the old time window in this same journal, never in an unrelated new run."""
    loop = costs.loop
    journal = loop.Journal(store,start)
    valid(journal.pointer and journal.state["stage"]=="ready", "unfinished_round")
    head = journal.pointer["checkpoint"]
    cursor = head
    while cursor != end:
        check()
        row = journal.fetch(cursor)
        loop.check_private(row)
        valid(row["start"]==start and row["program"]==journal.program and row["previous"],
              "unrelated_endpoint")
        cursor = row["previous"]
    plan = journal.fetch(journal.state["plan"])
    loop.validate_plan(plan)

    def unchanged():
        check()
        valid(loop.desk.last(loop.BASE/journal.name)==journal.pointer, "moved_journal")
    unchanged()
    return plan, unchanged


def run(check,store,stamp,visit=None,*,follow=False):
    valid(re.fullmatch("[0-9a-f]{64}",stamp),"wrong_id")
    fetch = compile_book.fetcher(store)
    report = fetch(stamp)
    valid(report["code"]==sha(Path(costs.__file__)) and report["publication"] is False
          and report["academic_acceptance"] is None,"different_meter")
    start,end = report["start"], report["end"]
    valid(all(re.fullmatch("[0-9a-f]{64}",h) for h in (start,end)), "invalid_references")
    original = fetch(fetch(end)["state"]["plan"])
    plan, stable = successor(check,store,start,end) if follow else (original, check)
    _,items,access,receipt,fresh = shelf_step.prepare(check,store,Namespace(after=plan["source"],resume=None))
    valid(costs.loop.current_heads()==costs.loop.heads(plan),"outdated_control")
    if follow:
        extend_scope(fetch,fetch(original["source"]),receipt,check)

    def current():
        fresh()
        stable()

    current()
    intervals, jobs, timings = costs.inputs(check,store,start,end)
    calls = timed_calls(report, intervals,jobs,timings,compile_book.MODEL,check)
    changed = sorted({n for n,_ in calls.values()})
    stats = {}
    for ordinal in changed:
        current()
        valid(type(ordinal) is int and 1<=ordinal<=len(items),"wrong_book")
        item = items[ordinal-1]
        part = fetch(receipt["books"][item["edition"]])
        valid(part["ordinal"]==ordinal and part["edition"]==item["edition"],"bad_range")
        book,records,queue,_ = knowledge.reopen(item,access,part,check)
        inspect_book(check,store,part,book,records,queue,calls,stats,visit)
        current()
    total = Counter()
    for data in stats.values():
        for row in data.values():
            total.update(row)
    counts = report["counts"]
    valid(not calls and total["requests"]==counts["second_requests"]
          and total["clipped"]==counts["second_clipped"] and total["model_ms"]==counts["second_ms"]
          and total["saved_sentences"]==counts["reread"], "unmatched_call_or_range")
    current()
    result = dict(costs=stamp, code=sha(Path(__file__)), figures={
        k:{str(i):row for i,row in data.items()} for k,data in stats.items()},
        total=total, editions=len(changed), academic_acceptance=None, publication=False)
    uid = key(result)
    store.put(uid,result)
    valid(fetch(uid)==result,"missing_receipt")
    current()
    if visit is None:
        print("intervals",uid,json.dumps(result,sort_keys=True))
    return uid,result,current


if __name__=="__main__":
    parser=ArgumentParser()
    parser.add_argument("--costs",required=True)
    args=parser.parse_args()
    preflight.main(False)
    session.safe(lambda:session.protected("reading-sizes",False,lambda check,store:run(check,store,args.costs)))
