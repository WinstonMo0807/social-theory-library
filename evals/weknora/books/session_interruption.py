"""Interrupt after the first answer of the second book. Only for two unopened first-pass groups."""
from argparse import ArgumentParser, Namespace
from pathlib import Path
from unittest.mock import patch

from books import compile_book, shelf_session
from contexts.session import protected, safe
from d2_discourse_plan import BASE, desk, key, sha, valid


class ProbeComplete(Exception):
    """Never catch a real guard, operator or transport exception."""


def run(check,store,stamp):
    from catalog.services.research import book_compilation as bc, book_review, scan_dependencies
    from catalog.services.research.compilation_receipts import private_key
    fetch = compile_book.fetcher(store)
    plan = fetch(stamp)
    raw = fetch(plan["source"])
    rows = plan["order"][:2]
    valid(len(rows)==2 and all(r["stage"]=="first" and r["first"]==0 for r in rows),"need_fresh_group")
    books = {part["ordinal"]:part for part in (fetch(h) for h in raw["books"].values())
             if part["ordinal"] in {r["book"] for r in rows}}
    packets = []
    for i,row in enumerate(rows):
        check()
        part = books[row["book"]]
        group = bc.select(part["summary"],row["root"])
        queue = fetch(part["queue"])
        handles = [p["input"] for n in group["runs"] for p in queue["runs"][n]["packets"]]
        selected = handles[:4 if i==0 else 1]
        valid(len(selected)==(4 if i==0 else 1) and all(store.get(k) is None and
              store.get(private_key(k)) is None for k in selected),"already_read")
        packets.extend(selected)
    statuses = (bc.STATUS,book_review.STATUS,scan_dependencies.STATUS)
    def heads():
        return [desk.last(BASE/name)["checkpoint"] for name in statuses]
    original = [plan[k] for k in ("source","knowledge","layout")]
    valid(heads()==original,"wrong_plan")
    accepted = []
    real = shelf_session.BatchBudget.after_receipt
    def interrupt(budget,calls):
        real(budget,calls)
        check()
        handle = packets[len(accepted)]
        answer = store.get(private_key(handle))
        valid(answer is not None and answer["input"]==handle and store.get(handle) is None,"not_saved")
        accepted.append([handle,key(answer)])
        if len(accepted)==len(packets):
            raise ProbeComplete
    try:
        with patch.object(shelf_session.BatchBudget,"after_receipt",interrupt):
            shelf_session.run(check,store,Namespace(plan=stamp,books=2,batches=2))
    except ProbeComplete:
        check()
        valid(len(accepted)==5 and heads()==original,"advanced_heads")
        data = dict(plan=stamp,receipt_digests=accepted,heads=original,interrupted=True,
                    published=False,program=sha(Path(__file__)))
        uid = key(data)
        store.put(uid,data)
        valid(fetch(uid)==data,"lost_probe")
        store.event("shelf-session-probe",uid,"intentional_stop",plan=stamp,answers=len(accepted))
        print("intentional_stop",uid,"saved",len(accepted),"heads unchanged",flush=True)
        return
    raise ValueError("did_not_interrupt")


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--plan",required=True)
    args = cli.parse_args()
    safe(lambda:protected("shelf-stop-probe",True,lambda check,store:run(check,store,args.plan)))
