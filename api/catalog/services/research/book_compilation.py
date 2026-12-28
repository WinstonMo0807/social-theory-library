"""A branch of ordered reading that preserves published and sealed work.

Reconstruct from authorized originals and rebound receipts, never from a model's
claim that a chapter was read. A heading is not a unit of academic acceptance.
"""
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path

from ..academic_reading import digest, ensure
from ..retrieval import chapter_threads as threads, ordered_compilation as oc

VERSION = "book-compilation-1"
STATUS = "book-compilation.status.jsonl"
rp = oc.progress
STATES = {"待补读":"revisit", "原文异常":"anomaly", "仅语境初判":"background", "有待核提案":"cited"}


def signature():
    source = [__file__, *(m.__file__ for m in (threads,rp,rp.rq,rp.rq.sequence,oc,oc.cr,oc.clauses))]
    return [sha256(Path(f).read_bytes()).hexdigest() for f in source]


def intervals(start, stop, existing):
    """Unaudited spans must be disjoint and contained in their own first-pass response."""
    cursor = start
    for a, b in sorted(existing):
        ensure(cursor <= a < b <= stop, "overlap_or_outside_parent")
        if cursor < a:
            yield [cursor, a]
        cursor = b
    if cursor < stop:
        yield [cursor, stop]


def summarize(atlas, queue, ledger, records):
    """Count each sentence once, including front matter and structurally uncertain sections."""
    by_input = defaultdict(list)
    for record in records:
        source = record["source"]
        initial = source["initial"]
        ensure(record["id"] == digest({k:v for k,v in record.items() if k!="id"}) and
               source["initial_response"] == ledger["replies"].get(initial) and
               source["model"] == queue["model"] and source["edition"] == atlas["edition"] and
               len(record["coverage"]) == record["stop"]-record["start"], "stale_second")
        by_input[initial].append(record)
    groups, runs, total = [], [], Counter()
    for group, held in threads.inventory(atlas, queue, ledger):
        summary = Counter()
        for i in group["runs"]:
            ensure(i == len(runs), "unassigned_run")
            job = queue["runs"][i]
            counts = Counter(lines=job["counts"]["lines"], first=0, second=0,
                             need_first=0, need_second=0, drafts=0, packets=0)
            gaps = []
            for j,p in enumerate(job["packets"]):
                a,b,handle = p["start"],p["stop"],p["input"]
                parts = by_input.pop(handle, [])
                if handle not in ledger["replies"]:
                    ensure(not parts, "orphan")
                    counts.update(need_first=b-a, packets=1)
                    gaps.append(["first", j, a, b])
                    continue
                counts["first"] += b-a
                holes = intervals(a,b,((r["start"],r["stop"]) for r in parts))
                for left,right in holes:
                    gaps.append(["second", j, left, right])
                    counts["need_second"] += right-left
                for r in parts:
                    counts.update(second=len(r["coverage"]), drafts=len(r["entries"]),
                                  holds=len(r["holds"]), notes=int(bool(r["check"])))
                    counts.update(STATES[c["state"]] for c in r["coverage"])
            ensure(counts["first"] == ledger["runs"][i]["counts"]["covered"]
                   and counts["lines"] == counts["first"]+counts["need_first"]
                   and counts["first"] == counts["second"]+counts["need_second"]
                   and counts["second"] == sum(counts[k] for k in STATES.values()), "count_loss")
            summary.update(counts)
            runs.append(dict(root=group["root"], counts=dict(counts), gaps=gaps))
        # Missing images or weak headings prevent a chapter claim, not reading the text that exists.
        stage = ("first" if summary["need_first"] else "second" if summary["need_second"]
                 else "review" if summary["lines"] else "no_text")
        groups.append(dict(root=group["root"], id=group["id"], kind=group["kind"], runs=group["runs"],
                           issues=held, flags=group["flags"], stage=stage, counts=dict(summary)))
        total.update(summary)
        total.update(groups=1, chapters=int(group["kind"]=="chapter"), connected=int(not held),
                     second_groups=int(not held and stage=="review"))
        total["groups_"+stage] += 1
    ensure(not by_input and len(runs) == len(queue["runs"]) and
           total["lines"] == ledger["counts"]["sentences"] and
           total["first"] == ledger["counts"]["covered"], "missing_coverage")
    return dict(groups=groups, runs=runs, counts=dict(total))


