"""Reconcile each once-truncated sentence with a live second-pass record or a specific open gap."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path

from books import compile_book, pass_audit, reading_priority, shelf_step, knowledge
from contexts.session import protected,safe
from d2_discourse_plan import key,sha,valid
from d2_scholar_trial import limited


def positions(audit):
    table = {}
    for n,root,h,a,b,why in audit["interruptions"]:
        for point in reading_priority.points([(h,a,b,why)]):
            pos = n,root,*point
            valid(pos not in table, "duplicate")
            table[pos] = why
    valid(len(table)==audit["counts"].get("after_failure",0), "missing_interruption")
    return table


def run(check,store,args):
    watch,budget = limited(store,check)
    fetch = compile_book.fetcher(store)
    start,now = fetch(args.start),fetch(args.finish)
    old = fetch(start["source"])
    plan,items,access,final,current = shelf_step.prepare(watch,store,args)
    valid(start["program"]==now["program"]==sha(Path(pass_audit.__file__))
          and old["origin"]==final["origin"] and old["books"].keys()==final["books"].keys()
          and all(plan[k]==now[k] for k in ("source","knowledge","layout")), "changed_audit")
    before,after = positions(start),positions(now)
    valid(after.keys()<=before.keys(), "additional_failures")
    pending = set(before)
    by_book = {}
    resolved = set()
    status = Counter()
    for n,item in enumerate(items,1):
        watch()
        ed = item["edition"]
        previous = fetch(old["books"][ed])
        part = fetch(final["books"][ed])
        leaves = [q[2:] for q in start["interruptions"] if q[0]==n]
        if not leaves:
            valid(previous==part, "unrelated_edition")
            continue
        current()
        valid(previous["entry"]["snapshot"]==part["entry"]["snapshot"]
              and previous["queue"]==part["queue"] and previous["legacy"]==part["legacy"],"moved_book")
        gained = reading_priority.recovered(previous,part,leaves)
        book,records,queue,_ = knowledge.reopen(item,access,part,watch)
        atlas = fetch(queue["atlas"])
        planner = book.plan(watch,780)
        anchors = {}
        from catalog.services.research import book_compilation as bc
        for r,job in enumerate(queue["runs"]):
            targets = {p["input"] for p in job["packets"]}
            expected = {p for p in before if p[0]==n and p[2] in targets}
            if not expected:
                continue
            rows = bc.rp.rq.reopen(book,planner,atlas,queue,r,queue["model"],watch)
            for point in expected:
                _,root,h,i = point
                entry, = [p for p in job["packets"] if p["input"]==h]
                valid(entry["start"]<=i<entry["stop"] and root==part["summary"]["runs"][r]["root"],
                      "changed_packet")
                ref = rows[i].proof
                book.verify(ref)
                valid(point not in anchors,"repeated_interval")
                anchors[point] = ref
        stats = Counter()
        for point,ref in anchors.items():
            watch()
            n,root,h,i = point
            pending.remove(point)
            hits = [rec for rec in records if rec["source"]["initial"]==h and rec["start"]<=i<rec["stop"]]
            stats.update(sentences=1,cross_page=int(len(ref["segments"])>1))
            if point in after:
                valid(not hits,"already_read")
                stats[after[point]]+=1
                continue
            rec, = hits
            cell = rec["coverage"][i-rec["start"]]
            valid(cell["id"]==ref["id"] and ref in rec["context"] and cell["id"] not in resolved,
                  "different_source")
            resolved.add(cell["id"])
            stats.update(restored=1,selected=int(bool(cell["uses"])),unselected=int(not cell["uses"]),
                         anomaly=int(cell["state"]=="原文异常"),revisit=int(cell["state"]=="待补读"))
        valid(stats["restored"]==gained, "counted_elsewhere")
        by_book[str(n)]=dict(stats)
        print(n,dict(stats),flush=True)
        status.update(stats)
        del book,records,queue,anchors
        budget.measure(0,"recovered")
    current()
    valid(not pending and len(resolved)==len(before)-len(after)==
          final["counts"]["second"]-old["counts"]["second"] and
          old["counts"]["first"]==final["counts"]["first"], "unexplained_change")
    report = dict(program=sha(Path(__file__)),start=args.start,finish=args.finish,source=plan["source"],
                  counts=dict(status),by_book=by_book,positions=key(sorted(resolved)),
                  publication=False,academic_acceptance=None)
    uid = key(report)
    store.put(uid,report)
    valid(fetch(uid)==report,"lost_counts")
    print("reconciled",uid,dict(status),flush=True)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--after",required=True)
    cli.add_argument("--start",required=True)
    cli.add_argument("--finish",required=True)
    args = cli.parse_args()
    args.resume = None
    safe(lambda:protected("reconciled",False,lambda check,store:run(check,store,args)))
