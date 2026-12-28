"""Focus a normal, access-checked shelf session on interrupted passages or the agreed pilot books."""
from argparse import ArgumentParser, Namespace
from collections import defaultdict
from pathlib import Path

from books import pass_audit, shelf_step
from contexts.session import protected, safe
from d2_discourse_plan import PILOT, key, sha, valid
from d2_ordered_units import MODEL, make, split_plan
from d2_scholar_trial import limited


def points(leaves):
    result = set()
    for h,a,b,reason in leaves:
        valid(type(a) is int and type(b) is int and 0<=a<b and reason in ("retry","split","manual")
              and (reason=="split" or b==a+1), "bad_leaf")
        for i in range(a,b):
            valid((h,i) not in result, "overlapping_leaves")
            result.add((h,i))
    return result


def recovered(before,after,leaves):
    """Only a new, validated second-pass binding within the frozen set counts."""
    old = {tuple(b) for b in before["entry"]["bindings"]}
    new = {tuple(b) for b in after["entry"]["bindings"]}
    valid(before["entry"]["ledger"]==after["entry"]["ledger"] and old<=new, "changed_baseline")
    added = points([[h,a,b,"split"] for h,a,b,*_ in new-old])
    valid(added<=points(leaves) and
          after["summary"]["counts"]["second"]-before["summary"]["counts"]["second"]==len(added),
          "outside_recovery")
    return len(added)


def recover_rows(plan,audit,editions):
    indexed = {(r["book"],r["root"]):r for r in plan["groups"]}
    pending = defaultdict(list)
    for n,root,h,a,b,why in audit["interruptions"]:
        valid(type(n) is int and type(root) is int and (n,root) in indexed, "bad_location")
        pending[n,root].append([h,a,b,why])
    result = []
    count = 0
    for (n,root),leaves in sorted(pending.items()):
        row = indexed[n,root]
        summary = audit["by_edition"][editions[n]][str(root)]
        size = len(points(leaves))
        count += size
        valid(size==summary["after_failure"] and size<=summary["pending"]==row["need_second"]
              and sum(x[3]=="manual" for x in leaves)==summary.get("blocked_single",0),
              "inconsistent_audit")
        work = [v for v in leaves if v[3]!="manual"]
        if work and row["stage"]=="second":
            result.append(dict(row,repair=work))
    valid(count==audit["counts"].get("after_failure",0), "lost_leaf")
    result.sort(key=lambda r:(not any(t[-1]=="retry" for t in r["repair"]),r["book"],r["root"]))
    return per_book(result)


def per_book(rows):
    chosen = {}
    for r in rows:
        chosen.setdefault(r["book"],r)
    return list(chosen.values())


def pilot_rows(plan):
    # Continue an active chapter before opening a new one, retain the book's order.
    # If no continuous chapter exists, keep the structural warning and read in place.
    selected = []
    for n in PILOT:
        rows = [r for r in plan["groups"] if r["book"]==n and r["stage"] in ("first","second")]
        if rows:
            selected.append(min(rows,key=lambda r:(r["kind"]!="chapter" or bool(r["issues"]),
                                                    not (r["second"] or 0<r["first"]<r["lines"]))))
    return selected


def focus(plan,items,receipt,fetch,audit_id):
    valid(not plan["resume"] and key(receipt)==plan["source"], "changed_plan")
    if audit_id:
        audit = fetch(audit_id)
        valid(key(audit)==audit_id and all(audit[k]==plan[k] for k in ("source","knowledge","layout"))
              and audit["publication"] is False and audit["academic_acceptance"] is None
              and audit["program"]==sha(Path(pass_audit.__file__)), "stale_audit")
        editions = {i:v["edition"] for i,v in enumerate(items,1)}
        rows = recover_rows(plan,audit,editions)
    else:
        rows = pilot_rows(plan)
    return dict(plan,base=key(plan),order=rows,priority="repair" if audit_id else "pilot",
                audit=audit_id,selection=sha(Path(__file__)))


def run(check,store,args):
    from books.compile_book import fetcher
    watch,_ = limited(store,check)
    plan,items,_,receipt,current = shelf_step.prepare(watch,store,Namespace(after=args.after,resume=None))
    result = focus(plan,items,receipt,fetcher(store),args.audit)
    current()
    uid = key(result)
    store.put(uid,result)
    valid(fetcher(store)(uid)==result, "lost_plan")
    print("priority",uid,result["priority"],[(r["book"],r["root"],r["lines"],r["second"],
          len(points(r.get("repair",[])))) for r in result["order"]],flush=True)


def restore(reader,oc,book,rows,packet,a,b,current,counts,leaves,failed=False):
    """Replay every existing response. Open only the exact split or single fallback authorized."""
    reader.check()
    targets = [(i,j,reason) for h,i,j,reason in leaves if h==packet.handle and i<b and j>a]
    allowance = 0
    if targets:
        handle = oc.request(book,rows,a,b,MODEL)[0]
        error = reader.store.get(key(["ordered-truncation",handle]))
        if error is not None:
            valid(error==dict(request=handle,issue="incomplete") and reader.store.get(handle) is None,
                  "conflicting_truncation")
        plan = split_plan(reader.store,handle,a,b)
        if len(targets)==1 and targets[0][:2]==(a,b):
            valid((targets[0][2]=="retry" and b==a+1 and error is not None) or
                  (targets[0][2]=="split" and failed), "not_interrupted")
            allowance = reader.maximum
        else:
            valid((error or plan) and a+1<b and all(a<=i<j<=b for i,j,_ in targets),"invalid_tree")
            mid = (a+b)//2
            for start,stop in ((a,mid),(mid,b)):
                yield from restore(reader,oc,book,rows,packet,start,stop,current,counts,
                                   leaves,failed or error is not None)
            return
    yield from make(reader,oc,book,rows,packet,a,b,current,counts,allowance)


if __name__=="__main__":
    parser = ArgumentParser()
    parser.add_argument("--after",required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--audit")
    mode.add_argument("--pilot",action="store_true")
    args = parser.parse_args()
    safe(lambda:protected("reading-priority",False,lambda check,store:run(check,store,args)))