def select(summary, root=None):
    """Default to book order. A specified group can never advance a neighbouring one."""
    if root is not None:
        ensure(type(root) is int and root>=0, "invalid_root")
        matches = [g for g in summary["groups"] if g["root"]==root]
        ensure(len(matches)==1, "not_a_root")
        return matches[0]
    return next((g for g in summary["groups"] if g["stage"] in ("first","second")), None)


def replay(book, plan, atlas, queue, history, ledger, entry, fetch, check):
    """Verify all observed replies, including those without any second reading."""
    rp.rq.anchors(book,plan,atlas)
    ensure(ledger == rp.project(queue,atlas,history,ledger["replies"])
           and entry["ledger"] == digest(ledger), "changed_ledger")
    for i, job in enumerate(queue["runs"]):
        if ledger["runs"][i]["counts"]["processed"]:
            check()
            rows = rp.rq.reopen(book,plan,atlas,queue,i,queue["model"],check)
            for j,p in enumerate(job["packets"]):
                handle = p["input"]
                if handle in ledger["replies"]:
                    check()
                    stamp = ledger["replies"][handle]
                    rp.inspect_answer(book,job,rows,queue["model"],j,fetch(handle,stamp),stamp)
    records,view = oc.replay(book,plan,atlas,queue,ledger,entry,fetch,check)
    return records,view,summarize(atlas,queue,ledger,records)


def edition_entry(book, ledger, records):
    view = oc.project(book,records)
    return dict(ledger=digest(ledger), snapshot=book.snapshot, graph=digest(view.dependency_map()),
                bindings=[[r["source"]["initial"],r["start"],r["stop"],r["source"]["input"],
                           r["source"]["response"],r["id"]] for r in records])


def advance(book, plan, atlas, queue, history, ledger, records, group, check, first, second):
    """One chapter at most. Callbacks own cache, local model, limits, and authorization."""
    prior = summarize(atlas,queue,ledger,records)
    ensure(select(prior, group["root"]) == group, "changed_selection")
    known = dict(ledger["replies"])
    affected = {}
    for i in group["runs"]:
        if not prior["runs"][i]["counts"]["need_first"]:
            continue
        job = queue["runs"][i]
        rows = rp.rq.reopen(book,plan,atlas,queue,i,queue["model"],check)
        for j,p in enumerate(job["packets"]):
            check()
            handle = p["input"]
            if handle in known:
                continue
            req = oc.cr.request(book,rows,p["start"],p["stop"],queue["model"])
            ensure(req[0] == handle, "wrong_first_input")
            response = first(req)
            if response is not None:
                known[handle], _ = rp.inspect_answer(book,job,rows,queue["model"],j,response)
    updated = rp.project(queue,atlas,history,known)
    # Recover split replies in the same order as the original second-pass runner.
    for i in group["runs"]:
        job = queue["runs"][i]
        rows = rp.rq.reopen(book,plan,atlas,queue,i,queue["model"],check)
        for j,p in enumerate(job["packets"]):
            check()
            handle = p["input"]
            if handle not in known:
                continue
            req = oc.cr.request(book,rows,p["start"],p["stop"],queue["model"])
            ensure(req[0] == handle, "wrong_parent")
            raw = first(req, known[handle])
            stamp,labels = rp.inspect_answer(book,job,rows,queue["model"],j,raw,known[handle])
            packet = oc.Packet(i,j,p["start"],p["stop"],handle,stamp,tuple(map(tuple,labels)))
            affected[handle] = []
            for a,b in oc.partition(book,rows,packet):
                for record in second(rows,packet,a,b):
                    ensure(record["source"]["initial"]==handle and
                           a <= record["start"] < record["stop"] <= b, "escaped_partition")
                    affected[handle].append(record)
    old = defaultdict(list)
    for r in records:
        old[r["source"]["initial"]].append(r)
    result = []
    for job in queue["runs"]:
        for p in job["packets"]:
            k = p["input"]
            result.extend(affected[k] if k in affected else old[k])
    ensure({r["id"] for r in records} <= {r["id"] for r in result}, "lost_record")
    return updated, result, summarize(atlas,queue,updated,result)
