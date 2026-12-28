"""Prepare one bounded, replayable reading round. The chapter list is never an exclusion rule."""
from argparse import ArgumentParser, Namespace
from collections import defaultdict
from fractions import Fraction
from pathlib import Path

from books import body_priority, compile_book, reading_priority, shelf_step
from contexts.session import protected, safe
from d2_discourse_plan import PILOT, key, sha, valid
from d2_scholar_trial import limited


def choose(groups, openings, recoveries, interruptions, positions, pilots=PILOT):
    """Enumerate each still-readable edition once. Do not treat an unsplittable line as complete."""
    manual = defaultdict(int)
    for n,root,_,a,b,reason in interruptions:
        if reason=="manual":
            valid(b==a+1,"bad_manual_range")
            manual[n,root]+=1
    indexed = {(row["book"],row["root"]):row for row in groups}
    valid(len(indexed)==len(groups) and set(manual)<=indexed.keys(), "bad_groups")
    for loc,count in manual.items():
        valid(count<=indexed[loc]["need_second"],"lost_manual")
    by_book = defaultdict(list)
    for r in groups:
        by_book[r["book"]].append(r)
    order,done = [],set()

    def admit(row,reason):
        n = row["book"]
        base = indexed[n,row["root"]]
        valid(n not in done and base.items()<=row.items() and base["stage"] in ("first","second")
              and base["need_first"]+base["need_second"]>manual.get((n,row["root"]),0),"inactive_group")
        done.add(n)
        order.append(dict(row,reason=reason))
    for r in recoveries:
        valid(bool(r.get("repair")),"missing_repair")
        admit(r,"recovery")

    blocked,priority,ordinary = [],[],[]
    numbers = {row["book"]:row for row in openings}
    valid(len(numbers)==len(openings) and numbers.keys()<=set(pilots), "duplicate_opening")
    for n,rows in by_book.items():
        if n in done:
            continue
        waiting = [r for r in rows if r["stage"] in ("first","second")]
        ready = [r for r in waiting if r["need_first"]+r["need_second"]>manual.get((n,r["root"]),0)]
        if not ready:
            if waiting:
                blocked.append(n)
            continue
        # Previous group's end must be the next group's actual start, not just the same page.
        boundary = {}
        for left,right in zip(rows,rows[1:]):
            if left["stage"]!="review" or left["kind"]!="chapter" or right["kind"]!="chapter":
                continue
            if left["issues"] or right["issues"] or right["root"]!=left["root"]+1:
                continue
            last = positions[n,left["root"]][1]
            if last and len(last)==2 and all(type(v) is int for v in last) and last==positions[n,right["root"]][0]:
                boundary[right["root"]] = left["group"]
        active = [r for r in ready if r["second"] or 0<r["first"]<r["lines"]]
        following = [r for r in ready if r["root"] in boundary]
        def rank(r):
            return (r["kind"]!="chapter" or bool(r["issues"]),r["stage"]!="second",r["root"])
        if n in numbers and any(r["root"]==numbers[n]["root"] for r in ready):
            chosen,reason = numbers[n],"numbered"
        elif any(r["second"] and not rank(r)[0] for r in active):
            chosen,reason = min((r for r in active if r["second"]),key=rank),"started"
        elif following:
            target = min(following,key=lambda r:r["root"])
            chosen,reason = dict(target,previous=boundary[target["root"]]),"adjacent"
        elif any(not rank(r)[0] for r in active):
            chosen,reason = min(active,key=rank),"started"
        else:
            chosen,reason = min(ready,key=rank),"inventory"
        progress = Fraction(sum(r["first"]+r["second"] for r in rows),2*sum(r["lines"] for r in rows))
        (priority if n in pilots else ordinary).append((progress,n,chosen,reason))
    priority.sort()
    ordinary.sort()
    # With two or more free places, at least one goes to the rest of the collection.
    for _,_,row,reason in priority[:1]+ordinary[:1]+priority[1:]+ordinary[1:]:
        admit(row,reason)
    waiting = {r["book"] for r in groups if r["stage"] in ("first","second")}
    valid(done.isdisjoint(blocked) and done|set(blocked)==waiting, "unaccounted_edition")
    return order,sorted(blocked),[[n,g,c] for (n,g),c in sorted(manual.items())]


def focus(plan,items,access,receipt,fetch,current,watch,audit_id):
    from catalog.services.research import reading_gaps
    valid(bool(audit_id), "missing_audit")
    recovery = reading_priority.focus(plan,items,receipt,fetch,audit_id)
    audit = fetch(audit_id)
    valid(audit["desk"]==sha(Path(reading_gaps.__file__)), "stale_coverage")
    numbered = body_priority.focus(plan,items,access,receipt,fetch,current,watch)
    # Only editions with a fully reread chapter can have a proven continuation.
    candidates = {r["book"] for r in plan["groups"]
                  if r["stage"]=="review" and r["kind"]=="chapter" and not r["issues"]}
    positions = {}
    for n,item in enumerate(items,1):
        if n not in candidates:
            continue
        current()
        part = fetch(receipt["books"][item["edition"]])
        atlas = fetch(fetch(part["queue"])["atlas"])
        valid(part["ordinal"]==n and part["entry"]["snapshot"]==atlas["snapshot"],"changed_snapshot")
        for root,run in enumerate(atlas["runs"]):
            positions[n,root] = (run["start"],run["end"])
    order,blocked,manual = choose(plan["groups"],numbered["order"],recovery["order"],
                                  audit["interruptions"],positions)
    current()
    return dict(plan,base=key(plan),order=order,priority="continuous",blocked=blocked,manual=manual,
                audit=audit_id,openings=key(numbered),recovery=key(recovery),
                selection=sha(Path(__file__)))


def run(check,store,args):
    watch,_ = limited(store,check)
    fetch = compile_book.fetcher(store)
    plan,items,access,receipt,current = shelf_step.prepare(watch,store,Namespace(after=args.after,resume=None))
    chosen = focus(plan,items,access,receipt,fetch,current,watch,args.audit)
    current()
    stamp = key(chosen)
    store.put(stamp,chosen)
    valid(fetch(stamp)==chosen and not chosen["published"], "lost_plan")
    print("round",stamp,len(chosen["order"]),"manual",chosen["manual"],"blocked",chosen["blocked"])
    print("next",[(r["book"],r["root"],r["stage"],r["reason"]) for r in chosen["order"][:8]])


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--after",required=True)
    cli.add_argument("--audit",required=True)
    args = cli.parse_args()
    safe(lambda:protected("reading-round",False,lambda check,store:run(check,store,args)))
