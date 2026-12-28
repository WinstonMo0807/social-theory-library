"""Show frozen, still-missing second-pass intervals without turning failures into readings."""
from collections import defaultdict

from ..academic_reading import digest, ensure
from . import book_compilation as bc

STATUS = "reading-interruptions.status.jsonl"
VERSION = "reading-interruptions-1"
REASONS = dict(split="截断后待分段接续",retry="截断后待单句重试",manual="单句重试仍截断 · 待人工核读")


def inventory(audit,source,knowledge,layout):
    ensure(audit["source"]==source and audit["knowledge"]==knowledge and audit["layout"]==layout
           and audit["publication"] is False and audit["academic_acceptance"] is None, "changed_audit")
    wanted = defaultdict(list)
    seen = set()
    for n,root,h,a,b,kind in audit["interruptions"]:
        ensure(type(n) is int and 1<=n<=58 and type(root) is int and root>=0 and
               type(a) is int and type(b) is int and 0<=a<b and kind in REASONS and
               (kind=="split" or b==a+1) and b-a<=audit["counts"]["after_failure"],"invalid_range")
        for i in range(a,b):
            ensure((h,i) not in seen,"duplicate_gap")
            seen.add((h,i))
        wanted[n].append((root,h,a,b,kind))
    ensure(len(seen)==audit["counts"].get("after_failure",0) and
           sum(kind=="manual" for *_,kind in audit["interruptions"])==audit["counts"].get("blocked_single",0),
           "incorrect_count")
    return dict(wanted)


def cards(book,part,interruptions,fetch,query,check):
    from . import compilation_receipts
    if not interruptions:
        return
    ensure(book.source["edition"]==part["edition"] and book.snapshot==part["entry"]["snapshot"],
           "wrong_edition")
    queue = fetch(part["queue"])
    atlas = fetch(queue["atlas"])
    entry = part["entry"]
    ledger = fetch(entry["ledger"])
    bound = compilation_receipts.bound(fetch,ledger,entry)
    plan = book.plan(check,780)
    _,_,summary = bc.replay(book,plan,atlas,queue,fetch(part["legacy"]),ledger,entry,bound,check)
    ensure(part["summary"]==summary,"changed_group")
    todo = defaultdict(list)
    for root,h,a,b,kind in interruptions:
        todo[h].append((root,a,b,kind))
    selected = []
    for r,run in enumerate(queue["runs"]):
        check()
        data = summary["runs"][r]
        rows = None
        for j,packet in enumerate(run["packets"]):
            h = packet["input"]
            for root,a,b,kind in todo.pop(h,()):
                check()
                ensure(root==data["root"] and h in ledger["replies"] and
                       packet["start"]<=a<b<=packet["stop"] and
                       any(t=="second" and idx==j and left<=a<b<=right
                           for t,idx,left,right in data["gaps"]), "no_longer_missing")
                if rows is None:
                    rows = bc.rp.rq.reopen(book,plan,atlas,queue,r,queue["model"],check)
                ensure(bc.oc.cr.request(book,rows,packet["start"],packet["stop"],queue["model"])[0]==h,
                       "wrong_parent")
                _,refs = bc.oc.cr.context(book,rows,a,b)
                target = {line.proof["id"] for line in rows[a:b]}
                ensure(len(target)==b-a and target<={v["id"] for v in refs},"incomplete_gap")
                evidence = [(ref,"待核原句" if ref["id"] in target else "相邻句 · 仅供核查") for ref in refs]
                address = f"区间 {r+1} 第 {a+1}–{b} 句" if b-a>1 else f"区间 {r+1} 第 {b} 句"
                text = address+"。核对原文、版面和发言者。没有完整二读结果，不据此生成学术判断。"
                if query and query not in REASONS[kind] and not any(
                        query in "".join(book.verify(ref)) for ref in refs):
                    continue
                selected.append(dict(id=digest([VERSION,book.snapshot,h,a,b,kind,refs]),
                                     kind=REASONS[kind],text=text,evidence=evidence))
    ensure(not todo,"missing_inputs")
    yield from selected
